"""Local-first worklog projection over durable captured events, independent of Jira eligibility.

No network, model, process or file writes. The Jira draft/post pipeline remains the authority for
what may be sent; this projection records what the local evidence says, even when that pipeline waits.
"""
import datetime as dt
import json
from collections import defaultdict
from functools import lru_cache

from . import common, timesheet as T, worklogattr as W, worktimeline as L
from .gitcmd import ignored


def valid(key, cfg):
    key = common.ticket_key(key)
    return key if key and key not in common.placeholder_tickets(cfg) else None


def branch_keys(branch, repo, cfg):
    """Use the existing branch conventions, but don't silently select the first of several keys."""
    if not common.work_branch_ticket(branch, cfg, repo):
        return []
    keys = []
    for match in common._TICKET_ANY_I.finditer(branch):
        key = common.ticket_from_branch(match.group(), cfg.get("ticket_prefixes") or [])
        key = valid(key, cfg)
        if key and not ignored(cfg, key) and not common.is_parent_ticket(key, cfg) and key not in keys:
            keys.append(key)
    return keys


def cached_links(cfg):
    """Consult the local link decisions without loading any provider data."""
    from . import gittrack

    @lru_cache(maxsize=512)
    def link(branch, repo):
        try:
            return gittrack.branch_link(repo, branch, cfg)
        except (OSError, common.Unreadable, ValueError, TypeError, AttributeError):
            return (None, None, False)  # a damaged ledger may contain an unlink
    return link


def branch_evidence(iv, cfg, link):
    branch, repo = iv.get("branch"), iv.get("repo")
    if not branch or not repo or not W._in_ctx(iv):
        return [], None
    keys = branch_keys(branch, repo, cfg)
    linked = link(branch, repo) if link else None
    if linked:
        key, how, _mine = linked
        key = valid(key, cfg)
        if key and how == "manual":
            return [key], "manual branch link"
        if not key:
            return [], None  # an explicit unlink or ignored branch must remain honoured
        if len(keys) > 1:
            return keys, "branch"
        # A cache's inferred link may describe a later reuse of an unkeyed branch. Never
        # backdate that association; the recorded branch name and dated commits are enough.
        if key in keys:
            return [key], "branch"
        return [], None
    return keys, "branch" if keys else None


def _checkout_history(repo, cfg):
    """Use only saved HEAD moves from the exact worktree. A namesake or the
    primary clone of a linked worktree is never evidence for this checkout."""
    from . import gittrack
    name = gittrack.storage_key(cfg, repo)
    if name in (".", ".."):
        return []
    data = gittrack.RepoData(name)
    try:
        meta = data.meta
        if not meta or meta.get("identity_unknown") or common.norm_path(meta.get("path")) != common.norm_path(repo):
            return []
        out = []
        # This append-only ledger can outlive the raw sessions by years. Stream
        # it once per snapshot without materialising every commit and PR.
        with open(gittrack.gdir(name, "events.jsonl"), encoding="utf-8", errors="replace") as events:
            for line in events:
                if '"checkout"' not in line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(e, dict) or (e.get("src"), e.get("ref"), e.get("kind")) != ("reflog", "HEAD", "checkout"):
                    continue
                if not all(isinstance(e.get(k), str) and e[k] for k in ("ts", "branch", "from")):
                    continue
                at = common.parse_ts(e["ts"])
                if at:
                    out.append((at, W._norm_branch(e["from"]), W._norm_branch(e["branch"])))
        return sorted(set(out))
    except (OSError, common.Unreadable, TypeError, ValueError, AttributeError, OverflowError):
        return []  # an unreadable optional ledger cannot prevent local capture


def with_checkouts(turns, controls, cfg, start, until, cached):
    """A switch corroborated by the last branch observation can refine a turn.
    Keep hook observations authoritative at a tie. No time is inferred between switches."""
    out = [dict(c) for c in controls if c["at"] < until]
    repos = {r["ctx"]: r["repo"] for r in list(turns) + out if r.get("repo") and W._in_ctx(r)}
    for ctx, repo in repos.items():
        if repo not in cached:
            cached[repo] = _checkout_history(repo, cfg)
        observed = {c["at"]: c for c in out if c["ctx"] == ctx and c["kind"] == "branch"}
        moves = defaultdict(list)
        for at, before, after in cached[repo]:
            if start <= at < until and at not in observed:
                moves[at].append((before, after))
        if not moves:
            continue
        branch, confirmed = None, start
        for at in sorted(set(observed) | set(moves)):
            if at in observed:
                branch = observed[at]["branch"]
                confirmed = observed[at].get("last_seen", at)
                continue
            if at <= confirmed:
                continue
            if len(moves[at]) != 1:
                branch = None  # ordering of same-second reflog records is unknown
                continue
            before, after = moves[at][0]
            if before != branch or not after or before == after:
                continue
            out.append({"kind": "branch", "id": "reflog|" + at.isoformat(), "at": at, "ctx": ctx,
                        "repo": repo, "session": "reflog", "seq": 0, "source": "reflog",
                        "from": before, "branch": after, "measured": False, "ticket": None, "intent": None})
            branch = after
    for c in out:
        c.pop("last_seen", None)  # private to the raw timeline cache
    return sorted(out, key=lambda c: c["at"])


def worked_branches(intervals, controls, cfg, link):
    """Branch candidates for the existing background refresh, measured work only."""
    by, moves, memo = defaultdict(list), defaultdict(list), {}
    for iv in intervals:
        if iv.get("kind") == "turn" and iv.get("repo"):
            by[iv["ctx"]].append(iv)
    for c in controls:
        moves[c["ctx"]].append(c)
    for ctx, ivs in by.items():
        for rank, part in L.steps(ivs, moves[ctx], (), ()):
            if rank in (L.TYPED, L.PART):
                k = part.get("branch"), part.get("repo"), ctx
                if k not in memo:
                    memo[k] = branch_evidence(part, cfg, link)[0]
                for key in memo[k]:
                    yield key, part


def _identity(r):
    return (r.get("kind"), r.get("ctx"), r.get("session"), r.get("turn"), r.get("explicit"))


def _jira(iv, key, official, mode, ev):
    """Status of linking, never an instruction to post. Only dated, scoped Jira evidence is accepted."""
    if not key:
        return "not_linked", ""
    if mode == "off":
        return "unavailable", "Jira attribution is disabled"
    if ev is None:
        return "pending", "Jira evidence unavailable"
    same = [r for r in official if r.get("ticket") == key]
    if any(r["state"] == "allocated" for r in same):
        return "verified", ""
    kind, detail = ev.state(key, iv["start"], iv["end"])
    if kind is None:
        return "pending", str(detail)
    if kind in ("not-mine", "outside") or detail == "not created yet":
        return "conflict", str(detail)
    if kind == "other" and not same:
        return "conflict", "Jira status: " + str(detail)
    if any(r["state"] == "allocated" for r in official):
        return "conflict", "Jira attribution chose another ticket"
    return "linked", next((r["reason"] for r in same), "Jira posting eligibility is separate")


def _reconcile(iv, key, source, candidates, official, mode, ev, cfg):
    """Jira can fill an unknown part or verify a match. Its status changes
    must never cause a fresh local decision or switch the active branch."""
    overlap = [r for r in official if r["start"] < iv["end"] and r["end"] > iv["start"]]
    edges = sorted({t for r in overlap for t in (r["start"], r["end"])})
    for part in W.split_at([iv], edges):
        matches = [r for r in overlap if r["start"] <= part["start"] and part["end"] <= r["end"]]
        ticket, how, choices = key, source, candidates
        if not key and not candidates and iv["kind"] == "turn":
            verified = {r["ticket"] for r in matches if r["state"] == "allocated" and r.get("ticket")}
            if len(verified) == 1 and valid(next(iter(verified)), cfg):
                ticket, how = next(iter(verified)), "Jira evidence"
            elif len(verified) > 1:
                choices = verified
        sync, reason = _jira(part, ticket, matches, mode, ev)
        yield dict(part, ticket=ticket, source=how, candidates=sorted(set(choices)),
                   attribution_state="attributed" if ticket else "review" if choices else "unassigned",
                   sync_state=sync, sync_reason=reason)


def resolve(day, cfg, intervals, controls, cal, official=(), mode="off", ev=None, link=None,
            carried=None, final=None, contexts=()):
    """Replay timestamped branch changes and manual selections. No current HEAD lookup occurs.
    An explicit switch or scoped pick holds until a checkout; plain mentions don't silently
    replace another active ticket. Concurrent work gets one share per ticket, not per session.
    """
    by, moves, jira = defaultdict(list), defaultdict(list), defaultdict(list)
    for iv in intervals:
        by[iv.get("ctx")].append(iv)
    for c in controls:
        moves[c["ctx"]].append(c)
    for r in official:
        jira[_identity(r)].append(r)
    picks = W.picks(cal, day, cfg)
    rows, links = [], {}
    for ctx in sorted(set(by) | set(moves) | set(contexts), key=lambda k: k or ""):
        ivs = by[ctx]
        selected, hold, on, conflict = (carried or {}).get(ctx, (None, False, None, ()))
        last_pick = last_move = move_source = None
        local_picks = [p for p in picks if p["ctx"] is None or p["ctx"] == W.ctx_key(ctx)] if ctx else []
        ctls = sorted(moves[ctx], key=lambda c: (c["at"], c.get("seq", 0)))
        for rank, iv in L.steps(ivs, ctls, local_picks, ()):
            if rank == L.BRANCH:
                new = iv["branch"]
                if on is not None and on != new:
                    last_move, move_source = iv["at"], iv.get("source")
                    selected, hold, conflict = None, False, ()
                on = new
                continue
            if rank in (L.PICK_ALL, L.PICK_HERE):
                keys = tuple(k for k in iv["tickets"] if valid(k, cfg))
                selected = keys[0] if len(keys) == 1 else None
                last_pick = iv["at"]
                hold, conflict = rank == L.PICK_HERE, keys if len(keys) > 1 else ()
                continue
            if rank == L.PROMPT:
                if iv.get("intent") == "switch" and valid(iv.get("ticket"), cfg):
                    selected, hold, conflict = iv["ticket"], True, ()
                continue
            key, source, candidates = None, None, ()
            explicit = valid(iv.get("explicit"), cfg)
            intent = iv.get("intent")
            if iv["kind"] != "turn":
                key, source = explicit, iv["kind"]
                if iv["kind"] == "commit" and not key:
                    candidates = iv.get("refs") or ()
            else:
                ident = iv.get("branch"), iv.get("repo"), ctx
                if ident not in links:
                    links[ident] = branch_evidence(iv, cfg, link)
                keys, how = links[ident]
                if iv.get("asked") and last_pick and iv["asked"] <= last_pick:
                    explicit = None
                if last_move and (not iv.get("asked") or iv["asked"] < last_move):
                    explicit = None  # a later pick or checkout already took effect
                if intent == "switch" and explicit and iv.get("asked") == iv["start"] and (
                        last_pick is None or last_pick < iv["start"]):
                    selected, hold, conflict = explicit, True, ()
                if conflict:
                    candidates = conflict
                elif hold and selected:
                    key, source = selected, "manual selection"
                elif len(keys) > 1:
                    candidates = keys
                elif keys:
                    if explicit and intent != "reference" and explicit != keys[0]:
                        candidates = (keys[0], explicit)
                    elif intent != "reference":
                        key, source = keys[0], how
                        if how == "branch" and move_source == "reflog" and last_move == iv["start"]:
                            source = "Git checkout"
                        selected = key
                    elif selected:
                        key, source = selected, "same context"
                elif explicit and intent != "reference":
                    if selected and selected != explicit:
                        candidates = (selected, explicit)
                    else:
                        key, source = explicit, "named ticket"
                        selected = key
                elif selected and intent != "reference":
                    key, source = selected, "same context"
            rows.extend(_reconcile(iv, key, source, candidates, jira.get(_identity(iv), ()), mode, ev, cfg))
        if final is not None and ctx:
            # Only a deliberately held selection survives to another work day. A branch name
            # or a plain mention by itself is not a durable instruction about future work.
            if hold and (selected or conflict):
                final[ctx] = (selected, hold, on, conflict)
            else:
                final.pop(ctx, None)
    return sorted(rows, key=lambda r: (r["start"], r.get("id") or ""))


def _manual_windows(rows, manual, day, cfg, ev, mode):
    """An explicit time window owns only the captured time it intersects.
    Keep the original adjustment intact, including minutes outside capture."""
    windows = []
    for m in manual:
        if T.hhmm_ok(m.get("start")) and m.get("minutes", 0) > 0:
            start = common.workday_instant(day, m["start"], cfg)
            windows.append((start, start + dt.timedelta(minutes=m["minutes"]), m["ticket"]))
    if not windows:
        return rows
    out = []
    for part in W.split_at(rows, sorted({t for a, b, _ in windows for t in (a, b)})):
        keys = sorted({k for a, b, k in windows if a <= part["start"] and part["end"] <= b})
        if keys:
            key = keys[0] if len(keys) == 1 else None
            state, reason = _jira(part, key, (), mode, ev)
            part = dict(part, ticket=key, source="manual time", candidates=[] if key else keys,
                        attribution_state="manual" if key else "review", sync_state=state, sync_reason=reason)
        out.append(part)
    return out


def summary(rows, manual, day, cfg, ev, mode):
    """Round once across the union so all displayed buckets add up exactly to the measured total."""
    rows = _manual_windows(rows, manual, day, cfg, ev, mode)

    def bucket(r):
        return (r["ticket"], tuple(r["candidates"]))

    mins = T.union_minutes([(r["start"], r["end"], bucket(r)) for r in rows])
    grouped = defaultdict(list)
    for r in rows:
        grouped[bucket(r)].append(r)
    whole = {k: int(v + 1e-8) for k, v in mins.items()}
    total = round(sum(mins.values()))
    for k in sorted(mins, key=lambda k: (-(mins[k] - whole[k]), str(k)))[:max(0, total - sum(whole.values()))]:
        whole[k] += 1
    entries = []
    for k, minutes in whole.items():
        if not minutes:
            continue
        rs = grouped[k]
        states = sorted({r["sync_state"] for r in rs})
        state = "manual" if all(r["attribution_state"] == "manual" for r in rs) else (
            "attributed" if k[0] else "review" if k[1] else "unassigned")
        folders = {W.pick_folder(r) for r in rs}
        hint = None
        if k[1] and len(folders) == 1 and None not in folders and not any(r["source"] == "manual time" for r in rs):
            first = min(r["start"] for r in rs)
            hint = " or ".join(W.pick_line(day, first, t, next(iter(folders))) for t in k[1][:3])
        entries.append({"ticket": k[0], "hint": hint, "attribution_state": state,
                        "candidates": list(k[1]), "minutes": minutes,
                        "windows": [[common.hhmm(a), common.hhmm(b)] for a, b in
                                    T._merged([(r["start"], r["end"]) for r in rs])],
                        "sources": sorted({r["source"] for r in rs if r["source"]}),
                        "sync_state": states[0] if len(states) == 1 else "mixed",
                        "sync_reasons": sorted({r["sync_reason"] for r in rs if r["sync_reason"]})})
    entries.sort(key=lambda e: (-e["minutes"], e["ticket"] or "", e["candidates"]))
    turns = round(sum(T.union_minutes([(r["start"], r["end"], None) for r in rows if r["kind"] == "turn"]).values()))
    return {"minutes": total, "turn_minutes": turns, "point_minutes": total - turns, "entries": entries, "manual": [
        {"ticket": m["ticket"], "minutes": m["minutes"], "start": m.get("start")} for m in manual]}
