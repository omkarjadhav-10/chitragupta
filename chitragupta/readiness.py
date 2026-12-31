"""What you can do now: one projection of the saved setup and health state for the Setup page, Health, `doctor` and
`setup check`. They all show the reasons written here, so the browser and the command line never disagree.

    read(cfg, now, health, build) -> {v, checked_at, version, ready, summary, next, task, after, capabilities, pr_rule,
                                      export}

Reading only: local files that are there already. It starts no process, asks no provider, queues no job, writes nothing
(not even a log line) and keeps no decision between two calls, so a changed account or folder counts from the next read
on. The checks that start a program (git, Claude Code, the scheduler) stay in doctor.run.

A capability is {id, label, group: core | optional, state, code, reason, effect, at, repair}. `state` is one of
  available   it works, or there is proof that it worked when it was last used
  unknown     switched on or expected, and nothing recorded shows whether it works
  disabled    switched off, or not set up; nothing is broken
  blocked     it should work and something recorded says that it doesn't
Only core rows can stand in the way of local work. `code` is a key of CODES. `export` is the text for a bug report:
codes, versions and times only, never a reason, a name, a ticket or a path.
"""
import datetime as _dt
import os
import re
import sys

from . import __version__, common, plugin

V = 1
STATES = ("available", "unknown", "disabled", "blocked")
SETUP_RUN_S = 600        # a setup that has not ended after this was stopped
EVENTS_S = 24 * 3600     # recording counts as working while an event is newer than this
TICK_S = 3600            # a background run (every five minutes) this old is late
JIRA_OLD_S = 24 * 3600   # an older answer from Jira says nothing about the connection now
LOCAL_LOOK = 50          # newest ticket records looked at for a task of your own
SETUP_STEPS = ("pointer", "layout", "config", "migrate", "pr-policy", "runtime", "task", "shortcut", "skill", "claude_md")

# The repairs, each something that exists already. kind: claude (a command for Claude Code) | link (a dashboard page).
_SETUP = {"kind": "claude", "run": "/cg:setup", "href": "", "label": "Run setup again"}
_FIRST = dict(_SETUP, label="Set up Chitragupta")
_REPOS = dict(_SETUP, label="Choose repositories")
_PLUGIN = {"kind": "claude", "run": "/plugin", "href": "", "label": "Enable the cg plugin"}
_DOCTOR = {"kind": "claude", "run": "/cg:doctor", "href": "", "label": "Show what is wrong"}
_RESUME = {"kind": "claude", "run": "/cg:pause resume", "href": "", "label": "Resume recording"}
_CONNECT = {"kind": "link", "run": "", "href": "#/settings?group=connections", "label": "Open Connections"}
_BUDGET = {"kind": "link", "run": "", "href": "#/settings?group=models", "label": "Open Models & budget"}
_IDENTITY = {"kind": "link", "run": "", "href": "#/profile?section=identity", "label": "Confirm who you are"}
_COMPANION = {"kind": "link", "run": "", "href": "#/companion", "label": "Open the Companion page"}

_BACK = "New sessions are still recorded. They become notes, tickets and a worklog draft once background runs work again."
_COPY = "Recording goes on. Background runs and this dashboard may use other code than your plugin."
_LIST = "Your assigned tickets are not listed."
_DRAFT = "The worklog is still drafted for you to copy."
_MANUAL = "You can still write and review a plan yourself."
_NOREPO = "Sessions are recorded anyway. Commits, branches and pull requests are not read."

# code: (state, what it means for you, repair)
CODES = {
    "setup_done": ("available", "", None),
    "not_set_up": ("blocked", "Nothing is recorded yet.", _FIRST),
    "config_unreadable": ("blocked", "Your saved notes are unchanged, but your settings can't be read. Earlier copies are in "
                                     ".worklog/backups in your data home.", _DOCTOR),
    "setup_running": ("unknown", "Wait for it to end. If you stopped it, run it again. What you chose earlier is kept.", _SETUP),
    "setup_unfinished": ("blocked", "Parts of the installation may be missing. Your records and what you chose earlier are "
                                    "kept.", _SETUP),
    "setup_failed": ("blocked", "The other parts are in place. Your records and what you chose earlier are kept.", _SETUP),
    "read_ok": ("available", "", None),
    "capture_ok": ("available", "", None),
    "capture_idle": ("available", "", None),
    "capture_waiting": ("unknown", "", None),
    "capture_paused": ("disabled", "New sessions are not recorded until you resume. What is saved stays readable.", _RESUME),
    "capture_stopped": ("blocked", "New work is not recorded. What is saved stays readable.", _PLUGIN),
    "tick_ok": ("available", "", None),
    "tick_waiting": ("unknown", "", None),
    "tick_declined": ("disabled", _BACK, _SETUP),
    "tick_never": ("blocked", _BACK, _SETUP),
    "tick_late": ("blocked", _BACK, _SETUP),
    "tick_failing": ("blocked", _BACK, _DOCTOR),
    "runtime_ok": ("available", "", None),
    "runtime_newer": ("available", "", None),
    "runtime_missing": ("blocked", "Background runs have nothing to start. Recording goes on.", _SETUP),
    "runtime_older": ("blocked", _COPY, _SETUP),
    "runtime_mismatch": ("blocked", _COPY, _SETUP),
    "runtime_conflict": ("blocked", _COPY, _SETUP),
    "runtime_interrupted": ("blocked", _COPY, _SETUP),
    "runtime_unreadable": ("blocked", _COPY, _SETUP),
    "repos_ok": ("available", "", None),
    "repos_none": ("disabled", _NOREPO, _REPOS),
    "repos_missing": ("blocked", _NOREPO, _REPOS),
    "identity_ok": ("available", "", None),
    "identity_none": ("disabled", "Your commits are not counted as yours yet.", _IDENTITY),
    "jira_read": ("available", "", None),
    "jira_budget": ("available", "", None),
    "jira_off": ("disabled", _LIST + " Everything recorded on this machine works without them.", _CONNECT),
    "jira_paused": ("disabled", "The saved list stays as it is until you resume recording.", _RESUME),
    "jira_account": ("blocked", _LIST, _IDENTITY),
    "jira_setup": ("blocked", _LIST, _CONNECT),
    "jira_unproven": ("unknown", "Your assigned tickets appear after the first check that works.", None),
    "jira_old": ("unknown", "You can still use the saved list.", None),
    "jira_failing": ("blocked", "You can still use saved tickets and work locally.", _CONNECT),
    "planning_on": ("available", "", None),
    "planning_off": ("disabled", _MANUAL, _BUDGET),
    "planning_cap": ("blocked", _MANUAL, _BUDGET),
    "posting_on": ("available", "", None),
    "posting_off": ("disabled", _DRAFT, None),
    "posting_unproven": ("unknown", _DRAFT, None),
    "posting_blocked": ("blocked", _DRAFT, _CONNECT),
    "pane_unseen": ("unknown", "If the pane doesn't load, the Companion page in this dashboard shows the same tasks.",
                    _COMPANION),
    "unreadable": ("unknown", "The other rows don't depend on it.", _DOCTOR),
}
LABELS = {"setup": "Setup", "read": "Reading saved work", "capture": "Recording your sessions", "background": "Background runs",
          "runtime": "Installed copy", "repos": "Repositories", "identity": "Your commits", "jira": "Assigned Jira tickets",
          "planning": "Plans written by a model", "posting": "Adding worklogs to Jira", "pane": "Pane in Claude Code"}
CORE = ("setup", "read", "capture", "background", "runtime")
NEXT = ("repair", "task", "first_capture", "processing", "review")


# --------------------------------------------------------------------------- times and words

def _ts(value):
    return common.parse_ts(value) if isinstance(value, str) else None


def _iso(moment):
    return moment.isoformat(timespec="seconds") if moment else None


def _from_epoch(seconds):
    return _dt.datetime.fromtimestamp(seconds).astimezone() if seconds else None


def ago(moment, now):
    """'5 minutes ago (24 Dec 09:00)': the age, with the time it is counted from."""
    if not moment:
        return "at an unknown time"
    s = max(0, (now - moment).total_seconds())
    n, unit = (int(s // 60), "minute") if s < 3600 else (int(s // 3600), "hour") if s < 172800 else (int(s // 86400), "day")
    age = "just now" if n == 0 else "%d %s%s ago" % (n, unit, "" if n == 1 else "s")
    at = moment.astimezone(now.tzinfo)
    return "%s (%d %s%s)" % (age, at.day, at.strftime("%b %H:%M"), "" if at.year == now.year else at.strftime(" %Y"))


def _cap(cid, code, reason, at=None):
    state, effect, repair = CODES[code]
    return {"id": cid, "label": LABELS[cid], "group": "core" if cid in CORE else "optional", "state": state, "code": code,
            "reason": reason, "effect": effect, "at": _iso(at), "repair": dict(repair) if repair else None}


# --------------------------------------------------------------------------- core

def setup_path():
    return common.wl("cache", "setup-state.json")


def setup_state():
    """What the last `setup apply` left (setup.py writes it): {state: running | done | failed | stopped, at, version,
    task: registered | declined | failed, failed: [steps]}, or {} (an older version, or never)."""
    rec = common.read_json(setup_path(), {})
    return rec if isinstance(rec, dict) and rec.get("state") in ("running", "done", "failed", "stopped") else {}


def task_declined():
    """You told setup not to register the background job, and no later setup has registered it."""
    return setup_state().get("task") == "declined"


def _setup(now, config_error):
    if not plugin.is_set_up():
        return _cap("setup", "not_set_up", "Chitragupta is not set up on this machine yet.")
    if config_error:
        return _cap("setup", "config_unreadable", "The settings file config.json can't be read.")
    rec = setup_state()
    at = _ts(rec.get("at"))
    if rec.get("state") == "running" and at and 0 <= (now - at).total_seconds() < SETUP_RUN_S:
        return _cap("setup", "setup_running", "Setup started %s and has not ended." % ago(at, now), at)
    if rec.get("state") in ("running", "stopped"):
        return _cap("setup", "setup_unfinished", "The last setup was stopped before it ended, %s." % ago(at, now), at)
    if rec.get("state") == "failed":
        steps = [s for s in SETUP_STEPS if s in (rec.get("failed") or [])]
        return _cap("setup", "setup_failed", "The last setup could not finish this part: %s." % (", ".join(steps) or "unknown"), at)
    return _cap("setup", "setup_done", "Setup is complete.", at)


def _reading(setup):
    if setup["code"] in ("not_set_up", "config_unreadable"):
        return _cap("read", setup["code"], setup["reason"])
    return _cap("read", "read_ok", "Your notes, tickets and worklogs are files on this machine. Reading them needs no connection.")


_SESSIONS = {"root": None, "at": 0.0, "value": 0.0}


def _last_session():
    """When a Claude Code session last wrote its transcript (epoch seconds, 0 without one). Looking through that folder
    can be slow, so the answer (a time, nothing of the session) is kept for a minute."""
    import time
    from . import doctor
    root = os.path.join(plugin.claude_dir(), "projects")
    if _SESSIONS["root"] != root or time.monotonic() - _SESSIONS["at"] > 60:
        _SESSIONS.update(root=root, at=time.monotonic(), value=doctor.newest_mtime(root, depth=2))
    return _SESSIONS["value"]


def capture_state(health=None, now=None):
    """(code, last event, last session): what the recorded events say about the hooks. Without any event, a session that
    ended before setup, or the one setup ran in, is no sign of a fault."""
    from . import doctor, ticklog
    now = now or common.now()
    hook = _ts((health or {}).get("last_hook_event"))
    raw = max(ticklog.last_event_time(), hook.timestamp() if hook else 0.0)
    if os.path.exists(common.wl("PAUSED")):
        return "capture_paused", _from_epoch(raw), None
    t = now.timestamp()
    if raw and t - raw < EVENTS_S:
        return "capture_ok", _from_epoch(raw), None
    seen = _last_session()
    if not seen or t - seen > EVENTS_S or (raw and seen <= raw) or \
            (not raw and seen < doctor._set_up_at() + doctor.NEW_SETUP_GRACE):
        return "capture_idle" if raw else "capture_waiting", _from_epoch(raw), _from_epoch(seen)
    return "capture_stopped", _from_epoch(raw), _from_epoch(seen)


def _capture(health, now):
    code, last, session = capture_state(health, now)
    text = {
        "capture_paused": "Recording is paused.",
        "capture_ok": "The last event was recorded %s." % ago(last, now),
        "capture_idle": "The last event was recorded %s. No Claude Code session has run since." % ago(last, now),
        "capture_waiting": "No Claude Code session has been recorded yet.",
        "capture_stopped": "A Claude Code session ran %s, but %s." % (
            ago(session, now), "the last recorded event is from %s" % ago(last, now) if last else "nothing was recorded")}
    return _cap("capture", code, text[code], last)


def _background(health, now):
    from . import doctor, ticklog
    ok, tried = _ts(health.get("last_tick_ok")), _ts(health.get("last_tick"))
    if ok and (now - ok).total_seconds() <= TICK_S and not ticklog.stale_warning(health, now):
        return _cap("background", "tick_ok", "The last run worked %s. The next one normally comes within five minutes."
                    % ago(ok, now), ok)
    if tried and (not ok or tried > ok) and (now - tried).total_seconds() <= TICK_S:
        return _cap("background", "tick_failing", "Runs start, but %s." % (
            "the last one that worked was %s" % ago(ok, now) if ok else "none has worked yet"), ok or tried)
    if task_declined():
        return _cap("background", "tick_declined", "You chose not to register the background job.%s" % (
            " The last run was %s." % ago(ok, now) if ok else ""), ok)
    if ok:
        return _cap("background", "tick_late", "The last run worked %s. When this computer was asleep or off, the next one "
                                               "normally comes within five minutes." % ago(ok, now), ok)
    if now.timestamp() - doctor._set_up_at() < doctor.NEW_SETUP_GRACE:
        return _cap("background", "tick_waiting", "The first run is due within five minutes of setup.")
    return _cap("background", "tick_never", "No background run has been recorded since setup.")


RUNTIME = {"installed": "runtime_ok", "verified": "runtime_ok", "newer": "runtime_newer", "missing": "runtime_missing",
           "older": "runtime_older", "mismatch": "runtime_mismatch", "conflict": "runtime_conflict",
           "interrupted": "runtime_interrupted", "unavailable": "runtime_unreadable"}


def runtime_state(build=None):
    """(state as in runtime.status, installed version, installed build) from the install metadata, without hashing the
    installed files as doctor does. `build` is the build of the code that is running (the dashboard works it out when
    it starts)."""
    from . import runtime
    try:
        cur = runtime.current_version()
        if os.path.exists(runtime._pending()):
            return "interrupted", cur, None
        if not cur:
            return "missing", None, None
        meta, target = runtime._metadata(cur)
        have = str(meta.get("build_id") or "")[:16] or None
        if runtime.newer(cur, __version__):
            return "newer", cur, have
        if cur != __version__:
            return "older", cur, have
        if not os.path.isfile(runtime.launcher_path()) or \
                not os.path.isfile(os.path.join(target, "chitragupta", "__init__.py")) or \
                meta and not os.path.isfile(os.path.join(target, "in-use")):
            return "mismatch", cur, have
        if build and have and build != have:
            own = runtime._installed(common.PACKAGE_DIR)
            return "conflict" if not own and meta["source"] != runtime._source_id(common.PACKAGE_DIR) else "mismatch", cur, have
        return "installed", cur, have
    except (OSError, RuntimeError, ValueError):
        return "unavailable", None, None


def _version(value):
    return value if isinstance(value, str) and re.fullmatch(r"\d{1,4}(\.\d{1,4}){1,3}", value) else None


def _runtime(state, cur):
    text = {
        "installed": "The installed copy has the version of the code that is running.",
        "verified": "The installed copy matches the plugin.",
        "newer": "The installed copy (%s) is newer than the code that is running (%s)." % (_version(cur) or "?", __version__),
        "missing": "The copy that background runs start from is not installed.",
        "older": "The installed copy is version %s. The code that is running is %s." % (_version(cur) or "unknown", __version__),
        "mismatch": "The installed copy has the same version but other files than the code that is running.",
        "conflict": "The installed copy came from another folder than the plugin that is running.",
        "interrupted": "An update of the installed copy was stopped before it ended.",
        "unavailable": "The installed copy can't be compared with the plugin."}
    return _cap("runtime", RUNTIME[state], text[state])


# --------------------------------------------------------------------------- optional parts

def _repos(cfg):
    listed = [r for r in cfg.get("watched_repos") or [] if isinstance(r, str) and r.strip()]
    there = [r for r in listed if os.path.isdir(r)]
    if not listed:
        return _cap("repos", "repos_none", "No repository is chosen.")
    return _cap("repos", "repos_ok" if there else "repos_missing", "%d of %d chosen %s found on this machine." % (
        len(there), len(listed), "repository" if len(listed) == 1 else "repositories"))


def _identity(prof):
    if prof["aliases"]:
        return _cap("identity", "identity_ok", "You confirmed the address you commit with.")
    return _cap("identity", "identity_none", "You have not confirmed the address you commit with.")


def _jira(cfg, now, view):
    """From Home's saved list only: a configured server or a stored sign-in is no proof that Jira answers."""
    from . import configstore, mcpjobs, profile
    at = _ts(view["checked_at"])
    if view["state"] == "setup":
        if not mcpjobs.enabled(cfg, "jira") or not configstore.on(cfg, "mcp.jira.cards") or \
                not configstore.on(cfg, "dashboard.preview_buttons"):
            return _cap("jira", "jira_off", "Reading your Jira tickets is switched off.")
        return _cap("jira", "jira_setup" if profile.Policy(cfg).jira_ids() else "jira_account", view["message"])
    seen = "Jira last answered %s." % ago(at, now) if at else "Jira has not answered yet."
    if view["reason"] in ("failed", "offline"):
        return _cap("jira", "jira_failing", "The last try to reach Jira failed. " + seen, at)
    if view["reason"] == "paused":
        return _cap("jira", "jira_paused", "Checks wait while recording is paused. " + seen, at)
    if not at:
        return _cap("jira", "jira_unproven", "Jira is switched on, but no check has worked yet. Being signed in does not show "
                                             "that it answers.")
    if (now - at).total_seconds() > JIRA_OLD_S:
        return _cap("jira", "jira_old", seen + " Whether it answers now is not known.", at)
    if view["state"] == "budget":
        return _cap("jira", "jira_budget", seen + " The rest of today's reads are kept for your worklog.", at)
    return _cap("jira", "jira_read", seen, at)


def _planning(cfg):
    from . import configstore, modelbudget
    if modelbudget.call_ceiling(cfg, "companion_plan")[0] is not None:
        return _cap("planning", "planning_on", "Switched on with a ceiling per call. A call starts only when you press its "
                                               "button.")
    if configstore.get(cfg, "budget.companion_call_usd") in (None, "", 0):
        return _cap("planning", "planning_off", "Switched off: no ceiling per call is set.")
    return _cap("planning", "planning_cap", "The ceiling per call does not fit in the daily cap.")


def _posting(cfg, jira):
    from . import configstore, mcpjobs
    if configstore.get(cfg, "mcp.jira.worklog_post") is not True:
        return _cap("posting", "posting_off", "Switched off. Only /cg:setup can switch it on.")
    if not mcpjobs.enabled(cfg, "jira"):
        return _cap("posting", "posting_blocked", "Switched on, but Jira is switched off.")
    if jira["state"] != "available":
        return _cap("posting", "posting_unproven", "Switched on, but it is not known whether Jira answers now.")
    if configstore.get(cfg, "dashboard.jira_worklog_post") is True:
        return _cap("posting", "posting_on", "Confirm one entry in Worklog or type the reviewed draft command.")
    return _cap("posting", "posting_on", "Switched on. Each time, you type the command for the draft you reviewed.")


# --------------------------------------------------------------------------- the saved task

def _link(key):
    return "#/tickets/%s?tab=plan" % key


def _dict(value):
    return value if isinstance(value, dict) else {}


def _own_task(cfg, pol, read):
    """The ticket you worked on last, among the newest records, that your profile shows as yours now. A record whose
    assignee was read for another account is left out: it belongs to the account that is gone."""
    from . import profile, store
    folder, found = common.hp("data", "tickets"), []
    try:
        with os.scandir(folder) as it:
            files = [(e.stat().st_mtime, e.name) for e in it
                     if e.name.endswith(".json") and store.TICKET_RX.fullmatch(e.name[:-5])]
    except OSError:
        return None
    done = {s.lower() for s in profile.progress_settings(cfg)["done_statuses"]}
    for _, name in sorted(files, reverse=True)[:LOCAL_LOOK]:
        key, tk = name[:-5], read(os.path.join(folder, name), {})
        if not isinstance(tk, dict) or store.jira_status(tk).lower() in done:
            continue
        own = _dict(tk.get("ownership"))
        if own.get("account") and not pol.bound(own["account"], own.get("state")):
            continue
        sc = pol.ticket_scope(key, tk)
        if sc["visible"] and sc["state"] not in ("reassigned", "other", "outside"):
            found.append((str(tk.get("last") or ""), key, tk))
    if not found:
        return None
    last, key, tk = max(found, key=lambda x: x[:2])
    try:
        day = _dt.date.fromisoformat(last)
        when = "%d %s" % (day.day, day.strftime("%b %Y"))
    except ValueError:
        when = ""
    return {"key": key, "title": store.display_title(tk), "status": store.jira_status(tk), "source": "local", "at": last or None,
            "text": "You last worked on it on %s." % when if when else "It is recorded on this machine.",
            "note": "", "href": _link(key), "label": "Continue " + key, "more": len(found) - 1}


def _task(cfg, now, view, read):
    """The one saved task to go on with: a ticket of Home's saved list that is in your planner too, else the ticket you
    worked on last, else a listed ticket that is not in the planner. None without one; nothing is made up."""
    from . import profile, store
    rows = view["current"]
    linked = [r for r in rows if r["linked"]]
    if not linked:
        own = _own_task(cfg, profile.Policy(cfg), read)
        if own or not rows:
            return own
    if linked:
        last = {r["key"]: str(_dict(read(store.ticket_path(r["key"]), {})).get("last") or "") for r in linked}
        row = max(linked, key=lambda r: last[r["key"]])  # the first of the list among equals
    else:
        row = rows[0]
    at = _ts(row["seen_at"])
    out = {"key": row["key"], "title": row["title"], "status": row["status"], "source": "jira", "at": _iso(at),
           "text": "%s in Jira, as read %s." % (row["status"], ago(at, now)), "note": "", "more": len(rows) - 1,
           "href": _link(row["key"]), "label": "Continue " + row["key"]}
    if view["reason"] in ("failed", "offline"):
        out["note"] = "Jira can't be reached now, so this may have changed. You can go on working with what is saved."
    elif view["state"] not in ("fresh", "partial"):
        out["note"] = "This may have changed since then."
    if not linked:
        out.update(href="#/today", label="Open Today")
        out["note"] = (out["note"] + " It is not in your planner yet. On Today, Active tickets lists it%s." % (
            " with Add to planner" if row["add"] == "offer" else "")).strip()
    return out


# --------------------------------------------------------------------------- the next step

def _step(code, title, reason, repair=None, guide=(), **more):
    r = repair or {}
    return dict({"code": code, "title": title, "reason": reason, "run": r.get("run", ""), "href": r.get("href", ""),
                 "label": r.get("label", ""), "guide": list(guide), "effect": "", "ticket": None,
                 "where": "claude" if r.get("run") else ""}, **more)


def _repair(cap):
    return _step("repair", cap["repair"]["label"], cap["reason"], cap["repair"], effect=cap["effect"], capability=cap["id"])


def _next(caps, task):
    """One step: first what keeps new work from being recorded, then your task, then the rest."""
    by = {c["id"]: c for c in caps}
    for cid in ("setup", "read", "capture"):
        if by[cid]["state"] == "blocked":
            return _repair(by[cid])
    if task:
        return _step("task", task["label"], task["text"], task, effect=task["note"], ticket=task["key"])
    if by["setup"]["code"] == "setup_running":
        return _repair(by["setup"])
    if by["capture"]["code"] == "capture_paused":
        return _repair(by["capture"])
    for cid in ("runtime", "background"):
        if by[cid]["state"] == "blocked":
            return _repair(by[cid])
    if by["capture"]["code"] == "capture_waiting":
        return _step("first_capture", "Record your first session", "Nothing is recorded yet, so there is no task to show.",
                     guide=("Open a terminal in a repository you work on.", "Start Claude Code there and work as usual.",
                            "Come back here. The session appears after the next background run."),
                     run="claude", where="terminal", label="Start Claude Code")
    if by["repos"]["repair"]:
        return _repair(by["repos"])
    if by["background"]["state"] == "unknown":
        return _step("processing", "Your session is recorded", "The first background run turns it into notes and tickets. "
                     + by["background"]["reason"], {"href": "#/worklog", "label": "Open the worklog"})
    if by["identity"]["repair"]:
        return _repair(by["identity"])
    return _step("review", "Look at what is recorded", "No unfinished ticket of yours is saved. Name a ticket in a session or "
                 "in a branch and it appears here.", {"href": "#/worklog", "label": "Open the worklog"})


def _after(caps, view):
    """What the next background run brings, or "" when none is to be expected."""
    by = {c["id"]: c for c in caps}
    if by["read"]["state"] != "available" or by["capture"]["state"] == "blocked":
        return ""
    if by["background"]["state"] in ("disabled", "blocked"):
        return ""
    out = "The next background run turns recorded sessions into notes, tickets and your worklog draft."
    if view["state"] == "setup" or by["jira"]["state"] == "disabled":
        return out
    due = _ts(view["next_due_at"])
    return out + (" Jira is asked for your tickets again after %s." % due.strftime("%H:%M") if due else
                  " It also asks Jira for your tickets.")


def _summary(caps):
    by = {c["id"]: c for c in caps}
    if by["read"]["state"] != "available":
        return "Set up Chitragupta first." if by["read"]["code"] == "not_set_up" else "Your settings need a repair first."
    if by["capture"]["state"] == "blocked":
        return "You can read your saved work. New work is not being recorded."
    if by["capture"]["state"] == "disabled":
        return "You can read your saved work. Recording is paused."
    n = len([c for c in caps if c["group"] == "core" and c["state"] == "blocked"])
    if n:
        return "You can work now. %s a repair." % ("One part needs" if n == 1 else "%d parts need" % n)
    return "You can work now." if by["capture"]["state"] == "available" else "Ready. Nothing is recorded yet."


# --------------------------------------------------------------------------- the diagnostic text

def _utc(value):
    at = _ts(value)
    return at.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if at else "-"


def export_text(r, installed=None, build=None):
    """What you may paste into a bug report. Built from allowlisted fields only: known codes, version numbers, a build id
    and times. A value of any other form is written as "-"."""
    from . import scheduler, worklogpolicy
    build = build if isinstance(build, str) and re.fullmatch(r"[0-9a-f]{16}", build) else "-"
    lines = ["chitragupta-diagnostic %d" % V, "made %s" % _utc(r["checked_at"]), "package %s" % __version__,
             "installed %s build %s" % (_version(installed) or "-", build),
             "python %d.%d system %s" % (sys.version_info[0], sys.version_info[1], scheduler.system())]
    for c in r["capabilities"]:
        if c["id"] in LABELS and c["code"] in CODES:
            lines.append("%s %s %s %s" % (c["id"], CODES[c["code"]][0], c["code"], _utc(c["at"])))
    source = (r["task"] or {}).get("source")
    lines.append("task %s" % (source if source in ("jira", "local") else "none"))
    lines.append("next %s" % (r["next"]["code"] if r["next"]["code"] in NEXT else "-"))
    lines.append("pr_rule %s" % (r["pr_rule"]["value"] if r["pr_rule"]["value"] in worklogpolicy.POLICIES else "blocked"))
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- everything

def _safely(cid, make):
    try:
        return make()
    except Exception:  # noqa: BLE001 - one damaged record is one unknown row, never a missing page
        return _cap(cid, "unreadable", "What is saved about this can't be read.")


_NO_VIEW = {"state": "setup", "reason": "setup", "message": "", "current": [], "checked_at": None, "next_due_at": None}


def read(cfg=None, now=None, health=None, build=None, runtime=None, reader=common.read_json):
    """The projection described above. `build`: the build id of the code that runs. `runtime`: a full runtime.status()
    when the caller has one (doctor), instead of the comparison by metadata. `reader`: the dashboard's cached reader."""
    from . import assignment_sync, configstore, profile, worklogpolicy
    now = now or common.now()
    err = configstore.read_raw()[1]
    cfg = cfg if cfg is not None else common.load_config()
    health = _dict(health if health is not None else reader(common.wl("health.json"), {}))
    setup = _setup(now, err)
    usable, view, damaged = setup["code"] not in ("not_set_up", "config_unreadable"), _NO_VIEW, False
    if usable:
        try:
            view = assignment_sync.view(cfg, now, health, read=reader)
        except Exception:  # noqa: BLE001
            damaged = True
    state, cur, have = (runtime["state"], runtime["current"], runtime["build_id"]) if runtime else runtime_state(build)
    jira = _cap("jira", "unreadable", "What is saved about this can't be read.") if damaged else \
        _safely("jira", lambda: _jira(cfg, now, view))
    caps = [setup, _reading(setup), _safely("capture", lambda: _capture(health, now)),
            _safely("background", lambda: _background(health, now)), _runtime(state, cur),
            _safely("repos", lambda: _repos(cfg)), _safely("identity", lambda: _identity(profile.load(cfg))), jira,
            _safely("planning", lambda: _planning(cfg)), _safely("posting", lambda: _posting(cfg, jira)),
            _cap("pane", "pane_unseen", "The optional pane inside Claude Code can't be seen from here.")]
    task = None
    if usable:
        try:
            task = _task(cfg, now, view, reader)
        except Exception:  # noqa: BLE001 - no task is better than a wrong one
            pass
    out = {"v": V, "checked_at": _iso(now), "version": __version__,
           "ready": all(c["state"] != "blocked" for c in caps if c["id"] in ("setup", "read", "capture")),
           "summary": _summary(caps), "next": _next(caps, task), "task": task, "after": _after(caps, view),
           "capabilities": caps, "pr_rule": {"value": worklogpolicy.effective(cfg)["value"], "text": worklogpolicy.describe(cfg)}}
    out["export"] = export_text(out, cur, have)
    return out


def text(r):
    """The same for the command line."""
    n, t = r["next"], r["task"]
    out = ["What you can do now: " + r["summary"], "Next: %s. %s" % (n["title"], n["reason"])]
    if n["effect"]:
        out.append("  " + n["effect"])
    out += ["  %d. %s" % (i + 1, g) for i, g in enumerate(n["guide"])]
    if n["run"]:
        out.append("  In %s: %s" % ("a terminal" if n["where"] == "terminal" else "Claude Code", n["run"]))
    elif n["href"]:
        out.append("  Dashboard page: " + n["href"])
    if t:
        out.append("Saved task: %s%s%s" % (t["key"], ", " + t["title"] if t["title"] else "",
                                           "" if n["code"] == "task" else ". " + " ".join(x for x in (t["text"], t["note"]) if x)))
        if n["code"] != "task":
            out.append("  Dashboard page: " + t["href"])
    if r["after"]:
        out.append(r["after"])
    for group, head in (("core", "On this machine:"), ("optional", "Optional (local work does not need these):")):
        out.append(head)
        for c in r["capabilities"]:
            if c["group"] == group:
                out.append("  [%-9s] %s: %s" % (c["state"], c["label"], c["reason"]))
                if c["repair"] and c["state"] != "available":
                    out.append("              %s: %s" % (c["repair"]["label"], c["repair"]["run"] or c["repair"]["href"]))
    out.append("Pull request rule for Jira time: " + r["pr_rule"]["text"])
    return "\n".join(out)
