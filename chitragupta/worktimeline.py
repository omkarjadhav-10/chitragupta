"""The work timeline: a day's captured events as measured intervals and zero-minute controls, and the order they apply in.

Everything here is pure and deterministic: rows in, rows out. It reads no file, runs no Git and calls nothing, so every
rebuild of the same day gives the same timeline. JiraWorklog builds the rows, worklogattr.Resolver applies them.

Control (a point event; it never carries minutes)
  {"id", "kind", "at", "ctx", "session", "seq", "source", "repo", "from", "branch", "ticket", "intent", "measured"}
  kind      branch  the working folder was seen on another branch than before (`from` -> `branch`), or its first branch of
                    the day (`from` None: nothing moved today, but it ends a hold carried from another branch)
            prompt  you named a ticket in your own words (`ticket`; `intent` switch | named), on `branch`
  ctx       the working folder (common.norm_path), else `session:<id>` / `time:<file>`
  seq       the event's place in its session; with `session`, `at` and `kind` it is the source reference (`id`)
  measured  False when the event's turn only moved between or listed branches (no minutes of its own)
A branch control needs evidence: an event of that folder's own repository that recorded a branch other than the last one.
A failed switch, a listing, a fetch, an unknown branch or a checkout in another folder gives none.

Interval (JiraWorklog.intervals), the fields this module reads: "start"/"end" ([start, end)), "ctx", "session", "branch",
"repo", "explicit", "intent", and
  asked     when the turn's prompt was typed (None: the turn began before this work day)
  turn      the turn's id: its later parts share it, so its words are applied once
  worked    the turn's last tool event that did more than move between branches (None: no such event)

Order (steps): by instant, and at one instant a branch change, then a prompt's words, then a pick for every folder, then a
pick for this folder, then the measured parts that start there. Equal ones follow session and place in the session.
"""
import datetime as _dt
import hashlib
import io
import json
import re
from bisect import bisect_left, bisect_right

from . import common
from .worklogattr import _in_ctx, _norm_branch, split_at

BRANCH, PROMPT, PICK_ALL, PICK_HERE, TYPED, PART = range(6)  # the rank of a step at one instant
COPY_S = 120  # agent.dedupe_recovered's window: a transcript row this close to a hook row of its session repeats it
NO_TURN = ("session-start", "session-end")


# --------------------------------------------------------------------------- captured events -> rows

_NAV = re.compile(r"^\s*(?:cd\s+\S+|git\s+(?:-C\s+\S+\s+)?(?:checkout|switch|branch(?!\s+(?:-[dDmMcC]\b|--(?:delete|move|copy)\b))|status|fetch|worktree\s+list|"
                  r"remote(?:\s+-v)?|rev-parse\s+--abbrev-ref|stash\s+list)\b(?:(?!\s--(?:\s|$))[^;&|])*)\s*$", re.I)


def nav_command(cmd):
    """True for a shell command that only moves between or lists branches (checkout, switch, branch, status,
    fetch...): every part of a chain must be one."""
    parts = [p for p in re.split(r"&&|\|\||;", str(cmd or "")) if p.strip()]
    return bool(parts) and all(_NAV.match(p) for p in parts)


def nav_turns(evs):
    """Mark (`_nav`) the events of turns that only checked out, switched or listed branches: a prompt whose every tool
    call is a nav_command (at least one). A checkout, a branch listing or an open window alone adds no time.
    -> the number of turns marked."""
    per = {}
    for e in evs:
        if e.get("event") not in ("session-start", "session-end") and e.get("ts") and not e.get("_time"):
            per.setdefault(e.get("session_id"), []).append(e)
    n = 0
    for lst in per.values():
        lst.sort(key=lambda e: e.get("_at") or common.parse_ts(e["ts"]) or _dt.datetime.min.replace(tzinfo=_dt.timezone.utc))
        turns = []
        for e in lst:
            if e.get("event") == "user-prompt" or not turns:
                turns.append([])
            turns[-1].append(e)
        for t in turns:
            tools = [e for e in t if e.get("event") in ("post-tool", "pre-tool")]
            if tools and all((e.get("payload") or {}).get("tool") in ("Bash", "PowerShell") and
                             nav_command(((e.get("payload") or {}).get("input") or {}).get("command")) for e in tools):
                for e in t:
                    e["_nav"] = True
                n += 1
    return n


def build_turns(evs, time_files, start, end, tail, idle):
    """Merge time-only captures and drop navigation-only turns before the worklog projection."""
    from . import timesheet as T
    # time-only sessions (the worklog folder, the home folder itself): ticket via the session's last mentioned one
    for fn, data in time_files.items():
        rows = []
        for line in io.BytesIO(data or b""):
            try:
                row = json.loads(line)
                if isinstance(row, dict) and isinstance(row.get("ts"), str):
                    at = common.parse_ts(row["ts"])
                    if at:
                        rows.append((at, row))
            except ValueError:
                pass
        sticky, named, own, intent = None, None, None, (None, ())
        words_at = None  # your own words' last turn: its answer (stop), else its start
        from .sessionevents import CONTINUE_S, time_intent
        rows.sort(key=lambda pair: pair[0])
        for ts, r in rows:
            if r.get("event") == "user-prompt":
                if r.get("ticket") and not common.is_placeholder(r["ticket"]):
                    sticky = r["ticket"]  # the session's ticket observed (knowledge), never intent by itself
                kind, t, refs = time_intent(r)
                timely = bool(ts and words_at and 0 <= (ts - words_at).total_seconds() <= CONTINUE_S)
                if kind in ("switch", "named"):
                    named = (t, kind)
                if kind:
                    own, intent = t, (kind, tuple(refs))
                elif named and sticky == named[0] and timely:
                    # a continuation of the ticket you named, within 30 minutes of that turn (agent.attribute's
                    # own-words chain): a plain mention, never a new switch
                    own, intent = named[0], ("named", ())
                else:
                    own, intent = None, (None, ())
                words_at = ts if own else None
            elif r.get("event") == "stop" and words_at and ts:
                words_at = ts
            if sticky or r.get("where") == "home":  # worklog-system sessions without a ticket are not work
                evs.append({"ts": r.get("ts"), "event": r.get("event"), "session_id": "time:" + fn, "_t": sticky,
                            "_own": own, "_intent": intent[0], "_refs": intent[1], "_ctx": "time:" + fn})
    evs = number(evs)
    nav = nav_turns(evs)
    ctls = controls(evs, start, end)
    last_work = worked(evs, nav_command)
    # (the times number() read are not read again)
    evs = [dict(e, ts=e["_at"]) for e in evs if not (nav and e.get("_nav"))]

    def key(e):
        sid = e.get("session_id")
        return (e.get("_t"), e.get("_own"), e.get("_ctx") or "session:%s" % sid, sid, e.get("branch") or "",
                e.get("repo_root") or "", e.get("_intent"), tuple(e.get("_refs") or ()),
                e["_at"] if e.get("event") == "user-prompt" else None, e["_seq"])
    return [{"kind": "turn", "start": a, "end": b, "observed": k[0], "explicit": k[1], "ctx": k[2], "session": k[3],
             "branch": k[4], "repo": k[5], "intent": k[6], "refs": list(k[7]), "asked": k[8],
             "turn": "%s|%d" % (k[3], k[9]), "worked": last_work.get((k[3], k[9]))}
            for a, b, k in T.active_intervals(evs, tail, idle, key=key)], ctls


def number(evs):
    """The day's events without exact copies (a transcript read twice), each with its place in its session (`_seq`)
    and its instant (`_at`, None when it has none)."""
    seen, count, out = {}, {}, []
    for e in evs:
        sid = e.get("session_id")
        same = seen.setdefault((sid, e.get("event"), e.get("ts"), e.get("event_id")), [])
        if any(e.get("payload") == x.get("payload") and e.get("branch") == x.get("branch") for x in same):
            continue
        same.append(e)
        e["_seq"] = count[sid] = count.get(sid, -1) + 1
        e["_at"] = common.parse_ts(e.get("ts"))
        out.append(e)
    return out


def _context(e):
    return e.get("_ctx") or "session:%s" % e.get("session_id")


def _timed(evs):
    return sorted((e for e in evs if e["_at"]), key=lambda e: (e["_at"], str(e.get("session_id") or ""), e["_seq"]))


def worked(evs, nav):
    """{(session, `_seq` of the turn's first event): the turn's last tool event that is not a branch command}. `nav`:
    jiraworklog.nav_command. A checkout with no work after it never moves the minutes around it."""
    turns = {}
    for e in _timed(evs):
        if e.get("event") in NO_TURN:
            continue
        lst = turns.setdefault(e.get("session_id"), [])
        if e.get("event") == "user-prompt" or not lst:
            lst.append([])
        lst[-1].append(e)
    out = {}
    for sid, lst in turns.items():
        for t in lst:
            for e in reversed(t):
                p = e.get("payload") if isinstance(e.get("payload"), dict) else {}
                if e.get("event") in ("post-tool", "pre-tool") and not nav((p.get("input") or {}).get("command")):
                    out[(sid, t[0]["_seq"])] = e["_at"]
                    break
    return out


def controls(evs, start, until):
    """The control rows of [start, until), in order. `evs`: number()'s events after agent.attribute and
    jiraworklog.nav_turns, the navigation turns still in."""
    rows = _timed(evs)
    hooked = {}  # session -> its hook rows' instants, for sessions that have transcript rows too
    for sid in {e.get("session_id") for e in rows if e.get("source") == "transcript"}:
        hooked[sid] = [e["_at"] for e in rows if e.get("session_id") == sid and e.get("source") != "transcript"]
    out, on, latest = [], {}, {}
    for e in rows:
        at, sid, ctx = e["_at"], e.get("session_id"), _context(e)
        if not start <= at < until:
            continue
        # Preserve a later confirmation of the same branch. A stale or contradictory
        # reflog move must never override it when the timeline is replayed.
        if ctx in latest and e.get("branch") == on[ctx] and e.get("source") != "transcript" and (
                e.get("repo_root") == latest[ctx]["repo"]):
            latest[ctx]["last_seen"] = at
        if e.get("event") != "user-prompt" and e.get("branch") == on.get(ctx):
            continue
        branch = _branch_of(at, e, hooked)
        row = {"at": at, "ctx": ctx, "session": sid, "seq": e["_seq"], "source": e.get("source"),
               "repo": e.get("repo_root") or "", "from": None, "branch": branch, "ticket": None, "intent": None,
               "last_seen": at, "measured": not e.get("_nav") and e.get("event") not in NO_TURN}
        if branch and on.get(ctx) != branch and row["repo"] and _in_ctx(row):
            out.append(dict(row, **{"kind": "branch", "from": on.get(ctx)}))
            latest[ctx] = out[-1]
            on[ctx] = branch
        own, intent = e.get("_own"), e.get("_intent")
        # a key in a prompt that only moved between branches may be a branch name: only a switch counts there
        if e.get("event") == "user-prompt" and own and not common.is_placeholder(own) and \
                intent in (("switch",) if e.get("_nav") else ("switch", "named")):
            out.append(dict(row, kind="prompt", ticket=own, intent=intent))
    for c in out:
        c["id"] = "%s|%s|%s|%d" % (c["kind"], c["session"], c["at"].isoformat(timespec="seconds"), c["seq"])
    return out


def _branch_of(at, e, hooked):
    """The branch an event proves, or None. A transcript names the branch as Claude Code last knew it ("HEAD" during a
    rebase too), so beside the hooks' own rows it proves nothing."""
    b = _norm_branch(e.get("branch")) or None
    if e.get("source") != "transcript" or not b:
        return b
    near = hooked.get(e.get("session_id")) or []
    k = bisect_left(near, at - _dt.timedelta(seconds=COPY_S))
    if b == "HEAD" or (k < len(near) and near[k] <= at + _dt.timedelta(seconds=COPY_S)):
        return None
    return b


# --------------------------------------------------------------------------- one working context, in order

def steps(ivs, ctls, picks, cuts):
    """One working context's timeline: [(rank, row)] in the order to apply. BRANCH and PROMPT: a control (a measured
    turn's words are applied with its first part, so only a branch-only turn's prompt is here). PICK_ALL, PICK_HERE:
    {"at", "tickets"}, the different tickets picked at that instant. TYPED, PART: a part of an interval, TYPED when a
    ticket you named begins it. `cuts`: the instants the evidence changes (Evidence.cut_points)."""
    moves = [c for c in ctls if c["kind"] == "branch"]
    said = [c for c in ctls if c["kind"] == "prompt"]
    chosen = {}
    for p in picks:  # in the order they were added
        lst = chosen.setdefault((p["at"], PICK_HERE if p["ctx"] else PICK_ALL), [])
        if p["ticket"] not in lst:
            lst.append(p["ticket"])
    moved, on = [c["at"] for c in moves], {}
    cuts = sorted(set(cuts) | {at for at, _ in chosen})
    out = [((c["at"], BRANCH, str(c["session"]), c["seq"], ""), c) for c in moves]
    out += [((c["at"], PROMPT, str(c["session"]), c["seq"], ""), c) for c in said if not c["measured"]]
    out += [((at, rank, "", 0, ""), {"at": at, "tickets": lst}) for (at, rank), lst in chosen.items()]
    for iv in ivs:
        a, w, asked = iv["start"], iv.get("worked"), iv.get("asked", iv["start"])
        pts = set(cuts[bisect_right(cuts, a):bisect_left(cuts, iv["end"])])
        here = bool(moves) and on.setdefault(iv.get("repo"), _in_ctx(iv))
        if w and here:  # the branch changed and the turn went on working there
            pts |= {c["at"] for c in moves[bisect_right(moved, a):bisect_left(moved, w)] if c["from"]}
        if w and not iv.get("explicit"):  # a choice typed in another session of this folder
            pts |= {c["at"] for c in said if a < c["at"] < w and c["session"] != iv.get("session")}
        for part in split_at([iv], sorted(pts)):
            k = bisect_right(moved, part["start"]) - 1
            if here and k >= 0 and moved[k] > (asked or a):
                part = dict(part, branch=moves[k]["branch"])
            typed = bool(iv.get("explicit")) and part["start"] == asked
            out.append(((part["start"], TYPED if typed else PART, "", 0, str(part.get("id") or "")), part))
    out.sort(key=lambda s: s[0])
    return [(key[1], row) for key, row in out]


# --------------------------------------------------------------------------- has anything changed?

def signature(ivs, ctls):
    """A digest of what can change a day's attribution: its measured intervals and its choices and checkouts. Listing
    branches, `git status`, a recovered copy or an event's place in its file leave it as it was."""
    def text(rows, fields):
        return sorted(json.dumps([r.get(f) for f in fields], default=str) for r in rows)
    what = [text(ivs, ("kind", "start", "end", "ctx", "session", "branch", "repo", "observed", "explicit", "intent",
                       "refs", "worked")),
            text([c for c in ctls if c["kind"] == "prompt" or c["from"]],
                 ("kind", "at", "ctx", "session", "from", "branch", "ticket", "intent"))]
    return hashlib.sha256(json.dumps(what).encode("utf-8")).hexdigest()
