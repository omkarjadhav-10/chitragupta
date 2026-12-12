"""/cg:log lines and the evening message's numbers (stdlib unittest, synthetic data only: ABC-…).

An impossible date, clock time or duration is reported as an invalid line with its reason, never an exception that
stops the tick (the last possible date, 9999-12-31, is a date like any other); `untime:` removes a wrong `time:`
entry; dateless lines get the day /cg:log checked them against; resend: takes only a day the sender still handles;
hours_per_day like 7.5 is honoured exactly, and the largest entry evens the day out without dropping below one step.
A `time:` window takes from each measured block exactly its share, counting held and pending work in the split; time
already in Jira comes off a `time:` line with attribution off too, so a meeting logged in both is not posted twice.
"""
import contextlib
import datetime as dt
import io
import json
import os
import unittest

from tests.support import Isolated, write_config
from tests.test_upgrade02 import TS, AgentCase, at, blk
from tests.test_worklog_attribution import A as PA, B as PB, D as PD, DD as PDD, ME, iso
from tests.test_worklog_pipeline import Pipeline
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

    def test_the_last_possible_date_is_a_day_not_an_exception(self):
        for kind in ("leave", "half-day", "holiday", "workday", "clear", "resend"):
            d = T.parse_directive("%s: 9999-12-31" % kind, D)
            self.assertEqual((d["kind"], d["days"]), (kind, ["9999-12-31"]), kind)
        d = T.parse_directive("leave: 9999-12-30..9999-12-31 Long trip", D)
        self.assertEqual((d["days"], d["name"]), (["9999-12-30", "9999-12-31"], "Long trip"))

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

    def test_a_45m_line_on_a_whole_step_day_is_evened_out(self):
        """maths#3: the target is whole steps but the time: line isn't; the largest entry takes the difference."""
        man = [{"ticket": "ABC-9", "minutes": 45, "text": "Planning call.", "start": None}]
        r = T.compose(D, D, [blk("ABC-1001", at(D, 9, 0), 200, ["Updated the cache."]),
                             blk("ABC-1002", at(D, 13, 0), 100, ["Checked the export."])],
                      man, {"half_day": {D: True}}, TS)
        self.assertEqual(sum(e["minutes"] for e in r["entries"]), 240)
        self.assertIn(("ABC-9", 45), [(e["ticket"], e["minutes"]) for e in r["entries"]])
        self.assertNotIn("These entries come to", r["note"])

    def test_no_entry_is_cut_below_one_step_to_reach_the_target(self):
        """maths#3: 2h 20m left to log (a half day less 1h 40m in Jira), two 1h time: lines and two short described
        blocks kept at one step each: nothing can even it out, so no entry becomes a sliver and the note says so."""
        man = [{"ticket": "ABC-9", "minutes": 60, "text": "Planning call.", "start": None},
               {"ticket": "ABC-9", "minutes": 60, "text": "Design review.", "start": None}]
        r = T.compose(D, D, [blk("ABC-1001", at(D, 9, 0), 10, ["Updated the cache."]),
                             blk("ABC-1002", at(D, 10, 0), 10, ["Checked the export."])],
                      man, {"half_day": {D: True}}, TS, already=[("ABC-1001", 100)])
        self.assertTrue(all(e["minutes"] >= 30 for e in r["entries"]), r["entries"])
        self.assertEqual(sum(e["minutes"] for e in r["entries"]), 180)
        self.assertIn("These entries come to 3h, not the 2h 20m to log: your time: entries stay as written", r["note"])
        self.assertIn("These entries come to 3h", r["text"])


class LegacyAlreadyInJira(unittest.TestCase):
    """maths#2: with attribution off, time already in Jira comes off a ticket's tracked minutes first, then off its
    time: lines, so a meeting logged both with /cg:log and in Jira is not listed (and posted) again."""

    def blocks(self):
        return [blk("ABC-1", at(D, 9, 0), 360, ["Worked on the change."])]

    def meeting(self, ticket="ABC-9", start="15:00"):
        return [{"ticket": ticket, "start": start, "minutes": 60, "text": "Team meeting."}]

    def entries(self, r):
        return sorted((e["ticket"], e["minutes"], bool(e.get("manual"))) for e in r["entries"])

    def test_a_meeting_in_jira_in_full_is_not_listed_again(self):
        r = T.compose(D, D, self.blocks(), self.meeting(), {}, TS, already=[("ABC-9", 60)])
        self.assertEqual(self.entries(r), [("ABC-1", 420, False)])
        self.assertIn("Already in Jira: ABC-9 1h.", r["note"])

    def test_a_meeting_partly_in_jira_is_shortened(self):
        r = T.compose(D, D, self.blocks(), self.meeting(), {}, TS, already=[("ABC-9", 20)])
        self.assertEqual(self.entries(r), [("ABC-1", 420, False), ("ABC-9", 40, True)])

    def test_jira_time_counts_against_tracked_minutes_first(self):
        r = T.compose(D, D, self.blocks(), self.meeting("ABC-1", "16:00"), {}, TS, already=[("ABC-1", 60)])
        self.assertEqual(self.entries(r), [("ABC-1", 60, True), ("ABC-1", 360, False)])

    def test_without_time_in_jira_the_line_stays_as_written(self):
        r = T.compose(D, D, self.blocks(), self.meeting(), {}, TS)
        self.assertEqual(self.entries(r), [("ABC-1", 420, False), ("ABC-9", 60, True)])


class WindowShares(unittest.TestCase):
    """maths#1: a time: line with a start takes from each measured block exactly its share of the window. Held and
    pending work counts in the split, so minutes shared with it outside the window are never left on two tickets."""

    def row(self, rid, ticket, state, h1, h2):
        return {"id": rid, "ticket": ticket, "state": state, "start": at(D, h1, 0), "end": at(D, h2, 0),
                "reason": "waiting", "code": None}

    def line(self, hh, mm=0, minutes=60):
        return {"ticket": "ABC-1004", "minutes": minutes, "text": "Team meeting.", "start_dt": at(D, hh, mm)}

    def run_(self, rows, manual):
        from chitragupta import worklogattr as W
        blocks, held = W.summarize(rows, 15)
        got = {}
        for e in T.measured_entries(blocks, manual, []):
            got[e["ticket"]] = got.get(e["ticket"], 0) + e["minutes"]
        return got, sum(h["minutes"] for h in held)

    def test_pending_time_outside_the_window_is_not_posted_twice(self):
        got, held = self.run_([self.row("r1", "ABC-1001", "allocated", 9, 12), self.row("r2", None, "pending", 9, 10)],
                              [self.line(11)])
        self.assertEqual((got, held), ({"ABC-1001": 90, "ABC-1004": 60}, 30))  # 180 wall-clock minutes

    def test_pending_time_inside_the_window(self):
        got, held = self.run_([self.row("r1", "ABC-1001", "allocated", 9, 12), self.row("r2", None, "held", 11, 12)],
                              [self.line(11)])
        self.assertEqual((got, held), ({"ABC-1001": 120, "ABC-1004": 60}, 30))

    def test_two_sessions_side_by_side_lose_their_share_each(self):
        rows = [self.row("r1", "ABC-1001", "allocated", 10, 12), self.row("r2", "ABC-1003", "allocated", 10, 12)]
        got, _ = self.run_(rows, [self.line(10, minutes=30)])
        self.assertEqual(got, {"ABC-1001": 45, "ABC-1003": 45, "ABC-1004": 30})

    def test_overlapping_lines_take_each_minute_once(self):
        got, _ = self.run_([self.row("r1", "ABC-1001", "allocated", 9, 13)], [self.line(11), self.line(11, 30)])
        self.assertEqual(got, {"ABC-1001": 150, "ABC-1004": 120})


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

    def test_the_last_possible_date_is_checked_not_raised(self):
        from chitragupta import cli
        d, err = cli.validate_directive("leave: 9999-12-31", D)
        self.assertEqual((d["kind"], d["days"], err), ("leave", ["9999-12-31"], None))
        d, err = cli.validate_directive("resend: 9999-12-31", D)
        self.assertIsNone(d)
        self.assertIn("resend: takes a day from", err)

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

    def test_cli_can_restore_identical_time_and_remove_it_again(self):
        from chitragupta import jiraworklog, sources
        self.clock(D, 12, 0)
        a = self.agent()
        add = "time: 09:00 1h ABC-1001 Reviewed the fix."
        remove = "untime: ABC-1001"
        for line, minutes in ((add, 60), (remove, 0), (add, 60), (remove, 0), (add, 60)):
            self.assertIn("Added to inbox.md", run_cli("log", line)[1])
            self.assertIn("Already in inbox.md", run_cli("log", line)[1])
            a.run_sources()
            self.assertEqual(sum(r["minutes"] for r in jiraworklog.load_cal()["time"].get(D, [])), minutes)
            self.assertEqual(sources.scan_inbox(a.cfg, a.state), [])
        self.assertFalse(a.health["jira_worklog"].get("invalid_inbox"))

    def test_matching_undo_reopens_only_the_removed_line_in_the_same_batch(self):
        from chitragupta import common, sources
        self.clock(D, 12, 0)
        a = self.agent()
        morning = "time: 2026-10-16 09:00 1h ABC-1001 Reviewed the fix."
        later = morning.replace("09:00", "11:00")
        undo = "untime: 2026-10-16 9:00 60m ABC-1001"
        with open(common.hp("inbox.md"), "w", encoding="utf-8") as f:
            f.write("\n".join([morning, later, morning, undo, later, morning, morning]))
        batch = sources.scan_inbox(a.cfg, a.state, defer=True)
        self.assertEqual([line["text"] for line, _, _ in batch], [morning, later, undo, morning])
        sources.mark_inbox_read(a.state, batch)
        self.assertEqual(sources.scan_inbox(a.cfg, a.state), [])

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


class TimeLinesThroughTheDraft(Pipeline):
    """maths#1 and maths#2 from captured turns through the draft and the stubbed Jira post."""

    def test_a_meeting_beside_pending_work_is_not_posted_twice(self):
        self.jira({PA: ("In Development", True, []), PB: ("In Development", False, [])})  # PB: a colleague's ticket
        self.my_branch(PA, "feature/ABC-1001-cache")
        self.turn("s1", 9, 0, 180, "feature/ABC-1001-cache", "Continue the cache work on the order list.")
        self.turn("s2", 9, 0, 60, "feature/ABC-1002-rules", "Review the ABC-1002 rules.", repo="C:/work/shop-web")
        self.lines(PA, [(9, 0, 11, 55, "Updated the cache expiry for the order list.")])
        self.pick("time: %s 11:00 1h %s Team meeting about the release." % (PD, PDD))
        held = sum(h["minutes"] for h in self.build()["attribution"]["held"])
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {PA: 90, PDD: 60})
        self.assertEqual(sum(self.draft_minutes(d).values()) + held, 180)  # 09:00-12:00, each minute once

    def test_attribution_off_a_meeting_already_in_jira_is_not_posted_again(self):
        self.set_cfg(lambda c: c["jira_worklog"]["attribution"].update(enabled=False))
        self.turn("s1", 9, 0, 360, "feature/ABC-1001-cache", "Continue the cache work on the order list.")
        self.pick("time: %s 15:00 1h %s Team meeting about the release." % (PD, PDD))
        self.evening(worklogs=[(PDD, 15, 0, 60, ME)])  # the same meeting, logged by hand in Jira
        fj = self.fake_jira(remote={PDD: [{"id": "40009", "started": iso(PD, 15, 0), "time_spent": "1h",
                                           "author": {"account_id": ME}}]})
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {PA: 420})
        r = self.post(d["hash"])
        self.assertTrue(r["ok"], r)
        self.assertEqual([(p["issue_key"], p["time_spent"]) for p in fj.posts], [(PA, "7h")])


if __name__ == "__main__":
    unittest.main()
