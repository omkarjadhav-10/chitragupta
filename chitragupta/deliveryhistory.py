"""What a target branch still holds: its bounded history, and the effect of the reverts recorded in it.

A commit can be an ancestor of a target whose files no longer hold its change (its merge was reverted), and a reverted
change can be back (the revert was reverted). Ancestry answers "did it arrive", so the delivery check (delivery.py)
also replays what happened to one change along the target's own history:

  History   one bounded `git log` of a target tip (or of the merged PR heads), read once per refresh and shared by every
            ticket and commit checked against it. `state` says how far it can be trusted:
              complete     every commit since the oldest tracked change
              limited      cut at MAX_COMMITS
              shallow      the clone's own history is cut inside the window
              unavailable  git could not read it
  trace()   one change through that graph, parents first. Three states: present, absent, or None (a person has to look).
            A single-parent commit passes its parent's state on, unless it introduces the change or reverts something.
            A merge does what git's three-way merge does: the side that changed the state since the merge base wins, so
            merging a branch again after its merge was reverted does not bring the old change back.
            A revert undoes what its target did to this change: reverting the commit, its squash or its merge removes
            it, reverting that revert restores it, reverting anything else changes nothing.
  verify()  is a revert the exact opposite of its target? One edited by hand is not, and reads "check".

Order comes from parents and revert targets only, never from dates. The git calls are reads through gitro, made in the
background refresh or /cg:check, never for a dashboard request.
"""
import bisect
import re

from . import gitro

ALGO = 1              # part of the saved verdict's signature: raise it whenever a rule here or in delivery.py changes
MAX_COMMITS = 3000    # per history read
MAX_REVERTS = 1000    # the revert-only read behind a history cut at MAX_COMMITS
MAX_HEADS = 120       # merged PR heads read together, newest first
MAX_PATH = 12         # steps kept in a saved evidence path

COMPLETE, LIMITED, SHALLOW, UNAVAILABLE = "complete", "limited", "shallow", "unavailable"

REVIEW = {  # why a cell needs a person: {code: (cell text, alert text)}
    "subject": ("%s is a revert that gives only this subject", "a revert there names it only by subject"),
    "ambiguous": ("%s reverts a short commit ID that fits more than one commit",
                  "a revert there gives a commit ID that fits more than one commit"),
    "unknown": ("%s reverts a commit with this subject that is not in the target",
                "a revert there names a commit the target does not hold"),
    "partial": ("%s says it is a revert but does not undo exactly that change", "a revert there was edited by hand"),
    "parent": ("%s reverts a merge without naming the side it keeps", "a revert there does not name the side it keeps"),
    "merge": ("%s merges two histories that disagree about it", "two merged histories disagree"),
    "limited": ("a revert in the target may concern it, and its arrival is outside the history read",
                "a revert there may concern it, and the history read stops short"),
    "shallow": ("this clone's history of the target is cut (shallow)", "this clone's history is cut (shallow)"),
    "rewritten": ("PR #%s merged, but the target no longer holds its merge commit (force-pushed?)",
                  "the target no longer holds a merged PR's commit (force-pushed?)"),
}

_TRAILER = re.compile(r"(?im)^\W*This reverts commit ([0-9a-f]{7,64})\b")
_AGAINST = re.compile(r"(?i)reversing\s+changes\s+made\s+to\s+([0-9a-f]{7,64})\b")
_QUOTED = re.compile(r'^(Revert|Reapply) "(.+)"(?: \(#\d+\))?$')
_ABSENT = (False, None)


def revert_ops(subject, body):
    """([(target id, mainline id or None)], quoted subject or None) of one commit message."""
    body = body or ""
    hits = list(_TRAILER.finditer(body))
    ops = []
    for i, m in enumerate(hits):
        rest = body[m.end():hits[i + 1].start() if i + 1 < len(hits) else len(body)]
        against = _AGAINST.search(rest)
        op = (m.group(1).lower(), against.group(1).lower() if against else None)
        if op not in ops:
            ops.append(op)
    q = _QUOTED.match(subject or "")
    quoted = None
    if q:
        quoted = q.group(2) if q.group(1) == "Revert" else 'Revert "%s"' % q.group(2)
    return ops, quoted


class History:
    """commits: [{sha, parents, date, subject, body}] in any order; `tip`: the commit the target points at."""

    def __init__(self, commits, tip=None, state=COMPLETE, holds=None):
        self.nodes = {c["sha"]: c for c in commits}
        self.tip, self.state = tip, state
        self.holds = holds or (lambda sha: False)  # is a commit outside this window in the target?
        self.older = None     # reverts older than a limited window, read on demand (older_reverts)
        self.inexact = set()  # (revert, target) pairs verify() found not to be exact opposites
        self.ops, self.quoted = {}, {}
        for c in commits:
            if len(c["parents"]) > 1:
                continue  # a merge's effect comes from its parents, whatever its message quotes
            ops, quoted = revert_ops(c["subject"], c["body"])
            if ops:
                self.ops[c["sha"]] = ops
            if quoted:
                self.quoted[c["sha"]] = quoted
        self._sorted = None
        self._anc, self._bases, self._subjects = {}, {}, None
        self._sort()

    # ---- the graph
    def find(self, prefix):
        """Every commit here whose full id starts with `prefix`."""
        if prefix in self.nodes:
            return [prefix]
        if len(prefix) >= 40:
            return []
        if self._sorted is None:
            self._sorted = sorted(self.nodes)
        i, out = bisect.bisect_left(self._sorted, prefix), []
        while i < len(self._sorted) and self._sorted[i].startswith(prefix):
            out.append(self._sorted[i])
            i += 1
        return out

    def _sort(self):
        """Parents and revert targets before the commits that depend on them."""
        need = {}
        for sha, c in self.nodes.items():
            need[sha] = [p for p in c["parents"] if p in self.nodes]
            for hexid, _against in self.ops.get(sha) or ():
                need[sha] += self.find(hexid)
        self.order, self.index, seen = [], {}, set()
        for root in reversed(list(self.nodes)):
            stack = [(root, 0)]
            while stack:
                sha, i = stack.pop()
                if i == 0:
                    if sha in seen:
                        continue
                    seen.add(sha)
                deps = need[sha]
                while i < len(deps) and deps[i] in seen:
                    i += 1
                if i < len(deps):
                    stack.append((sha, i + 1))
                    stack.append((deps[i], 0))
                else:
                    self.index[sha] = len(self.order)
                    self.order.append(sha)

    def ancestors(self, sha):
        """The commits of this window reachable from `sha`, itself included."""
        if sha not in self._anc:
            self._anc[sha] = self._reach(sha)
        return self._anc[sha]

    def bases(self, sha):
        """The merge bases of a merge's parents inside this window ([] when they are older than it)."""
        got = self._bases.get(sha)
        if got is None:
            common = None
            for p in self.nodes[sha]["parents"]:
                a = self._reach(p)
                common = a if common is None else common & a
            got = []
            for x in sorted(common or (), key=self.index.get, reverse=True):
                if x in common:
                    got.append(x)
                    common = common - self._reach(x)
            self._bases[sha] = got
        return got

    def _reach(self, sha):  # ancestors() without keeping a set per commit
        got, stack = set(), [sha]
        while stack:
            x = stack.pop()
            if x not in got and x in self.nodes:
                got.add(x)
                stack += self.nodes[x]["parents"]
        return got

    def with_subject(self, subject):
        if self._subjects is None:
            self._subjects = {}
            for sha, c in self.nodes.items():
                self._subjects.setdefault(c["subject"], []).append(sha)
        return self._subjects.get(subject) or []

    def names(self, sha):
        """Does a revert here name this full id?"""
        return any(sha.startswith(h) for ops in self.ops.values() for h, _against in ops)

    def concerns(self, alias, subjects):
        """Could a revert here undo a change whose arrival is outside this window? A revert of the change itself or
        of any merge could, and so could one that only quotes its subject."""
        for ops, quoted in [(o, self.quoted.get(s)) for s, o in self.ops.items()] + \
                [((), q) for s, q in self.quoted.items() if s not in self.ops] + list(self.older or []):
            if any(against or any(a.startswith(h) for a in alias) for h, against in ops) or (not ops and quoted in subjects):
                return True
        return False

    # ---- one change
    def trace(self, intro, maybe=None, alias=(), subjects=(), at=None):
        """(state, path) of one change at `at` (default: the tip).

        intro     {sha: anything} commits that bring the exact change in: its own, a same-patch copy, its squash
        maybe     {sha: text} commits that may bring it in (same message, different patch)
        alias     full ids that name the change but need not be in this history (its commits and merges elsewhere)
        subjects  its subjects, for a revert that gives no commit id
        path      [(op, sha, detail)], oldest first: introduced, merged, reverted, restored, review"""
        maybe = maybe or {}
        start = min([self.index[s] for s in list(intro) + list(maybe) if s in self.index] or [len(self.order)])
        st = {}
        for sha in self.order[start:]:
            parents = self.nodes[sha]["parents"]
            if len(parents) > 1:
                s = self._merged(sha, parents, st)
            else:
                s = st.get(parents[0], _ABSENT) if parents else _ABSENT
            if sha in intro:
                if s[0] is not True:
                    s = (True, (("introduced", sha, None), s[1]))
            elif sha in maybe:
                if s[0] is False and (s[1] or not intro):  # a lookalike counts only when the exact change isn't there
                    s = (None, (("review", sha, maybe[sha]), s[1]))
            elif sha in self.ops or sha in self.quoted:
                s = self._undo(sha, s, st, alias, subjects)
            if s is not _ABSENT:
                st[sha] = s
        state, link = st.get(at or self.tip, _ABSENT)
        path = []
        while link:
            path.append(link[0])
            link = link[1]
        return state, path[::-1]

    def _merged(self, sha, parents, st):
        sides = [st.get(p, _ABSENT) for p in parents]
        if all(s[0] is sides[0][0] for s in sides):
            return next((s for s in sides if s[1]), sides[0])
        base = {st.get(b, _ABSENT)[0] for b in self.bases(sha)} or {False}
        if len(base) == 1:
            b = base.pop()
            moved = [s for s in sides if s[0] is not b]
            if all(s[0] is moved[0][0] for s in moved):
                s = moved[0]
                return s if s is sides[0] else (s[0], (("merged", sha, None), s[1]))
        return None, (("review", sha, "merge"), next((s[1] for s in sides if s[1]), None))

    def _undo(self, sha, s, st, alias, subjects):
        """The state after a commit that says it reverts something. Only an effect that changes the state counts."""
        ops, quoted = self.ops.get(sha) or [], self.quoted.get(sha)
        for hexid, against in ops or [(None, None)]:
            here = [x for x in (self.find(hexid) if hexid else self.with_subject(quoted)) if self.index[x] < self.index[sha]]
            if not hexid:
                before = self._reach(sha) if here else ()
                here = [x for x in here if x in before]
            away = [a for a in alias if hexid and a.startswith(hexid) and a not in here]
            live = self._live(s, [self._effect(h, against, st) for h in here] + [(False, True)] * len(away))
            code = None if hexid else "subject"
            if not hexid and not live and quoted in subjects:
                live = self._live(s, [(False, True)])
            if hexid and not here and not away and quoted:  # it names a commit nobody here knows
                live = self._live(s, [self._effect(h, None, st) for h in self.with_subject(quoted)
                                      if self.index[h] < self.index[sha]] + ([(False, True)] if quoted in subjects else []))
                if live and self.holds(hexid):
                    continue  # an older commit of the target that happens to share the subject
                code = "unknown"
            if not live:
                continue
            if hexid and len(here) + len(away) > 1:
                code = "ambiguous"
            elif live[0] == "parent":
                code = code or "parent"
            elif not code and (len(ops) > 1 or (sha, (here + away)[0]) in self.inexact):
                code = "partial"
            if code:
                s = (None, (("review", sha, code), s[1]))
            elif live[0][0] is None:  # back to a state nobody could tell either
                s = (None, (("review", sha, None), s[1]))
            else:
                s = (live[0][0], (("restored" if live[0][0] else "reverted", sha, (here + away)[0]), s[1]))
        return s

    @staticmethod
    def _live(s, effects):
        return [e for e in effects if e == "parent" or (e[0] is not e[1] and e[0] is not s[0])]

    def _effect(self, sha, against, st):
        """(state before, state after) a commit, seen from the parent a revert of it goes back to."""
        after, parents = st.get(sha, _ABSENT)[0], self.nodes[sha]["parents"]
        if len(parents) > 1:
            hit = [p for p in parents if against and p.startswith(against)]
            if len(hit) != 1:
                return (after, after) if all(st.get(p, _ABSENT)[0] is after for p in parents) else "parent"
            return st.get(hit[0], _ABSENT)[0], after
        return (st.get(parents[0], _ABSENT)[0] if parents else False), after


# --------------------------------------------------------------------------- git reads

_FMT = "--format=%H%x1f%P%x1f%cI%x1f%s%x1f%b%x1e"


def _parse(so):
    out = []
    for rec in so.split("\x1e"):
        p = rec.strip("\n").split("\x1f")
        if len(p) >= 5:
            out.append({"sha": p[0].strip(), "parents": p[1].split(), "date": p[2], "subject": p[3].strip(), "body": p[4]})
    return out


def read(r, tips, since, holds=None):
    """One bounded log of `tips` (full ids) -> History. An id this clone doesn't have is ignored."""
    args = ["log", "--ignore-missing", "-n", str(MAX_COMMITS)] + (["--since=" + since] if since else []) + [_FMT]
    rc, so, _ = gitro.run(r.cfg, r.path, args + list(tips), timeout=90) if tips else (0, "", "")
    commits = _parse(so) if rc == 0 else []
    state = COMPLETE
    if rc != 0:
        state = UNAVAILABLE
    elif r.shallow() and any(not c["parents"] for c in commits):
        state = SHALLOW
    elif len(commits) >= MAX_COMMITS:
        state = LIMITED
    return History(commits, tips[0] if tips else None, state, holds)


def older_reverts(r, h, since):
    """Behind a limited window: every revert since `since`, in one bounded read. Leaves h.older set."""
    if h.older is None:
        h.older = []
        if h.state == LIMITED:
            rc, so, _ = gitro.run(r.cfg, r.path, ["log", "-i", "-n", str(MAX_REVERTS), "--since=" + since, "--no-merges",
                                                  "--grep=^This reverts commit", "--grep=^Revert \"", _FMT, h.tip], timeout=90)
            got = _parse(so) if rc == 0 else []
            h.older = [revert_ops(c["subject"], c["body"]) for c in got]
            if rc != 0 or len(got) >= MAX_REVERTS:
                h.older.append(([("", "unread")], None))  # unknown reverts remain: anything may be concerned
    return h.older


def verify(r, pairs):
    """{(revert, target): True | False | None}: is the revert's patch exactly the target's in reverse? Context and line
    numbers don't count (-U0), so nearby later work is fine. A merge is compared with its first parent. None: git could
    not say. One log and one patch-id call per direction for all pairs, kept for the refresh."""
    memo, facts = r.undo_ids, None if r.facts is None or r.shallow() else r.facts
    for reverse, shas in ((False, [a for a, _ in pairs]), (True, [b for _, b in pairs])):
        for s in shas if facts else ():
            if (s, reverse) not in memo and facts.undo(s, reverse) is not None:
                memo[(s, reverse)] = facts.undo(s, reverse)
        want = [s for s in dict.fromkeys(shas) if (s, reverse) not in memo]
        if not want:
            continue
        rc, so, _ = gitro.run(r.cfg, r.path, ["log", "--no-walk=unsorted", "-p", "-U0", "--no-prefix", "--no-renames", "-m",
                                              "--first-parent"] + (["-R"] if reverse else []) + ["--format=commit %H"] + want,
                              timeout=120)
        rc2, ids, _ = gitro.run(r.cfg, r.path, ["patch-id", "--stable"], input_text=so, timeout=120) if rc == 0 else (1, "", "")
        got = {b[1]: b[0] for b in (line.split() for line in ids.splitlines()) if len(b) == 2} if rc2 == 0 else {}
        for s in want:
            memo[(s, reverse)] = got.get(s, "") if rc2 == 0 else None
            if facts and rc2 == 0:
                facts.put_undo(s, reverse, memo[(s, reverse)])
    out = {}
    for a, b in pairs:
        x, y = memo[(a, False)], memo[(b, True)]
        out[(a, b)] = None if x is None or y is None else x == y
    return out


def settle(r, h, intro, maybe=None, alias=(), subjects=(), at=None):
    """trace(), with every revert on the path checked against the change it says it undoes."""
    tried = set()
    while True:
        state, path = h.trace(intro, maybe, alias, subjects, at)
        pairs = []
        for op, sha, target in path:
            if op not in ("reverted", "restored") or (sha, target) in tried:
                continue
            ops = h.ops.get(sha) or []
            parents = (h.nodes.get(target) or {}).get("parents") or []
            if len(parents) > 1 and not (ops and ops[0][1] and parents[0].startswith(ops[0][1])):
                continue  # kept the other side of a merge: nothing cheap to compare with
            pairs.append((sha, target))
        if not pairs:
            return state, path
        tried.update(pairs)
        h.inexact.update(p for p, same in verify(r, pairs).items() if same is False)


def saved_path(path):
    """The evidence path as saved with a verdict: full commit ids, oldest first, the first and the last steps."""
    if len(path) > MAX_PATH:
        path = path[:1] + path[1 - MAX_PATH:]
    return [dict({"op": op, "sha": sha}, **({"of": d} if op in ("reverted", "restored") and d else
                                           {"why": d} if op == "review" and d else {})) for op, sha, d in path]
