"""Home's assigned tickets: the saved list, the scheduled or requested Jira check, and the tickets you add to the
planner from it.

KBJobs.tick runs `check` and `imports` under the agent lock; the dashboard only reads (`view`) and leaves requests
(`queue`). A page that is opened, reloaded or left open starts nothing. None of this is evidence for a worklog or a
pull request, and no reader of those uses these files.

The saved list, .worklog/cache/jira-active.json
  binding        digest of your confirmed accounts, projects, Jira source and done statuses. Under another binding
                 nothing of the file is shown, and a check is due at once.
  at, partial    the last usable search (its start), and whether its page proved to be the whole result
  rows           [{key, title, status, seen_at}]. A partial search keeps the tickets it did not return, with their older
                 seen_at; one it returned as finished or someone else's is dropped. A complete search replaces them all.
  complete       {at} of the last complete search. Earlier caches also duplicated its rows.
  attempt        {at, state: ok | running | failed, failures, next_at}. Written before the search as `running`, so a
                 run that is killed counts as a failure
  An earlier version reads binding, at, partial and rows, and this one reads its files.

Due: no usable search yet, or EVERY_S after the last one. After a failure not before next_at (RETRY_S). While
the recorder is paused, only the evening's units are left or the Jira server is backing off, it waits.

A request, .worklog/cache/planner-add/<KEY>.json
  {key, binding, generation, at, state: queued | added | refused, reason, tries, next_at}
  The run reads the ticket's card once (one unit), checks key, site, assignee and status on Jira's raw answer, and only
  then saves the card and the ticket record. No workflow, plan, worklog time or Jira write.
"""
import datetime as _dt
import hashlib
import json
import os
import re
import threading
import traceback
import types

from . import common, configstore, jiraserver, mcpjobs, profile, store

EVERY_S = 3 * 3600
RETRY_S = (300, 900, 3600)  # after the first, second and every later failure
MAX_ROWS = 100              # rows kept when partial searches add up
IMPORTS_PER_RUN = 2
IMPORT_TRIES = 3
IMPORT_TTL_S = 24 * 3600    # a request nothing could answer by then lapses
IMPORTS_WAITING = 10
FINISHED_KEEP_S = 7 * 86400
RUN_S = 600                 # a search still marked as running after this was killed
OPEN_STATES = ("fresh", "partial")  # the states whose own rows can be added to the planner
_QUEUE = threading.Lock()
_CHECK = threading.Lock()
MANUAL_GAP = 300
FAILURES = {
    "auth": "Confirm the Jira account and reconnect Jira in Settings, then refresh.",
    "rate": "Jira rate limit reached. Wait for the next retry.",
    "offline": "Jira or its MCP server is offline. Check the connection in Settings.",
    "timeout": "Jira timed out. A retry is scheduled.",
    "invalid": "Jira returned an unverifiable search. Check the connection in Settings.",
    "interrupted": "The last refresh was interrupted. The agent will retry.",
    "budget": "The daily Jira budget is reserved for worklogs.",
}


def refresh_path():
    return common.wl("cache", "jira-active-request.json")


def interval(cfg):
    value = configstore.get(cfg, "mcp.jira.assignment_refresh_minutes")
    return value * 60 if type(value) is int and 15 <= value <= 1440 else EVERY_S


def _queued(binding, lst, now):
    req = _dict(common.read_json(refresh_path(), {}))
    at = _ts(req.get("at"))
    return bool(at and not elapsed(at, now, 86400) and req.get("binding") == signature(binding)
                and req.get("generation") == lst["generation"] and (not lst["tried_at"] or at > lst["tried_at"]))


def _signed_out(lst):
    """The last check failed on the sign-in. Only you can fix that, so your own request doesn't wait for the retry."""
    return lst["state"] == "failed" and lst["failure"] == "auth"


def request_refresh(cfg, now):
    """One bounded, expiring intent. An attempt at or after the request consumes it, even on failure."""
    with _QUEUE:
        p = plan(cfg, now, common.read_json(common.wl("health.json"), {}))
        code, lst = p["code"], p["list"]
        if code == "setup":
            return 409, {"error": p["message"]}
        if code == "running" or p.get("queued"):
            return 200, {"ok": True, "duplicate": True, "state": "running" if code == "running" else "queued"}
        if code == "fresh" and not elapsed(lst["at"], now, MANUAL_GAP):
            return 200, {"ok": True, "duplicate": True, "state": "fresh"}
        why = code
        if code == "fresh" or code == "failed" and _signed_out(lst):
            why = held_back(cfg, now, common.read_json(common.wl("health.json"), {}))[0]
        elif code == "due":
            why = ""
        if why:
            return 409, {"error": FAILURES.get(why, "Resume recording or wait for the next scheduled retry.")}
        common.write_json(refresh_path(), {"at": _iso(now), "binding": signature(p["binding"]),
                                           "generation": lst["generation"]})
        return 200, {"ok": True, "state": "queued", "duplicate": False}


def _failure(error, failures):
    kind, delay = getattr(error, "assignment_failure", None) or mcpjobs.assignment_error(error)
    return kind, max(_wait(failures), _dt.timedelta(seconds=delay))


def path():
    return common.wl("cache", "jira-active.json")


def requests_dir():
    return common.wl("cache", "planner-add")


def request_path(key):
    return os.path.join(requests_dir(), key + ".json")


# --------------------------------------------------------------------------- what the list is bound to

def scope(cfg):
    """(binding, "") or (None, what to set up first)."""
    if not configstore.on(cfg, "dashboard.preview_buttons"):
        return None, "Enable preview buttons in Settings to check Jira."
    if not mcpjobs.enabled(cfg, "jira") or not configstore.on(cfg, "mcp.jira.cards"):
        return None, "Enable Jira and ticket cards in Settings."
    pol = profile.Policy(cfg)
    source = jiraserver.resolve(cfg)
    instance = source.get("instance")
    ids = sorted({a["id"] for a in pol.accounts("jira") if a.get("id") and
                  (not instance or not a.get("instance") or a["instance"] == instance)})
    if not ids:
        return None, "Confirm your Jira account in Profile."
    if source.get("status") != "resolved":
        return None, "Check your Jira connection in Settings."
    projects = sorted(set(pol.p["projects"]))
    if any(not re.fullmatch(r"[A-Z][A-Z0-9_]{0,19}", p) for p in projects):
        return None, "Check your Jira projects in Profile."
    return {"ids": ids, "projects": projects, "source": source["source"], "server": source["server"],
            "done": sorted(profile.progress_settings(cfg)["done_statuses"])}, ""


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode("utf-8")).hexdigest()


def signature(binding):
    return _digest([mcpjobs.ACTIVE_FILTER, binding])  # as in earlier versions, so their lists stay valid


# --------------------------------------------------------------------------- the saved list

def _iso(t):
    return t.isoformat(timespec="seconds")


def _ts(x):
    return common.parse_ts(x) if isinstance(x, str) else None


def _dict(x):
    return x if isinstance(x, dict) else {}


def _rows(value, at):
    """The rows of a saved list, or None when one of them is damaged."""
    if not isinstance(value, list):
        return None
    out = []
    for r in value[:MAX_ROWS]:
        if not isinstance(r, dict) or not store.TICKET_RX.fullmatch(str(r.get("key") or "")) or \
                not all(isinstance(r.get(k), str) for k in ("title", "status")) or not r["status"]:
            return None
        out.append({"key": r["key"], "title": r["title"], "status": r["status"],
                    "seen_at": r["seen_at"] if _ts(r.get("seen_at")) else at})
    return out


def saved(binding, rec=None):
    """What the file says under `binding`. `at` is None without a usable search; nothing of another binding passes."""
    rec = _dict(common.read_json(path(), {}) if rec is None else rec)
    if rec.get("binding") != signature(binding):
        rec = {}
    at, rows = _ts(rec.get("at")), _rows(rec.get("rows"), rec.get("at"))
    if not at or rows is None:
        at, rows = None, []
    att, full = _dict(rec.get("attempt")), _dict(rec.get("complete"))
    partial = bool(at and rec.get("partial"))
    if at and not partial and not _ts(full.get("at")):  # a list of an earlier version
        full = {"at": rec["at"], "rows": rows}
    failures = att.get("failures")
    return {"at": at, "rows": rows, "partial": partial, "complete": full if at and _ts(full.get("at")) else None,
            "state": att.get("state") if att.get("state") in ("running", "failed") else "",
            "failures": failures if isinstance(failures, int) and failures > 0 else 0,
            "failure": att.get("failure") if isinstance(att.get("failure"), str) and att["failure"] in FAILURES else "",
            "tried_at": _ts(att.get("at")), "next_at": _ts(att.get("next_at")),
            "generation": _digest([rec["binding"], rec["at"], partial, rows])[:16] if at else ""}


def merged(old, found, at):
    """The rows after one search: its own first, then, when it was partial, the earlier ones it said nothing about."""
    rows = [dict(r, seen_at=at) for r in found["rows"]]
    if found["partial"]:
        known = {r["key"] for r in rows} | set(found["gone"])
        rows += [r for r in old["rows"] if r["key"] not in known]
    return rows[:MAX_ROWS]


# --------------------------------------------------------------------------- when the next check may run

def elapsed(since, now, seconds=EVERY_S):
    """`seconds` have really gone by (a clock change doesn't count), or the clock was set back."""
    return not 0 <= (now - since).total_seconds() < seconds


def next_day(cfg, now):
    """When the next work day, with its own budget, starts."""
    day = _dt.date.fromisoformat(common.workday(now, cfg)) + _dt.timedelta(days=1)
    return common.workday_instant(day.isoformat(), (cfg.get("day_starts_at") or "04:00"), cfg)


def _schedule(lst, now, every, queued=False):
    """Search cadence and retry deadlines, independent of today's available jobs. A search you asked for (`queued`) doesn't
    wait for the cadence, nor for a retry that only you could clear (_signed_out)."""
    asked = queued and _signed_out(lst)
    if not asked and lst["state"] and lst["next_at"] and now < lst["next_at"] and not (
            lst["tried_at"] and now < lst["tried_at"]):
        ends = lst["tried_at"] + _dt.timedelta(seconds=RUN_S) if lst["tried_at"] else now
        if lst["state"] == "running" and now < ends:
            return "running", min(ends, lst["next_at"])
        return "failed", lst["next_at"]
    if not lst["state"] and not queued and lst["at"] and not elapsed(lst["at"], now, every):
        return "fresh", lst["at"] + _dt.timedelta(seconds=every)
    return "due", None


def reads_kept(cfg, day):
    """Ordinary jobs to protect from enrichment, never from the worklog or a requested planner import.

    Early release and PR jobs can run before Home. Leave room for today's first search and one follow-up,
    then just the next search. Release the slot when the next check falls in a new budget period.
    """
    now = common.now()
    if day != common.workday(now, cfg) or os.path.exists(common.wl("PAUSED")):
        return 0
    binding, _ = scope(cfg)
    if not binding:
        return 0
    lst = saved(binding)
    every = interval(cfg)
    _, due = _schedule(lst, now, every, _queued(binding, lst, now))
    due = due or now
    end = next_day(cfg, now)
    if due >= end:
        return 0
    first = not lst["at"] or common.workday(lst["at"], cfg) != day
    return 2 if first and due + _dt.timedelta(seconds=every) < end else 1


def held_back(cfg, now, health):
    """Why Home must wait, when it can try again, and the budget figures if they caused the wait."""
    from . import kbjobs
    if os.path.exists(common.wl("PAUSED")):
        return "paused", None, None
    mcp = _dict(_dict(health).get("mcp"))
    copy = {"mcp": dict(mcp, calls=dict(_dict(mcp.get("calls"))), empty=dict(_dict(mcp.get("empty"))))}  # budget_left prunes
    day = common.workday(now, cfg)
    left, kept = mcpjobs.budget_left(copy, cfg, day), kbjobs.reserve(cfg, day)
    if left <= kept:
        return "budget", next_day(cfg, now), {"limit": mcpjobs.daily_budget(cfg), "remaining": max(0, left),
                                              "reserved": kept}
    until = kbjobs.KBJobs(types.SimpleNamespace(cfg=cfg, health=copy)).held_until("jira")
    return ("offline", until, None) if until else ("", None, None)


def plan(cfg, now, health):
    """The one decision the background run and the page share. Reads only.
    -> {"binding", "message", "list": saved(), "code": setup | fresh | running | failed | paused | budget | offline |
        due, "next_at"}. `next_at` None means the next background run (or, for setup and paused, once you change that)."""
    binding, message = scope(cfg)
    if not binding:
        return {"binding": None, "message": message, "list": None, "code": "setup", "next_at": None}
    lst = saved(binding)
    queued = _queued(binding, lst, now)
    code, until = _schedule(lst, now, interval(cfg), queued)
    budget = None
    if code == "due":
        code, until, budget = held_back(cfg, now, health)
    return {"binding": binding, "message": "", "list": lst, "code": code or "due", "next_at": until, "queued": queued,
            "budget": budget}


# --------------------------------------------------------------------------- the check (agent only, under its lock)

def _ours(agent, binding):
    """This run still holds the lock, and what the job was bound to is still what is configured."""
    lock = getattr(agent, "lock", None)
    return (lock is None or lock.held()) and scope(common.load_config())[0] == binding


def _wait(failures):
    return _dt.timedelta(seconds=RETRY_S[min(failures, len(RETRY_S)) - 1])


def check(agent):
    # The agent lock arbitrates processes. Also collapse reentrant checks within one process.
    if not _CHECK.acquire(blocking=False):
        return 0
    try:
        return _check(agent)
    finally:
        _CHECK.release()


def _check(agent):
    """The scheduled search, when it is due. -> 1 when it ran, whatever came of it, else 0."""
    began = common.now()
    p = plan(agent.cfg, began, agent.health)
    if p["code"] != "due":
        return 0
    binding, old = p["binding"], p["list"]
    if not _ours(agent, binding):
        return 0
    n, at = old["failures"] + 1, _iso(began)
    rec = common.read_json(path(), {})
    rec = {k: rec[k] for k in ("at", "rows", "partial", "complete") if k in rec} if old["at"] else {}
    rec.update(v=2, binding=signature(binding),
               attempt={"at": at, "state": "running", "failures": n, "next_at": _iso(began + _wait(n))})
    common.write_json(path(), rec)
    try:
        found = mcpjobs.jira_active(agent.cfg, agent.health, binding)
        if (not isinstance(found, dict) or _rows(found.get("rows"), at) is None
                or not isinstance(found.get("partial"), bool) or not isinstance(found.get("gone"), list)):
            raise ValueError("invalid search response")
    except (mcpjobs.JobError, OSError, ValueError, TypeError, KeyError) as e:
        kind, wait = _failure(e, n)
        rec["attempt"].update(failure=kind, next_at=_iso(common.now() + wait))
        common.log("mcp", "Home ticket check failed: " + kind)
        found = None
    if not _ours(agent, binding):
        common.log("mcp", "Home's ticket check was not saved: another run took over, or your Jira settings changed")
        return 1
    if found is None:
        rec["attempt"]["state"] = "failed"
        common.write_json(path(), rec)
        return 1
    rec.update(at=at, partial=found["partial"], rows=merged(old, found, at),
               attempt={"at": at, "state": "ok", "failures": 0, "next_at": None})
    if not found["partial"]:
        rec["complete"] = {"at": at}
    elif old["complete"]:
        rec["complete"] = {"at": old["complete"]["at"]}
    common.write_json(path(), rec)
    return 1


# --------------------------------------------------------------------------- the rows you may see now

def _newer_status(card, seen):
    """The status of a ticket's cached Jira record when that is newer than `seen` and still says yours and unfinished:
    None (nothing newer), "" (it no longer does, or can't prove it), or the status."""
    from . import release
    f = mcpjobs.card_completion(card)
    at = _ts(f["at"])
    if not at or at <= seen["at"]:
        return None
    if f["assignee_read"] and not mcpjobs.active_assignee(f["assignee"], seen["binding"]):
        return ""
    if not f["status"] or f["status"] == seen["status"]:
        return None
    raw = _dict(mcpjobs.unwrap(card.get("raw"))) if f["source"] == "card" else {}
    category = mcpjobs.status_category(release._getter(raw)[0]("status"))
    ok = f["assignee_read"] and category and category != "done" and f["status"].lower() not in seen["binding"]["done"]
    return mcpjobs.redact(f["status"]) if ok else ""


def _planned(sc):
    return sc["visible"] and sc["state"] not in ("reassigned", "other", "outside")


def visible(cfg, binding, lst, read=common.read_json):
    """(rows, hidden): the saved rows without those a newer local Jira read rules out. A row takes the newer read's
    status when that read confirms it is still yours. Each row also has `linked`: your tickets and the planner list it
    already (companionviews._cards has the same rule)."""
    pol, out, hidden = profile.Policy(cfg), [], 0
    for r in lst["rows"]:
        key, at = r["key"], _ts(r["seen_at"])
        tk = _dict(read(store.ticket_path(key), {}))
        own = _ts(_dict(tk.get("ownership")).get("checked_at"))
        status = "" if own and own > at and pol.ownership_of(tk)[0] != "you" else _newer_status(
            _dict(read(common.hp("data", "jira", key + ".json"), {})), {"at": at, "binding": binding, "status": r["status"]})
        if status == "":
            hidden += 1
            continue
        out.append({"key": key, "title": r["title"], "status": status or r["status"], "seen_at": r["seen_at"],
                    "older": at < lst["at"], "linked": bool(tk) and _planned(pol.ticket_scope(key, tk))})
    return out, hidden


def view(cfg, now, health=None, read=common.read_json):
    """What Home shows (GET /api/home?view=tickets). Reads local files only."""
    health = read(common.wl("health.json"), {}) if health is None else health
    p = plan(cfg, now, health)
    lst, code = p["list"], p["code"]
    out = {"state": "setup", "reason": code, "message": p["message"], "current": [], "count": 0, "hidden": 0,
           "partial": False, "checked_at": None, "complete_at": None, "generation": "", "adding": None,
           "next_due_at": p["next_at"] and _iso(p["next_at"]),
           "refresh_in": max(1, int((p["next_at"] - now).total_seconds()) + 1) if p["next_at"] else None}
    if code == "setup":
        return out
    queued = p.get("queued") and code == "due"
    failure = lst["failure"] or ("interrupted" if lst["state"] == "running" and code != "running" else "")
    out.update(sync="running" if code == "running" else "queued" if queued else "failed" if code == "failed"
               else "success" if code == "fresh" else code, failure=failure, failure_message=FAILURES.get(failure, ""),
               attempted_at=lst["tried_at"] and _iso(lst["tried_at"]),
               refresh_available=not queued and (code in ("due", "fresh") or code == "failed" and _signed_out(lst)))
    if queued:
        out["refresh_in"] = 15
    failed = lst["failures"] > (1 if code == "running" else 0)
    if code == "budget":
        state = "budget"
        out["budget"] = p["budget"]
    elif not lst["at"]:
        state = "first_use"
    elif code == "fresh":
        state = "partial" if lst["partial"] else "fresh"
    else:
        state = "stale" if failed else "waiting"
    out["state"] = state
    if not lst["at"]:
        return out
    rows, hidden = visible(cfg, p["binding"], lst, read)
    waiting = False
    for r in rows:
        req = _request(r["key"], p["binding"], read)
        r["add"], r["add_reason"] = "", ""
        if r["linked"]:
            r["add"] = "added" if req and req["state"] == "added" else ""
        elif req and req["state"] == "queued":
            r["add"], waiting = "queued", True
        elif state in OPEN_STATES and not r["older"]:
            r["add"] = "refused" if req and req["state"] == "refused" else "offer"
            r["add_reason"] = str(req.get("reason") or "") if r["add"] == "refused" else ""
    if waiting:
        why, until, _ = held_back(cfg, now, health)
        out["adding"] = {"reason": why, "next_at": until and _iso(until)}
    out.update(current=rows, count=len(rows), hidden=hidden, partial=lst["partial"], checked_at=_iso(lst["at"]),
               complete_at=lst["complete"] and lst["complete"]["at"], generation=lst["generation"])
    return out


# --------------------------------------------------------------------------- Add to planner

def _request(key, binding, read=common.read_json):
    """The request for a ticket under this binding, or None."""
    req = _dict(read(request_path(key), {}))
    return req if req.get("key") == key and req.get("state") in ("queued", "added", "refused") and _ts(req.get("at")) and \
        (binding is None or req.get("binding") == signature(binding)) else None


def queue(cfg, key, generation, now):
    """Your explicit choice of one listed ticket: a request for the next background run. Clicking again changes nothing.
    Reads no Jira. -> (HTTP status, answer)"""
    v = view(cfg, now)
    row = next((r for r in v["current"] if r["key"] == key), None)
    if row and row["linked"]:
        return 200, {"ok": True, "state": "added", "duplicate": True}
    if row and row["add"] == "queued":
        return 200, {"ok": True, "state": "queued", "duplicate": True}
    if v["state"] not in OPEN_STATES:
        return 409, {"error": "This list needs a new Jira check first. Try again after the next one."}
    if generation != v["generation"]:
        return 409, {"error": "The list changed meanwhile. Check the ticket and try again."}
    if not row or row["older"]:
        return 409, {"error": "The last Jira check did not confirm %s as yours." % key}
    with _QUEUE:
        binding = scope(cfg)[0]
        cur = _request(key, binding) if binding else None
        if cur and cur["state"] == "queued":
            return 200, {"ok": True, "state": "queued", "duplicate": True}
        if len([r for r in _requests() if r["state"] == "queued"]) >= IMPORTS_WAITING:
            return 409, {"error": "%d tickets are waiting already. Try again after the next background sync." % IMPORTS_WAITING}
        if not binding:
            return 409, {"error": "Your Jira settings changed. Try again after the next Jira check."}
        common.write_json(request_path(key), {"v": 1, "key": key, "binding": signature(binding), "generation": generation,
                                              "at": _iso(now), "state": "queued", "reason": "", "tries": 0, "next_at": None})
    return 200, {"ok": True, "state": "queued", "duplicate": False}


def _requests():
    out = []
    for fn in sorted(os.listdir(requests_dir())) if os.path.isdir(requests_dir()) else []:
        if fn.endswith(".json") and store.TICKET_RX.fullmatch(fn[:-5]):
            req = _request(fn[:-5], None)
            if req:
                out.append(req)
    return sorted(out, key=lambda r: (_ts(r["at"]), r["key"]))


def _settle(req, state, reason="", **more):
    """Write a request's outcome, unless you asked again meanwhile."""
    cur = _request(req["key"], None)
    if cur and cur["at"] == req["at"]:
        common.write_json(request_path(req["key"]), dict(req, state=state, reason=reason, done_at=common.now_iso(), **more))


def imports(jobs, left):
    """The waiting requests, oldest first, at most IMPORTS_PER_RUN card reads and never from the evening's units. What
    no longer holds (your settings, the list, a day gone by) is settled without a read. -> jobs run"""
    from . import kbjobs
    agent, now, n = jobs.a, common.now(), 0
    for req in _requests():
        if req["state"] != "queued":
            if (now - _ts(req.get("done_at") or req["at"])).total_seconds() > FINISHED_KEEP_S:
                common.log("mcp", "a finished planner request was removed: %s" % req["key"])
                from .safety import paths
                paths.delete(request_path(req["key"]))
            continue
        binding = scope(agent.cfg)[0]
        lst = saved(binding) if binding and req["binding"] == signature(binding) else None
        if lst is None or not lst["at"]:
            _settle(req, "refused", "scope")
            continue
        if elapsed(_ts(req["at"]), now, IMPORT_TTL_S):
            _settle(req, "refused", "expired")
            continue
        row = next((r for r in visible(agent.cfg, binding, lst)[0] if r["key"] == req["key"]), None)
        if row is None or row["linked"]:
            _settle(req, "added" if row else "refused", "" if row else "gone")
            continue
        wait = _ts(req.get("next_at"))
        if n >= IMPORTS_PER_RUN or left() <= kbjobs.reserve(agent.cfg, common.workday(now, agent.cfg)) or \
                wait and now < wait:
            continue
        n += jobs._job("jira", _import, jobs, req, binding, row)
    return n


def _import(jobs, req, binding, row):
    """Read one ticket's card, verify it, then store the card and the ticket record. -> 1 (it ran)"""
    agent, key, tries = jobs.a, req["key"], int(req.get("tries") or 0) + 1
    req = dict(req, tries=tries, next_at=_iso(common.now() + _wait(tries)))
    common.write_json(request_path(key), req)

    def verify(issue):
        from . import release
        get = release._getter(issue)[0]
        if issue.get("key") != key:
            raise mcpjobs.JobError("Jira returned another ticket", code="key")
        if not mcpjobs.active_assignee(get("assignee"), binding):
            raise mcpjobs.JobError("the ticket is not assigned to you", code="owner")
        name, category = mcpjobs._status_name(get("status")), mcpjobs.status_category(get("status"))
        if not name or name.lower() in binding["done"] or category == "done" or not category and name != row["status"]:
            raise mcpjobs.JobError("the ticket is finished, or its status is not clear", code="status")
        if not _ours(agent, binding):
            raise mcpjobs.JobError("another run took over, or your Jira settings changed", code="scope")
    try:
        rec = mcpjobs.jira_card(key, agent.cfg, agent.health, verify=verify,
                                fresh_instance=jiraserver.resolve(agent.cfg).get("instance") or None)
    except mcpjobs.JobError as e:
        common.log("mcp", "%s was not added to the planner: %s" % (key, e))
        lock = getattr(agent, "lock", None)
        if (lock is None or lock.held()) and (e.code or tries >= IMPORT_TRIES):
            _settle(req, "refused", e.code or "failed")
        return 1
    jobs.apply_card(key, rec)
    if agent.save_store():  # a request is done only once the ticket is on disk
        _settle(req, "added")
    return 1


def run(jobs, left):
    """Home's part of a background run (KBJobs.tick): the due check, then what you asked to add. -> jobs run"""
    n = 0
    try:
        if plan(jobs.cfg, common.now(), jobs.a.health)["code"] == "due":  # the budget included (held_back)
            n += jobs._job("jira", check, jobs.a)
        n += imports(jobs, left)
    except Exception:  # noqa: the other jobs still run; the next tick decides again
        common.log("agent", "Home's tickets failed: " + traceback.format_exc())
    return n
