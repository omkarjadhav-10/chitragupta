"""A message that is due goes out before the slow steps of a background run and within its time, and one that failed is
tried again after growing waits (stdlib unittest, synthetic data only: ABC-…; Slack, Jira and the model are stubs).
"""
import datetime as dt
import json
import os
import subprocess
import time
import unittest
from unittest import mock

from tests.support import PY, ROOT, Isolated, write_config
from tests.test_tick_checkpoint import TickCase
from tests.test_upgrade02 import AgentCase, at

THU, D = "2026-10-15", "2026-10-16"  # D is a Friday
SLACK = {"self_user_id": "U000TEST", "send_tool": "mcp__slack__slack_send_message", "mode": "strict"}
SLOW = ["branches", "activity", "curate", "pathcheck", "jobs"]
KEYS = ("ABC-1001", "ABC-1002", "ABC-1003")


class RunCase(TickCase):
    """Whole background runs on a Friday evening. `order` is what they did; `during[step]` is called in that step."""

    def setUp(self):
        self.t = at(D, 20, 5)
        clock = mock.patch("chitragupta.common.now", side_effect=lambda: self.t)
        clock.start()
        self.addCleanup(clock.stop)
        super().setUp()
        from chitragupta import common, extract
        write_config(self.home, dict(common.read_json(common.wl("config.json")), jira_worklog={"slack": SLACK}))
        self.order, self.during, self.sent = [], {}, []
        self.slack = {"ok": True, "ts": "1.2"}

        def did(name):
            self.order.append(name)
            self.during.get(name, lambda: None)()
        for target, name in (("agent.Agent.run_branches", "branches"), ("activity.tick", "activity"),
                             ("features.Features.curate_and_generate", "curate"), ("pathcheck.run", "pathcheck"),
                             ("kbjobs.KBJobs.tick", "jobs")):
            self.patch("chitragupta." + target, lambda *a, _name=name, **k: did(_name))

        def send(cfg, text, health):
            self.sent.append(text)
            did("send")
            return dict(self.slack)
        self.patch("chitragupta.slack.send", send)

        def model(kind, text, cfg, timeout=None, **kw):
            did(" ".join([kind] + [k for k in KEYS if k in text][:1]))
            return {"items": []}, 0.0
        extract.call_claude = model  # TickCase puts the real one back

    def patch(self, target, new):
        p = mock.patch(target, new)
        p.start()
        self.addCleanup(p.stop)

    def clock(self, hh, mm):
        self.t = at(D, hh, mm)

    def worked(self, ticket="ABC-1001", hh=10, sid="s1", day=D, command=None):
        """Two hours of work on a ticket that no summary covers yet."""
        from chitragupta import common
        p = common.wl("raw", day, sid + ".jsonl")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            for k in range(24):
                ev = {"ts": (at(day, hh, 0) + dt.timedelta(minutes=5 * k)).isoformat(timespec="seconds"), "source": "hook",
                      "event": "user-prompt", "session_id": sid, "cwd": self.work, "repo_root": self.work,
                      "branch": "feature/%s-null-check" % ticket, "payload": {"prompt": ticket + " why does checkout fail?"}}
                if command and k == 1:
                    ev.update(event="post-tool", payload={"tool": "Bash", "input": {"command": command}})
                f.write(json.dumps(ev) + "\n")

    def inbox(self, line):
        from chitragupta import common
        with open(common.hp("inbox.md"), "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def run_once(self, minutes_old=0, limited=True):
        """One scheduled run, its process already `minutes_old` when it begins. `limited`: the scheduler ends it at 20."""
        from chitragupta import agent
        self.order.clear()
        with mock.patch.object(agent, "hard_limited", return_value=limited), \
                mock.patch.object(agent.Agent, "began", time.monotonic() - 60 * minutes_old):
            self.assertEqual(agent.cmd_tick(), 0)
        return self.order

    def health(self):
        from chitragupta import common
        return common.read_json(common.wl("health.json"))

    def branches_seen(self):
        """The branches of the git commands saved for the branch step."""
        from chitragupta import common, gittrack
        root = common.hp("data", "git")
        return [e["branch"] for name in (os.listdir(root) if os.path.isdir(root) else [])
                for e in gittrack.RepoData(name).events()]


class MessageFirst(RunCase):
    def test_it_goes_before_the_slow_steps(self):
        self.worked()
        self.inbox("time: %s 18:30 1h ABC-1002 Met the team." % D)
        self.clock(19, 55)
        self.assertEqual(self.run_once(), ["extract ABC-1001"] + SLOW)
        self.worked(hh=17)
        self.clock(20, 1)
        self.assertEqual(self.run_once(), ["extract ABC-1001", "send"] + SLOW)
        self.assertIn("ABC-1001", self.sent[0])
        self.assertIn("Met the team.", self.sent[0])

    def test_what_came_in_since_the_last_run_is_in_it(self):
        self.inbox("time: %s 18:30 1h ABC-1002 Met the team." % D)
        self.assertEqual(self.run_once(), ["send"] + SLOW)
        self.assertIn("Met the team.", self.sent[0])

    def test_a_resend_line_goes_before_the_work_that_waits(self):
        self.worked("ABC-1001", day=THU)
        self.worked("ABC-1003", sid="s3")
        self.inbox("time: %s 11:30 1h ABC-1002 Met the team." % D)
        self.inbox("- resend: " + D)
        self.clock(15, 0)
        self.assertEqual(self.run_once()[:3], ["extract ABC-1003", "send", "extract ABC-1001"])
        self.assertIn("Met the team.", self.sent[0])

    def test_a_line_that_fails_counts_once_a_run(self):
        """A run reads inbox.md more than once."""
        from chitragupta import agent
        self.worked()
        self.inbox("resend: " + D)
        with mock.patch.object(agent.Agent, "_inbox_line", side_effect=OSError("denied")):
            for n in (1, 2):
                self.run_once()
                self.assertEqual(list(self.state()["inbox_retries"].values()), [n])
        self.assertEqual(self.run_once(), ["send"] + SLOW)
        self.assertNotIn("inbox_retries", self.state())

    def test_a_run_going_at_send_at_sends_between_two_sessions(self):
        self.worked("ABC-1001", sid="s1", day=THU)
        self.worked("ABC-1002", sid="s2", day=THU, hh=14)
        self.worked("ABC-1003", sid="s3")
        self.clock(19, 58)
        self.during["extract ABC-1001"] = lambda: self.clock(20, 1)
        self.assertEqual(self.run_once()[:5], ["extract ABC-1001", "extract ABC-1003", "send", "extract ABC-1002",
                                               "branches"])

    def test_a_run_going_at_send_at_sends_after_the_step_it_is_in(self):
        from chitragupta import jiraworklog
        self.worked()
        self.clock(19, 50)
        self.run_once()
        for step, after in (("branches", 1), ("activity", 2), ("curate", 4), ("pathcheck", 4), ("jobs", 5)):
            self.clock(19, 58)
            self.during = {step: lambda: self.clock(20, 1)}
            self.assertEqual(self.run_once(), SLOW[:after] + ["send"] + SLOW[after:], step)
            os.remove(jiraworklog.sheet_path(D))

    def test_the_hourly_release_check_waits_for_it(self):
        """It goes through every repository and asks Jira, ahead of the other slow steps. A message that becomes due
        meanwhile is next."""
        from chitragupta import common
        write_config(self.home, dict(common.read_json(common.wl("config.json")), releases={"enabled": True}))

        def sync(agent):
            self.order.append("releases")
            self.during.get("releases", lambda: None)()
        self.patch("chitragupta.personalrelease.sync", sync)
        self.worked("ABC-1001", day=THU)
        self.worked("ABC-1003", sid="s3")
        self.clock(19, 58)
        self.during["releases"] = lambda: self.clock(20, 1)
        self.assertEqual(self.run_once()[:4], ["releases", "extract ABC-1003", "send", "extract ABC-1001"])
        self.during.clear()
        self.inbox("resend: " + D)
        self.assertEqual(self.run_once()[:2], ["send", "releases"])

    def test_a_run_that_is_nearly_over_leaves_it_to_the_next(self):
        """Its slow steps end there, and the git commands only this run saw are kept for them."""
        self.worked(command="git checkout -b feature/ABC-1002-totals")
        self.assertEqual(self.run_once(minutes_old=10), ["pathcheck"])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.branches_seen(), ["feature/ABC-1002-totals"])
        self.t += dt.timedelta(minutes=5)
        self.assertEqual(self.run_once(), ["extract ABC-1001", "send"] + SLOW)

    def test_your_branch_decisions_are_kept_for_the_next_branch_step(self):
        from chitragupta import sources
        scan = sources.scan_inbox

        def late(*a, only=None, **k):  # the message becomes due as this run reads inbox.md: no time for the branches
            if not only:
                self.clock(20, 1)
            return scan(*a, only=only, **k)
        self.patch("chitragupta.sources.scan_inbox", late)
        self.inbox("branch-link: ABC-1002 shop feature/totals")
        self.clock(19, 58)
        self.assertEqual(self.run_once(minutes_old=10), ["pathcheck"])
        self.assertEqual(self.state()["branches_left"], {"tickets": ["ABC-1002"], "force": ["ABC-1002"]})

    def test_what_only_this_run_saw_is_saved_before_it_sends(self):
        """The scheduler can end a run in any step."""
        self.worked(command="git checkout -b feature/ABC-1002-totals")
        self.inbox("branch-link: ABC-1002 shop feature/totals")
        saved = {}
        self.during["send"] = lambda: saved.update(git=self.branches_seen(), decided=self.state().get("branches_left"))
        self.run_once()
        self.assertEqual(saved, {"git": ["feature/ABC-1002-totals"],
                                 "decided": {"tickets": ["ABC-1002"], "force": ["ABC-1002"]}})

    def test_git_commands_that_cannot_be_saved_hold_up_no_step(self):
        self.worked(command="git checkout -b feature/ABC-1002-totals")
        with mock.patch("chitragupta.gittrack.RepoData.append_events", side_effect=OSError("denied")):
            self.assertEqual(self.run_once(), ["extract ABC-1001", "send"] + SLOW)
        self.assertIn("denied", self.health()["step_errors"]["git_events"]["error"])
        self.run_once()
        self.assertFalse(self.health()["step_errors"])

    def test_a_long_run_still_sends_where_nothing_stops_it(self):
        """Without the scheduler's limit (macOS): no new model work after 15 minutes, but the message goes out."""
        self.worked()
        self.assertEqual(self.run_once(minutes_old=16, limited=False), ["send", "branches", "activity", "pathcheck"])
        self.assertIn("ABC-1001", self.sent[0])

    def test_one_that_becomes_due_while_another_is_sent_follows_at_once(self):
        from chitragupta import jiraworklog
        self.worked()
        self.inbox("resend: " + D)
        self.clock(19, 59)
        self.during["send"] = lambda: self.clock(20, 1)
        self.assertEqual(self.run_once(), ["extract ABC-1001", "send", "send"] + SLOW)
        self.assertEqual([v["why"] for v in jiraworklog.load_sheet(D)["versions"]], ["resend", "first"])

    def test_a_run_stopped_after_the_send_applies_no_resend_line_twice(self):
        from chitragupta import common
        self.worked()
        self.clock(15, 0)
        self.run_once()
        self.inbox("resend: " + D)
        disk = {}
        self.during["send"] = lambda: disk.update(self.state())
        self.assertEqual(self.run_once(), ["send"] + SLOW)
        common.write_json(common.wl("state.json"), disk)  # what the scheduler's stop would have left behind
        self.assertEqual(self.run_once(), SLOW)

    def test_the_days_page_is_owed_from_the_moment_it_is_sent(self):
        self.worked()
        self.clock(19, 50)
        self.run_once()  # writes the page of what there is
        owed = {}
        for step in ("send", "branches"):
            self.during[step] = lambda step=step: owed.update({step: D in (self.state().get("unrendered") or {}).get("days", ())})
        self.clock(20, 1)
        self.run_once()
        self.assertEqual(owed, {"send": False, "branches": True})

    def test_a_day_that_stays_due_holds_up_no_step(self):
        """Whatever keeps it due, a run stops for it only a few times and still does the rest."""
        from chitragupta import agent, jiraworklog
        with mock.patch.object(jiraworklog.JiraWorklog, "tick", lambda j: self.order.append("worklog")):
            self.assertEqual(self.run_once(), ["worklog"] * agent.MESSAGE_ROUNDS + SLOW[:-1] + ["worklog", "jobs"])

    def test_a_message_step_that_fails_is_tried_once_more_at_the_end(self):
        from chitragupta import jiraworklog

        def broken(j):
            self.order.append("worklog")
            raise RuntimeError("calendar.json is locked")
        with mock.patch.object(jiraworklog.JiraWorklog, "tick", broken):
            self.assertEqual(self.run_once(), ["worklog"] + SLOW[:-1] + ["worklog", "jobs"])
        self.assertIn("calendar.json is locked", self.health()["step_errors"]["worklog"]["error"])

    def test_a_scan_that_fails_does_not_hold_it_up(self):
        """The run ends with that error, as its sources step meets it again, and no warning stays behind."""
        from chitragupta import agent
        self.worked()
        with mock.patch("chitragupta.sources.mark_commits_seen", side_effect=OSError("denied")):
            self.assertEqual(agent.cmd_tick(), 1)
        self.assertEqual(self.order, ["extract ABC-1001", "send"])
        self.run_once()
        self.assertFalse(self.health()["step_errors"])

    def test_a_day_that_cannot_be_read_holds_up_no_step(self):
        from chitragupta import jiraworklog
        self.worked()
        with mock.patch.object(jiraworklog.JiraWorklog, "due_days", side_effect=OSError("denied")):
            self.assertEqual(self.run_once(), ["extract ABC-1001"] + SLOW)
        self.assertIn("denied", self.health()["step_errors"]["worklog"]["error"])

    def test_work_you_do_during_the_slow_steps_counts_in_the_steps_after_them(self):
        """The worklog's step runs twice then: the second one, and the jobs, don't go by what the first one measured."""
        from chitragupta import agent, worklogrefresh
        self.worked()
        a = agent.Agent()
        first = worklogrefresh.work(a, [D])[D]
        self.worked(hh=17)
        again = worklogrefresh.work(a, [D])[D]
        self.assertEqual((first["last"][11:16], again["last"][11:16]), ("11:55", "18:55"))
        self.assertEqual(again["rev"], worklogrefresh.work(agent.Agent(), [D])[D]["rev"])

    def test_nothing_goes_first_while_the_worklog_is_off_or_the_recorder_paused(self):
        from chitragupta import agent, common
        self.assertTrue(agent.Agent().message_due())
        open(common.wl("PAUSED"), "w").close()
        self.assertFalse(agent.Agent().message_due())
        os.remove(common.wl("PAUSED"))
        write_config(self.home, dict(common.read_json(common.wl("config.json")), jira_worklog={"enabled": False}))
        self.assertFalse(agent.Agent().message_due())

    def told_by(self, step):
        """One run that reaches send_at inside `step`: what the step was told before that and after it."""
        told = []

        def run(*a):
            give_way = a[-1]
            told.append(give_way())
            self.clock(20, 1)
            told.append(give_way())
        self.clock(19, 58)
        self.patch("chitragupta." + step, run)
        self.worked()
        self.run_once()
        return told

    def test_the_background_jobs_are_told_when_one_becomes_due(self):
        self.assertEqual(self.told_by("kbjobs.KBJobs.tick"), [False, True])
        self.assertEqual(self.order[-2:], ["pathcheck", "send"])

    def test_the_sorting_of_requests_is_told_as_well(self):
        self.assertEqual(self.told_by("features.Features.curate_and_generate"), [False, True])
        self.assertEqual(self.order[-3:], ["pathcheck", "send", "jobs"])


class Limits(RunCase):
    """Nothing read before a message can hold it up, and what was cut short for it counts as no failure."""

    def test_each_part_of_a_message_has_its_time(self):
        from chitragupta import agent, common, extract, jiraworklog, mcpjobs
        self.worked()
        cfg = common.read_json(common.wl("config.json"))
        cfg["mcp"]["jira"]["enabled"] = True
        write_config(self.home, dict(cfg, jira_worklog={"slack": SLACK, "attribution": {"enabled": False}}))
        left = {}

        def part(name, out=None):
            def run(*a, **k):
                left.setdefault(name, extract.seconds_left())
                return out
            return run
        describe = jiraworklog.JiraWorklog.describe

        def wording(j, *a, **k):
            left.setdefault("wording", extract.seconds_left())
            return describe(j, *a, **k)
        self.during["send"] = part("send")
        for age, want in ((0, {"summaries": 210, "jira read": 420, "jira facts": 420, "wording": 930, "send": 1110}),
                          (8, {"summaries": 135, "jira read": 270, "jira facts": 270, "wording": 450, "send": 630})):
            with mock.patch.object(agent.Agent, "run_extractions", part("summaries")), \
                    mock.patch("chitragupta.kbjobs.KBJobs.pre_send_read", part("jira read", 0)), \
                    mock.patch.object(mcpjobs, "jira_evening", part("jira facts", {"comments": [], "worklogs": [],
                                                                                   "status_changes": []})), \
                    mock.patch.object(jiraworklog.JiraWorklog, "describe", wording):
                self.assertEqual(self.run_once(minutes_old=age), ["send"] + SLOW)
            for name, s in want.items():
                self.assertAlmostEqual(left[name], s, delta=60, msg="%s of a run %d minutes old" % (name, age))
            left.clear()
            os.remove(jiraworklog.sheet_path(D))
        self.assertEqual(extract.seconds_left(), float("inf"))

    def test_a_summary_cut_short_is_no_failure(self):
        from chitragupta import agent, extract
        self.worked()
        a = agent.Agent()
        a.ingest()

        def slow(kind, text, cfg, timeout=None, **kw):
            self.order.append("extract")
            raise extract.ExtractError("claude rc=124: timeout after 210s")
        extract.call_claude = slow
        with extract.until(time.monotonic() + extract.SHORTEST_S - 1):
            a.run_extractions(only_day=D, any_size=True)
        self.assertEqual(self.order, [])  # too little time: not started
        with mock.patch.object(extract, "room", return_value=True), extract.until(time.monotonic()):
            a.run_extractions(only_day=D, any_size=True)
        s = a.state["sessions"]["s1"]
        self.assertEqual((self.order, s.get("fail")), (["extract"], None))
        self.assertGreater(s["pending_chars"], 0)  # the next run summarises it
        a.run_extractions(only_day=D, any_size=True)
        self.assertEqual(s["fail"]["n"], 1)  # the same error without that limit is one

    def test_a_message_composed_too_late_waits_for_the_next_run(self):
        """The computer slept while it was composed: a send the scheduler cuts off could reach you twice."""
        from chitragupta import agent, jiraworklog
        self.worked()
        a = agent.Agent()
        a.ingest()
        build = a.jwl.build

        def slept(*x, **k):
            res = build(*x, **k)
            a.hard_deadline = time.monotonic() + 60
            return res
        a.jwl.build = slept
        a.jwl.tick()
        self.assertEqual((self.sent, jiraworklog.load_sheet(D)), ([], {}))
        self.assertEqual(self.run_once(), ["send"] + SLOW)


class TimeLeft(Isolated, unittest.TestCase):
    """extract.until: one end time for the calls made in a block (MCP jobs: test_audit_jobs)."""

    def setUp(self):
        self.isolate()
        from chitragupta import slack
        slack._run = self._real_mcp[2]  # the real sender, its claude process replaced (calls); restored by Isolated

    def test_the_earlier_end_counts(self):
        from chitragupta import extract
        self.assertEqual((extract.cap(600), extract.room(), extract.over()), (600, True, False))
        now = time.monotonic()
        with extract.until(now + 300):
            self.assertAlmostEqual(extract.cap(600), 300, delta=5)
            self.assertEqual(extract.cap(120), 120)
            with extract.until(now + 900):
                self.assertAlmostEqual(extract.seconds_left(), 300, delta=5)
            with extract.until(now + 30):
                self.assertFalse(extract.room())
                self.assertFalse(extract.over())
            with extract.until(now - 1):
                self.assertTrue(extract.over())
                self.assertEqual(extract.cap(600), 1)
            self.assertTrue(extract.room())
        self.assertEqual(extract.cap(600), 600)

    def calls(self, answer):
        """commands.run answers `answer`; -> the timeouts it was given. Works where Claude Code isn't installed (CI)."""
        from chitragupta import extract
        from chitragupta.safety import claude, commands
        seen = []

        def run(args, purpose, timeout=None, **k):
            seen.append(timeout)
            return answer
        for p in (mock.patch.object(commands, "run", run), mock.patch.object(claude, "build", return_value=["claude"]),
                  mock.patch.object(extract, "resolve_claude", return_value=["claude"])):
            p.start()
            self.addCleanup(p.stop)
        return seen

    def test_every_claude_call_ends_with_it(self):
        from chitragupta import extract, slack
        cfg = {"mcp": {"daily_call_budget": 9}, "jira_worklog": {"slack": SLACK}}
        seen = self.calls((124, "", "timeout after 100s"))
        end = time.monotonic() + 100
        with extract.until(end):
            with self.assertRaises(extract.ExtractError):
                extract.call_claude("extract", "text", cfg)
            self.assertFalse(slack.send(cfg, "Today's update", {})["ok"])
        self.assertEqual(len(seen), 3)  # Slack's second try has time
        self.assertTrue(all(50 < s <= 100 for s in seen), seen)

    def test_slack_gets_a_second_try_only_with_time_for_it(self):
        from chitragupta import extract, slack
        cfg = {"jira_worklog": {"slack": SLACK}}
        seen = self.calls((0, "", ""))  # the model wrote the call as text instead of making it
        slack.send(cfg, "Today's update", {})
        self.assertEqual(len(seen), 2)
        with extract.until(time.monotonic() + 30):
            slack.send(cfg, "Today's update", {})
        self.assertEqual(len(seen), 3)

    def test_a_jira_job_that_was_cut_does_not_pause_the_others(self):
        from chitragupta import kbjobs, mcpjobs
        from types import SimpleNamespace
        jobs = kbjobs.KBJobs(SimpleNamespace(health={}, cfg={}, state={}, store=None))
        jobs._skipped("jira", mcpjobs.JobError("no time left to run it now", skip=True, transient=True, cut=True))
        self.assertNotIn("jira", jobs.h.get("skip") or {})
        jobs._skipped("jira", mcpjobs.JobError("the server is not reachable", skip=True))
        self.assertIn("jira", jobs.h["skip"])


class StoppedProgram(Isolated, unittest.TestCase):
    def test_a_program_stopped_at_its_timeout_is_over(self):
        """Also when one it started, an MCP server for example, runs on and still holds its output."""
        from chitragupta.safety import commands
        self.isolate()
        server = "import time; time.sleep(25)"
        code = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', %r]); time.sleep(25)" % server
        t = time.monotonic()
        with mock.patch.object(commands, "check"), mock.patch.object(commands, "KILL_WAIT_S", 1, create=True):
            self.assertEqual(commands.run([PY, "-c", code], "probe", timeout=3), (124, "", "timeout after 3s"))
        self.assertLess(time.monotonic() - t, 15)

    def test_what_a_program_says_comes_back_whole(self):
        from chitragupta.safety import commands
        self.isolate()
        code = "import sys; t = sys.stdin.read(); print(t * 2); print('\u20ac' if len(t) else '', file=sys.stderr); sys.exit(3)"
        with mock.patch.object(commands, "check"):
            rc, out, err = commands.run([PY, "-X", "utf8", "-c", code], "probe", input_text="\u20ac" * 100_000, timeout=60)
            self.assertEqual((rc, out.strip(), err.strip()), (3, "\u20ac" * 200_000, "\u20ac"))
            self.assertEqual(commands.run([PY + "-missing"], "probe")[0], 127)


class ProcessClock(Isolated, unittest.TestCase):
    """A scheduled run counts its time from the start of its process, not from its first line."""

    def setUp(self):
        self.isolate()

    def begin(self, argv, age):
        """The Agent that `argv` starts in a process `age` seconds old, and how long ago its clock began."""
        from chitragupta import agent
        from chitragupta.safety import commands
        made = []

        def tick(force=False):
            made.append((agent.Agent(), time.monotonic()))
            return 0
        with mock.patch.object(commands, "process_age", return_value=age), mock.patch.object(agent, "cmd_tick", tick), \
                mock.patch.object(agent, "ensure_dashboard"), mock.patch.object(agent, "hard_limited", return_value=True):
            agent._main(argv)
        self.assertIsNone(agent.Agent.began)
        a, now = made[0]
        self.assertAlmostEqual(a.deadline - a.started, agent.TICK_BUDGET_S)
        self.assertAlmostEqual(a.hard_deadline - a.started, agent.HARD_LIMIT_S)
        return now - a.started

    def test_the_time_before_its_first_line_counts(self):
        self.assertAlmostEqual(self.begin(["tick", "--from-task"], 500.0), 500, delta=10)

    def test_a_run_you_start_counts_from_now(self):
        self.assertAlmostEqual(self.begin(["tick"], 500.0), 0, delta=10)

    def test_an_age_past_the_schedulers_limit_is_a_clock_that_was_set(self):
        self.assertAlmostEqual(self.begin(["tick", "--from-task"], 7200.0), 0, delta=10)

    def test_a_run_that_crashed_leaves_no_clock_behind(self):
        from chitragupta import agent
        with mock.patch.object(agent, "cmd_tick", side_effect=RuntimeError("boom")), self.assertRaises(RuntimeError):
            agent._main(["tick", "--from-task"])
        self.assertIsNone(agent.Agent.began)

    def test_process_age(self):
        from chitragupta.safety import commands
        code = "import sys, time; sys.path.insert(0, %r); time.sleep(1); from chitragupta.safety import commands; " \
               "print(commands.process_age())" % ROOT
        out = float(subprocess.run([PY, "-c", code], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout)
        if commands.process_start(os.getpid()):  # Windows and Linux; elsewhere the age is unknown
            self.assertTrue(1 <= out < 120, out)
        for made in (None, "", "soon"):
            with mock.patch.object(commands, "process_start", return_value=made):
                self.assertEqual(commands.process_age(), 0.0)


class Retries(AgentCase):
    def failing(self, on):
        os.environ["CHITRAGUPTA_SLACK_FAIL"] = "1" if on else ""

    def run_at(self, day, hh, mm):
        """One run's worklog step -> (messages it tried to send, health's warning)."""
        from chitragupta import agent
        self.clock(day, hh, mm)
        n = len(self.sent)
        a = self.agent()
        a.jwl.tick()
        agent.save_state(a)
        return len(self.sent) - n, a.health["jira_worklog"].get("send_warning") or ""

    def test_a_failed_send_is_tried_again_after_growing_waits(self):
        self.raw(D, "ABC-1", 11, 0, n=20)
        self.failing(True)
        tries, t = [], at(D, 20, 5)
        while t < at("2026-10-17", 6, 55):  # every run of the evening and the night
            day, hh, mm = t.date().isoformat(), t.hour, t.minute
            n, warning = self.run_at(day, hh, mm)
            if n:
                tries.append(("%02d:%02d" % (hh, mm), warning))
            t += dt.timedelta(minutes=5)
        self.assertEqual([when for when, _ in tries], ["20:05", "20:10", "20:25", "21:25", "01:25"])
        self.assertEqual([bool(w) for _, w in tries], [False, False, True, True, True])
        self.assertIn("failed 3 times", tries[2][1])
        self.assertIn("tried again after 21:25", tries[2][1])
        self.assertIn("tried again after 01:25", tries[3][1])
        self.assertIn("the message is in the daily file", tries[4][1])
        self.assertNotIn("tried again", tries[4][1])

    def test_it_goes_out_once_slack_can_be_reached(self):
        from chitragupta import jiraworklog
        self.raw(D, "ABC-1", 11, 0, n=20)
        self.failing(True)
        for mm in (5, 10, 25):
            self.assertEqual(self.run_at(D, 20, mm)[0], 1)
        self.failing(False)
        self.assertEqual(self.run_at(D, 21, 20)[0], 0)
        self.assertEqual(self.run_at(D, 21, 25), (1, ""))
        sh = jiraworklog.load_sheet(D)
        self.assertEqual((sh["status"], sh["attempts"]), ("sent", 0))
        self.assertNotIn("retry_at", sh)

    def test_a_resend_line_does_not_wait_for_the_next_try(self):
        self.raw(D, "ABC-1", 11, 0, n=20)
        self.failing(True)
        for mm in (5, 10):
            self.run_at(D, 20, mm)
        self.assertEqual(self.run_at(D, 20, 15)[0], 0)  # the next try is at 20:25
        self.agent().jwl.handle_inbox({"text": "resend: " + D})
        self.failing(False)
        self.assertEqual(self.run_at(D, 20, 15)[0], 1)

    def ask(self, hh, mm):
        self.clock(D, hh, mm)
        self.agent().jwl.handle_inbox({"text": "resend: " + D})

    def not_composed(self, *times):
        """Runs at those times that can't compose the message. -> the day's record"""
        from chitragupta import jiraworklog
        with mock.patch.object(jiraworklog.JiraWorklog, "build", side_effect=ValueError("cannot compose")):
            for hh, mm in times:
                self.run_at(D, hh, mm)
        return jiraworklog.load_sheet(D)

    def test_a_request_that_fails_holds_back_no_evening_message(self):
        from chitragupta import jiraworklog
        self.raw(D, "ABC-1", 11, 0, n=20)
        self.ask(19, 45)
        sh = self.not_composed((19, 50), (19, 55))
        self.assertEqual((sh["request_attempts"], sh.get("attempts"), sh.get("status")), (2, None, None))
        self.assertEqual(self.run_at(D, 19, 58)[0], 0)  # its next try is at 20:10
        self.assertEqual(self.run_at(D, 20, 1)[0], 1)
        sh = jiraworklog.load_sheet(D)
        self.assertEqual(sh["status"], "sent")
        self.assertEqual({"resend", "request_attempts", "request_retry_at", "retry_at"} & set(sh), set())

    def test_a_request_for_a_message_still_to_go_out_is_that_message(self):
        self.raw(D, "ABC-1", 11, 0, n=20)
        self.ask(20, 5)
        sh = self.not_composed((20, 5))
        self.assertEqual((sh["status"], sh["attempts"], sh.get("request_attempts")), ("failed", 1, None))
        self.assertEqual(self.run_at(D, 20, 8)[0], 0)
        self.assertEqual(self.run_at(D, 20, 10)[0], 1)

    def test_a_clock_that_was_set_back_holds_nothing_up(self):
        self.raw(D, "ABC-1", 11, 0, n=20)
        self.failing(True)
        for hh, mm in ((20, 5), (20, 10), (20, 25), (21, 25)):
            self.run_at(D, hh, mm)  # the next try is at 01:25
        self.failing(False)
        self.assertEqual(self.run_at(D, 21, 30)[0], 0)
        self.assertEqual(self.run_at(D, 20, 30)[0], 1)

    def test_a_last_try_that_is_cut_off_is_the_last(self):
        from chitragupta import jiraworklog, slack
        self.raw(D, "ABC-1", 11, 0, n=20)
        self.failing(True)
        for hh, mm in ((20, 5), (20, 10), (20, 25), (21, 25)):
            self.run_at(D, hh, mm)
        with mock.patch.object(slack, "send", side_effect=SystemExit), self.assertRaises(SystemExit):
            self.run_at("2026-10-17", 1, 25)
        sent, warning = self.run_at("2026-10-17", 1, 45)
        self.assertEqual(sent, 0)
        self.assertIn("it was the last try; `resend: %s`" % D, warning)
        sh = jiraworklog.load_sheet(D)
        self.assertEqual((sh["status"], sh["attempts"]), ("failed", 5))


if __name__ == "__main__":
    unittest.main()
