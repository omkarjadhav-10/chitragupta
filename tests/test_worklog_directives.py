"""/cg:log lines and the evening message's day target (stdlib unittest, synthetic data only: ABC-…).

An impossible date, clock time or duration is reported as an invalid line with its reason, never an exception that
stops the tick; `untime:` removes a wrong `time:` entry; dateless lines get the day /cg:log checked them against;
resend: takes only a day the sender still handles; hours_per_day like 7.5 is honoured exactly.
"""
import contextlib
import datetime as dt
import io
import json
import os
import unittest

from tests.support import Isolated, write_config
from tests.test_upgrade02 import TS, AgentCase, at, blk
from chitragupta import timesheet as T

D = "2026-10-16"  # a Friday


def run_cli(*argv):
    from chitragupta import cli
    buf, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        rc = cli.main(list(argv))
    return rc, buf.getvalue(), err.getvalue()


class ParseDirective(unittest.TestCase):
    def test_impossible_dates_are_invalid_lines_not_exceptions(self):
        for line in ("leave: 2026-02-30", "half-day: 2026-09-31", "holiday: 2026-13-01 Festival",
                     "clear: 2026-10-20..2026-10-32", "time: 2026-09-31 1h ABC-2 Planning call.",
                     "active: 2026-02-30 ABC-1", "untime: 2026-02-30 ABC-2"):
            d = T.parse_directive(line, D)
            self.assertEqual(d["kind"], "invalid", line)
            self.assertIn("is not a date", d["reason"], line)

    def test_clock_times_and_durations_are_checked(self):
        for line, why in (("time: 2026-10-16 24:00 1h ABC-2 Late call.", "24:00 is not a clock time"),
                          ("time: 18:75 1h ABC-2 Late call.", "18:75 is not a clock time"),
                          ("active: 2026-10-16 25:00 ABC-1", "25:00 is not a clock time"),
                          ("time: 25h ABC-1 Too long.", "at most 16h"),
                          ("time: 16h 1m ABC-1 Too long.", "at most 16h")):
            d = T.parse_directive(line, D)
            self.assertEqual(d["kind"], "invalid", line)
            self.assertIn(why, d["reason"], line)
        self.assertEqual(T.parse_directive("time: 16h ABC-1 A long day.", D)["minutes"], 960)
        self.assertEqual(T.parse_directive("time: 9:05 30m ABC-1 Call.", D)["start"], "09:05")

    def test_a_spaced_range_covers_every_day(self):
        d = T.parse_directive("leave: 2026-10-20 .. 2026-10-22", D)
        self.assertEqual((d["days"], d["name"]), (["2026-10-20", "2026-10-21", "2026-10-22"], ""))
        d = T.parse_directive("holiday: 2026-10-20..2026-10-21 Festival", D)
        self.assertEqual((d["days"], d["name"]), (["2026-10-20", "2026-10-21"], "Festival"))
        self.assertIn("ends before it starts", T.parse_directive("leave: 2026-10-22..2026-10-20", D)["reason"])

    def test_untime_removes_only_the_matching_entries(self):
        cal = {}
        for line in ("time: 2026-10-16 18:30 1h ABC-2 Met the team.", "time: 2026-10-16 30m ABC-2 Notes.",
                     "time: 2026-10-16 8h ABC-1 Typo, meant 1h."):
            T.apply_directive(cal, T.parse_directive(line, D))
        self.assertEqual(T.apply_directive(cal, T.parse_directive("untime: 2026-10-16 8h ABC-1", D)), [D])
        self.assertEqual([(r["ticket"], r["minutes"]) for r in cal["time"][D]], [("ABC-2", 60), ("ABC-2", 30)])
        # the time: line itself with "un" in front: start, duration and ticket must all match
        d = T.parse_directive("untime: 2026-10-16 18:30 1h ABC-2 Met the team.", D)
        self.assertEqual((d["start"], d["minutes"], d["ticket"]), ("18:30", 60, "ABC-2"))
        self.assertEqual(T.apply_directive(cal, d), [D])
        self.assertEqual([(r["start"], r["minutes"]) for r in cal["time"][D]], [(None, 30)])
        self.assertEqual(T.apply_directive(cal, T.parse_directive("untime: 2026-10-16 ABC-9", D)), [])  # no match
        T.apply_directive(cal, T.parse_directive("untime: ABC-2", D))  # no date: today's, every one of ABC-2
        self.assertNotIn(D, cal["time"])


class DayTarget(unittest.TestCase):
    """compose#8: hours_per_day 7.5 is 7h 30m everywhere, never 7h."""

    def ts(self, **kw):
        return T.settings({"jira_worklog": dict({"hours_per_day": 7.5}, **kw)})

    def test_day_minutes(self):
        self.assertEqual(T.day_minutes(self.ts()), 450)
        self.assertEqual(T.day_minutes(T.settings({})), 480)
        self.assertEqual(T.day_minutes({"hours_per_day": "x"}), 480)

    def test_full_and_half_day_targets(self):
        r = T.compose(D, D, [blk("ABC-1001", at(D, 10, 0), 200), blk("ABC-1002", at(D, 13, 0), 100)], [], {},
                      self.ts())
        self.assertEqual((r["target"], sum(e["minutes"] for e in r["entries"])), (450, 450))
        self.assertIn("7h 30m", r["note"])
        r = T.compose(D, D, [blk("ABC-1001", at(D, 10, 0), 120), blk("ABC-1002", at(D, 13, 0), 60)], [],
                      {"half_day": {D: True}}, self.ts())
        self.assertEqual((r["target"], sum(e["minutes"] for e in r["entries"])), (225, 225))

    def test_leave_entry(self):
        cal = {"leave": {D: True}}
        r = T.compose(D, D, [], [], cal, self.ts(leave_ticket="ABC-9000"))
        self.assertEqual([(e["ticket"], e["minutes"]) for e in r["entries"]], [("ABC-9000", 450)])
        r = T.compose(D, D, [], [], cal, self.ts(leave_ticket="ABC-9000"), measured=True)
        self.assertEqual([(e["ticket"], e["minutes"]) for e in r["entries"]], [("ABC-9000", 450)])


class StoredBadStart(unittest.TestCase):
    """compose#3: a time: entry with an impossible start, typed into calendar.json by hand, never breaks the day."""

    def test_compose_counts_it_without_a_start(self):
        manual = [{"ticket": "ABC-2", "start": "24:00", "minutes": 60, "text": "Late call."}]
        r = T.compose(D, D, [blk("ABC-1001", at(D, 10, 0), 300)], [dict(m) for m in manual], {}, TS)
        self.assertEqual(r["kind"], "message")
        self.assertIn(("ABC-2", 60), [(e["ticket"], e["minutes"]) for e in r["entries"]])
        r = T.compose(D, D, [blk("ABC-1001", at(D, 10, 0), 300)], [dict(m) for m in manual], {}, TS, measured=True)
        self.assertIn(("ABC-2", 60), [(e["ticket"], e["minutes"]) for e in r["entries"]])
        with self.assertRaises(ValueError):
            T.at_clock(D, "18:75")


class ValidateDirective(Isolated, unittest.TestCase):
    """What /cg:log accepts: the agent's own checks, plus the resend window."""

    def setUp(self):
        self.isolate()
        write_config(self.home, {"ticket_prefixes": ["ABC"], "day_starts_at": "04:00"})
        from chitragupta import common
        self._now = common.now
        t = at(D, 17, 0)
        common.now = lambda: t

    def tearDown(self):
        from chitragupta import common
        common.now = self._now
        self.restore()

    def test_bad_dates_times_and_durations_are_refused(self):
        from chitragupta import cli
        for line, why in (("time: 2026-09-31 1h ABC-2 Planning call.", "2026-09-31 is not a date"),
                          ("active: 2026-02-30 ABC-1", "2026-02-30 is not a date"),
                          ("time: 2026-10-16 24:00 1h ABC-2 Late call.", "24:00 is not a clock time"),
                          ("time: 25h ABC-1001 A very long day.", "at most 16h"),
                          ("leave: 2026-02-30", "2026-02-30 is not a date")):
            d, err = cli.validate_directive(line, D)
            self.assertIsNone(d, line)
            self.assertIn(why, err, line)

    def test_resend_takes_today_or_the_late_days_only(self):
        from chitragupta import cli
        for day in ("2026-10-13", "2026-10-16"):
            self.assertIsNone(cli.validate_directive("resend: " + day, D)[1], day)
        for day in ("2026-10-12", "2026-10-17", "2026-10-05"):
            d, err = cli.validate_directive("resend: " + day, D)
            self.assertIsNone(d, day)
            self.assertIn("resend: takes a day from 2026-10-13 to 2026-10-16", err)

    def test_the_dashboard_counts_against_the_same_target(self):
        from chitragupta.dashboard import api
        cfg = {"jira_worklog": {"hours_per_day": 7.5}, "workday": {}}
        res = api.calendar(D, D, cfg=cfg)
        self.assertEqual((res["hours_per_day"], res["days"][0]["target"]), (7.5, T.day_minutes(T.settings(cfg))))

    def test_request_resend_refuses_a_day_it_would_never_send(self):
        from chitragupta import jiraworklog
        for day in ("2026-10-17", "2026-10-05"):
            with self.assertRaises(ValueError):
                jiraworklog.request_resend(day, "req-" + day)
        self.assertFalse(jiraworklog.request_resend(D, "req-ok")["duplicate"])

    def test_a_dateless_line_gets_the_day_it_was_checked_against(self):
        from chitragupta import common
        rc, out, err = run_cli("log", "time:", "1h", "ABC-1001", "Reviewed the fix.")
        self.assertEqual(rc, 0, err)
        rc, out, err = run_cli("log", "untime:", "1h", "ABC-1001")
        self.assertEqual(rc, 0, err)
        rc, out, err = run_cli("log", "active:", "14:00", "ABC-1002")
        self.assertEqual(rc, 0, err)
        with open(common.hp("inbox.md"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[:2], ["time: 2026-10-16 1h ABC-1001 Reviewed the fix.", "untime: 2026-10-16 1h ABC-1001"])
        self.assertTrue(lines[2].startswith("active: 2026-10-16 14:00 ABC-1002"), lines[2])


class InboxLines(AgentCase):
    """compose#2: one bad inbox line is reported and skipped; the lines after it still apply."""

    def test_a_bad_line_does_not_stop_the_batch(self):
        from chitragupta import common, jiraworklog
        self.clock(D, 12, 0)
        with open(common.hp("inbox.md"), "w", encoding="utf-8") as f:
            f.write("leave: 2026-02-30\ntime: 2026-09-31 1h ABC-2 Planning call.\n"
                    "time: 2026-10-16 1h ABC-2 Synced with the team.\nhalf-day: 2026-10-23\n")
        a = self.agent()
        a.run_sources()
        cal = jiraworklog.load_cal()
        self.assertEqual([r["ticket"] for r in cal["time"][D]], ["ABC-2"])
        self.assertEqual(cal["half_day"], {"2026-10-23": True})
        bad = a.health["jira_worklog"]["invalid_inbox"]
        self.assertEqual(len(bad), 2)
        self.assertIn("2026-02-30 is not a date", bad[0])
        self.assertNotIn("inbox", a.health.get("step_errors") or {})

    def test_a_resend_outside_the_window_is_reported(self):
        from chitragupta import jiraworklog
        self.clock(D, 12, 0)
        a = self.agent()
        self.assertTrue(a.jwl.handle_inbox({"text": "resend: 2026-10-05"}))
        self.assertTrue(a.jwl.handle_inbox({"text": "resend: 2026-10-17"}))
        self.assertEqual(jiraworklog.load_sheet("2026-10-05"), {})
        self.assertEqual(jiraworklog.load_sheet("2026-10-17"), {})
        self.assertEqual(len(a.health["jira_worklog"]["invalid_inbox"]), 2)

    def test_untime_on_a_sent_day_sends_a_correction(self):
        from chitragupta import jiraworklog
        self.raw(D, "ABC-1", 11, 0, n=20)
        self.clock(D, 12, 0)
        a = self.agent()
        a.jwl.handle_inbox({"text": "time: 2026-10-16 8h ABC-2 Typo."})
        self.clock(D, 20, 5)
        a = self.agent()
        a.jwl.tick()
        self.assertIn("ABC-2", self.sent[-1])
        a.jwl.handle_inbox({"text": "untime: 2026-10-16 8h ABC-2"})
        self.assertTrue(jiraworklog.load_sheet(D).get("pending_correction"))
        self.clock(D, 20, 30)
        a = self.agent()
        a.jwl.tick()
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(self.sent[1].startswith("Corrected update for 16 Oct"))
        self.assertNotIn("ABC-2", self.sent[1])

    def test_untime_that_matches_nothing_says_so(self):
        self.clock(D, 12, 0)
        a = self.agent()
        a.jwl.handle_inbox({"text": "untime: 2026-10-16 ABC-2"})
        self.assertIn("matched no time: entry", a.health["jira_worklog"]["invalid_inbox"][-1])


if __name__ == "__main__":
    unittest.main()
