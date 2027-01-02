"""The /cg: commands' engine: `python -m chitragupta cli <command> …`.

  where [--json]                         data home, user folder, runtime, version, set up or not
  today [--date D] [--no-preview]        time per ticket so far + tonight's Jira-worklog preview
  ticket <KEY> [--json] [--brief]        a ticket's files and a short summary; --brief writes its brief now
  trace <KEY>                            the ticket's DB flow and its QA worked example
  hours [--week|--month] [--date D] [--csv]   hours per ticket for a week (by day) or a month (by ISO week)
  search <query…> [--type T] [--ticket K] [--repo R] [--from D] [--to D] [--limit N] [--offset N] [--json] [--rebuild]
                                         the top search results with the file to read for each
  log <directive…>                      append ONE time:/leave:/half-day:/holiday:/workday:/clear:/resend: line to inbox.md
  log task: [YYYY-MM-DD] call|message <title>   save a local task without logging time
  log --today                            print the current work day (for resolving "Monday", "yesterday")
  worklog local [<day>|--from A --to B] [--json]   read saved activity with local assignments and Jira match states
  worklog show|draft [<day>|--from A --to B] [--json]   the Jira worklog draft of a day (or up to 14 days): one
                                         entry per ticket, each with its hash, and the hash to type to post it;
                                         show builds and saves it when there is none, draft builds it again
  worklog edit <day> <KEY|KEY#2> [--time "1h 30m"] [--start HH:MM] [--comment "text"] [--drop|--restore]
                                         change one entry (--restore undoes your drop and edits of it)
  worklog post <day>|--from A --to B <hash>   add the reviewed draft's entries to Jira: only inside the
                                         /cg:worklog-post command you typed (safety rule 6, safety/approval.py)
  pause | resume | status                the PAUSED switch (<home>/.worklog/PAUSED)
  db table <name|id> [--env E]           a database object's passport from cached records (several matches: candidates)
  db flow <start> [--kind K] [--env E] [--no-save]   a business operation's flow (ticket, api, symbol, table, text)
  db flows | db resolve <text> [--kind K]            saved flows; candidates for a start
  db ingest                              rebuild the database-flow records from local files (no query, no model)
  db map-confirm --from A --to B [--via Event.field] [--transform T] [--note N]   record a mapping you confirmed
  db plan <flow|start> --env E --object O --key field=value ... [--connection C ...] [--run [--wait]]
                                         review a bounded trace plan for one record (keys never in a file name or log)
  db run <plan> --fingerprint F [--wait] | db status <job> | db cancel <job>   run / follow / stop a reviewed plan
  db investigations [text] | db investigation <id> | db note <id> --text T --revision N | db handoff <id>
  [--regenerate] [--copy] | db context [--flow F] [--investigation I]          your saved record investigations
  db impact [<object|column>] [--change KIND] [--refresh]   cached change impact (rename, type, nullability, default,
                                         semantic, application_only); --refresh recomputes from cached metadata
  db compare [<left> <right>] [--objects A,B] [--confirm schema.table[=other]] [--refresh]   cached metadata
                                         comparison of two permitted connections or two snapshots (conn@snapshot)
  db reconcile | db snapshots <connection>   mark flows needing revalidation; list a connection's metadata snapshots
  graph summary|trace|changes <KEY> [--requirement R] [--workflow W] [--since S] [--cursor C] [--basis B]
  [--history] [--privacy] [--json]       the Evidence Graph: requirements to plan, code, tests, PRs and release
  graph status | graph rebuild           what the index holds; replace it from cached records (skipped while a
                                         background run holds the lock)

Everything is read-only except `log` (one line appended to inbox.md or one local task), `pause`/`resume`, `search --rebuild`
(rewrites the search index cache, .worklog/cache/search.sqlite), `check` (refreshes Chitragupta's own branch, PR and
delivery data, like the background tick; it fetches remote-tracking refs only when fetching is on) and the `db`
commands that keep their result in data/db/: `db ingest`, `db map-confirm` and `db flow` (saves a new flow version
only when the flow changed; --no-save shows it without saving), `db plan` / `db run` / `db cancel` / `db note` /
`db handoff --regenerate` (personal investigation records; a run is executed by the agent, `agent db-trace`), and
`db impact` / `db compare` (cache a result computed from cached metadata) and `db reconcile` (review marks), and
`graph rebuild` (replaces Chitragupta's own index .worklog/cache/evidence-graph.sqlite and re-indexes data/graph/),
`worklog show|draft|edit` (the draft in data/jira/worklog-drafts/) and `worklog post`.
No command calls a model, Jira, Slack or the database MCP itself, except `worklog post`: the one Jira write, which
runs only with the typed /cg:worklog-post command's approval (one read-only job for the existing worklogs, then one
pinned jira_add_worklog job per entry, within the daily MCP budget). `db run` and `db plan --run` start the agent's
record-trace runner through the safety layer, and --wait only reads the job record until it ends.
"""
import argparse
import csv
import datetime as _dt
import io
import json
import os
import re
import sys

from . import __version__
from . import common
from .safety import paths
from . import timesheet as T

KEY_RX = re.compile(r"^[A-Za-z][A-Za-z0-9]{1,9}-\d{1,6}$")
# The /cg: skills inject `cli ticket '$0'`; typed without an argument, Claude Code leaves the placeholder as it is.
SKILL_PLACEHOLDER = re.compile(r"^\$(?:\d+|ARGUMENTS(?:\[\d+\])?)$")
GRAMMAR = """Accepted lines (one per call):
  task: [YYYY-MM-DD] call|message <what needs doing>   (local task, no ticket or time required)
  time: [YYYY-MM-DD] [HH:MM] <2h|1h 30m|45m> <TICKET> <what you did>   (16h at most)
  untime: [YYYY-MM-DD] [HH:MM] [<duration>] <TICKET>   (removes that day's matching time: entries)
  leave: YYYY-MM-DD[..YYYY-MM-DD]
  half-day: YYYY-MM-DD
  holiday: YYYY-MM-DD [name]
  workday: YYYY-MM-DD
  clear: YYYY-MM-DD[..YYYY-MM-DD]   (removes a leave/half-day/holiday/workday mark)
  resend: YYYY-MM-DD   (today or one of the last late_days days)
  active: [YYYY-MM-DD] [HH:MM] <TICKET> [in <folder>]   (your active In Development ticket from then on, for the
          Jira worklog; scoped to the worktree it is run in, to every context when run outside a repository)"""


def out(s=""):
    sys.stdout.write(s + "\n")


def today_day(cfg):
    return common.workday(common.now(), cfg)


def hours(m):
    return "%.1f" % ((m or 0) / 60.0)


def read_day(day):
    from . import store
    return common.read_json(store.day_path(day), None) or {}


def read_ticket(key):
    """A ticket record inside your personal scope (profile.ticket_scope), else None."""
    from . import store
    from .dashboard import api
    tk = common.read_json(store.ticket_path(key), None)
    if tk and not api.scope_of(key).get("visible"):
        return None
    return tk


def outside(key):
    """True (after saying why) when the ticket has a record that is outside your personal scope."""
    from . import store
    from .dashboard import api
    if not os.path.exists(store.ticket_path(key)):
        return False
    s = api.scope_of(key)
    if s.get("visible"):
        return False
    out("%s is outside your personal scope: %s. Only your own work is shown; include it on the Profile page "
        "(Collaborative tickets) if you work on it with someone." % (key, s.get("reason")))
    return True


def norm_key(key):
    """Upper-cased ticket key, or None (after saying so) when it isn't one."""
    key = (key or "").strip()
    if not key:
        out("Not a ticket key: none given (expected something like ABC-1234).")
        return None
    if not KEY_RX.match(key):
        out("Not a ticket key: %r (expected something like ABC-1234)." % key)
        return None
    return key.upper()


# --------------------------------------------------------------------------- where / status

def is_set_up():
    try:
        from . import plugin
        return bool(plugin.is_set_up())
    except Exception:  # plugin.py not there (older checkout) -> the same rule, inline
        configured = bool(os.environ.get("CHITRAGUPTA_HOME")) or os.path.isfile(common.home_pointer())
        return configured and os.path.isfile(common.wl("config.json"))


def runtime_info():
    rt = os.path.join(common.user_dir(), "runtime")
    cur = common.read_text(os.path.join(rt, "current")).strip()
    return {"dir": rt, "current": cur, "launcher": common.launcher(),
            "launcher_exists": os.path.isfile(common.launcher()), "up_to_date": cur == __version__}


def cmd_where(a):
    info = {"version": __version__, "home": common.home(), "home_source": "CHITRAGUPTA_HOME" if os.environ.get(
        "CHITRAGUPTA_HOME") else ("pointer" if os.path.isfile(common.home_pointer()) else "default"),
            "user_dir": common.user_dir(), "package": common.PACKAGE_DIR, "runtime": runtime_info(),
            "set_up": is_set_up(), "paused": os.path.exists(common.wl("PAUSED"))}
    if a.json:
        out(json.dumps(info, indent=2))
        return 0
    rt = info["runtime"]
    out("Chitragupta %s" % info["version"])
    out("Set up:    %s" % ("yes" if info["set_up"] else "no - run /cg:setup"))
    out("Data home: %s (%s)" % (info["home"], info["home_source"]))
    out("User dir:  %s" % info["user_dir"])
    out("Runtime:   %s (%s)" % (rt["dir"], ("version %s" % rt["current"]) if rt["current"] else "not installed"))
    out("Launcher:  %s%s" % (rt["launcher"], "" if rt["launcher_exists"] else " (missing)"))
    out("Package:   %s" % info["package"])
    if info["paused"]:
        out("Capture is PAUSED (run /cg:pause resume).")
    return 0


def cmd_status(a):
    health = common.read_json(common.wl("health.json"), {}) or {}
    p = common.wl("PAUSED")
    if os.path.exists(p):
        since = common.read_text(p).strip().splitlines()
        out("Paused%s." % (" since " + since[0] if since and since[0] else ""))
    else:
        out("Running (not paused).")
    out("Last tick: %s" % (health.get("last_tick") or "never"))
    if not is_set_up():
        out("Not set up yet - run /cg:setup.")
    return 0


def cmd_pause(a):
    p = common.wl("PAUSED")
    if os.path.exists(p):
        out("Already paused (%s)." % p)
        return 0
    common.write_text(p, common.now_iso() + "\n")
    out("Paused. Hooks capture nothing and the background tick only does housekeeping until you resume.")
    return 0


def cmd_resume(a):
    p = common.wl("PAUSED")
    if not os.path.exists(p):
        out("Not paused.")
        return 0
    from . import reconcile
    reconcile.resume()
    paths.delete(p)
    out("Resumed. Capture starts again with the next Claude Code event.")
    return 0


# --------------------------------------------------------------------------- today

def day_rows(dd, store=None):
    rows = []
    for t, slot in sorted((dd.get("tickets") or {}).items(), key=lambda kv: -(kv[1].get("minutes") or 0)):
        title = ""
        if store is not None:
            title = (store.ticket(t).get("title") or "")
        rows.append((t, title, slot.get("minutes") or 0))
    other = sum((s or {}).get("minutes") or 0 for s in (dd.get("other") or {}).values())
    return rows, other


def preview(day, cfg, pv=None):
    """Tonight's message exactly as the 20:00 job would build it now (the sender's own builder), from the cached Jira
    facts and condensed lines: no Jira or model call, nothing saved or sent. -> (text, notes)."""
    from . import jiraworklog
    pv = pv or jiraworklog.preview(day)
    notes = []
    if pv.get("facts_as_of"):
        notes.append(pv["facts_as_of"] + ".")
    elif pv.get("kind") == "message" and ((cfg.get("mcp") or {}).get("jira") or {}).get("enabled"):
        notes.append("No Jira data yet: time already logged in Jira is subtracted at %s." % (pv.get("send_at") or "20:00"))
    n = sum(1 for e in pv.get("entries") or [] if e.get("pending_condense"))
    if n:
        notes.append("%d description%s condensed at %s." % (n, " is" if n == 1 else "s are", pv.get("send_at") or "20:00"))
    return pv.get("text") or "(no message for %s: %s)" % (day, pv.get("reason")), notes


def cmd_today(a):
    cfg = common.load_config()
    day = a.date or today_day(cfg)
    from .store import Store
    st = Store()
    dd = read_day(day)
    rows, other = day_rows(dd, st)
    pv = None
    if not rows and not other and not a.no_preview and T.settings(cfg).get("enabled", True):
        # The first raw events may have arrived before the background day rollup.
        from .dashboard import api
        d = api.day(day, cfg)
        pv = d["worklog_preview"]
        other = sum(l["minutes"] for l in d["lanes"] if not l["ticket"])
        rows = [(l["ticket"], l["title"], l["minutes"]) for l in d["lanes"] if l["ticket"]]
    total = sum(m for _, _, m in rows) + other
    wd = T.WEEKDAYS[_dt.date.fromisoformat(day).weekday()]
    out("# %s (%s) - about %s tracked%s" % (day, wd, common.fmt_minutes(total),
                                           " so far" if day == today_day(cfg) else ""))
    out("_From Claude Code activity; approximate. Updated %s._" % (dd.get("updated_at") or "never"))
    out()
    if rows or other:
        out("| Ticket | Title | ≈ Time |")
        out("|---|---|---|")
        for t, title, m in rows:
            out("| %s | %s | %s |" % (t, title.replace("|", "/"), common.fmt_minutes(m)))
        if other:
            out("| (no ticket) | | %s |" % common.fmt_minutes(other))
    else:
        out("_Nothing tracked yet._")
    cal = common.read_json(common.hp("data", "calendar.json"), {}) or {}
    manual = (cal.get("time") or {}).get(day) or []
    if manual:
        out()
        out("Logged by hand (time: lines):")
        for m in manual:
            out("- %s %s%s %s" % (m.get("ticket"), T.jira_dur(m.get("minutes") or 0),
                                  (" at " + m["start"]) if m.get("start") else "", m.get("text") or ""))
    kind = T.day_kind(day, cal, T.settings(cfg))
    if kind != "workday":
        out()
        out("Calendar: %s." % T.TAGS[kind])
    if a.no_preview:
        return 0
    out()
    ts = T.settings(cfg)
    if not ts.get("enabled", True):
        out("Jira worklog is off (jira_worklog.enabled = false).")
        return 0
    out("## Jira worklog preview (sent at %s; nothing is sent now)" % ts.get("send_at", "20:00"))
    out()
    try:
        text, notes = preview(day, cfg, pv)
        out(text)
        if notes:
            out()
            out("_%s_" % " ".join(notes))
    except Exception as ex:  # a preview problem must not hide the time table
        out("(preview unavailable: %s)" % ex)
    return 0


# --------------------------------------------------------------------------- ticket / trace

def ticket_files(key):
    h = common.home()
    cands = [("README", ("tickets", key, "README.md")), ("requests", ("tickets", key, "requests.md")),
             ("replay", ("tickets", key, "replay.sh")), ("bruno", ("bruno", key)),
             ("db-flow", ("tickets", key, "db-flow.md")), ("queries", ("tickets", key, "queries.md")),
             ("artifacts", ("tickets", key, "artifacts", "INDEX.md")), ("data", ("data", "tickets", key + ".json")),
             ("jira", ("data", "jira", key + ".json")), ("qa-trace", ("data", "qa-trace", key + ".json"))]
    return [(name, os.path.join(h, *parts)) for name, parts in cands if os.path.exists(os.path.join(h, *parts))]


def ticket_summary(key, tk):
    from . import render
    from .dashboard import api
    items = list((tk.get("items") or {}).values())
    closed = [i for i in items if i.get("kind") not in render.OPEN_KINDS]
    opens = [i for i in items if i.get("kind") in render.OPEN_KINDS]
    rcs = sorted([i for i in items if i.get("kind") == "root_cause"], key=lambda i: i.get("date") or "", reverse=True)
    timeline = sorted((tk.get("timeline") or {}).items(), reverse=True)
    return {"key": key, "title": tk.get("title") or "", "status": tk.get("status") or "", "first": tk.get("first") or "",
            "last": tk.get("last") or "", "minutes": render.total_minutes(tk), "tldr": tk.get("tldr") or "",
            "findings": len(closed), "open": len(opens), "queries": len(tk.get("queries") or {}),
            "apis": len(tk.get("apis") or {}), "requests": len((tk.get("replay") or {}).get("final") or []),
            "dbflow_steps": len(tk.get("data_flow") or {}), "endpoint_traces": api._trace_count(tk),
            "artifacts": len(tk.get("artifacts") or {}),
            "root_causes": [i.get("text") or "" for i in rcs[:3]],
            "recent_days": [{"day": d, "minutes": (v or {}).get("minutes") or 0, "line": (v or {}).get("line") or ""}
                            for d, v in timeline[:5]]}


def cmd_ticket(a):
    key = norm_key(a.key)
    if not key:
        return 0  # informational: the /cg: skills inject this output
    if outside(key):
        return 0
    tk = read_ticket(key)
    files = ticket_files(key)
    if not tk and not files:
        out("Nothing recorded for %s in %s." % (key, common.home()))
        return 0
    if getattr(a, "export", False):
        from . import export
        path = export.export_to_file(key, a.mode)
        out("Exported %s (%s): %s" % (key, a.mode, path))
        return 0
    if getattr(a, "brief", False):
        from . import brief
        res = brief.refresh(key, wait_s=60)
        sk = res.get("skipped")
        if sk == "unchanged":
            out("Brief unchanged: nothing new since it was written.")
        elif sk and not res.get("epic"):
            out("No new brief: %s." % (
                {"budget": "today's model budget is used up", "daily cap": "today's brief cap is used up"}.get(sk, sk)))
        if res.get("view"):
            out("\n".join(brief.text_lines(res["view"])))
        return 0
    s = ticket_summary(key, tk or {})
    if a.json:
        s["files"] = dict(files)
        out(json.dumps(s, indent=2, ensure_ascii=False))
        return 0
    out("# %s%s" % (key, (" - " + s["title"]) if s["title"] else ""))
    out("Status (inferred): %s · first worked %s · last worked %s · ≈ %s in total" % (
        s["status"] or "unknown", s["first"] or "-", s["last"] or "-", common.fmt_minutes(s["minutes"])))
    if s["tldr"]:
        out()
        out("TL;DR: " + s["tldr"])
    for rc in s["root_causes"]:
        out("- Root cause: " + rc)
    out()
    out("Recorded: %d findings, %d open items, %d queries, %d APIs, %d saved requests, %d DB-flow steps%s, %d artifacts" % (
        s["findings"], s["open"], s["queries"], s["apis"], s["requests"], s["dbflow_steps"],
        ", %d endpoint traces" % s["endpoint_traces"] if s["endpoint_traces"] else "", s["artifacts"]))
    if s["recent_days"]:
        out()
        out("Recent days:")
        for d in s["recent_days"]:
            out("- %s · %s · %s" % (d["day"], common.fmt_minutes(d["minutes"]), d["line"]))
    out()
    out("Files:")
    for name, p in files:
        out("- %s: %s" % (name, p))
    return 0


# --------------------------------------------------------------------------- branches & PRs

SYM = {"in": "✓", "same": "✓", "squash": "✓", "open": "⏳", "missing": "✗", "reverted": "↩", "check": "?"}


def branches_report(key, tk):
    """Compact chat view of tk['git']: strategy, branches, PRs, delivery per target, alerts."""
    from . import delivery, release, render
    g = tk.get("git") or {}
    plan = release.brief_lines(tk, key)
    if not g.get("repos"):
        msg = ["No branches recorded for %s yet (the background agent links them within one tick of seeing them)." % key]
        return (["# %s — release plan" % key] + plan + [""] + msg) if plan else msg
    L = ["# %s — branches & PRs" % key, g.get("summary", ""), ""]
    if plan:
        L += plan + [""]
    for name, x in sorted(delivery.tracked(g).items()):
        how = ("%s (%s)" % (x["strategy"], x.get("strategy_how"))) if x.get("strategy") else (x.get("note") or "no strategy")
        L.append("## %s · strategy %s · %s" % (name, how, render.PR_SOURCE.get(x.get("pr_source"), "PR info unavailable")))
        for b in x.get("branches") or []:
            par = "%s%s" % (b.get("parent") or "?", " (inferred)" if b.get("parent_source") == "inferred" else "")
            extra = []
            if b.get("prs"):
                extra.append("PR " + ", ".join("#%s" % n for n in b["prs"]))
            if b.get("unpushed"):
                extra.append("%d unpushed" % b["unpushed"])
            if b.get("suggested"):
                extra.append(b["suggested"] + "?")
            L.append("- %s ← %s · %s%s" % (b["branch"], par, b["status"], " · " + " · ".join(extra) if extra else ""))
        for p in x.get("prs") or []:
            L.append("- PR #%s %s → %s · %s%s%s" % (p["number"], p.get("source"), p.get("target"), p.get("state"),
                                                 " · " + p["review"] if p.get("review") else "",
                                                 " · merged " + (p.get("merged_at") or "")[:10] if p.get("merged_at") else ""))
        for t in x.get("targets") or []:
            counts = {}
            for row in x.get("rows") or []:
                s = (row["cells"].get(t["role"]) or {}).get("s")
                counts[s] = counts.get(s, 0) + 1
            if counts:
                L.append("- %s: %s" % (t["name"], " · ".join("%s %d" % (SYM.get(k, k), n) for k, n in sorted(counts.items()))))
    al = render.git_alerts(tk)
    if al:
        L += ["", "Needs attention:"] + ["- ⚠ %s%s" % (a["text"], " (%s)" % ", ".join(a["commits"][:5]) if a.get("commits") else "")
                                         for a in al]
    L += ["", "Ticket page: %s" % os.path.join(common.home(), "tickets", key, "README.md")]
    return L


MONTH_ARG = re.compile(r"^(\d{4}-\d{2}|month|this-month|releases?)$", re.I)


def cmd_branches(a):
    if not (a.key or "").strip() or MONTH_ARG.match(a.key.strip()) or getattr(a, "month", None):
        return cmd_releases(a)  # no key, or a month: the release overview
    key = norm_key(a.key)
    if not key:
        return 0  # informational: the /cg: skills inject this output
    if outside(key):
        return 0
    tk = read_ticket(key) or {}
    if a.json:
        out(json.dumps(tk.get("git") or {}, indent=1, ensure_ascii=False))
        return 0
    for line in branches_report(key, tk):
        out(line)
    return 0


def cmd_releases(a):
    """The monthly release overview: my tickets by planned release date, overdue and unresolved ones apart."""
    from . import release
    m = a.month or ((a.key or "").strip() if re.match(r"^\d{4}-\d{2}$", (a.key or "").strip()) else None)
    try:
        ov = release.month_overview(m)
    except ValueError as e:
        out("Not shown: %s" % e)
        return 2
    if getattr(a, "json", False):
        out(json.dumps(ov, indent=1, ensure_ascii=False))
        return 0
    for line in release.overview_lines(ov):
        out(line)
    return 0


def cmd_relations(a):
    """`relations detect [REPO]` proposes base relations from local refs (read-only git, no fetch);
    `relations set REPO --json '[...]'` stores them through the config write path; `relations show [REPO]`."""
    from . import gitcmd, relations, setup
    cfg = common.load_config()
    repos = {os.path.basename(str(r).rstrip("/\\")): r for r in cfg.get("watched_repos") or [] if r}
    if a.action == "set":
        if not a.repo or a.repo not in repos and a.repo not in (gitcmd.settings(cfg)["repos"] or {}):
            out("Name a watched repo: %s" % ", ".join(sorted(repos)) or "(none)")
            return 2
        try:
            raw = json.loads(a.json_value or "")
        except ValueError as e:
            out("--json isn't valid JSON: %s" % e)
            return 2
        rels, warnings = relations.normalize(raw)
        if warnings:
            out("Not saved: " + "; ".join(warnings))
            return 2
        raw, err = setup.read_raw_config()
        if raw is None:
            out(err)
            return 1
        new = json.loads(json.dumps(raw))
        rc = new.setdefault("branching", {}).setdefault("repos", {}).setdefault(a.repo, {})
        if rels:
            rc["relations"] = rels
        else:
            rc.pop("relations", None)
        res = setup.write_raw_config(new, raw)  # the one config write path (backup, history)
        out("Saved %d relation(s) for %s." % (len(rels), a.repo) if res else "No change.")
        return 0
    names = [a.repo] if a.repo else sorted(repos)
    report = []
    for n in names:
        conf = gitcmd.repo_conf(cfg, n)
        if a.action == "show":
            report.append({"repo": n, "relations": conf["relations"], "warnings": conf["relation_warnings"]})
        elif n in repos:
            res = relations.detect(cfg, repos[n], conf["bases"], conf["remote"])
            res["repo"] = n
            res["configured"] = conf["relations"]
            report.append(res)
    if a.json_value is not None:  # detect/show: --json is a flag
        out(json.dumps(report, indent=1, ensure_ascii=False))
        return 0
    for r in report:
        out("%s" % r["repo"])
        for p in r.get("proposals", r.get("relations") or []):
            to = p["to"] if isinstance(p["to"], str) else ", ".join(p["to"])
            out("  %s %s %s%s" % (p["from"], p["rel"].replace("_", " "), to, "   (%s)" % p["evidence"] if p.get("evidence") else ""))
        for w in r.get("warnings") or []:
            out("  ! " + w)
    return 0


def check_headline(res):
    """What /cg:check did: only the repos actually fetched are called fetched (fetching can be off or not due)."""
    repos, fetched = res.get("repos") or [], res.get("fetched") or []
    if not repos:
        return "Refreshed no repos."
    if not fetched:
        return "Refreshed %s from local git data (no fetch: fetching is off or not due)." % ", ".join(repos)
    rest = [r for r in repos if r not in fetched]
    if rest:
        return "Fetched %s; refreshed %s from local git data." % (", ".join(fetched), ", ".join(rest))
    return "Fetched and refreshed %s." % ", ".join(fetched)


def cmd_check(a):
    from . import agent
    key = norm_key(a.key) if a.key else None
    if a.key and key is None:
        return 2
    res = agent.cmd_branch_check(key)
    if res.get("skipped"):
        out("Not checked: " + res["skipped"])
        return 3
    out(check_headline(res))
    if res.get("applied"):
        n = res["applied"]
        out("Applied %d branch or release line%s from inbox.md." % (n, "" if n == 1 else "s"))
    for n, e in (res.get("errors") or {}).items():
        out("! %s: %s" % (n, e))
    for t in res["tickets"]:
        out()
        for line in branches_report(t, read_ticket(t) or {}):
            out(line)
    if not res["tickets"]:
        out("No active tickets with branches.")
    return 0


def _append_inbox(line, repeat=False, today=None):
    from . import jiraworklog
    return jiraworklog.append_inbox(line, repeat, today)


def cmd_branch(a):
    """branch link|unlink <repo> <branch> <KEY> · branch abandon|restore <repo> <branch> · branch strategy <repo|KEY> <name>
    -> one inbox.md line (the background agent is the only writer of the data)."""
    from . import gittrack
    act, args = a.action, a.args
    if act in ("link", "unlink") and len(args) == 3:
        line = "branch-%s: %s %s %s" % (act, args[2].upper(), args[0], args[1])
    elif act in ("abandon", "restore") and len(args) == 2:
        line = "branch-%s: %s %s" % (act, args[0], args[1])
    elif act == "strategy" and len(args) == 2:
        line = "strategy: %s %s" % (args[0], args[1])
    elif act in RELEASE_ACTIONS:
        return _release_directive(act, args)
    else:
        sys.stderr.write("usage: branch link|unlink <repo> <branch> <KEY> | branch abandon|restore <repo> <branch> | "
                         "branch strategy <repo|KEY> <strategy> | branch release-map <repo> <release> <branch> | "
                         "branch release-unmap <repo> <release> | branch release-pick <KEY> <release>|- | "
                         "branch release-branch <KEY> <repo> <branch>|- | branch release-repos <KEY> <repo>...|- | "
                         "branch uat <KEY> required|not_required|unknown\n")
        return 2
    d = gittrack.parse_directive(line)
    if not d or d["kind"] == "invalid":
        sys.stderr.write("Not added: could not read %r\n" % line)
        return 2
    if d["kind"] in ("strategy", "ticket-strategy"):
        names = sorted(gittrack.settings(common.load_config())["strategies"])
        if d["strategy"] not in names:
            sys.stderr.write("Not added: unknown strategy %r (known: %s)\n" % (d["strategy"], ", ".join(names)))
            return 2
    if _append_inbox(line):
        out("Added to inbox.md: `%s`" % line)
        out("The background agent applies it on its next tick (within about 5 minutes); /cg:check applies it now.")
    else:
        out("Already in inbox.md: `%s` (nothing added)." % line)
    return 0


RELEASE_ACTIONS = ("release-map", "release-unmap", "release-pick", "release-branch", "release-repos", "uat",
                   "uat-deployed", "uat-accepted")


def _release_directive(act, args):
    """One release-tracking decision -> one inbox.md line, applied by the background agent (its only writer)."""
    from . import release
    line = release.directive_line(act, list(args))
    d = release.parse_directive(line)
    if not d or d["kind"] == "invalid":
        sys.stderr.write("Not added: could not read %r (see /cg:branch for the forms)\n" % line)
        return 2
    if _append_inbox(line):
        out("Added to inbox.md: `%s`" % line)
        out("The background agent applies it on its next tick (within about 5 minutes); /cg:check applies it now.")
    else:
        out("Already in inbox.md: `%s` (nothing added)." % line)
    return 0


def database_configured(cfg):
    from . import mcpjobs
    return (mcpjobs.configured(cfg) and mcpjobs.enabled(cfg, "database")
            and bool(((cfg.get("mcp") or {}).get("database") or {}).get("server")))


def cmd_trace(a):
    key = norm_key(a.key)
    if not key or outside(key):  # the same personal scope as cli ticket: another person's DB flow and QA values stay out
        return 0
    cfg = common.load_config()
    p = common.hp("tickets", key, "db-flow.md")
    if os.path.isfile(p):
        out("<!-- %s -->" % p)
        out(common.read_text(p).rstrip())
    else:
        out("No DB flow recorded for %s yet. Ask Claude to \"map the DB flow for %s\" and it is filed from the reply." % (
            key, key))
    out()
    out("## QA worked example")
    qa = common.read_json(common.hp("data", "qa-trace", key + ".json"), None)
    if qa:
        tr = qa.get("trace") or {}
        out("Fetched %s (%s, connection %s)." % (qa.get("fetched_at") or "?", qa.get("env") or "qa",
                                                qa.get("connection") or "?"))
        if (qa.get("start") or {}).get("how"):
            out("Start `%s`: %s." % (qa["start"].get("table"), qa["start"]["how"]))
        for d in qa.get("declined") or []:
            out("Declined: %s." % d)
        if tr.get("summary"):
            out(tr["summary"])
        for s in tr.get("steps") or []:
            out("- `%s` where %s: %s%s" % (s.get("table"), s.get("key"), s.get("values"),
                                           (" (%s)" % s["note"]) if s.get("note") else ""))
        for c in tr.get("changes") or []:
            out("- changed `%s.%s`: %s -> %s%s" % (c.get("table"), c.get("column"), c.get("before"), c.get("after"),
                                                   "" if c.get("validated") else " (model summary, unvalidated)"))
    else:
        out("No QA worked example saved for %s." % key)
    out()
    if database_configured(cfg):
        out("database_mcp: configured (%s) - `agent qa-trace %s` can fetch a fresh QA example (read-only SELECTs)." % (
            cfg["mcp"]["database"]["server"], key))
    else:
        out("database_mcp: not configured - QA examples need a database MCP (see /cg:setup).")
    return 0


# --------------------------------------------------------------------------- hours

def iso_week(day):
    y, w, _ = _dt.date.fromisoformat(day).isocalendar()
    return "%d-W%02d" % (y, w)


def period_days(mode, day):
    d = _dt.date.fromisoformat(day)
    if mode == "month":
        first = d.replace(day=1)
        nxt = (first + _dt.timedelta(days=32)).replace(day=1)
        n = (nxt - first).days
    else:
        first = d - _dt.timedelta(days=d.weekday())
        n = 7
    return [(first + _dt.timedelta(days=i)).isoformat() for i in range(n)]


def hours_table(mode, day):
    """-> (columns, rows [(ticket, title, {col: minutes}, total)], calendar notes, manual entries)."""
    from .store import Store
    st = Store()
    days = period_days(mode, day)
    col_of = (lambda d: iso_week(d)) if mode == "month" else (lambda d: d)
    cols = []
    for d in days:
        if col_of(d) not in cols:
            cols.append(col_of(d))
    from .timeviews import DayTotals
    cal = common.read_json(common.hp("data", "calendar.json"), {}) or {}
    reader = DayTotals(common.load_config(), cal)
    buckets, warnings = reader.periods(days, col_of, read_day)
    per = {}
    for col, totals in buckets.items():
        for key, minutes in totals.items():
            if minutes:
                per.setdefault(key, {})[col] = minutes
    other = per.pop("", {})
    rows = [(t, st.ticket(t).get("title") or "", v, sum(v.values())) for t, v in per.items()]
    rows.sort(key=lambda r: (-r[3], r[0]))
    if other:
        rows.append(("(no ticket)", "", other, sum(other.values())))
    notes = [(d, "manual overlap unknown" if info["overlap_unknown"] else "manual conflict to review")
             for d, info in warnings.items()]
    for key, label in (("leave", "leave"), ("half_day", "half day"), ("holiday", "holiday"), ("workday", "working day")):
        for d in sorted(cal.get(key) or {}):
            if d in days:
                name = (cal[key] or {}).get(d)
                notes.append((d, label + ((" " + name) if isinstance(name, str) and name else "")))
    manual = [(d, m) for d in days for m in ((cal.get("time") or {}).get(d) or [])]
    return cols, rows, sorted(notes), manual


def cmd_hours(a):
    cfg = common.load_config()
    mode = "month" if a.month else "week"
    day = a.date or today_day(cfg)
    cols, rows, notes, manual = hours_table(mode, day)
    if mode == "week":
        heads = ["%s %s" % (T.WEEKDAYS[_dt.date.fromisoformat(c).weekday()], c[8:]) for c in cols]
        label = "week %s (%s to %s)" % (iso_week(day), cols[0], cols[-1])
    else:
        heads = cols
        label = "month %s" % day[:7]
    if a.csv:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["ticket", "title"] + cols + ["total_hours"])
        for t, title, v, tot in rows:
            w.writerow([t, title] + [("%.2f" % (v[c] / 60.0)) if v.get(c) else "" for c in cols] + ["%.2f" % (tot / 60.0)])
        sys.stdout.write(buf.getvalue())
        return 0
    out("# Hours per ticket, %s" % label)
    out("_Captured activity with manual adjustments. Hours, one decimal._")
    out()
    if not rows:
        out("_Nothing tracked in this period._")
    else:
        out("| Ticket | Title | %s | Total |" % " | ".join(heads))
        out("|---|---|%s---|" % ("---|" * len(cols)))
        for t, title, v, tot in rows:
            out("| %s | %s | %s | %s |" % (t, title.replace("|", "/")[:60],
                                         " | ".join(hours(v[c]) if v.get(c) else "" for c in cols), hours(tot)))
        totals = {c: sum(r[2].get(c, 0) for r in rows) for c in cols}
        out("| **Total** | | %s | %s |" % (" | ".join(hours(totals[c]) if totals[c] else "" for c in cols),
                                          hours(sum(totals.values()))))
    if notes:
        out()
        out("Calendar: " + "; ".join("%s %s" % (d, lab) for d, lab in notes))
    if manual:
        out()
        out("Manual entries used in the table (original amounts):")
        for d, m in manual:
            out("- %s %s %s %s" % (d, m.get("ticket"), T.jira_dur(m.get("minutes") or 0), m.get("text") or ""))
    return 0


# --------------------------------------------------------------------------- log

def normalize_directive(words):
    line = " ".join(w for w in words if w is not None).strip()
    line = re.sub(r"^\s*[-*]\s*", "", line)
    m = re.match(r"^(task|time|untime|leave|half-day|holiday|workday|clear|resend|active)\b\s*:?\s*", line, re.I)
    if m:  # "leave 2026-10-20" -> "leave: 2026-10-20"
        line = "%s: %s" % (m.group(1).lower(), line[m.end():].strip())
    return line.strip()


def validate_directive(line, today, cfg=None):
    """-> (parsed, error). The same checks the agent applies when it reads the line (timesheet.parse_directive: real
    dates and clock times, 16h at most), plus: a time: line needs a description, and resend: takes only a day the
    agent still sends (today or one of the last late_days days)."""
    if "\n" in line or "\r" in line:
        return None, "one line only"
    try:
        d = T.parse_directive(line, today)
    except ValueError as ex:  # never expected: parse_directive reports bad dates itself
        return None, "bad date: %s" % ex
    if not d:
        return None, "not a worklog directive"
    if d["kind"] == "invalid":
        return None, d.get("reason") or "could not read %r" % line
    if d["kind"] == "time" and not d.get("text"):
        return None, "time: needs a short description of what you did"
    if d["kind"] == "resend":
        from . import jiraworklog
        first, _ = jiraworklog.late_window(today, cfg)
        if any(not first <= day <= today for day in d["days"]):
            return None, ("resend: takes a day from %s to %s (an older day is not sent again; a later day has no "
                          "message yet)" % (first, today))
    return d, None


def with_date(line, d):
    """A time:, untime: or active: line without a date gets the day it was checked against, so the agent applies it to
    that day even when it reads the line after the work day has changed."""
    m = T.DIRECTIVE.match(line)
    if not m or d["kind"] not in ("time", "untime", "active") or re.match(r"\d{4}-\d{2}-\d{2}\b", m.group(2).strip()):
        return line
    return "%s: %s %s" % (m.group(1).lower(), d["days"][0], m.group(2).strip())


def cmd_log(a):
    cfg = common.load_config()
    today = today_day(cfg)
    if a.today:  # for resolving relative dates: the current work day
        out("%s (%s); a work day starts at %s" % (today, T.WEEKDAYS[_dt.date.fromisoformat(today).weekday()],
                                                  cfg.get("day_starts_at") or "04:00"))
        return 0
    line = normalize_directive(a.directive)
    if line.startswith("task:"):
        # A task is saved immediately. Never feed its free text to the background directive parser.
        from . import workinbox
        match = re.fullmatch(r"task: (?:(\d{4}-\d{2}-\d{2}) )?(call|message) (.+)", line, re.I)
        if not match:
            sys.stderr.write("Not added. Use task: [YYYY-MM-DD] call|message <what needs doing>.\n")
            return 2
        try:
            task = workinbox.capture(match[2].lower(), match[3], match[1] or today)
        except (ValueError, workinbox.Conflict) as e:
            sys.stderr.write("Not added. %s\n" % e)
            return 2
        except OSError:
            sys.stderr.write("Could not save the task. Check the local inbox.\n")
            return 1
        out("Saved a %s task for %s in More > Task inbox. No time logged." % (task["source"], task["day"]))
        return 0
    d, err = validate_directive(line, today, cfg)
    if err:
        sys.stderr.write("Not added: %s.\n%s\n" % (err, GRAMMAR))
        return 2
    line = with_date(line, d)
    if d["kind"] == "active" and not d.get("ctx"):
        root = common.find_repo_root(os.getcwd())  # the pick belongs to this worktree, not to your other ones
        if root:
            line, d["ctx"] = "%s in %s" % (line, root), root
    from . import jiraworklog
    if d["kind"] == "resend" and len(d["days"]) == 1 and line == "resend: " + d["days"][0]:
        import uuid  # an action line: every request counts, so a repeat is added (each command is its own request)
        warn = jiraworklog.request_resend(d["days"][0], "cli-" + uuid.uuid4().hex).get("warning")
        if warn:
            out("Note: " + warn + ".")
    elif d["kind"] in ("resend", "leave", "half-day", "holiday", "workday", "clear"):  # counted lines: repeats count
        _append_inbox(line, repeat=True)
    elif not _append_inbox(line, today=today):
        out("Already in inbox.md: `%s` (the agent ignores repeated lines, so nothing was added)." % line)
        return 0
    out("Added to inbox.md: `%s`" % line)
    out("The background agent applies it on its next tick (within about 5 minutes).")
    if d["kind"] == "active":
        _active_report(d, cfg)
    ts, (first, _) = T.settings(cfg), jiraworklog.late_window(today, cfg)
    for day in d["days"]:
        sh = jiraworklog.load_sheet(day)
        recent = first <= day <= today
        if d["kind"] == "resend":
            if day == today and sh.get("status") in (None, "") and common.now() < _send_at(day, ts):
                out("%s's message goes out at %s as usual: this sends the day so far now, and the %s message still "
                    "follows." % (day, ts["send_at"], ts["send_at"]))
        elif sh.get("status") in ("sent", "nudged") and recent:
            out("%s was already messaged, so a \"Corrected update\" follows about %d minutes later."
                % (day, int(ts.get("correction_debounce_minutes") or 15)))
        elif sh.get("status") == "none" and recent:
            out("%s had no message; the next tick sends one if the day now has time to log." % day)
    return 0


def _active_report(d, cfg):
    """What an `active:` pick reaches: the day's time waiting for a pick in its working context from its time on
    (counted as the note counts it: time shared with other work split between them), or a note when no work of that
    day was recorded there (a pick typed in another folder changes nothing). A pick without `in` names every context
    it reaches, and a ticket that wasn't yours and In Development then is named too. Cached records only, nothing
    written; the line is added either way."""
    try:
        from . import agent as agentmod
        from . import worklogattr as W, worklogpolicy
        if W.mode(cfg)[0] == "off":
            return
        day = d["days"][0]
        at = common.workday_instant(day, d["start"], cfg) if d.get("start") else common.day_bounds(day, cfg)[0]
        ctx = W.ctx_key(d["ctx"]) if d.get("ctx") else None
        every = [r for r in agentmod.Agent().jwl.attribution(day).get("intervals") or [] if r["end"] > at]
        here = [r for r in every if r.get("kind") == "turn" and (ctx is None or W.ctx_key(r.get("ctx")) == ctx)]
        where = "in %s " % d["ctx"] if ctx else ""
        if not here:
            out("Note: no work of %s %swas recorded after %s, so this pick changes nothing yet." % (
                day, where, common.hhmm(at)))
            return
        if ctx is None:
            places = list(dict.fromkeys(str(W.pick_folder(r) or r.get("ctx")) for r in here))
            out("Note: this line names no folder, so it applies to every worktree and session of %s (%s); in a "
                "worktree on your own ticket's branch that branch still decides. For one worktree only, run /cg:log "
                "there or add ` in <folder>`." % (day, common.truncate(", ".join(places), 200)))
        ev = W.Evidence(cfg)
        kind, detail = ev.state(d["ticket"], at, at)
        if kind in ("dev", "completed") and worklogpolicy.needs_pr(W.settings(cfg)["pr_policy"], kind):
            out("Note: %s was %s at %s, so its time counts only with a PR of yours for it opened that day."
                % (d["ticket"], detail, common.hhmm(at)))
        elif kind == "other":
            m = ev.moves(d["ticket"])
            past = not m or m["reached"] and m["reached"] <= at
            out("Note: %s was %s at %s, not In Development, so its time counts only if you move it %sto In Development "
                "that same day%s." % (d["ticket"], detail, common.hhmm(at), "back " if past else "",
                                      "" if past else " or have a commit or PR of yours for it that day"))
        elif kind in ("not-mine", "outside"):
            out("Note: %s at %s, so this pick doesn't count." % (detail, common.hhmm(at)))
        wait = {id(r) for r in here if r.get("state") == "pending" and r.get("code") in ("choose", "named")}
        share = T.union_minutes([(max(r["start"], at), r["end"], r["ticket"] if r.get("state") == "allocated"
                                  else "~%d" % k) for k, r in enumerate(every)])
        mins = sum(share.get("~%d" % k, 0) for k, r in enumerate(every) if id(r) in wait)
        wait = [r for r in here if id(r) in wait]
        if mins >= 1:
            out("%s %shas %s waiting for a pick from %s on." % (day, where, T.jira_dur(int(mins + 1e-6)),
                                                               common.hhmm(max(wait[0]["start"], at))))
    except Exception:  # noqa: the report is a hint; the line is in inbox.md
        import traceback
        common.log("agent", "active: report failed: " + traceback.format_exc())


def _send_at(day, ts):
    try:
        h, m = map(int, str(ts.get("send_at") or "20:00").split(":"))
        return _dt.datetime.combine(_dt.date.fromisoformat(day), _dt.time(h, m)).astimezone()
    except (TypeError, ValueError):
        return _dt.datetime.combine(_dt.date.fromisoformat(day), _dt.time(20, 0)).astimezone()


# --------------------------------------------------------------------------- Jira worklog draft / post

def cmd_worklog(a):
    from . import jirapost
    from .safety import approval
    cfg = common.load_config()
    tgt = [t for t in a.target if not SKILL_PLACEHOLDER.match(t.strip())]
    if a.action == "post":
        toks = list(tgt) + (["--from", a.frm] if a.frm else []) + (["--to", a.to] if a.to else [])
        args = approval.parse_post_args(toks)
        if not args:
            sys.stderr.write("usage: worklog post <day> <hash> | worklog post --from <day> --to <day> <hash>\n")
            return 2
        # a post you typed: its jobs count with the runs you ask for, apart from the background budget and the 20:00
        # reserve (jirapost.MAX_POSTS and POST_BUDGET_S bound it per command)
        os.environ["CHITRAGUPTA_MCP_MANUAL"] = os.environ["WORKLOG_MCP_MANUAL"] = "1"
        res = jirapost.post(args)
        print(json.dumps(res, indent=1)) if a.json else out(jirapost.report(res))
        return 0 if res.get("ok") else 1
    try:
        if a.action == "edit":
            if len(tgt) != 2:
                sys.stderr.write('usage: worklog edit <day> <KEY|KEY#2> [--time "1h 30m"] [--start HH:MM] '
                                 '[--comment "text"] [--drop | --restore]\n')
                return 2
            if a.time is None and a.start is None and a.comment is None and not a.drop and not a.restore:
                sys.stderr.write("worklog edit: nothing to change (--time, --start, --comment, --drop or --restore)\n")
                return 2
            day = jirapost.resolve_day(tgt[0], cfg)
            d = jirapost.edit(day, tgt[1], cfg, time_spent=a.time, start=a.start, comment=a.comment, drop=a.drop,
                              restore=a.restore)
            from . import worklogattr
            if worklogattr.measured(cfg):  # shown as the post will see it (the rules and the time already in Jira
                d = jirapost.ensure(day, cfg)  # apply to an edit too), so the hash shown is one a post accepts
            drafts = [d]
        else:
            if len(tgt) > 1 or (tgt and (a.frm or a.to)):
                sys.stderr.write("usage: worklog local|show|draft [<day> | --from <day> --to <day>]\n")
                return 2
            frm = tgt[0] if tgt else (a.frm or "today")
            days = jirapost.days_of(frm, a.to or frm, cfg)
            if a.action == "local":
                from . import jiraworklog
                logs = jiraworklog.local_days(days)
                if a.json:
                    print(json.dumps(logs, indent=2))
                else:
                    for day, log in logs.items():
                        out("%s  %s of local activity" % (day, common.fmt_minutes(log["minutes"])))
                        for e in log["entries"]:
                            label = e["ticket"] or " / ".join(e["candidates"]) or "unassigned"
                            out("  %s  %s  %s  %s  %s" % (label, common.fmt_minutes(e["minutes"]),
                                e["attribution_state"], e["sync_state"], ", ".join(e["sources"])))
                        for m in log["manual"]:
                            out("  adjustment  %s  %s  %s" % (m["ticket"], m["start"] or "untimed",
                                                               common.fmt_minutes(m["minutes"])))
                return 0
            drafts = jirapost.ensure_range(days, cfg, rebuild=a.action == "draft")
    except jirapost.DraftError as ex:
        sys.stderr.write("%s\n" % ex)
        return 2
    if a.json:
        print(json.dumps({"drafts": drafts, "hash": jirapost.range_hash(drafts), "posting": jirapost.state(cfg)},
                         indent=1, ensure_ascii=False))
    else:
        out(jirapost.table(drafts, cfg))
    return 0


# --------------------------------------------------------------------------- search

def cmd_search(a):
    from . import searchidx
    q = " ".join(a.query).strip()
    if a.rebuild:
        res = searchidx.rebuild()
        out("Search index rebuilt: %d units from %d sources in %.1f s (%s)." % (
            res["units"], res["sources"], res["ms"] / 1000.0, os.path.join(common.wl("cache"), searchidx.DB_NAME)))
        if not q:
            return 0
    if not q:
        out("Nothing to search for. Usage: search <words> [--type ticket,finding,…] [--ticket KEY] [--repo NAME] "
            "[--from YYYY-MM-DD] [--to YYYY-MM-DD] [--limit N] [--offset N] [--rebuild]")
        return 0
    types = [t for t in re.split(r"[,\s]+", a.type or "") if t] or None
    bad = [t for t in types or [] if t not in searchidx.TYPE_ORDER]
    if bad:
        out("Unknown type %s. Types: %s." % (", ".join(bad), ", ".join(searchidx.TYPE_ORDER)))
        return 2
    try:
        res = searchidx.search(q, types, ticket=a.ticket, repo=a.repo, frm=getattr(a, "from"), to=a.to, limit=a.limit, offset=a.offset)
    except ValueError as e:
        out(str(e))
        return 2
    if a.json:
        out(json.dumps(res, indent=1, ensure_ascii=False))
        return 0
    if not res["total"]:
        out("No results for %r." % q)
        return 0
    h = common.home()
    out("%d result(s) for %r (%s, %d ms). Data home: %s" % (res["total"], q, res["engine"], res["took_ms"], h))
    if res["has_more"]:
        out("Continue with --offset %d." % res["next_offset"])
    elif not res["groups"]:
        out("No more results at this offset.")
    for g in res["groups"]:
        out()
        out("## %s (%d)" % (g["label"], g["count"]))
        for r in g["results"]:
            meta = " · ".join(x for x in (r["ticket"] if r["type"] != "ticket" else "", r["repo"], r["date"]) if x)
            out("- %s%s" % (r["title"], "  (%s)" % meta if meta else ""))
            if r["snippet"] and r["snippet"] != r["title"]:
                out("  %s" % r["snippet"])
            if r["path"]:
                out("  file: %s" % os.path.join(h, *r["path"].split("/")))
    return 0


# --------------------------------------------------------------------------- main

def parser():
    p = argparse.ArgumentParser(prog="chitragupta cli", description="Chitragupta commands (read-only except log, pause/resume, search --rebuild, check, worklog drafts and the typed worklog post).")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("where")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_where)
    s = sub.add_parser("today")
    s.add_argument("--date")
    s.add_argument("--no-preview", action="store_true")
    s.set_defaults(fn=cmd_today)
    s = sub.add_parser("ticket")
    s.add_argument("key", nargs="?", default="")
    s.add_argument("--json", action="store_true")
    s.add_argument("--export", action="store_true", help="save the whole ticket page as one HTML file")
    s.add_argument("--brief", action="store_true", help="write the ticket's brief now (when its inputs changed)")
    s.add_argument("--mode", choices=("full", "team", "shareable"), default="full")
    s.set_defaults(fn=cmd_ticket)
    s = sub.add_parser("branches", help="a ticket's branches, PRs and release plan; no key or a month: the release overview")
    s.add_argument("key", nargs="?", default="")
    s.add_argument("--month", default=None, help="YYYY-MM for the release overview (default: this month)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_branches)
    s = sub.add_parser("relations", help="base-branch relations: detect (read-only), show, set")
    s.add_argument("action", choices=["detect", "show", "set"])
    s.add_argument("repo", nargs="?", default="")
    s.add_argument("--json", dest="json_value", nargs="?", const="", default=None)
    s.set_defaults(fn=cmd_relations, json=False)
    s = sub.add_parser("check")
    s.add_argument("key", nargs="?", default="")
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("branch")
    s.add_argument("action", choices=("link", "unlink", "abandon", "restore", "strategy") + RELEASE_ACTIONS)
    s.add_argument("args", nargs="*")
    s.set_defaults(fn=cmd_branch)
    s = sub.add_parser("trace")
    s.add_argument("key", nargs="?", default="")
    s.set_defaults(fn=cmd_trace)
    s = sub.add_parser("hours")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--week", action="store_true")
    g.add_argument("--month", action="store_true")
    s.add_argument("--date")
    s.add_argument("--csv", action="store_true")
    s.set_defaults(fn=cmd_hours)
    s = sub.add_parser("search")
    s.add_argument("query", nargs="*")
    s.add_argument("--type", default="")
    s.add_argument("--ticket")
    s.add_argument("--repo")
    s.add_argument("--from", dest="from")
    s.add_argument("--to")
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--offset", type=int, default=0)
    s.add_argument("--json", action="store_true")
    s.add_argument("--rebuild", action="store_true")
    s.set_defaults(fn=cmd_search)
    s = sub.add_parser("log")
    s.add_argument("--today", action="store_true")
    s.add_argument("directive", nargs=argparse.REMAINDER)
    s.set_defaults(fn=cmd_log)
    s = sub.add_parser("worklog", help="the Jira worklog draft: show, draft, edit; post only from /cg:worklog-post")
    s.add_argument("action", choices=("local", "show", "draft", "edit", "post"))
    s.add_argument("target", nargs="*")
    s.add_argument("--from", dest="frm")
    s.add_argument("--to")
    s.add_argument("--time", help="edit: time spent in Jira's form (1h 30m, 2h, 45m)")
    s.add_argument("--start", help="edit: start time HH:MM")
    s.add_argument("--comment", help="edit: the comment (plain sentences)")
    s.add_argument("--drop", action="store_true", help="edit: leave this entry out of the draft")
    s.add_argument("--restore", action="store_true", help="edit: undo your drop and edits of this entry")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_worklog)
    s = sub.add_parser("share")
    s.add_argument("key", nargs="?", default="")
    s.add_argument("--sections", default="", help="comma-separated: summary,findings,requests,queries,dbflow,"
                                                 "branches,artifacts,timeline,notes, findings.<kind> or all")
    s.add_argument("--level", choices=("team", "public"))
    s.add_argument("--target")
    s.add_argument("--yes", action="store_true", help="write the bundle (without it: a preview, nothing written)")
    s.add_argument("--notes", action="store_true", help="list the team notes (read-only)")
    s.add_argument("--search", help="find shared fixes by question or diagnostic")
    s.add_argument("--sync", action="store_true", help="refresh the selected team destination without publishing")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_share)
    s = sub.add_parser("profile", help="your developer profile: show, context, candidates, discover, confirm, check")
    s.add_argument("action", nargs="?", default="show",
                   choices=("show", "context", "candidates", "discover", "confirm", "check"))
    s.add_argument("id", nargs="?", default="")
    s.add_argument("--hosts", action="store_true", help="discover: also ask gh / glab / az which account they use")
    s.add_argument("--jira", action="store_true", help="discover: one Jira lookup for your primary email")
    s.add_argument("--reveal", action="store_true", help="show emails and account ids unmasked")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_profile)
    s = sub.add_parser("progress", help="your progress: today, week, month, records, wins, pbc or reflect")
    s.add_argument("period", nargs="?", default="today", choices=("today", "week", "month", "records", "wins", "pbc", "reflect"))
    s.add_argument("text", nargs="?", default=None, help="reflect: the note (what moved forward)")
    s.add_argument("--from", dest="start", help="pbc: first profile day (YYYY-MM-DD)")
    s.add_argument("--to", dest="end", help="pbc: last profile day (default today)")
    s.add_argument("--range", dest="span", choices=("month", "quarter", "year", "90", "365"), help="pbc: default quarter")
    s.add_argument("--evidence", action="store_true", help="pbc: append the PR and commit list")
    s.add_argument("--date", help="YYYY-MM-DD (default: today)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_progress)
    s = sub.add_parser("db", help="database investigation from cached records: table, flow, flows, resolve, ingest, "
                                  "map-confirm (no query, no model)")
    s.add_argument("action", choices=("table", "flow", "flows", "resolve", "ingest", "map-confirm", "plan", "run",
                                      "status", "cancel", "investigations", "investigation", "note", "handoff",
                                      "context", "impact", "compare", "reconcile", "snapshots"))
    s.add_argument("target", nargs="*")
    s.add_argument("--env")
    s.add_argument("--kind", choices=("ticket", "api", "symbol", "table", "text"))
    s.add_argument("--cursor", help="continue a long answer (printed at its end)")
    s.add_argument("--no-save", action="store_true", help="flow: show it without saving a version")
    s.add_argument("--from", dest="map_from", action="append", default=[])
    s.add_argument("--to", dest="map_to", action="append", default=[])
    s.add_argument("--via", default="")
    s.add_argument("--transform", default="")
    s.add_argument("--note", default="")
    s.add_argument("--key", action="append", default=[],
                   help="plan: one key field as field=value (repeat). Chitragupta keeps it only until the run takes "
                        "it, but your shell may keep it in its history")
    s.add_argument("--object", help="plan: the start object (o_ ID, schema.table or connection:schema.table)")
    s.add_argument("--connection", action="append", default=[], help="plan: limit to these connections (repeat)")
    s.add_argument("--objective", help="plan: what this investigation is for")
    s.add_argument("--run", action="store_true", help="plan: run it now (the explicit execution option)")
    s.add_argument("--wait", action="store_true", help="plan --run / run: wait until the job ends")
    s.add_argument("--fingerprint", help="run: the reviewed plan's fingerprint")
    s.add_argument("--text", help="note: your notes text")
    s.add_argument("--revision", type=int, help="note: the notes' revision you edited")
    s.add_argument("--regenerate", action="store_true", help="handoff: regenerate the draft from the evidence")
    s.add_argument("--copy", action="store_true", help="handoff: print the redacted copy text")
    s.add_argument("--flow", help="context: a saved flow ID")
    s.add_argument("--investigation", help="context / plan: an investigation ID")
    s.add_argument("--change", choices=("rename", "type", "nullability", "default", "semantic", "application_only"),
                   help="impact: the kind of change")
    s.add_argument("--refresh", action="store_true", help="impact / compare: recompute from cached metadata (no query)")
    s.add_argument("--objects", action="append", default=[], help="compare: only these objects (schema.table, ...)")
    s.add_argument("--confirm", action="append", default=[],
                   help="compare: record that schema.table (=its name on the right) is the same object on both sides")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_db)
    s = sub.add_parser("companion", help="task companion text from cached records: planner, resume TICKET|w_ID, "
                                         "review, verification, handoff, changes, draft (read-only; not capture "
                                         "resume)")
    s.add_argument("action", choices=("planner", "resume", "review", "verification", "handoff", "changes", "draft"))
    s.add_argument("target", nargs="*")
    s.add_argument("--audience", choices=("pr", "qa", "session"),
                   help="draft: PR reviewer, QA tester or next developer session (prints the current version or a "
                        "preview; never saves)")
    s.add_argument("--cursor", help="continue a long answer (printed at its end)")
    s.add_argument("--group", help="planner: one stage group (new, planned, review_incomplete, in_development, "
                                   "paused, awaiting_verification, pr_review, completed)")
    s.add_argument("--privacy", action="store_true", help="hide ticket titles in summaries")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_companion)
    s = sub.add_parser("graph", help="Evidence Graph from cached records: summary, trace, changes, status (read-only); "
                                     "rebuild replaces its index")
    s.add_argument("action", choices=("summary", "trace", "changes", "status", "rebuild"))
    s.add_argument("key", nargs="?", help="the ticket (summary, trace, changes)")
    s.add_argument("--requirement", help="trace: gr_ id, alias (ac2) or R<n>")
    s.add_argument("--workflow", help="the w_ workflow an alias belongs to, when several use it")
    s.add_argument("--since", help="changes: after this journal sequence (default: the latest change)")
    s.add_argument("--cursor", help="continue a long answer (printed at its end)")
    s.add_argument("--basis", choices=("observed", "declared", "inferred", "unknown"), help="trace: links of one basis")
    s.add_argument("--history", action="store_true", help="trace: include earlier wording and superseded links")
    s.add_argument("--privacy", action="store_true", help="hide requirement text, commit subjects and PR titles")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_graph)
    for name, fn in (("pause", cmd_pause), ("resume", cmd_resume), ("status", cmd_status)):
        sub.add_parser(name).set_defaults(fn=fn)
    return p


def cmd_db(a):
    """`db …`: the database-investigation views (dbviews) as text; `ingest`, `map-confirm` and `flow` keep their
    result in data/db/. Nothing here queries a database or calls a model."""
    from . import dbaccess, dbflows, dbingest, dbviews
    cfg = common.load_config()
    text = " ".join(a.target).strip()

    def show(env):
        out(json.dumps(env, ensure_ascii=False, indent=1) if a.json else dbviews.render_text(env).rstrip())
        return 0
    from . import dbcli
    if a.action in dbcli.ACTIONS:  # record investigations (dbcli)
        try:
            return dbcli.run(a, cfg, out, show)
        except (dbviews.ViewError, dbviews.CursorError, dbflows.FlowError) as e:
            out("Not possible: %s" % e)
            return 2
    try:
        if a.action == "ingest":
            s = dbingest.run(cfg)
            if a.json:
                out(json.dumps(s, ensure_ascii=False, indent=1))
                return 0
            out("Ingested %d schema card(s), %d ticket(s)%s%s; %d source(s) unchanged, %d record(s) rejected." % (
                s["cards"], s["tickets"], ", the link map" if s["linkmap"] else "",
                ", your mappings" if s["mappings"] else "", s["unchanged"], s["rejected"]))
            for src, why in s["skipped"][:20]:
                out("  skipped %s: %s" % (src, why))
            return 0
        if a.action == "map-confirm":
            if not a.map_from or not a.map_to:
                out("Name both sides: db map-confirm --from shop.orders.id --to billing.refunds.order_ref "
                    "[--via OrderCancelled.orderRef] [--transform T] [--note N]")
                return 2
            rec = dbingest.confirm_mapping(cfg, a.map_from, a.map_to, via=a.via, transform=a.transform, note=a.note)
            dbingest.run(cfg, only={"mappings"})
            out("Recorded your mapping %s -> %s%s (You confirmed: self-reported evidence)." % (
                ", ".join(rec["from"]), ", ".join(rec["to"]), " via " + rec["via"] if rec["via"] else ""))
            return 0
        ctx = dbaccess.AccessContext(cfg)
        if a.action == "flows":
            return show(dbviews.flows_list(ctx, cursor=a.cursor, cfg=cfg))
        if not text:
            out("Name what to look up: db %s <name>" % a.action)
            return 2
        if a.action == "table":
            return show(dbviews.table_view(ctx, text, env=a.env, cursor=a.cursor, cfg=cfg))
        if a.action == "resolve":
            return show(dbviews.resolve(ctx, text, a.kind, cfg=cfg))
        r = dbviews.resolve(ctx, text, a.kind, cfg=cfg)
        start = r["data"]["start"]
        if r["data"]["state"] != "resolved" or not start:
            return show(r)
        if a.no_save or a.cursor:
            return show(dbviews.flow_view(ctx, start=start, env=a.env, cursor=a.cursor, cfg=cfg))
        f = dbflows.build_flow(ctx, start, env=a.env, save=True, cfg=cfg)
        return show(dbviews.flow_view(ctx, fid=f["id"], cfg=cfg))
    except (dbviews.ViewError, dbviews.CursorError, dbflows.FlowError, dbflows.NotFound, dbingest.MappingError) as e:
        out("Not possible: %s" % e)
        return 2


def cmd_companion(a):
    """`companion …`: the task companion's read-only text fallback (companioncli). Never global capture resume."""
    from . import companioncli
    return companioncli.run(a, out)


def cmd_graph(a):
    """`graph …`: the Evidence Graph (graphviews) as text or the JSON envelope. `rebuild` replaces Chitragupta's own
    index from cached records (never a repository, Jira or a model); everything else only reads."""
    from . import graphstore, graphviews
    cfg = common.load_config()
    key = (a.key or "").strip().upper()
    try:
        if a.action == "rebuild":
            r = graphstore.rebuild(cfg)
            if a.json:
                out(json.dumps(r, ensure_ascii=False, indent=1))
            elif r["skipped"]:
                out("skipped: %s" % r["skipped"])
            else:
                out("Rebuilt the Evidence Graph: %d built, %d re-indexed, %d unchanged%s." % (
                    len(r["built"]), len(r["recovered"]), len(r["unchanged"]),
                    ", %d failed (see the log)" % len(r["errors"]) if r["errors"] else ""))
            return 1 if r["skipped"] or r["errors"] else 0
        if a.action == "status":
            s = graphstore.stats(cfg)
            if a.json:
                out(json.dumps(s, ensure_ascii=False, indent=1))
                return 0
            if s["state"] != "ok":
                out("Evidence Graph: %s; %s visible ticket(s) waiting for the background run." % (
                    s["state"].replace("_", " "), s.get("behind", 0)))
                return 0
            out("Evidence Graph: %d ticket(s), %d nodes, %d edges, %d requirement rows; generation %d, built %s%s." % (
                s["tickets"], s["nodes"], s["edges"], s["requirements"], s["generation"], s["built_at"] or "never",
                ", full rebuild %s" % s["full_at"] if s["full_at"] else ""))
            out("Behind on %d visible ticket(s)." % s["behind"] if s["behind"] else "Up to date with its inputs.")
            if s["last_error"]:
                out("Last problem: %s" % s["last_error"])
            return 0
        if not key:
            out("Name a ticket: graph %s <KEY>" % a.action)
            return 2
        args = {"view": a.action, "ticket": key}
        for name in ("requirement", "workflow", "cursor", "basis"):
            if getattr(a, name, None):
                args[name] = getattr(a, name)
        if a.since is not None:
            args["since"] = int(a.since) if a.since.isdigit() else a.since
        if a.history:
            args["history"] = True
        if a.privacy:   # not given: the profile's privacy setting decides
            args["privacy"] = True
        env = graphviews.read(args)
        out(json.dumps(env, ensure_ascii=False, indent=1) if a.json else graphviews.render_text(env))
        return 0
    except PermissionError:
        out("Not available: %s is not one of your tickets in the current profile." % (key or "that ticket"))
        return 2
    except ValueError as e:
        out("Not possible: %s" % e)
        return 2


def cmd_share(a):
    """`share KEY` previews the bundle (nothing written); `share KEY --yes` writes it to the share target, only when
    the deny-list and secret scan pass; `share --notes` lists the team's bundles."""
    from . import share
    try:
        if a.sync:
            from . import teamnotes
            cfg = common.load_config()
            res = teamnotes.sync(share.resolve_target(a.target, cfg), cfg)
            if res["ok"] and share._conf(cfg).get("debug_hints") is True:
                teamnotes.index_hints(cfg)
            out(json.dumps(res) if a.json else res.get("error") or "Team notes refreshed.")
            return 0 if res["ok"] else 1
        if a.search:
            from . import teamsearch
            try:
                out(teamsearch.for_assistant(a.search, common.load_config(), a.target, a.json))
            except ValueError as e:
                out(str(e))
                return 2
            return 0
        if a.notes:
            notes = share.team_notes(a.target)
            if a.json:
                out(json.dumps(notes, indent=1, ensure_ascii=False))
                return 0
            if not notes:
                out("No team notes yet (targets: %s)." % (", ".join("%s%s" % (t.get("name"), " — " + t["problem"]
                                                                              if t["problem"] else "")
                                                                   for t in share.targets()) or "none configured"))
            for n in notes:
                out("%s  %s  %-6s %s%s  %s" % (n["at"].replace("T", " "), n["key"], n["level"], n["title"][:60],
                                               " · " + n["by"] if n["by"] else "", n["readme"]))
            return 0
        if not a.key:
            out("Name a ticket: share ABC-1001 [--sections …] [--level team|public] [--target NAME] [--yes]")
            return 2
        if a.yes:
            res = share.share(a.key, a.sections or None, a.level, a.target)
        else:
            targets = share.targets()
            selected = share.resolve_target(a.target) if a.target or targets else {}
            res = share.preview(a.key, a.sections or None, a.level or selected.get("default_level"))
    except share.ShareError as e:
        out("Not shared: %s" % e)
        return 2
    if a.json:
        out(json.dumps(res, indent=1, ensure_ascii=False, default=str))
        return 0 if not res["blocked"] else 1
    out("%s · level %s · sections: %s" % (res["key"], res["level"], ", ".join(res["sections"])))
    for sid, text in res["removed_text"].items():
        if text:
            out("  removed from %s: %s" % (sid, text))
    out("  never included: " + ", ".join(res["never"]))
    if res["blocked"]:
        out("BLOCKED, nothing written:")
        for p in res["problems"]:
            out("  - " + p)
        for h in res["hits"][:20]:
            out("  - %s %s line %s: %s (%s)" % (h["section"], h["file"], h["line"], h["kind"], h["rule"]))
        return 1
    if not a.yes:
        out("")
        out(res["markdown"])
        out("Preview only; add --yes to write it to the share target.")
        return 0
    out("Written: %s" % res["path"])
    if res.get("committed"):
        out("Committed%s" % (" and pushed" if res["pushed"] else "; push failed: %s" % res["push_error"]))
    return 0 if res["ok"] else 1


def cmd_progress(a):
    """`progress [today|week|month|records|wins] [--date D] [--json]` your recorded progress (no model call, no email
    or account id); `progress reflect "text" [--date D]` saves your note for the day (self-reported, local only)."""
    from . import progress
    cfg = common.load_config()
    if a.period == "pbc":
        from . import pbc
        if a.text or (a.date and a.end) or (a.start and a.span):
            out("Use --from or --range for the start and --to for the end.")
            return 2
        try:
            review = pbc.report(cfg, a.start, a.end or a.date, period=a.span or "quarter")
        except ValueError as e:
            out(str(e))
            return 2
        out(json.dumps(review, indent=1, ensure_ascii=False) if a.json else
            (review["summary"] + (review["appendix"] if a.evidence else "")).rstrip())
        return 0
    if a.start or a.end or a.span or a.evidence:
        out("Use the review options with progress pbc.")
        return 2
    if a.period == "reflect":
        if a.text is None:
            rec = progress.read_reflection(a.date or progress.Ctx(cfg).today)
            out(rec["text"] if rec else "No note for that day yet.")
            return 0
        try:
            rec = progress.save_reflection(a.date or progress.Ctx(cfg).today, a.text)
        except ValueError as e:
            out("Not saved: %s" % e)
            return 2
        out("Saved your note (%d characters, kept on this machine only)." % len(rec["text"]))
        return 0
    if a.json:
        fn = {"today": lambda: progress.today(cfg, day=a.date), "week": lambda: progress.week(cfg, a.date),
              "month": lambda: progress.month(cfg, (a.date or "")[:7] or None), "records": lambda: progress.records_answer(cfg),
              "wins": lambda: progress.weekly_wins(cfg, a.date)}[a.period]
        out(json.dumps(fn(), indent=1, ensure_ascii=False))
        return 0
    out(progress.markdown(a.period, a.date, cfg).rstrip())
    return 0


def cmd_profile(a):
    """`profile show [--reveal]` your profile and what is unresolved per provider; `profile candidates` the identity
    suggestions with their provenance; `profile discover [--hosts] [--jira]` refreshes them (git config always, the
    host CLIs' signed-in accounts with --hosts, one budgeted Jira lookup with --jira); `profile confirm <id>` makes one
    yours through the settings write path; `profile check` the status per provider. Emails and ids are masked unless
    --reveal (the output may land in a transcript)."""
    from . import profile
    cfg = common.load_config()
    mask = (lambda x: x) if a.reveal else profile.mask
    if a.action == "context":
        # Explicit preview from settings, including when automatic session context is off.
        text = profile.context_text(cfg)
        if a.json:
            out(json.dumps({"context": text, "session_context": profile.settings(cfg)["session_context"]},
                           ensure_ascii=False))
        else:
            out(text or "No profile summary yet. Add your role or current focus on the Profile page.")
        return 0
    if a.action == "confirm":
        if not a.id:
            out("Name the suggestion: profile confirm <id> (ids: profile candidates).")
            return 2
        try:
            res = profile.confirm(a.id, cfg)
        except ValueError as e:
            out("Not confirmed: %s" % e)
            return 2
        out("Confirmed (%d change%s recorded; undo it on the Settings page)." % (
            len(res["changes"]), "" if len(res["changes"]) == 1 else "s"))
        return 0
    if a.action == "discover":
        if a.jira:
            os.environ["CHITRAGUPTA_MCP_MANUAL"] = os.environ["WORKLOG_MCP_MANUAL"] = "1"  # asked for: outside the budget
        res = profile.discover(cfg, hosts_too=a.hosts, jira=a.jira,
                               health=common.read_json(common.wl("health.json"), {}) or {})
        out("%d suggestion(s)%s." % (len(res["candidates"]), "; problems: " + "; ".join(
            "%s: %s" % kv for kv in sorted(res["errors"].items())) if res["errors"] else ""))
        a.action = "candidates"
        cfg = common.load_config()
    if a.action == "candidates":
        c = profile.read_candidates(cfg)
        if not a.reveal:
            c = profile.masked_candidates(c)
        if a.json:
            out(json.dumps(c, indent=1, ensure_ascii=False))
            return 0
        if not c["candidates"]:
            out("No suggestions yet: run profile discover (add --hosts for your Git host accounts).")
        for x in c["candidates"]:
            what = x["value"] if x["kind"] == "email" else "%s %s %s" % (
                x["provider"], x["instance"], x.get("login") or x.get("id") or "")
            state = "confirmed" if x["confirmed"] else ("bot: can't be confirmed" if x["bot"] else
                                                       "confirm with: profile confirm %s" % x["cid"])
            out("- %s  %s  (from %s) · %s" % (x["cid"], what, x["source"], state))
        return 0
    st = profile.status(cfg)
    if a.json:
        out(json.dumps(st, indent=1, ensure_ascii=False))
        return 0
    if a.action == "show":
        p = profile.load(cfg)
        out("Profile: %s%s" % (p["display_name"] or "(no name)", " · " + mask(p["email"]) if p["email"] else ""))
        out("Commit emails: %s" % (", ".join(mask(e) for e in p["aliases"]) or "none confirmed"))
        accts = [a_ for a_ in p["accounts"]] + ([p["jira"]] if p["jira"] and p["jira"].get("legacy") else [])
        for x in accts:
            login = x.get("login") or ""
            who = mask(login) if "@" in login else login or mask(x["id"])
            out("Account: %s %s %s" % (x["provider"], x["instance"] or "(any instance)", who))
        s = p["settings"]
        if s["role"]:
            out("Role: %s" % s["role"])
        if s["technologies"]:
            out("Tech stack: %s" % ", ".join(map(str, s["technologies"])))
        if s["focus"]:
            out("Focus: %s" % s["focus"])
        out("Profile at session start: %s (preview with profile context)" % ("on" if s["session_context"] else "off"))
    for k in ("git", "jira"):
        out("%s: %s — %s" % ("Git" if k == "git" else "Jira", st[k]["state"], st[k]["why"]))
    for h in st["hosts"]:
        out("%s %s: %s — %s" % (h["provider"], h["instance"], h["state"], h["why"]))
    out("Time zone: %s — %s" % (st["timezone"]["state"], st["timezone"]["why"]))
    out("History: %s" % st["coverage"]["label"])
    return 0


def _check_date(s):
    if s:
        try:
            _dt.date.fromisoformat(s)
        except ValueError:
            raise SystemExit("bad date %r (use YYYY-MM-DD)" % s)


def main(argv):
    a = parser().parse_args(argv)
    if isinstance(getattr(a, "key", None), str) and SKILL_PLACEHOLDER.match(a.key.strip()):
        a.key = ""  # no argument typed: `/cg:branches` is then the release overview, `/cg:ticket` asks for a key
    _check_date(getattr(a, "date", None))
    try:
        return a.fn(a)
    except common.Unreadable as e:
        print("%s; try again in a moment" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    sys.exit(main(sys.argv[1:]))
