"""Diagnose a Chitragupta install. Never repairs anything; each failing row names the fix.

    python -m chitragupta doctor [--json] [--fast]

Ends with what you can do now, from readiness.py (the Setup page shows the same). Rows are {name, ok, detail}; exit 1
when any row fails. --fast uses the cached MCP status instead of running
`claude mcp list`. Slack, Jira and the database MCP are optional: "missing" is reported but is not a failure;
a configured server that is signed out or unreachable is (the row keeps the check's error text, and what the last
background job saw).
"""
import json
import os
import sys
import time

from . import common
from . import plugin

HOOK_WINDOW = 24 * 3600
TICK_MAX_AGE = 3600
NEW_SETUP_GRACE = 15 * 60
ERROR_WINDOW = 24 * 3600


def _row(name, ok, detail):
    return {"name": name, "ok": bool(ok), "detail": detail}


def _age(ts):
    d = common.parse_ts(ts) if isinstance(ts, str) else ts
    if not d:
        return None
    return (common.now() - d).total_seconds()


def _fmt_age(sec):
    if sec is None:
        return "never"
    if sec < 90:
        return "%ds ago" % sec
    if sec < 5400:
        return "%dm ago" % (sec // 60)
    if sec < 172800:
        return "%.1fh ago" % (sec / 3600)
    return "%dd ago" % (sec // 86400)


def newest_mtime(root, depth=2, suffix=".jsonl"):
    best = 0.0
    if not os.path.isdir(root):
        return 0.0
    base = root.rstrip("\\/").count(os.sep)
    for dp, dns, fns in os.walk(root):
        if dp.count(os.sep) - base >= depth:
            dns[:] = []
        for fn in fns:
            if fn.endswith(suffix):
                try:
                    best = max(best, os.path.getmtime(os.path.join(dp, fn)))
                except OSError:
                    pass
    return best


def _set_up_at():
    """When this home got its configuration (epoch seconds), or 0."""
    try:
        return os.path.getctime(common.wl("config.json"))
    except OSError:
        return 0.0


def _new_setup():
    return time.time() - _set_up_at() < NEW_SETUP_GRACE


def hooks_row():
    """Raw events in the last 24 h, unless Claude Code itself wasn't used in that time."""
    last_raw = newest_mtime(common.wl("raw"), depth=3)
    now = time.time()
    if last_raw and now - last_raw < HOOK_WINDOW:
        return _row("hooks", True, "last event %s" % _fmt_age(now - last_raw))
    last_session = newest_mtime(os.path.join(plugin.claude_dir(), "projects"), depth=2)
    if not last_session or now - last_session > HOOK_WINDOW or (last_raw and last_session <= last_raw) or \
            (not last_raw and last_session < _set_up_at() + NEW_SETUP_GRACE):  # it ran before setup, or setup ran in it
        return _row("hooks", True, "no Claude Code sessions to capture in the last 24 h" if last_raw else
                    "no events yet: they appear after the next Claude Code session")
    return _row("hooks", False, "Claude Code sessions ran %s but no hook event since %s: is the plugin enabled "
                "(/plugin) and set up? (sessions in excluded or .worklog-ignore folders are never captured)"
                % (_fmt_age(now - last_session), _fmt_age(now - last_raw) if last_raw else "setup"))


def _busy_note():
    """'; N run(s) skipped in the last hour (agent busy)' from the run records, else ''."""
    from . import ticklog
    now = common.now()
    n = sum(1 for r in ticklog.recent() if r.get("outcome") == "skipped-busy" and
            (now - (common.parse_ts(r.get("at")) or now)).total_seconds() < 3600)
    return "; %d run(s) skipped in the last hour (agent busy)" % n if n else ""


def tick_row(health, task_expected=True):
    from . import ticklog
    a = _age(health.get("last_tick_ok"))
    stale = ticklog.stale_warning(health)
    if stale:
        return _row("last tick", False, stale.split(": ", 1)[-1] + " (see the task row; `setup apply` re-registers it)")
    if a is not None and a <= TICK_MAX_AGE:
        return _row("last tick", True, _fmt_age(a) + _busy_note())
    if a is None and (_new_setup() or not task_expected):
        return _row("last tick", True, "no background run yet (the task runs every 5 minutes)"
                    if task_expected else "no background run yet (no task registered)")
    last_any = _age(health.get("last_tick"))
    detail = "last successful background run %s" % _fmt_age(a)
    if last_any is not None and (a is None or last_any < a):
        detail += "; last attempt %s (%s)" % (_fmt_age(last_any), (health.get("last_error") or "")[:160])
    return _row("last tick", False, detail + " (see the task row; `setup apply` re-registers it)")


def push_row(cfg, health):
    if not (cfg.get("github_remote") or "").strip():
        return _row("last push", True, "no GitHub remote configured (local only)")
    if health.get("privacy") == "public":
        return _row("last push", False, "the GitHub repo is public, so pushes are blocked")
    if health.get("privacy") == "unknown":
        from . import gitsync
        return _row("last push", False, gitsync.privacy_warning(health))
    pf = health.get("push_failing_since")
    if pf:
        return _row("last push", False, "pushes failing since %s" % pf)
    a = _age(health.get("last_push"))
    return _row("last push", True, _fmt_age(a) if a is not None else "nothing pushed yet")


def model_row(health, cfg):
    """Today's model spend against budget.model_daily_usd (over it: supersession and briefs wait for tomorrow)."""
    from . import modelbudget
    m = modelbudget.summary(health or {}, cfg)
    detail = "today $%.2f of $%.2f cap, %d call(s), %d tokens in, %d out" % (m["usd"], m["cap"], m["calls"], m["in"], m["out"])
    if m["over"]:
        detail += "; cap reached: supersession and briefs wait until tomorrow (extraction continues)"
    return _row("model spend", not m["over"], detail)


def gemini_row(cfg):
    """Gemini reviews (optional, advisory): off is fine; switched on but unable to run is reported, never probed."""
    from . import configstore, geminireview
    if configstore.get(cfg or {}, "gemini.call_usd") in (None, "", 0):
        return _row("Gemini review", True, "off (set gemini.call_usd in Models & budget to enable it)")
    why = geminireview.unavailable(cfg)
    return _row("Gemini review", not why, why or "ready: runs only when you request a review on the Companion page")


def profile_row(cfg):
    """The developer profile per provider. Nothing confirmed yet isn't a fault (that provider's work just isn't counted
    as yours); a time zone this machine can't resolve is."""
    from . import profile
    try:
        st = profile.status(cfg)
    except Exception as e:  # noqa: BLE001 - a broken profile is one row, never the whole doctor
        return _row("profile", False, "can't read the profile: %s" % str(e)[:200])
    bits = ["commits %s" % st["git"]["state"], "Jira %s" % st["jira"]["state"]] + \
        ["%s %s" % (h["instance"], h["state"]) for h in st["hosts"]]
    detail = ", ".join(bits)
    if st["timezone"]["state"] == "error":
        return _row("profile", False, "%s; %s" % (detail, st["timezone"]["why"]))
    if any(x["state"] != "ok" for x in [st["git"], st["jira"]] + st["hosts"]):
        detail += " (confirm your identities on the dashboard's Profile page or with /cg:setup)"
    return _row("profile", True, detail)


def errors_row(health):
    issues = []
    le = health.get("last_error") or ""
    a = _age(le.split(" ", 1)[0]) if le else None
    if a is not None and a < ERROR_WINDOW:
        issues.append("agent: %s" % le[:200])
    for name, e in sorted((health.get("step_errors") or {}).items()):  # a tick step that failed in the last run
        if isinstance(e, dict):
            issues.append("%s step: %s (agent.log)" % (e.get("label") or name, str(e.get("error") or "failed")[:160]))
    jerr = ((health.get("mcp") or {}).get("job_errors") or {})
    for job, e in sorted(jerr.items() if isinstance(jerr, dict) else []):  # an MCP job's last failure (mcp.log)
        if isinstance(e, dict):
            issues.append("%s job: %s" % (job, str(e.get("error") or "failed")[:160]))
    if health.get("send_warning"):
        issues.append(str(health["send_warning"])[:200])
    for name in ("hook-errors", "maintenance"):
        p = common.wl("logs", name + ".log")
        try:
            if time.time() - os.path.getmtime(p) < ERROR_WINDOW:
                lines = [ln for ln in common.read_text(p).splitlines() if ln.strip()]
                last = lines[-1] if lines else ""
                if name == "hook-errors" or "failed" in last:
                    issues.append("%s: %s" % (name, last[:200]))
        except OSError:
            pass
    return _row("recent errors", not issues, "; ".join(issues) or "none in the last 24 h")


def slack_row(r, cfg):
    """Slack from the engine's own view (slack.state: ready | off | not_connected) plus the server's live status."""
    from . import slack
    state = slack.state(cfg)
    status = r.get("status") or "unknown"
    if state == "off":
        return _row("Slack", True, slack.OFF_NOTE)
    if status in ("signed out", "offline", "unreachable", "not listed"):
        return _row("Slack", False, "%s: %s%s (sign in once: `setup add-slack` prints the steps)" % (
            _word(status), r.get("detail"), _err(r)))
    if state == "not_connected":
        hint = "run `setup slack-user`" if status in ("connected", "configured") else "run `setup add-slack`"
        return _row("Slack", True, "%s (%s)" % (slack.NOT_CONNECTED_NOTE, hint))
    return _row("Slack", True, "%s: %s" % (status if status != "missing" else "ready", r.get("detail") or ""))


def _word(status):
    return "unreachable" if status == "offline" else status  # "offline": what older versions cached


def _err(r):
    """'; <the check's error text> (HH:MM)' for an unreachable / signed-out row, else ''."""
    if not r.get("error"):
        return ""
    at = common.parse_ts(r.get("error_at"))
    return "; %s%s" % (r["error"], " (%s)" % at.strftime("%H:%M") if at else "")


_FIX = {"signed out": " - sign in again with /mcp in Claude Code",
        "unreachable": " - is the server running and reachable? `claude mcp list` shows it"}


def _last_job(health, server, source=None):
    """'; last job HH:MM: <state> (<error>)' from health.json mcp.server_state, else ''. With `source` (the Jira
    source that resolves now), a failure recorded for another definition of that server is labelled as such."""
    m = (health or {}).get("mcp") or {}
    e = (m.get("server_state") or {}).get(server or "")
    if not isinstance(e, dict) or not e.get("state"):
        return ""
    at = common.parse_ts(e.get("at"))
    rec = (m.get("server_source") or {}).get(server or "") if isinstance(m.get("server_source"), dict) else None
    old = " (an earlier definition)" if source and rec and rec != source else ""
    return "; last job%s%s: %s%s" % (" " + at.strftime("%m-%d %H:%M") if at else "", old, e["state"],
                                     " (%s)" % e["error"][:160] if e.get("error") else "")


def mcp_rows(st, cfg=None, health=None):
    cfg = cfg if cfg is not None else common.load_config()
    if not st:
        return [_row(label, True, "not checked (run doctor without --fast)") for label in ("Slack", "Jira", "database MCP")]
    rows = [slack_row(st.get("slack") or {}, cfg)]
    for key, label in (("jira", "Jira"), ("database", "database MCP")):
        r = st.get(key) or {}
        status = _word(r.get("status") or "unknown")
        if status in ("connected", "configured"):
            ok = True
        elif status in ("missing", "unsupported"):
            ok = not (key == "database" and r.get("server"))  # a chosen database server that vanished is a failure
        elif key == "jira" and status in ("ambiguous", "scope"):
            ok = not r.get("enabled")  # the jobs are on but can't tell (or reach) which existing server to use
        else:
            ok = False  # signed out / unreachable / not listed
        detail = "%s: %s%s%s" % (status, r.get("detail") or "", _err(r), "" if ok else _FIX.get(status, ""))
        if r.get("enabled", True) and r.get("server"):
            detail += _last_job(health, r["server"], r.get("source") if key == "jira" else None)
        rows.append(_row(label, ok, detail))
    return rows


def run(probe=True, task_expected=None, mcp=None):
    from . import install, readiness, runtime, setup
    if task_expected is None:
        task_expected = not readiness.task_declined()
    task_expected = task_expected and not common.env("NO_TASK")
    rows = []
    cfg_raw, cfg_err = setup.read_raw_config()
    cfg = common.load_config()
    env = [r for r in setup.environment(cfg) if r["name"] in ("python", "git", "claude")]
    rows += env
    h = setup.home_state()
    src = "CHITRAGUPTA_HOME" if h["env"] else "pointer %s" % h["pointer_file"] if h["pointer"] else "default"
    rows.append(_row("home", plugin.is_set_up() and os.path.isdir(h["resolved"]),
                     "%s (%s)%s" % (h["resolved"], src, "" if plugin.is_set_up() else ": not set up, run /cg:setup")))
    if cfg_err:
        rows.append(_row("config", False, cfg_err))
    elif not h["config_exists"]:
        rows.append(_row("config", False, "%s missing: run /cg:setup" % common.wl("config.json")))
    else:
        rows.append(_row("config", True, "%s parses (%d keys)" % (common.wl("config.json"), len(cfg_raw or {}))))
    health = common.read_json(common.wl("health.json"))
    rows.append(hooks_row())
    rows.append(tick_row(health, task_expected))
    rows.append(push_row(cfg, health))
    rows.append(model_row(health, cfg))
    rows.append(profile_row(cfg))
    rows.append(gemini_row(cfg))
    rt = runtime.status()
    rows.append(_row("runtime", rt["verified"], rt["detail"]))
    from . import scheduler
    ts = scheduler.status(cfg)
    rows.append(_row("task", (ts["installed"] and ts["current"] is not False) or not task_expected,
                     ts["detail"] + ("" if ts["installed"] or not task_expected else ": re-run `/cg:setup`")))
    sk = setup.skill_installed()
    rows.append(_row("recall skill", sk["installed"], sk["path"] + ("" if sk["installed"] else
                     (" belongs to another skill (name: %s)" % sk.get("name") if os.path.exists(sk["path"])
                      else " missing: re-run `setup apply`"))))
    bl = setup.block_installed()
    rows.append(_row("CLAUDE.md block", bl["installed"], bl["path"] + ("" if bl["installed"] else
                     ": %s" % (bl["problem"] or "block missing, re-run `setup apply`"))))
    st = mcp if mcp is not None else (setup.mcp_status(cfg, probe=True) if probe else setup.cached_mcp_status())
    rows += mcp_rows(st, cfg, health)
    from .safety import status as safety_status
    rows += safety_status.doctor_rows(cfg, next((r["detail"] for r in env if r["name"] == "claude" and r["ok"]), ""))
    rows.append(errors_row(health))
    return rows


def main(argv):
    rows = run(probe="--fast" not in argv)
    if "--json" in argv:
        print(json.dumps(rows, indent=1))
    else:
        for r in rows:
            print("[%s] %-16s %s" % ("ok" if r["ok"] else "!!", r["name"], r["detail"]))
        from . import readiness, runtime
        print("\n" + readiness.text(readiness.read(runtime=runtime.status())))
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass  # pythonw has no console
    sys.exit(main(sys.argv[1:]))
