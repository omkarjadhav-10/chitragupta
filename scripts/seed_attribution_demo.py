"""Seed a throwaway data home with the branch-switch example of Jira-aware attribution (synthetic data only).

    python scripts/seed_attribution_demo.py [--home .dev-attr-demo] [--day 2026-11-04] [--scenario branch-switch|ac01]

Writes, into a NEW folder inside this checkout (it refuses anything else):
  .worklog/config.json            ticket prefix ABC, the Jira MCP marked on (no job is ever run here), a confirmed
                                  synthetic Jira account, the default development statuses; posting stays off
  .worklog/raw/<day>/s1.jsonl     one session: 50 min on ABC-1001's branch, 25 min on a colleague's ABC-1002 branch,
                                  15 min back on ABC-1001
  data/jira/_worklog/tickets.json the background read's record: ABC-1001 yours and In Development, ABC-1002 someone
                                  else's

Then, with CHITRAGUPTA_HOME pointing at that folder, `hooks/run.py cli worklog show <day>` (what /cg:worklog runs)
shows the draft: ABC-1001 1h 30m, no ABC-1002 entry. Nothing here calls Jira, a Git host, Slack or a model.

--scenario ac01 (acceptance scenario AC-01) words the middle turn as a comparison that names ABC-1002 first ("Check
ABC-1002 to confirm how the validation works for ABC-1001.") and adds the day's worklog lines
(data/days/<yyyy>/<day>.json): two for ABC-1001, and for ABC-1002 one plain investigation line and one claim ("Fixed
the rule engine and raised a PR for ABC-1002."). The draft is one ABC-1001 entry of 1h 30m whose comment describes the
comparison and carries no ABC-1002 key or claim.
"""
import argparse
import datetime as dt
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def at(day, hh, mm):
    return dt.datetime.combine(dt.date.fromisoformat(day), dt.time(hh, mm)).astimezone()


def write(path, obj=None, lines=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        if lines is not None:
            f.write("".join(json.dumps(x) + "\n" for x in lines))
        else:
            json.dump(obj, f, indent=1)


def turn(sid, day, hh, mm, minutes, branch, prompt, repo):
    t0 = at(day, hh, mm)
    rows = [{"ts": t0.isoformat(), "event": "user-prompt", "session_id": sid, "branch": branch, "repo_root": repo,
             "cwd": repo, "payload": {"prompt": prompt}}]
    for i in range(1, minutes // 5):  # one event every 5 minutes; the 5-minute tail closes the turn exactly
        rows.append({"ts": (t0 + dt.timedelta(minutes=5 * i)).isoformat(), "event": "post-tool", "session_id": sid,
                     "branch": branch, "repo_root": repo, "cwd": repo, "payload": {}})
    return rows


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--home", default=os.path.join(ROOT, ".dev-attr-demo"))
    p.add_argument("--day", default="2026-11-04")
    p.add_argument("--scenario", choices=("branch-switch", "ac01"), default="branch-switch")
    a = p.parse_args(argv)
    home = os.path.abspath(a.home)
    if os.path.commonpath([home, ROOT]) != ROOT or home == ROOT:
        sys.exit("refused: the demo home must be a folder inside this checkout (it is never your real data home)")
    if os.path.exists(home) and os.listdir(home):
        sys.exit("refused: %s exists and is not empty (pick a new folder or remove it)" % home)
    day = a.day
    repo = "C:/work/shop-api" if os.name == "nt" else "/work/shop-api"
    write(os.path.join(home, ".worklog", "config.json"), {
        "ticket_prefixes": ["ABC"], "day_starts_at": "07:00",
        "capture_scope": {"include_paths": [], "exclude_paths": []},
        "mcp": {"daily_call_budget": 10, "jira": {"enabled": True, "worklog_post": False}},
        "profile": {"accounts": [{"provider": "jira", "instance": "acme.test", "id": "jira-me"}],
                    "jira_projects": ["ABC"]},
        "jira_worklog": {"attribution": {"dev_statuses": ["In Development"],
                                         "completed_statuses": ["Development Completed"]}}})
    if a.scenario == "ac01":
        rows = (turn("s1", day, 10, 0, 50, "feature/ABC-1001-validation", "Start the order form validation change.", repo)
                + turn("s1", day, 10, 50, 25, "feature/ABC-1002-rules",
                       "Check ABC-1002 to confirm how the validation works for ABC-1001.", repo)
                + turn("s1", day, 11, 15, 15, "feature/ABC-1001-validation", "Apply the missing check here.", repo))

        def ln(h, m, h2, m2, text):
            return {"from": at(day, h, m).isoformat(timespec="seconds"),
                    "to": at(day, h2, m2).isoformat(timespec="seconds"), "line": text}
        write(os.path.join(home, "data", "days", day[:4], day + ".json"), {"date": day, "worklog_lines": {
            "ABC-1001": [ln(10, 0, 10, 45, "Updated the order form validation."),
                         ln(11, 15, 11, 28, "Added the missing check to the order form.")],
            "ABC-1002": [ln(10, 50, 11, 10, "Checked how the validation works on a related branch and identified the "
                                            "missing check."),
                         ln(10, 52, 11, 12, "Fixed the rule engine and raised a PR for ABC-1002.")]}})
    else:
        rows = (turn("s1", day, 10, 0, 50, "feature/ABC-1001-cache", "Start the cache expiry change for the order list.",
                     repo)
                + turn("s1", day, 10, 50, 25, "feature/ABC-1002-evict",
                       "Check out their branch and see how eviction is done there.", repo)
                + turn("s1", day, 11, 15, 15, "feature/ABC-1001-cache", "Back on my branch: apply the same approach here.",
                       repo))
    write(os.path.join(home, ".worklog", "raw", day, "s1.jsonl"), lines=rows)
    write(os.path.join(home, "data", "jira", "_worklog", "tickets.json"), {
        "v": 1, "read_at": at(day, 19, 0).isoformat(timespec="seconds"), "binding": "jira-me", "error": None,
        "issues": {
            "ABC-1001": {"status": "In Development", "status_id": "", "assignee_me": True, "match": True,
                         "history": True, "assignee_history": [],
                         "status_history": [{"at": at(day, 9, 0).isoformat(timespec="seconds"), "from": "To Do",
                                             "to": "In Development"}]},
            "ABC-1002": {"status": "In Development", "status_id": "", "assignee_me": False, "match": False,
                         "history": True, "assignee_history": [], "status_history": []}}})
    print("Seeded %s for %s." % (home, day))
    print("Next (PowerShell, from the repo root):")
    print('  $env:CHITRAGUPTA_HOME = "%s"' % home)
    print('  $env:CHITRAGUPTA_USER_DIR = "%s"' % os.path.join(ROOT, ".dev-user"))
    print('  $env:CHITRAGUPTA_CLAUDE_DIR = "%s"' % os.path.join(ROOT, ".dev-claude"))
    print('  $env:CHITRAGUPTA_NO_TASK = "1"')
    print("  py -3 hooks/run.py cli worklog show %s" % day)
    return 0


if __name__ == "__main__":
    sys.exit(main())
