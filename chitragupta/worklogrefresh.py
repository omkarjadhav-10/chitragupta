"""When the background attribution read (mcpjobs.jira_worklog_tickets) is due, for which tickets, and whether late evidence
can change a message already sent.

KBJobs runs the read and JiraWorklog sends the message; this module only decides, from cached records. It makes no Jira,
Git-host or model call and writes no file: what it remembers is in state.json (`kbjobs.worklog_tickets`, `worklog_work`,
`worklog_settle`), which the tick saves.

Work revision (work, day_work)
  One digest per work day over what can change that day's attribution: its measured turns, commits, Bruno runs and your
  Jira comments, your prompts' tickets and checkouts, your picks and `time:` lines. Beside it, when the work was last seen
  (`last`) and how far its measured time reaches (`until`, with a turn's reading time). It covers commits the tick has
  not saved yet. A Jira read, a listed branch or a recovered copy of an event leaves it as it was.

Due (plan): any of
  scope_changed, not_read, incomplete   no complete search counts under the settings now
  work, new_ticket                      work after the last complete search; a ticket of your work never asked for
  late_move                             time still waiting for a move at send time or after the work day ends
  history                               a ticket whose changelog was not asked for yet
  behind                                a ticket of yours verified less far than the last search, its work or yours
  retry                                 a ticket Jira's changelog answer left out: 10 minutes later, then an hour later,
                                        then not before the next work day. At most RETRY_READS reads a work day are made
                                        for that alone, and never the day's last one
  upgrade                               a record of an earlier version
Every limit stays with the caller's settings: refresh_minutes, reads_per_day, the daily MCP budget and its reserve.
Once only the reads kept for this are left of that budget (kbjobs.status_reads_kept), a read that only follows new work
(work, behind) waits longer, so that they reach until the evening message instead of being used up by noon.

Order (batch): tickets of your work with a missing history, then other missing histories, then the oldest coverage; in
a group the one asked for longest ago comes first. `asked` {KEY: time} is the rotation cursor, bound to the record's
scope_key: another scope starts afresh. Being asked never counts as being verified: only the record's own
`last_verified_at` does.
"""
import datetime as _dt
import hashlib
import json
import os

from . import common

V = 2
_NEVER_ASKED = _dt.datetime.fromtimestamp(0, _dt.timezone.utc)
BATCH = 40          # tickets one read asks the changelog for (jiraevidence.MAX_KEYS)
RESERVED = 8        # of them kept for older waits while the tickets of your work alone would fill the batch
ASK_S = 600         # after a read, before the next one for histories it did not ask for
RETRY_S = (600, 3600)  # after the first and second unanswered request of one ticket; later ones wait for the next work day
RETRY_READS = 2     # reads a work day made only to ask again for a ticket Jira left out
SETTLE_MIN = 5      # a corrected update needs at least this many minutes that a ticket gets now

WHY = {
    "scope_changed": "your Jira accounts, source, projects or statuses changed",
    "not_read": "Jira has not been read for your tickets yet",
    "incomplete": "no complete Jira search yet",
    "work": "work after the last Jira read",
    "new_ticket": "a ticket of your work that Jira was not asked about",
    "history": "a status history that was not asked for yet",
    "behind": "an older status history",
    "retry": "a status history Jira's answer left out",
    "upgrade": "the saved Jira read is from an earlier version",
    "asked": "you asked for it",
    "late_move": "work waiting for a move into development",
}


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:24]


def _ts(x):
    return common.parse_ts(x) if isinstance(x, str) else None


def _iso(t):
    return t.isoformat(timespec="seconds")


def _dict(x):
    return x if isinstance(x, dict) else {}


# --------------------------------------------------------------------------- the work revision

def _listing(folder, pick=lambda fn: True):
    out = []
    for fn in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if pick(fn):
            try:
                st = os.stat(os.path.join(folder, fn))
                out.append((fn, st.st_mtime_ns, st.st_size))
            except OSError:
                continue
    return out


def _inputs(agent, day, cal, comments, base):
    """A cheap digest of everything day_work reads: file times and sizes, and what is in memory only."""
    prev = (_dt.date.fromisoformat(day) - _dt.timedelta(days=1)).isoformat()  # a session's tail names its first turn
    dd = agent.store.day(day)
    bruno = []
    if day == common.workday(common.now(), agent.cfg):  # your own request files count for today only
        root = common.hp("bruno")
        bruno = [(t, _listing(os.path.join(root, t))) for t in sorted(os.listdir(root))] if os.path.isdir(root) else []
    return digest([base, [_listing(p, lambda fn: fn.endswith(".jsonl")) for p in (
        common.wl("raw", prev), common.wl("raw", day), common.wl("raw", day, "time"))],
        [(c.get("sha"), c.get("date"), c.get("ticket"), c.get("subject")) for c in dd.get("commits") or []],
        [(b.get("path"), b.get("ts"), b.get("ticket")) for b in _dict(dd.get("outside")).get("bruno") or []],
        _dict(cal.get("active")).get(day), _dict(cal.get("time")).get(day), comments, bruno])


def day_work(jwl, day, cal=None, comments=None):
    """{"rev", "last", "until", "tickets" {KEY: when it was last seen in the work, or picked}} of one work day."""
    from . import jiraworklog as J, timesheet as T, worklogattr as W, worktimeline as L
    cal = J.load_cal() if cal is None else cal
    ivs, ctls = jwl.intervals(day), jwl.controls(day)
    tail = _dt.timedelta(minutes=T.time_params(jwl.cfg)[0])
    last, until, tickets = None, None, {}

    def seen(key, at):
        if key and not common.is_placeholder(key) and (key not in tickets or at > tickets[key]):
            tickets[key] = at
    for iv in ivs:
        at = max(iv["start"], iv["end"] - tail) if iv["kind"] == "turn" else iv["end"]
        last, until = max(last or at, at), max(until or iv["end"], iv["end"])
        seen(iv.get("observed"), at)
        seen(iv.get("explicit"), at)
        if iv["kind"] == "commit":
            for key in iv.get("refs") or []:
                seen(key, at)
    # A continuation can still observe the old ticket after a checkout. Ask about
    # the measured branch too, without spending a read on a navigation-only turn.
    from . import localworklog as H
    for key, part in H.worked_branches(ivs, ctls, jwl.cfg, H.cached_links(jwl.cfg)):
        seen(key, max(part["start"], part["end"] - tail))
    for c in comments or []:  # yours, as the evening facts keep them: each has the time before it
        at = _ts(c.get("time"))
        if at and c.get("ticket"):
            last, until = max(last or at, at), max(until or at, at)
            seen(c["ticket"], at)
    for entry in _dict(cal.get("time")).get(day) or []:
        if isinstance(entry, dict) and entry.get("ticket"):
            when = entry.get("start")
            seen(entry["ticket"], common.workday_instant(day, when, jwl.cfg) if T.hhmm_ok(when)
                 else common.day_bounds(day, jwl.cfg)[0])
    for p in W.picks(cal, day, jwl.cfg):
        seen(p["ticket"], p["at"])
    return {"rev": digest([V, L.signature(ivs, ctls), sorted(tickets),
                           _dict(cal.get("active")).get(day), _dict(cal.get("time")).get(day),
                           [(c.get("ticket"), c.get("time")) for c in comments or []]]),
            "last": last and _iso(last), "until": until and _iso(until),
            "tickets": {k: _iso(t) for k, t in sorted(tickets.items())}}


def work(agent, days):
    """{day: day_work()} for `days`. A day whose inputs are unchanged since an earlier tick is not read again."""
    from . import __version__, jiraworklog as J
    kept = _dict(agent.state.get("worklog_work"))
    # Late checkout evidence and link/unlink decisions invalidate the work cursor even
    # when there are no new prompts. Provider data is never part of this revision.
    from . import gittrack
    git_inputs = []
    for name in gittrack.all_repo_names():
        meta = _dict(common.read_json(gittrack.gdir(name, "repo.json"), {}))
        git_inputs.append((name, meta.get("path"), meta.get("identity_unknown"), meta.get("manual"),
                           _listing(gittrack.gdir(name), lambda f: f == "events.jsonl")))
    cal, base = J.load_cal(), [V, __version__, digest(agent.cfg), digest(git_inputs)]
    out = {}
    for day in days:
        comments = _dict(J.evening_cache(day).get("facts")).get("comments") or []
        try:
            sig = _inputs(agent, day, cal, comments, base)
            old = _dict(kept.get(day))
            if old.get("in") == sig:
                out[day] = old
            else:
                agent.jwl.measure_again(day)  # a run asks more than once, minutes apart
                out[day] = dict(day_work(agent.jwl, day, cal, comments), **{"in": sig})
        except Exception:  # noqa: one unreadable day must not hold up the others (its attribution fails the same way)
            import traceback
            common.log("agent", "the work of %s could not be read: %s" % (day, traceback.format_exc()))
            out[day] = _dict(kept.get(day)) or {"in": "", "rev": "", "last": None, "until": None, "tickets": {}}
    floor = (_dt.date.fromisoformat(common.workday(common.now(), agent.cfg)) - _dt.timedelta(days=14)).isoformat()
    agent.state["worklog_work"] = {d: r for d, r in {**kept, **out}.items() if d >= floor}
    return out


# --------------------------------------------------------------------------- the cursor

def cursor(st, rec, snap, cfg):
    """state.kbjobs.worklog_tickets, brought up to date with the record and put back into `st`:
    {"scope_key", "at" (last attempt), "ok_at" (last one that gave a record), "seen" (the attempt counted last),
     "asked" {KEY: time}, "waits" {KEY: {n, at, next, why, facts}}, "retries" {work day: reads made only to ask again},
     "pre_send" {work day: n}}. The record names the tickets of each attempt, so a run that stopped before it saved its
    state loses nothing."""
    old = _dict(st.get("worklog_tickets"))
    scope = snap.scope["scope_key"]
    if old.get("scope_key", scope) != scope or ("scope_key" not in old and snap.reason == "scope_changed"):
        old = {k: old[k] for k in ("pre_send", "retries") if k in old}
    cur = dict(old, scope_key=scope, asked=dict(_dict(old.get("asked"))), waits=dict(_dict(old.get("waits"))))
    st["worklog_tickets"] = cur
    at = rec.get("last_attempt_at") if snap.eligible else None
    if not at or at == cur.get("seen"):
        return cur
    cur["seen"] = at
    if not _ts(cur.get("at")) or _ts(cur["at"]) < _ts(at):
        cur["at"] = at
    if _dict(rec.get("coverage")).get("state") == "failed":
        return cur  # nothing was answered: no ticket moves on
    cur["ok_at"] = at
    t, hist = _ts(at), snap.histories
    later = common.day_bounds(common.workday(t, cfg), cfg)[1]
    for k in hist.get("requested") or []:
        cur["asked"][k] = at
        ev = snap.issues.get(k)
        if k in (hist.get("verified") or []) or not ev:  # not in the answer at all: Jira has no such ticket for you
            cur["waits"].pop(k, None)
            continue
        was, facts = _dict(cur["waits"].get(k)), digest([ev["status"], ev["owner"]])
        n = int(was.get("n") or 0) + 1 if was.get("facts") == facts else 1  # it moved: its changelog has an entry now
        nxt = t + _dt.timedelta(seconds=RETRY_S[n - 1]) if n <= len(RETRY_S) else later
        cur["waits"][k] = {"n": n, "at": at, "next": _iso(nxt), "facts": facts,
                           "why": ev["history_reason"] or ev["history_state"]}
    return cur


# --------------------------------------------------------------------------- which tickets

def batch(worked, missing, rest, limit=BATCH, reserved=RESERVED):
    """(priority, keys) of one read from three ordered groups, at most `limit` in all. Tickets of your work that would
    fill the batch leave `reserved` places to the others, and missing histories leave half of those to the rest."""
    a = worked[:limit - min(reserved, len(missing) + len(rest))]
    b = missing[:max(0, limit - len(a) - min(reserved // 2, len(rest)))]
    c = rest[:limit - len(a) - len(b)]
    return a + b, c


def groups(cands, tickets, through, asked):
    """`cands` in three ordered groups: worked with a missing history, other missing, the rest. A history is missing for
    work it does not reach (`through` {KEY: verified up to, or None}; `tickets` {KEY: last seen in the work})."""
    worked, missing, rest = [], [], []
    for k in cands:
        t, w = through.get(k), tickets.get(k)
        (worked if w and (t is None or t < w) else missing if t is None else rest).append(k)

    def turn(k):
        return _rotation(k, asked)
    return sorted(worked, key=turn), sorted(missing, key=turn), sorted(rest, key=lambda k: (through[k],) + turn(k))


def _rotation(key, asked):
    return _ts(asked.get(key)) or _NEVER_ASKED, len(key), key


def _days(agent, today):
    """Today, yesterday, and each day whose message left time pending and can still be corrected."""
    from . import jiraworklog as J
    first, _ = agent.jwl.late_window(today)
    d, out = _dt.date.fromisoformat(first), []
    while d.isoformat() <= today:
        day, d = d.isoformat(), d + _dt.timedelta(days=1)
        if (_dt.date.fromisoformat(today) - _dt.date.fromisoformat(day)).days <= 1 or J.load_sheet(day).get("pending_minutes"):
            out.append(day)
    yesterday = (_dt.date.fromisoformat(today) - _dt.timedelta(days=1)).isoformat()
    return out if yesterday in out else [yesterday] + out  # late_days 0


# --------------------------------------------------------------------------- is a read due

def _waiting_for_move(agent, wk, today, now, pre_send, through):
    """A status can change after the last session. Recheck pending time before sending and once the day is over,
    even if no new work arrives. Only replay a day with possibly stale evidence, within the correction window."""
    from . import jiraworklog as J, worklogpolicy as P
    first, _ = agent.jwl.late_window(today)
    waiting = set()
    for day, row in wk.items():
        if day < first or not row.get("last"):
            continue
        if day == today:
            if not pre_send or now < agent.jwl.send_time(day):
                continue
            checkpoint = now
        else:
            checkpoint = P.day_end(day, agent.cfg)
            if now < checkpoint:
                continue
        stale = {k for k in row["tickets"] if through.get(k) and through[k] < checkpoint}
        if not stale or (day != today and not J.load_sheet(day).get("pending_minutes")):
            continue
        held = agent.jwl.attribution(day, until=now if day == today else None)["held"]
        waiting.update(h["ticket"] for h in held if h["code"] == "not_moved" and h["ticket"] in stale)
    return waiting


def plan(agent, today, st, pre_send=False, spread=0, asked=None):
    """Whether the attribution read is due now -> {"due", "code", "codes", "reason", "next_at" (when it is, if not now),
    "retry_only", "priority", "keys", "revision", "cursor"}. `pre_send`: right before the evening message, outside
    refresh_minutes and reads_per_day; its work is measured up to now, a turn's reading time included. `spread`: how
    many reads the budget still has for this today, to divide the time until the evening message by; 0: more than that.
    `asked`: the day you want refreshed: now, whatever is due (a ticket you just moved shows in no record yet), with that
    day's tickets first."""
    from . import jiraevidence as E, profile, worklogattr as W
    cfg, now, s = agent.cfg, common.now(), W.settings(agent.cfg)
    rec = common.read_json(W.tickets_path(), {})
    rec = rec if isinstance(rec, dict) else {}
    snap = E.load(cfg, rec)
    days = _days(agent, today)
    if asked and asked not in days:
        days.append(asked)
    cur, wk = cursor(st, rec, snap, cfg), work(agent, days)
    pol = profile.Policy(cfg)
    tickets = {}
    for row in wk.values():
        for k, t in row["tickets"].items():
            if E.KEY_RX.fullmatch(k) and pol.project_in_scope(k) and (k not in tickets or _ts(t) > tickets[k]):
                tickets[k] = _ts(t)
    issues = {k: r for k, r in _dict(rec.get("issues")).items() if isinstance(r, dict)} if snap.eligible else {}
    mine = [k for k, r in issues.items() if r.get("match") and pol.project_in_scope(k)]
    read_at = _ts(rec.get("read_at")) if snap.eligible else None
    through = {}
    for k, r in issues.items():
        if snap.legacy:  # its own flag: a dated proof exists only from version 2 on
            through[k] = read_at if r.get("history") else _ts(r.get("history_at"))
        else:
            through[k] = _ts(_dict(snap.issues.get(k)).get("last_verified_at"))
    cands = sorted(set(mine) | set(tickets))
    cur["asked"] = {k: t for k, t in cur["asked"].items() if k in cands}
    cur["waits"] = {k: w for k, w in cur["waits"].items() if k in cands}

    day_end = common.day_bounds(today, cfg)[1]
    done = int(_dict(rec.get("reads")).get(today) or 0) - int(_dict(cur.get("pre_send")).get(today) or 0)
    left = s["reads_per_day"] - done
    last_try, every = _ts(cur.get("at")), _dt.timedelta(minutes=s["refresh_minutes"])
    calm = max(every, (agent.jwl.send_time(today) - last_try) / (spread + 1)) if spread and last_try else every
    due = []  # (from when, code)

    def after(gap):
        return now if pre_send or not last_try else last_try + gap
    waiting = _waiting_for_move(agent, wk, today, now, pre_send, through) if read_at and not asked else set()
    if read_at is None:
        due.append((after(every), snap.reason or "incomplete"))
    else:
        ends = [_ts(row["until" if pre_send else "last"]) for row in wk.values()]
        end = max([t for t in ends if t], default=None)
        if end and pre_send:
            end = min(end, now) - _dt.timedelta(minutes=1)  # less than a minute never shows as time waiting
        if end and end > read_at:
            due.append((after(calm), "work"))
        if waiting.difference(cur["waits"]):
            due.append((after(every), "late_move"))
        if any(k not in issues and k not in cur["asked"] for k in tickets):
            due.append((after(every), "new_ticket"))
        if snap.legacy and not pre_send:
            due.append((after(every), "upgrade"))
        for k in cands:
            if k not in issues:
                continue
            t, w = through[k], tickets.get(k)
            if k in cur["waits"]:
                need = w or (end if k in mine else None)
                if k in waiting or t is None or need and t < min(need, read_at):
                    at = _ts(cur["waits"][k]["next"]) or now
                    if not pre_send:
                        at = max(at, after(_dt.timedelta(seconds=ASK_S)))
                        if int(_dict(cur.get("retries")).get(today) or 0) >= RETRY_READS or left <= 1:
                            at = max(at, day_end)
                    due.append((at, "retry"))
            elif t is None or w and t < min(w, read_at):
                due.append((after(_dt.timedelta(seconds=ASK_S)), "history"))
            elif k in mine and end and t < min(end, read_at):
                due.append((after(calm), "behind"))
    codes = list(dict.fromkeys(c for at, c in sorted(due, key=lambda d: d[0]) if at <= now))
    out = {"due": bool(codes), "code": codes[0] if codes else None, "codes": codes, "next_at": None,
           "retry_only": codes == ["retry"], "priority": [], "keys": [], "cursor": cur,
           "revision": digest([(d, r["rev"]) for d, r in sorted(wk.items())]), "reason": ""}
    if codes:
        out["reason"] = "; ".join(WHY[c] for c in codes)
        if not pre_send and left <= 0:
            out.update(due=False, code="reads_used", next_at=_iso(day_end), reason="today's %d reads are used (%s)" % (
                s["reads_per_day"], out["reason"]))
    elif due:
        at, code = min(due, key=lambda d: d[0])
        out.update(code=code, next_at=_iso(at), reason=WHY[code])
    if asked:
        out.update(due=True, retry_only=False, next_at=None, code=codes[0] if codes else "asked",
                   reason="; ".join(WHY[c] for c in ["asked"] + codes))
        out["requested"] = sorted(set(wk[asked]["tickets"]).intersection(tickets))
    if out["due"]:
        out["priority"], out["keys"] = _select(cands, tickets, through, cur["asked"], out.get("requested", waiting))
    return out


def _select(cands, tickets, through, asked, preferred=()):
    """Put the requested day's tickets ahead of unrelated missing histories. Within that day rotate oldest first."""
    preferred = set(preferred)
    front = sorted(preferred, key=lambda k: _rotation(k, asked))[:BATCH]
    left = BATCH - len(front)
    if not left:
        return front, []
    rest = groups((k for k in cands if k not in preferred), tickets, through, asked)
    priority, keys = batch(*rest, limit=left, reserved=min(RESERVED, left))
    return front + priority, keys


def refresh_warning(plan, rec):
    """A usable search can still be partial or omit the requested day's histories."""
    warnings = []
    if _dict(rec.get("coverage")).get("state") != "complete":
        warnings.append("the Jira search was incomplete")
    hist = _dict(rec.get("histories"))
    requested = set(plan.get("requested") or ())
    missing = requested.intersection(hist.get("requested") or ()).difference(hist.get("verified") or ())
    if missing:
        warnings.append("Jira did not verify the history of %s" % common.truncate(", ".join(sorted(missing)), 120))
    if requested.difference(hist.get("requested") or ()):
        warnings.append("this read covers %d of %d tickets. The next refresh prioritizes the rest" %
                        (BATCH, len(requested)))
    return ". ".join(warnings)


def status(cur, rec, **now):
    """What health.jira_worklog.jira_read says: `now` (state idle | waiting | blocked | read | failed, code, reason,
    next_at, revision) with the last attempt, the last good one, the last search's coverage and the tickets whose
    history Jira left out."""
    waits = {k: {"why": w["why"], "asked": w["n"], "next_at": w["next"]} for k, w in sorted(cur["waits"].items())}
    return dict(now, last_attempt_at=cur.get("at"), last_ok_at=cur.get("ok_at"), scope_key=cur["scope_key"],
                coverage=_dict(_dict(rec).get("coverage")).get("state"), left_out=waits)


# --------------------------------------------------------------------------- late evidence

def evidence(cfg):
    """A revision of the cached evidence a message's pending time waits for: the Jira record as read, your PRs (their
    material revision, activity.pr_evidence, not when they were fetched) and when each PR list was last complete, the
    branch links, and the settings that decide with them."""
    from . import activity, profile, worklogattr as W
    pol, sig = profile.Policy(cfg), profile.signature(cfg)
    prs = []
    for led in W.ledgers():
        e = activity.pr_evidence(cfg, led, pol, sig)
        prs.append([_dict(led.get("repo")).get("id"), e["state"], e["revision"], e["coverage"].get("last_complete_at")])
    d, git = common.hp("data", "git"), []
    for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        git.append([name, _listing(os.path.join(d, name), lambda fn: fn in ("branches.json", "repo.json"))])
    rec = _dict(common.read_json(W.tickets_path(), {}))
    jira = [rec.get(k) for k in ("scope_key", "binding", "statuses", "read_at", "issues")]
    return digest([V, digest(cfg), jira, sorted(prs, key=str), git])
