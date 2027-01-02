"""Per ticket: which strategy applies, where every commit has (and hasn't) arrived, and what needs attention.

For each required target of the repo's strategy and each of the ticket's commits, exactly one status:
  in       the commit is an ancestor of <remote>/<target>
  same     the same change is there (cherry-picked or rebased; equal patch-id)
  squash   a merged PR carried it and its squash commit reached the target, directly or through a later merge
  open     a PR that carries it is open
  missing  no PR carries it, or it was pushed after its PR merged
  reverted a later commit in the target reverts it (or the merge that brought it), and nothing restored it
  check    a person has to look: only the message or a "cherry picked from" trailer matches (the patch changed), or a
           revert there can't be tied to it with certainty (`review` says why, deliveryhistory.REVIEW)
The first three hold for what the target contains now, not only for what once arrived: a change whose revert was itself
reverted is back. A cell's `path` lists the commits that decided it.
Rows are the ticket's own commits grouped by patch-id, so a cherry-picked copy is the same row.
"""
import fnmatch
import hashlib
import json
import re

from . import common
from . import deliveryhistory as dh
from . import gitcmd
from . import gittrack as gt
from . import relations
from .redact import redact

SYMBOL = {"in": "✓", "same": "✓", "squash": "✓", "open": "⏳", "missing": "✗", "reverted": "↩", "check": "?"}
LABEL = {"in": "in target", "same": "same change in target", "squash": "via squash PR", "open": "PR open",
         "missing": "missing", "reverted": "reverted", "check": "check by hand"}
GOOD = ("in", "same", "squash")


# --------------------------------------------------------------------------- strategy

def jira_parent(tk, key):
    p = (tk.get("jira") or {}).get("parent")
    if not p:
        card = (common.read_json(common.hp("data", "jira", key + ".json"), {}) or {}).get("card") or {}
        p = card.get("parent")
    return (p or "").strip() or None


def strategy_for(cfg, r, key, tk):
    """(name, how) — ticket override, then a rule (e.g. by Jira parent), then the repo's setting, then the default."""
    return gitcmd.strategy_for(cfg, r.conf, r.data.meta.get("manual"), key, tk, jira_parent(tk, key))


# --------------------------------------------------------------------------- targets

def resolve_targets(r, strat, branches, prs, pins=None):
    """[{role, name, refs, how}] for the strategy's targets. For a pattern role (release/*) the release that counts is
    the branch release tracking resolved for the ticket's Jira release (`pins`, verified against the refs), else the
    PR's target, else the parent of the ticket branch cut from it; with neither, every recent release branch (and
    main) is checked and the column says so. A UAT branch release tracking requires is added as one more target."""
    bases = r.conf["bases"]
    pins = pins or {}
    out = []
    roles = list(strat["targets"])
    # A confirmed shipping branch still needs checking on tickets whose strategy only tracks QA.
    if pins.get("release") and "release" not in roles:
        roles.insert(0, "release")
    for role in roles:
        if role == "release" and pins.get("release"):
            ref = r.ref_for(pins["release"])
            out.append({"role": role, "name": pins["release"], "refs": [ref] if ref else [], "pinned": True,
                        "how": "the Jira release's branch" if ref else "release branch %s not found" % pins["release"]})
            continue
        if role == "uat" and pins.get("uat"):
            ref = r.ref_for(pins["uat"])
            out.append({"role": role, "name": pins["uat"], "refs": [ref] if ref else [],
                        "how": "UAT required (release tracking)" if ref else "UAT branch %s not found" % pins["uat"]})
            continue
        if not gt.is_pattern_role(bases, role):
            refs = r.base_refs(role)
            out.append({"role": role, "name": (r.remote_name(refs[0]) or refs[0]) if refs else role, "refs": refs[:1],
                        "how": "base" if refs else "no %s branch found" % role})
            continue
        pats = gt._list(bases.get(role))
        named = []
        for p in sorted(prs, key=lambda p: p.get("merged_at") or p.get("created_at") or "", reverse=True):
            if p.get("target") and any(fnmatch.fnmatchcase(p["target"], x) for x in pats) and p.get("state") != "closed":
                named.append((p["target"], "PR #%s target" % p["number"]))
        for b in sorted(branches, key=lambda b: b.get("created_at") or "", reverse=True):
            if guessed(b):
                continue  # a guess can't pick the release that counts
            if b.get("parent_role") == role and b.get("parent") and any(fnmatch.fnmatchcase(b["parent"], x) for x in pats):
                named.append((b["parent"], "parent of %s" % b["branch"]))
        if named:
            name, how = named[0]
            ref = r.ref_for(name)
            out.append({"role": role, "name": name, "refs": [ref] if ref else [], "how": how})
            continue
        refs = r.base_refs(role) + r.base_refs("main")
        out.append({"role": role, "name": "any %s" % role, "refs": refs, "any": True,
                    "how": "no %s branch linked yet: checked every recent %s branch and main" % (role, role)})
    if pins.get("uat") and "uat" not in strat["targets"]:
        ref = r.ref_for(pins["uat"])
        out.append({"role": "uat", "name": pins["uat"], "refs": [ref] if ref else [], "extra": True,
                    "how": "UAT required (release tracking)" if ref else "UAT branch %s not found" % pins["uat"]})
    return out


def pins_for(tk, repo):
    """{release, uat}: the branches release tracking pinned for this repo (release.resolve), or {}."""
    return (((tk or {}).get("release") or {}).get("pins") or {}).get(repo) or {}


# --------------------------------------------------------------------------- rows

def _subject_tickets(s, cfg):
    return set(common.find_tickets(s or "", cfg.get("ticket_prefixes") or []))


def rows_for(r, key, counted, cfg):
    """The ticket's commits, grouped by patch-id. A commit whose subject names another ticket (and not this one), or
    that isn't mine and doesn't name this ticket (for example a release delta brought in by a merge), is left out."""
    picked = []
    for b in counted:
        for c in b.get("own") or []:
            ts = _subject_tickets(c["subject"], cfg)
            if key in ts or (not ts and c.get("mine", True) is not False):  # unknown authorship stays in the check
                picked.append((b["branch"], c))
    pids = r.patch_ids([c["sha"] for _, c in picked])
    rows = {}
    for bname, c in picked:
        rid = pids.get(c["sha"]) or c["sha"]
        row = rows.setdefault(rid, {"id": rid, "pid": pids.get(c["sha"]) or "", "shas": [], "subject": c["subject"],
                                    "date": c["date"], "branches": [], "picked_from": []})
        if c["sha"] not in row["shas"]:
            row["shas"].append(c["sha"])
        if bname not in row["branches"]:
            row["branches"].append(bname)
        if c.get("picked_from"):
            row["picked_from"].append(c["picked_from"])
        if c["date"] < row["date"]:
            row["date"], row["subject"] = c["date"], c["subject"]
    # a copy whose patch changed (conflict resolved while cherry-picking, with a -x trailer) joins its original as a
    # loose copy: reaching a target only through it reads "check by hand"
    by_sha = {s: rid for rid, row in rows.items() for s in row["shas"]}
    for rid, row in list(rows.items()):
        if len(row["shas"]) != 1 or not row["picked_from"]:
            continue
        src = next((by_sha[s] for s in by_sha for p in row["picked_from"] if s.startswith(p) and by_sha[s] != rid), None)
        if src and src in rows:
            rows[src].setdefault("loose", []).append(row["shas"][0])
            rows[src]["branches"] += [b for b in row["branches"] if b not in rows[src]["branches"]]
            del rows[rid]
    return sorted(rows.values(), key=lambda x: x["date"])


# --------------------------------------------------------------------------- the check

def _shared_merges(r, names):
    """Integration PRs can carry several tickets. They never become the ticket's own PRs."""
    from .release import MAX_SHARED_PRS
    candidates = [p for p in r.data.prs.values()
                  if p.get("source") and p["source"] not in names and p.get("state") == "merged"
                  and p.get("merge_commit") and p.get("head_at_merge") and p.get("number")
                  and gitcmd.role_of(p.get("target"), r.conf["bases"]) == "qa"]
    return sorted(candidates, key=lambda p: p.get("merged_at") or "", reverse=True)[:MAX_SHARED_PRS]


class Checker:
    """One ticket's rows against its targets. What a target still holds is replayed from its own history
    (deliveryhistory.py), which the refresh reads once per target and shares between tickets."""

    def __init__(self, r, key, rows, prs, branches, cfg):
        self.r, self.key, self.rows, self.prs, self.branches, self.cfg = r, key, rows, prs, branches, cfg
        since = min([x["date"] for x in rows] or [common.now_iso()])
        d = common.parse_ts(since)
        self.since = d - gt._days(3) if d else None
        self.all_refs = []
        self.shared = _shared_merges(r, {b["branch"] for b in branches})
        self.merged = [p for p in prs if p.get("state") == "merged" and p.get("target") and p.get("merge_commit")
                       and p.get("head_at_merge")]
        self.checked = {}  # ref -> its History
        self._recent, self._intro, self._carried = {}, {}, {}

    def history(self, ref):
        if ref not in self.checked:
            self.checked[ref] = self.r.history(ref)
        return self.checked[ref]

    # ---- how a change can have come in
    def recent(self, ref):
        """The target's commits since this ticket began, without merges: [(commit, redacted subject)]."""
        if ref not in self._recent:
            out = []
            for c in self.history(ref).nodes.values():
                d = common.parse_ts(c["date"]) if len(c["parents"]) < 2 else None
                if d and (not self.since or d >= self.since):
                    if "text" not in c:
                        c["text"] = redact(c["subject"])[:200]  # as the ticket's own commits are kept
                    out.append((c, c["text"]))
            self._recent[ref] = out
        return self._recent[ref]

    def copies(self, ref, row, squashes=()):
        """({sha: "same"} of the target commits with the row's patch (or a squash's), {sha: why} of the ones where only
        the message or a trailer matches)."""
        nodes = self.history(ref).nodes
        shas = row["shas"] + list(squashes)
        subjects = {row["subject"]} | {nodes[s].get("text") for s in squashes}
        others = {s for x in self.rows if x is not row for s in x["shas"]}
        cands, near = [], {}
        for c, text in self.recent(ref):
            if c["sha"] in shas:
                continue
            pick = re.search(r"cherry picked from commit ([0-9a-f]{7,40})", c["body"] or "")
            match = text in subjects or bool(pick and any(s.startswith(pick.group(1)) for s in shas))
            if match or self.key in _subject_tickets(text, self.cfg):
                cands.append(c["sha"])
            if match and c["sha"] not in others:
                near[c["sha"]] = "same message, different patch (conflict-resolved cherry-pick?)"
        pids = self.r.patch_ids(cands + list(squashes)) if cands else {}
        want = {x for x in [row["pid"]] + [pids.get(s) for s in squashes] if x}
        same = {s: "same" for s in cands if pids.get(s) in want}
        for s in row.get("loose") or []:
            if s in nodes:
                near[s] = "cherry-picked with changes (conflict resolved?)"
        return same, {s: why for s, why in near.items() if s not in same}

    def carried(self, row, pr):
        """Did the final head of a merged PR hold this row? True, False (it never did), "undone" (reverted in it) or
        "unsure" (a revert in it may concern the row)."""
        k = (row["id"], pr["number"])
        if k not in self._carried:
            head, h = pr["head_at_merge"], self.r.pr_heads()
            mine = [s for s in row["shas"] if s in h.ancestors(head)]
            if mine:
                state, _path = dh.settle(self.r, h, dict.fromkeys(mine, "in"), None, row["shas"], {row["subject"]}, at=head)
                self._carried[k] = {True: True, False: "undone", None: "unsure"}[state]
            elif head in h.nodes and h.state == dh.COMPLETE:
                self._carried[k] = False
            else:
                self._carried[k] = any(self.r.is_ancestor(s, head) for s in row["shas"])
        return self._carried[k]

    # ---- one cell
    def cell(self, row, tgt):
        """{s: status, ref?, via?, pr?, why?, review?, path?}"""
        found = {}
        for ref in tgt["refs"]:
            found[ref] = self._settled(ref, row)
            if (found[ref] or {}).get("s") in GOOD:
                return found[ref]
        for ref in tgt["refs"]:
            if found[ref] is None or found[ref].pop("_loose", None):
                far = self._outside(ref, row)
                if (far or {}).get("s") in GOOD:
                    return far
                found[ref] = far or found[ref]
        if tgt["role"] == "qa":
            for ref in tgt["refs"]:
                got = self._shared(ref, row)
                if got:
                    return got
        rest = [c for c in found.values() if c]
        if rest:  # another release branch may still hold it: a doubt outranks a revert
            return next((c for c in rest if c["s"] == "check"), rest[0])
        return self._absent(row, tgt)

    def _verdict(self, ref, row, intro, maybe=None, prs=None):
        """The row's cell from the commits that brought it to `ref`, or None when nothing did."""
        h, prs = self.history(ref), prs or {}
        # a revert can also name the row's commit or merge as it is in another target
        alias = list(row["shas"]) + [p["merge_commit"] for p in self.merged if p["merge_commit"] not in h.nodes
                                     and h.names(p["merge_commit"]) and self.carried(row, p) is True]
        state, path = dh.settle(self.r, h, intro, maybe, alias, {row["subject"]})
        steps = dh.saved_path(path)
        last = {op: (sha, detail) for op, sha, detail in path if detail is not None or op == "introduced"}
        if state:
            sha = last["introduced"][0] if "introduced" in last else last["restored"][0]
            hit = {"s": intro.get(sha, "same"), "ref": ref, "via": sha[:9], "path": steps}
            if sha in prs:
                hit["pr"] = prs[sha]
            undo = ["%s by %s" % (op, s[:9]) for op, s, _d in path if op in ("reverted", "restored")]
            if undo:
                hit["why"] = ", then ".join(undo[-4:])
                if path[-1][0] == "introduced" or undo[-1].startswith("reverted"):
                    hit["why"] += ", then brought in again by %s" % sha[:9]
            return hit
        if state is False:
            if not intro or "reverted" not in last:
                return None  # only a lookalike was there, and it is gone
            sha, of = last["reverted"]
            return {"s": "reverted", "ref": ref, "via": sha[:9], "path": steps,
                    "why": "reverted by %s" % sha[:9] + ("" if of in row["shas"] else " (which undoes %s)" % of[:9])}
        sha, code = last.get("review") or (path[-1][1], "merge")
        cell = {"s": "check", "ref": ref, "via": sha[:9], "path": steps}
        if code in dh.REVIEW:
            return dict(cell, why=dh.REVIEW[code][0] % sha[:9], review=code)
        return dict(cell, why=code, **({} if intro else {"_loose": True}))

    def _settled(self, ref, row):
        """From the target's own bounded history: the exact commits, then same-patch copies, then the squash of a PR."""
        h = self.history(ref)
        intro = self._intro[(ref, row["id"])] = {s: "in" for s in row["shas"] if s in h.nodes}
        got = self._verdict(ref, row, intro) if intro else None
        if got and got["s"] in GOOD:
            return got
        same, near = self.copies(ref, row)
        if same:
            intro.update(same)
            got = self._verdict(ref, row, intro)
            if got and got["s"] in GOOD:
                return got
        # A PR squashed into release can reach QA when release is merged there. Require the actual merge commit in this
        # ref and the row in the final PR head, even for a direct merge.
        prs = {}
        for p in self.merged:
            mc = p["merge_commit"]
            if mc not in h.nodes or mc in intro:
                continue
            had = self.carried(row, p)
            if had is True:
                prs[mc] = p["number"]
            elif had == "unsure":
                near[mc] = "PR #%s carried it, but a revert on its branch may concern it" % p["number"]
            elif had == "undone" and not got:
                got = {"s": "reverted", "ref": ref, "via": mc[:9],
                       "why": "reverted on the branch before PR #%s merged" % p["number"]}
        if prs:
            intro.update(dict.fromkeys(prs, "squash"))
            got = self._verdict(ref, row, intro, prs=prs)
            if not got or got["s"] not in GOOD:  # the squash itself may have been brought back
                again = {s: "same" for s in self.copies(ref, row, list(prs))[0] if s not in intro}
                if again:
                    intro.update(again)
                    got = self._verdict(ref, row, intro, prs=prs)
        if near and (not got or got["s"] == "reverted"):
            got = self._verdict(ref, row, intro, near, prs) or got
        return got

    def _outside(self, ref, row):
        """The change is in the target, but came in before the history read, or that read failed: ask git directly."""
        h, hit, merge = self.history(ref), None, None
        for sha in row["shas"]:
            if sha not in h.nodes and ref in self.r.containing(sha, self.all_refs):
                hit = {"s": "in", "ref": ref, "via": sha[:9], "path": [{"op": "introduced", "sha": sha}]}
                break
        for p in self.merged if not hit else ():
            merge = p["merge_commit"]
            if merge not in h.nodes and self.r.is_ancestor(merge, ref) and self.carried(row, p) is True:
                hit = {"s": "squash", "ref": ref, "pr": p["number"], "via": merge[:9], "path": [{"op": "introduced", "sha": merge}]}
                break
        if not hit:
            return None
        if h.state == dh.UNAVAILABLE:  # ancestry alone, tried again on the next check
            return dict(hit, why="reverts not checked: git could not read the target's history")
        dh.older_reverts(self.r, h, self.r.history_since())
        if h.concerns(row["shas"] + ([merge] if merge else []), {row["subject"]}):
            return {"s": "check", "ref": ref, "via": hit["via"], "why": dh.REVIEW["limited"][0], "review": "limited",
                    "path": hit["path"]}
        return hit

    def _shared(self, ref, row):
        """A squash of a shared release sync has neither the source SHAs nor their individual patch IDs. Require both
        sides of the merged PR: the row in its final head, and its single-parent merge commit in this QA ref."""
        nodes, name = self.history(ref).nodes, self.r.remote_name(ref) or ref
        prs = {p["merge_commit"]: p["number"] for p in self.shared if p["target"] == name and p["merge_commit"] in nodes
               and len(nodes[p["merge_commit"]]["parents"]) == 1 and self.carried(row, p) is True}
        if not prs:
            return None
        return self._verdict(ref, row, dict(self._intro.get((ref, row["id"])) or {}, **dict.fromkeys(prs, "squash")), prs=prs)

    def _absent(self, row, tgt):
        names = {tgt["name"]} | {self.r.remote_name(x) or x for x in tgt["refs"]}
        for p in self.prs:
            if p.get("state") in ("open", "draft") and p.get("target") in names:
                head = self._branch_tip(p.get("source")) or p.get("head")
                if head and any(self.r.is_ancestor(sha, head) for sha in row["shas"]):
                    return {"s": "open", "pr": p["number"]}
        why = self.why_missing(row, names)
        if why == "no PR carries it":
            for p in self.merged:  # merged there once, and this clone has the merge: the target was rewritten
                if p["target"] in names and self.r.sha(p["merge_commit"]) and self.carried(row, p) is True:
                    return {"s": "check", "pr": p["number"], "via": p["merge_commit"][:9], "review": "rewritten",
                            "why": dh.REVIEW["rewritten"][0] % p["number"]}
            if any(self.history(ref).state == dh.SHALLOW for ref in tgt["refs"]):
                return {"s": "check", "why": dh.REVIEW["shallow"][0], "review": "shallow"}
        return {"s": "missing", "why": why}

    def _branch_tip(self, b):
        rec = self.r.data.branches.get(b or "") or {}
        return rec.get("remote_tip") or rec.get("tip")

    def why_missing(self, row, names):
        for b in self.branches:
            if set(row["shas"]) & set(b.get("unpushed_shas") or []) and not b.get("remote_tip"):
                return "not pushed"
        for p in sorted(self.prs, key=lambda p: p.get("merged_at") or ""):
            if p.get("state") != "merged" or p.get("target") not in names or not p.get("head_at_merge"):
                continue
            tip = self._branch_tip(p.get("source"))
            carries = tip and any(self.r.is_ancestor(sha, tip) for sha in row["shas"])
            if carries and not any(self.r.is_ancestor(sha, p["head_at_merge"]) for sha in row["shas"]):
                return "pushed after PR #%s merged" % p["number"]
        for b in self.branches:
            if set(row["shas"]) & set(b.get("unpushed_shas") or []):
                return "not pushed"
        for p in self.prs:  # the host says merged, but the merge isn't in the local refs yet
            if p.get("state") == "merged" and p.get("target") in names and p.get("head_at_merge") and \
                    any(s == p["head_at_merge"] or self.r.is_ancestor(s, p["head_at_merge"]) for s in row["shas"]) and \
                    p.get("merge_commit") and not self.r.sha(p["merge_commit"]):
                return "PR #%s merged; fetch pending" % p["number"]
        return "no PR carries it"


# --------------------------------------------------------------------------- statuses and suggestions

def branch_status(b, prs):
    mine = [p for p in prs if p.get("source") == b["branch"]]
    if b.get("abandoned"):
        return "abandoned"
    if any(p.get("state") in ("open", "draft") for p in mine):
        return "pr_open"
    merged = [p for p in mine if p.get("state") == "merged"]
    if merged:
        last = max(merged, key=lambda p: p.get("merged_at") or "")
        head = last.get("head_at_merge")
        tip = b.get("remote_tip") or b.get("tip")
        if not head or tip == head or not b.get("own") or b["own"][0]["sha"] == head:
            return "merged"
    if b.get("deleted_at") and not b.get("local") or b.get("remote_gone") and not b.get("local"):
        return "merged" if merged else "deleted_remote"
    return "merged" if merged and not b.get("own") else "active"


def guessed(b):
    """The parent (or the role it passes on) was inferred, not recorded by a command or the reflog."""
    return b.get("parent_source") == "inferred" or bool(b.get("role_guessed"))


from_roles = gitcmd.from_roles


def superseded(b, branches, strat, prs):
    """Wrong parent, and the ticket later got a branch from a parent that fits, and this one has no PR and no newer
    commits -> the replacement's name."""
    roles = from_roles(strat)
    if not b.get("parent_role") or b["parent_role"] in roles or guessed(b):
        return None
    if any(p.get("source") == b["branch"] for p in prs):
        return None
    t0 = b.get("created_at") or b.get("first_seen") or ""
    for o in branches:
        if o is b or o.get("parent_role") not in roles:
            continue
        t1 = o.get("created_at") or o.get("first_seen") or ""
        if t1 > t0 and (not b.get("own") or (b["own"][0]["date"] <= t1)):
            return o["branch"]
    return None


def explain_with_relations(row, targets, rels):
    """A missing cell whose change is already in another target that flows into it says so, e.g. "in release/x;
    reaches qa when release/x is merged into qa". Only the wording changes; the verdict stays real reachability."""
    if not rels:
        return
    for t in targets:
        c = row["cells"].get(t["role"]) or {}
        if c.get("s") != "missing":
            continue
        for u in targets:
            cu = row["cells"].get(u["role"]) or {}
            if u is t or cu.get("s") not in ("in", "same", "squash") or u.get("any"):
                continue
            hint = relations.explain(u["name"], t["name"], rels)
            if hint:
                c["why"] = "in %s; %s" % (u["name"], hint) + ("; " + c["why"] if c.get("why") and c["why"] != "no PR carries it" else "")
                break


# --------------------------------------------------------------------------- one ticket in one repo

def compute(r, key, tk, cfg, now=None):
    now = now or common.now()
    s = gt.settings(cfg)
    branches = sorted([b for b in r.data.branches.values() if b.get("ticket") == key],
                      key=lambda b: b.get("created_at") or b.get("first_seen") or "")
    names = {b["branch"] for b in branches}
    prs = sorted([p for p in r.data.prs.values() if p.get("source") in names],
                 key=lambda p: p.get("created_at") or p.get("merged_at") or "")
    name, how = strategy_for(cfg, r, key, tk)
    strat = s["strategies"].get(name) if name else None
    out = {"repo": r.name, "strategy": name, "strategy_how": how, "pr_source": r.data.meta.get("pr_source"),
           "branches": [], "prs": [], "targets": [], "rows": [], "alerts": [],
           "relations": list(r.conf.get("relations") or [])}
    for b in branches:
        st = branch_status(b, prs)
        sup = superseded(b, branches, strat, prs) if strat else None
        out["branches"].append({
            "branch": b["branch"], "parent": b.get("parent"), "parent_role": b.get("parent_role"),
            "parent_source": b.get("parent_source"), "role_guessed": b.get("role_guessed"), "created_at": b.get("created_at"), "link": (b.get("link") or {}).get("how"),
            "status": st, "suggested": "abandon (superseded by %s)" % sup if sup and st != "abandoned" else None,
            "prs": [p["number"] for p in prs if p.get("source") == b["branch"]], "unpushed": b.get("unpushed") or 0,
            "ahead": b.get("ahead"), "behind": b.get("behind"), "last_commit": b.get("last_commit"),
            "local": b.get("local"), "on_remote": b.get("on_remote"), "own": len(b.get("own") or []),
            "mine": sum(1 for c in b.get("own") or [] if c.get("mine") is True),
            "commits": [{"sha": c["sha"][:9], "subject": c["subject"], "date": c["date"]} for c in (b.get("own") or [])[:40]]})
    for p in prs:
        out["prs"].append({k: p.get(k) for k in ("number", "title", "source", "target", "state", "review", "created_at",
                                                 "merged_at", "merge_commit", "head_at_merge", "url", "src", "head")})
    ci = {str(p["number"]): p["ci"] for p in prs if isinstance(p.get("ci"), dict)}
    if ci:  # FLOW-03 check runs by PR number (hosts.ci_record), beside the PRs so their copies stay small
        out["ci"] = ci
    if not strat:
        out["note"] = "no branching strategy set for this repo"
        return out
    excluded = {x["branch"] for x in out["branches"] if x["status"] == "abandoned" or x["suggested"]}
    counted = [b for b in branches if b["branch"] not in excluded]
    targets = resolve_targets(r, strat, counted or branches, prs, pins_for(tk, r.name))
    rows = rows_for(r, key, counted, cfg)
    ck = Checker(r, key, rows, prs, branches, cfg)
    ck.all_refs = sorted({ref for t in targets for ref in t["refs"]})
    for row in rows:
        row["cells"] = {t["role"]: ck.cell(row, t) if t["refs"] else {"s": "missing", "why": t["how"]} for t in targets}
        explain_with_relations(row, targets, out["relations"])
    out["targets"] = [dict({k: t.get(k) for k in ("role", "name", "how", "any")},
                           **{k: True for k in ("pinned", "extra") if t.get(k)}) for t in targets]
    out["rows"] = [{"id": x["id"][:12], "shas": [s_[:9] for s_ in x["shas"]], "loose": [s_[:9] for s_ in x.get("loose") or []],
                    "subject": x["subject"], "date": x["date"], "branches": x["branches"], "cells": x["cells"]} for x in rows]
    # what the verdicts stand on: the rules' version, each target tip and how far its history could be read, and the
    # fetch those tips came from (None: the last fetch failed or none ran, so no fetch vouches for them)
    out["evidence"] = {"algo": dh.ALGO, "fetched_at": _gap_fetch(r),
                       "targets": {ref: {"tip": h.tip, "history": h.state} for ref, h in sorted(ck.checked.items())}}
    out["alerts"] = alerts(r, key, out, strat, branches, counted, rows, prs, targets, s, now)
    if any(a["kind"] == "gap" for a in out["alerts"]):
        out["gap_fetch"] = _gap_fetch(r)
        heads = set(r.data.meta.get("_heads") or [])
        for alert in out["alerts"]:
            if alert["kind"] != "gap":
                continue
            refs = next(t["refs"] for t in targets if t["role"] == alert["target"])
            failed = any((sha, ref) in r.containment_errors for row in rows
                         if row["cells"][alert["target"]]["s"] == "missing" for sha in row["shas"] for ref in refs)
            if refs and all(r.remote_name(ref) in heads for ref in refs) and not failed:
                alert["verified_at"] = out["gap_fetch"]
    return out


def _n(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def alerts(r, key, out, strat, branches, counted, rows, prs, targets, s, now):
    A = []

    def add(kind, text, commits=None, **kw):
        a = {"kind": kind, "text": text, "commits": [c[:9] for c in (commits or [])]}
        a.update(kw)
        A.append(a)

    tname = {t["role"]: t["name"] for t in targets}
    done = set()
    # 1. pushed after the PR merged (the lost-commit case)
    lost = {}
    for row in rows:
        for role, c in row["cells"].items():
            if c["s"] == "missing" and (c.get("why") or "").startswith("pushed after PR #"):
                lost.setdefault((role, c["why"]), []).append(row)
    for (role, why), rs in sorted(lost.items()):
        pr = why.split("#", 1)[1].split()[0]
        add("lost", "%s not in %s — pushed after PR #%s merged." % (_n(len(rs), "commit"), tname[role], pr),
            [x["shas"][0] for x in rs], target=role)
        done |= {(x["id"], role) for x in rs}
    # 2. in one target but not another (release-then-qa: qa behind release; qa-cherry-pick: uat/staging behind qa)
    gaps = {}
    checks = {}
    for row in rows:
        for ro, c in row["cells"].items():
            if c["s"] == "check":
                checks.setdefault((ro, c.get("review") or ""), []).append(row)
        have = [ro for ro, c in row["cells"].items() if c["s"] in GOOD]
        if not have:
            continue
        for ro, c in row["cells"].items():
            if c["s"] == "missing" and (row["id"], ro) not in done:
                gaps.setdefault((have[0], ro), []).append(row)
    for (h, m), rs in sorted(gaps.items()):
        add("gap", "%s in %s but not in %s." % (_n(len(rs), "commit"), tname[h], tname[m]), [x["shas"][0] for x in rs], target=m)
    for (ro, code), rs in sorted(checks.items()):
        n = _n(len(rs), "commit")
        add("check", "Check %s in %s by hand: %s." % (n, tname[ro], dh.REVIEW[code][1]) if code else
            "%s reached %s only with a changed patch — check it by hand." % (n, tname[ro]), [x["shas"][0] for x in rs], target=ro)
    # 3. only on an abandoned / superseded branch
    counted_ids = {x["id"] for x in rows}
    excluded = [b for b in branches if b not in counted]
    for b in excluded:
        own = b.get("own") or []
        if not own:
            continue
        pids = r.patch_ids([c["sha"] for c in own])
        only = []
        for c in own:
            pid = pids.get(c["sha"]) or c["sha"]
            if pid in counted_ids:
                continue
            if any(r.is_ancestor(c["sha"], ref) for t in targets for ref in t["refs"]):
                continue
            only.append(c["sha"])
        if only:
            add("only-copy", "%s exist only on %s, which is %s." % (
                _n(len(only), "commit"), b["branch"], "abandoned" if b.get("abandoned") else "superseded"), only, branch=b["branch"])
    # 4. created from a parent the strategy doesn't use
    roles = from_roles(strat)
    for b in out["branches"]:
        if b["status"] == "abandoned" or not b.get("parent_role") or b["parent_role"] in roles or guessed(b):
            continue  # only a recorded parent (command / reflog) is judged
        txt = "%s was created from %s, which %s doesn't use (%s)." % (
            b["branch"], b["parent"], out["strategy"], ", ".join(sorted(x for x in roles if x)))
        if b.get("suggested"):
            txt += " It looks superseded: /cg:branch abandon %s %s" % (r.name, b["branch"])
        add("wrong-parent", txt, branch=b["branch"])
    # 5. PR into an unexpected base / carrying other tickets' commits
    by_branch = {b["branch"]: b for b in branches}
    for p in prs:
        if p.get("state") == "closed":
            continue
        src = by_branch.get(p.get("source")) or {}
        prole = src.get("parent_role")
        trole = r.role(p.get("target") or "")
        expect = [st.get("pr_into") for st in strat["steps"] if st.get("from") == prole]
        if prole and trole and expect and trole not in expect:
            foreign = []
            if p.get("state") in ("open", "draft"):
                tref = r.ref_for(p["target"])
                head = src.get("remote_tip") or src.get("tip")
                if tref and head:
                    for c in r.commits("%s..%s" % (tref, head), limit=300):
                        if key not in _subject_tickets(c["subject"], r.cfg) and not any(c["sha"] in x["shas"] for x in rows):
                            foreign.append(c)
            txt = "PR #%s goes from a %s-based branch into %s; %s expects %s." % (
                p["number"], prole, p["target"], out["strategy"], " or ".join(expect))
            if foreign:
                txt += " It would carry %s from other work." % _n(len(foreign), "commit")
            add("pr-base", txt, [c["sha"] for c in foreign[:20]], pr=p["number"])
    # 6. not pushed
    for b in counted:
        if b.get("unpushed"):
            add("unpushed", "%s on %s not pushed." % (_n(b["unpushed"], "commit"), b["branch"]),
                b.get("unpushed_shas") or [], branch=b["branch"])
    # 7. stale PRs
    for p in prs:
        if p.get("state") not in ("open", "draft"):
            continue
        made = common.parse_ts(p.get("created_at"))
        age = (now - made).days if made else None
        if p.get("review") == "approved":
            add("pr-stale", "PR #%s into %s is approved but not merged." % (p["number"], p.get("target")), pr=p["number"])
        elif age is not None and age > s["stale_pr_days"]:
            add("pr-stale", "PR #%s into %s has been open %d days." % (p["number"], p.get("target"), age), pr=p["number"])
    return A


# --------------------------------------------------------------------------- ticket record

def sig_of(r, key, tk, cfg):
    branches = sorted((b["branch"], b.get("tip"), b.get("remote_tip"), b.get("parent"), b.get("abandoned"), b.get("unpushed"),
                       b.get("deleted_at"), b.get("remote_gone")) for b in r.data.branches.values() if b.get("ticket") == key)
    names = {b[0] for b in branches}
    # a PR's CI checks (hosts.ci_record) count by their signature only, and only when present: unchanged otherwise
    prs = sorted((p["number"], p.get("state"), p.get("review"), p.get("head"), p.get("merge_commit"))
                 + ((p.get("target"), p.get("head_at_merge")) if p.get("state") == "merged" else ())
                 + ((p["ci"]["sig"],) if isinstance(p.get("ci"), dict) and p["ci"].get("sig") else ())
                 for p in r.data.prs.values() if p.get("source") in names)
    shared = [(p["number"], p["target"], p["merge_commit"], p["head_at_merge"])
              for p in _shared_merges(r, names)]
    bases = sorted((ref, r.sha(ref)) for ref in r.all_base_refs())
    blob = json.dumps([branches, prs, bases, tk.get("git_override"), (tk.get("jira") or {}).get("parent"),
                       r.data.meta.get("manual"), gt.settings(cfg), r.conf, gt.ALGO]
                      + ([shared] if shared else [])
                      + ([{"delivery": dh.ALGO}] if bases else [])  # without targets there is no verdict to redo
                      + ([{"targets": 2}, pins_for(tk, r.name)] if pins_for(tk, r.name) else []), sort_keys=True, default=str)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def tracked(git):
    """{repository: entry} of tk["git"] without the ones kept under a name no longer written to (see retire)."""
    return {n: x for n, x in ((git or {}).get("repos") or {}).items() if not (isinstance(x, dict) and x.get("replaced"))}


def summarize(git):
    """One line for daily files / Slack: 'Branches 2 · PRs 1 merged, 1 open · Delivery ⚠ 3 commits not in release'."""
    repos = tracked(git)
    nb = sum(len([b for b in x["branches"] if b["status"] != "abandoned"]) for x in repos.values())
    states = {}
    for x in repos.values():
        for p in x["prs"]:
            st = "open" if p["state"] in ("open", "draft") else p["state"]
            states[st] = states.get(st, 0) + 1
    prs = ", ".join("%d %s" % (states[k], k) for k in ("merged", "open", "closed") if states.get(k))
    missing = {}
    for x in repos.values():
        tn = {t["role"]: t["name"] for t in x.get("targets") or []}
        for row in x.get("rows") or []:
            for role, c in row["cells"].items():
                if c["s"] not in GOOD and c["s"] != "open":
                    missing.setdefault(tn.get(role, role), set()).add(row["id"])
    if not any(x.get("strategy") for x in repos.values()):
        dl = "Delivery not checked (no strategy)"
    elif missing:
        worst = max(missing.items(), key=lambda kv: len(kv[1]))
        dl = "Delivery ⚠ %s not in %s" % (_n(len(worst[1]), "commit"), worst[0].replace("any ", ""))
        if len(missing) > 1:
            dl += " (+%d more target%s)" % (len(missing) - 1, "" if len(missing) == 2 else "s")
    elif any(x.get("rows") for x in repos.values()):
        dl = "Delivery ✓"
    else:
        dl = "Delivery: no commits yet"
    return "Branches %d · PRs %s · %s" % (nb, prs or "none", dl)


# --------------------------------------------------------------------------- the delivery stage (computed, never model text)

STAGES = ("not started", "committed", "pushed", "pr open", "merged", "in release")


def stage(git):
    """The ticket's delivery stage from its branch and PR data (tk['git']), or None when branch tracking has none.
    {"kind": one of STAGES, "text": "Merged to qa (PR #7, 2026-09-02) · not yet in release/x", "merged": [{pr, target,
    date}], "open": [...], "gaps": [target names], "checked_at"}. Pure: no git, no I/O."""
    repos = tracked(git)
    if not repos:
        return None
    branches = [b for x in repos.values() for b in x.get("branches") or [] if b.get("status") != "abandoned"]
    prs = [p for x in repos.values() for p in x.get("prs") or []]
    merged = sorted(({"pr": p.get("number"), "target": p.get("target") or "?", "date": (p.get("merged_at") or "")[:10]}
                     for p in prs if p.get("state") == "merged"), key=lambda m: (m["date"], str(m["pr"])))
    opened = [{"pr": p.get("number"), "target": p.get("target") or "?"} for p in prs if p.get("state") in ("open", "draft")]
    released, gaps, has_release = True, [], False
    for x in repos.values():
        for t in x.get("targets") or []:
            cells = [(row.get("cells") or {}).get(t.get("role")) or {} for row in x.get("rows") or []]
            if not cells:
                continue
            bad = [c for c in cells if c.get("s") not in GOOD]
            if t.get("role") == "release":
                has_release = True
                released = released and not bad
            if any(c.get("s") != "open" for c in bad) and t.get("name") not in gaps:
                gaps.append(t.get("name") or t.get("role"))
    unpushed = sum(int(b.get("unpushed") or 0) for b in branches)
    own = sum(int(b.get("own") or 0) for b in branches)
    if has_release and released and merged:
        kind, text = "in release", "In release (%s)" % ", ".join(sorted({m["target"] for m in merged}))
    elif merged:
        last = {}
        for m in merged:
            last[m["target"]] = m
        kind = "merged"
        text = "Merged to " + "; ".join("%s (PR #%s, %s)" % (t, m["pr"], m["date"] or "date unknown") for t, m in last.items())
    elif opened:
        kind, text = "pr open", ""
    elif any(b.get("on_remote") for b in branches) and own:
        kind, text = "pushed", "Pushed, no PR yet"
    elif own:
        kind, text = "committed", "Committed locally"
    else:
        kind, text = "not started", "No commits yet"
    parts = [text] if text else []
    parts += ["PR #%s open → %s" % (o["pr"], o["target"]) for o in opened]
    if unpushed and kind in ("committed", "pushed", "pr open", "merged"):
        parts.append(_n(unpushed, "commit") + " not pushed")
    if kind in ("merged", "in release"):
        parts += ["not yet in %s" % g for g in gaps]
    return {"kind": kind, "text": " · ".join(parts), "merged": merged, "open": opened, "gaps": gaps,
            "checked_at": (git or {}).get("checked_at") or ""}


_SENT = re.compile(r"(?<=[.!?])\s+")
_CLAIM = re.compile(r"(?i)\b(pending|not (yet )?(been )?(committed|pushed|merged|deployed|raised|opened|on|in)\b|"
                    r"unmerged|yet to be (merged|pushed|committed)|awaiting (merge|review)|(open|raise) (the|a) pr)")
_TOPIC = re.compile(r"(?i)\b(commit\w*|push\w*|merg\w*|prs?|pull request|branch\w*|deploy\w*|server)\b")


def check_tldr(text, st):
    """[(sentence, note or None)]: a sentence that says the work is pending / not merged / not on a target while a PR
    already merged gets the note "outdated: PR #<n> merged <date>". A plain keyword check, deterministic."""
    sents = [s for s in _SENT.split((text or "").strip()) if s]
    if not st or not st.get("merged"):
        return [(s, None) for s in sents]
    out = []
    for s in sents:
        note = None
        if _CLAIM.search(s):
            hit = [m for m in st["merged"] if re.search(r"(?i)(?<![\w/-])%s(?![\w/-])" % re.escape(m["target"]), s)]
            if hit or _TOPIC.search(s):
                m = (hit or st["merged"])[-1]
                note = "outdated: PR #%s merged %s" % (m["pr"], m["date"] or "")
        out.append((s, note.strip() if note else None))
    return out


def _gap_fetch(r):
    meta = r.data.meta
    if not meta.get("fetch_error") and not meta.get("identity_unknown"):
        return meta.get("fetched_at")
    return None


def _unread(old, r):
    """Was a verdict settled on a target history that may read better now, with the same tips? A failed read is tried
    again; a shallow clone is looked at again once it is no longer shallow."""
    states = {t.get("history") for t in ((old.get("evidence") or {}).get("targets") or {}).values()}
    return dh.UNAVAILABLE in states or (dh.SHALLOW in states and not r.shallow())


def unsettled(old):
    """Must a saved check still follow its targets once the ticket went quiet? One made by older rules, or one that
    found a change reverted: the target can bring it back at any time."""
    rows = old.get("rows") or []
    return bool(rows) and ((old.get("evidence") or {}).get("algo") != dh.ALGO or
                           any(c.get("s") == "reverted" for row in rows for c in (row.get("cells") or {}).values()))


def _record(repos, sigs):
    """tk["git"] of these repository entries. A PR's alert is listed once, though every clone of its remote has it."""
    alerts_all, seen = [], set()
    for n, x in sorted(repos.items()):
        urls = {p.get("number"): p.get("url") for p in x.get("prs") or []}
        for a in x.get("alerts") or []:
            url = urls.get(a.get("pr")) if a.get("pr") is not None else None
            if url and (a.get("kind"), url) in seen:
                continue
            seen.add((a.get("kind"), url))
            alerts_all.append(dict(a, repo=n))
    new = {"repos": repos, "sigs": sigs, "sig": "ok", "alerts": alerts_all, "checked_at": common.now_iso()}
    new["summary"] = summarize(new)
    return new


def retire(store, key, names):
    """Stop acting on what a ticket keeps under repository names no longer written to (gittrack.replaced_names): the
    entry stays for readers that look a repository up by its folder name, marked "replaced" and without alerts; what
    adds a ticket's repositories up leaves it out (tracked). -> True if changed."""
    tk = store.ticket(key)
    g = tk.get("git") if isinstance(tk.get("git"), dict) else {}
    repos, sigs = dict(g.get("repos") or {}), dict(g.get("sigs") or {})
    old = [n for n in sorted(names) if n in repos and not repos[n].get("replaced")]
    if not old:
        return False
    for n in old:
        repos[n] = dict(repos[n], replaced=True, alerts=[])
        sigs.pop(n, None)  # should the name come back into use, it is worked out again
    tk["git"] = dict(g, **_record(repos, sigs))
    if g.get("checked_at"):
        tk["git"]["checked_at"] = g["checked_at"]  # nothing was checked now
    store.touch_ticket(key)
    return True


def update_ticket(store, key, rx, cfg, now=None, force=False):
    """Recompute tk['git'] for every repo in `rx` ({name: Repo}) that has branches for the ticket. Returns True if changed."""
    tk = store.ticket(key)
    if gt.ignored(cfg, key):
        if tk.pop("git", None) is not None:
            store.touch_ticket(key)
            return True
        return False
    g = tk.get("git") if isinstance(tk.get("git"), dict) else {}
    repos = dict(g.get("repos") or {})
    sigs = dict(g.get("sigs") or {})
    changed = counted = False
    for name, r in rx.items():
        has = any(b.get("ticket") == key for b in r.data.branches.values())
        if not has:
            if name in repos:
                repos.pop(name)
                sigs.pop(name, None)
                changed = True
            continue
        sg = sig_of(r, key, tk, cfg)
        if not force and sigs.get(name) == sg and name in repos and g.get("sig") is not None:
            # A saved negative can survive a transient Git failure even when
            # the next successful fetch sees exactly the same destination tip.
            old = repos[name]
            if not _unread(old, r) and not any(a.get("kind") == "gap" for a in old.get("alerts") or []) or (
                    "gap_fetch" in old and old["gap_fetch"] == _gap_fetch(r)):
                for b in old.get("branches") or []:  # how far it is behind decides nothing: no new check for that number
                    n = (r.data.branches.get(b.get("branch")) or {}).get("behind")
                    if n != b.get("behind"):
                        b["behind"], counted = n, True
                continue
        repos[name] = compute(r, key, tk, cfg, now)
        sigs[name] = sg
        changed = True
    if not changed:
        if counted:
            store.touch_ticket(key)
        return counted
    tk["git"] = _record(repos, sigs)
    store.touch_ticket(key)
    return True
