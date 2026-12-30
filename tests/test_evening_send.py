"""The evening message: nothing lost, nothing stuck, and as complete as the Jira read allows (stdlib unittest,
synthetic data only: ABC-…, acme.test; Slack, Jira and the model are stubs).
"""
import os
import unittest
from unittest import mock

from tests.test_upgrade02 import AgentCase
from tests.test_worklog_attribution import A, D as AD, Base, at as aat, iso as aiso

D = "2026-10-16"  # a Friday
NEXT_DAY = "2026-11-05"  # the work day after AD


class SendSchedule(AgentCase):
    def test_one_bad_day_never_holds_back_the_others(self):
        from chitragupta import jiraworklog
        self.raw("2026-10-15", "ABC-1", 11, 0, n=20)
        self.raw(D, "ABC-2", 11, 0, n=20, sid="s2")
        self.clock(D, 20, 5)
        a = self.agent()
        real = a.jwl.build

        def build(day, *x, **k):
            if day == "2026-10-15":
                raise ValueError("hour must be in 0..23")
            return real(day, *x, **k)
        a.jwl.build = build
        a.jwl.tick()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("ABC-2", self.sent[0])
        self.assertEqual(jiraworklog.load_sheet(D)["status"], "sent")
        sh = jiraworklog.load_sheet("2026-10-15")  # counted and tried again like a failed send: 5 times in all
        self.assertEqual((sh["status"], sh["attempts"]), ("failed", 1))
        self.assertIn("hour must be in 0..23", sh["last_error"])
        warnings = [a.health["jira_worklog"].get("send_warning")]
        for day, hh, mm in ((D, 20, 10), (D, 20, 25), (D, 21, 25), ("2026-10-17", 1, 25), ("2026-10-17", 9, 0)):
            self.clock(day, hh, mm)
            a = self.agent()
            a.jwl.build = build
            a.jwl.tick()
            warnings.append(a.health["jira_worklog"].get("send_warning"))
        self.assertEqual(jiraworklog.load_sheet("2026-10-15")["attempts"], 5)
        self.assertIn("2026-10-15: the message could not be composed", warnings[4])
        self.assertIsNone(warnings[5])  # given up after 5 tries: no more attempts
        self.assertEqual(len(self.sent), 1)

    def test_a_hand_typed_bad_start_still_sends(self):
        from chitragupta import common, jiraworklog
        self.raw(D, "ABC-1", 11, 0, n=20)
        common.write_json(jiraworklog.cal_path(), {"time": {D: [{"ticket": "ABC-2", "start": "24:00", "minutes": 60,
                                                                 "text": "Late call."}]}})
        self.clock(D, 12, 0)
        self.assertIn("ABC-2", jiraworklog.preview(D)["text"])
        self.clock(D, 20, 5)
        self.agent().jwl.tick()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Late call.", self.sent[0])

    def test_an_early_resend_keeps_the_evening_message(self):
        """compose#5: resend: for today before send_at sends the day so far; the 20:00 message still follows."""
        from chitragupta import jiraworklog
        self.raw(D, "ABC-1", 11, 0, n=20)
        self.clock(D, 17, 0)
        a = self.agent()
        a.jwl.handle_inbox({"text": "resend: " + D})
        a.jwl.tick()
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("ABC-2", self.sent[0])
        sh = jiraworklog.load_sheet(D)
        self.assertNotIn("status", sh)
        self.assertNotIn("resend", sh)
        self.raw(D, "ABC-2", 17, 30, n=20, sid="s2")
        self.clock(D, 18, 0)
        self.agent().jwl.tick()
        self.assertEqual(len(self.sent), 1)  # no second early send
        self.clock(D, 20, 5)
        self.agent().jwl.tick()
        self.assertEqual(len(self.sent), 2)
        self.assertIn("ABC-2", self.sent[1])
        sh = jiraworklog.load_sheet(D)
        self.assertEqual((sh["status"], [v["why"] for v in sh["versions"]]), ("sent", ["resend", "first"]))

    def test_a_send_that_never_finished_is_sent_again(self):
        """compose#6: "composed" with no answer from Slack (the run stopped) is retried after 15 minutes."""
        from chitragupta import jiraworklog
        self.raw(D, "ABC-1", 11, 0, n=20)
        self.clock(D, 20, 5)
        self.agent().jwl.run_day(D, "first", send=False)
        self.assertEqual(jiraworklog.load_sheet(D)["status"], "composed")
        self.clock(D, 20, 10)
        a = self.agent()
        self.assertNotIn(D, [d for d, _ in a.jwl.due_days()])  # still within the send's own time
        self.clock(D, 20, 25)
        a = self.agent()
        a.jwl.tick()
        self.assertEqual(len(self.sent), 1)
        sh = jiraworklog.load_sheet(D)
        self.assertEqual((sh["status"], [v["why"] for v in sh["versions"]]), ("sent", ["first", "retry"]))
        self.assertEqual(a.health["jira_worklog"]["interrupted"]["day"], D)
        self.clock(D, 21, 0)
        self.agent().jwl.tick()
        self.assertEqual(len(self.sent), 1)

    def _stop_sends(self):
        """slack.send that hands the text over, then the run is killed (Task Scheduler's limit, a shutdown)."""
        from chitragupta import jiraworklog, slack
        handed = []

        def killed(cfg, text, health=None):
            handed.append(text)
            raise SystemExit("killed")
        orig = slack.send
        slack.send = jiraworklog.slack.send = killed
        return handed, lambda: setattr(slack, "send", orig) or setattr(jiraworklog.slack, "send", orig)

    def _stopped_early_resend(self):
        from chitragupta import jiraworklog
        self.raw(D, "ABC-1", 11, 0, n=20)
        self.clock(D, 14, 0)
        handed, undo = self._stop_sends()
        a = self.agent()
        a.jwl.handle_inbox({"text": "resend: " + D})
        with self.assertRaises(SystemExit):
            a.jwl.tick()
        undo()
        self.assertEqual(len(handed), 1)
        self.assertEqual(jiraworklog.load_sheet(D)["status"], "composed")

    def _evening_follows(self):
        from chitragupta import jiraworklog
        sh = jiraworklog.load_sheet(D)
        self.assertNotIn("status", sh)  # still owed its evening message
        self.raw(D, "ABC-2", 16, 30, n=20, sid="s2")
        self.clock(D, 20, 5)
        self.agent().jwl.tick()
        self.assertEqual(len(self.sent), 2)
        self.assertIn("ABC-2", self.sent[1])
        sh = jiraworklog.load_sheet(D)
        self.assertEqual(sh["status"], "sent")
        self.assertNotIn("early_resend", sh)
        self.clock(D, 21, 0)
        self.agent().jwl.tick()
        self.assertEqual(len(self.sent), 2)

    def test_a_stopped_early_resend_read_again_keeps_the_evening_message(self):
        """evening#2 (B): the next tick reads the same resend: line again; the 20:00 message still goes out."""
        self._stopped_early_resend()
        self.clock(D, 14, 5)
        a = self.agent()
        a.jwl.handle_inbox({"text": "resend: " + D})
        a.jwl.tick()
        self.assertEqual(len(self.sent), 1)
        self._evening_follows()

    def test_a_second_early_resend_after_a_stopped_one_keeps_the_evening_message(self):
        """evening#2 (C): Send again pressed at 16:00 after the 14:00 one stopped mid-send."""
        self._stopped_early_resend()
        self.clock(D, 16, 0)
        a = self.agent()
        self.assertNotIn(D, [d for d, _ in a.jwl.due_days()])  # not due before send_at without a request
        a.jwl.handle_inbox({"text": "resend: " + D})
        a.jwl.tick()
        self.assertEqual(len(self.sent), 1)
        self._evening_follows()

    def test_a_stopped_early_resend_with_no_new_request_sends_at_send_at(self):
        from chitragupta import jiraworklog
        self._stopped_early_resend()
        self.clock(D, 20, 5)
        a = self.agent()
        self.assertEqual(a.jwl.due_days(), [(D, "first")])
        a.jwl.tick()
        self.assertEqual(len(self.sent), 1)
        sh = jiraworklog.load_sheet(D)
        self.assertEqual((sh["status"], sh.get("attempts")), ("sent", 0))
        self.assertNotIn("interrupted", a.health["jira_worklog"])

    def test_a_send_stopped_every_time_gives_up_after_four_retries(self):
        """evening#5: the first send and each retry are killed after Slack got the text: 4 retries, then none."""
        from chitragupta import jiraworklog
        self.raw(D, "ABC-1", 11, 0, n=20)
        handed, _ = self._stop_sends()  # no addCleanup(undo): it runs after tearDown and would leave setUp's sender
        warn = None
        for k in range(12):  # 20:05 .. 22:50, every 15 minutes
            mins = 5 + 15 * k
            self.clock(D, 20 + mins // 60, mins % 60)
            a = self.agent()
            try:
                a.jwl.tick()
            except SystemExit:
                pass
            warn = a.health["jira_worklog"].get("send_warning") or warn
        self.assertEqual(len(handed), 5)
        sh = jiraworklog.load_sheet(D)
        self.assertEqual((sh["status"], sh["attempts"]), ("failed", 5))
        self.assertEqual([v["why"] for v in sh["versions"]], ["first", "retry", "retry", "retry", "retry"])
        self.assertNotIn(D, [d for d, _ in self.agent().jwl.due_days()])
        self.assertIn("may not have been sent", warn)
        self.assertIn("it was the last try", warn)

    def test_a_request_whose_compose_keeps_failing_is_dropped_after_four_tries(self):
        """evening#5: a resend: that can't be composed is tried 4 times, then dropped; the sent day is left alone."""
        from chitragupta import jiraworklog
        self.raw(D, "ABC-1", 11, 0, n=20)
        self.clock(D, 20, 5)
        self.agent().jwl.tick()
        self.assertEqual(len(self.sent), 1)
        self.clock(D, 21, 0)
        self.agent().jwl.handle_inbox({"text": "resend: " + D})
        tries = []
        for k, (hh, mm) in enumerate(((21, 5), (21, 10), (21, 25), (22, 25), (22, 30))):
            self.clock(D, hh, mm)
            a = self.agent()
            real = a.jwl.build

            def build(day, *x, **kw):
                if day == D:
                    tries.append(day)
                    raise ValueError("cannot compose")
                return real(day, *x, **kw)
            a.jwl.build = build
            a.jwl.tick()
            sh = jiraworklog.load_sheet(D)
            if k < 3:
                self.assertEqual(sh.get("request_attempts"), k + 1)
            else:
                self.assertNotIn("resend", sh)
                self.assertNotIn("request_attempts", sh)
            if k == 3:
                self.assertIn("could not be composed", a.health["jira_worklog"]["send_warning"])
        self.assertEqual(len(tries), 4)
        sh = jiraworklog.load_sheet(D)
        self.assertEqual((sh["status"], sh["attempts"]), ("sent", 0))
        self.assertEqual(len(self.sent), 1)

    def test_a_resend_of_the_oldest_day_just_before_the_day_turns_warns(self):
        """evening#1: the window moves on at day_starts_at, before the next tick reads the line."""
        from chitragupta import jiraworklog
        first, today = jiraworklog.late_window(D)
        self.clock(D, 23, 0)
        self.assertIsNone(jiraworklog.request_resend(first, "r1")["warning"])
        nxt = (__import__("datetime").date.fromisoformat(D) + __import__("datetime").timedelta(days=1)).isoformat()
        self.clock(nxt, 6, 55)  # still work day D (day_starts_at 07:00 here)
        res = jiraworklog.request_resend(first, "r2")
        self.assertIn("leaves the resend window at 07:00", res["warning"])
        self.assertIsNone(jiraworklog.request_resend(today, "r3")["warning"])

    def test_time_for_a_day_that_had_no_message(self):
        """compose#11: a weekend day with nothing tracked (status none) gets its message once time is logged."""
        from chitragupta import common, jiraworklog
        from tests.test_worklog_directives import run_cli
        sat = "2026-10-17"
        self.clock(sat, 20, 5)
        self.agent().jwl.tick()
        self.assertEqual(jiraworklog.load_sheet(sat)["status"], "none")
        self.assertEqual(self.sent, [])
        self.clock("2026-10-19", 9, 0)
        rc, out, err = run_cli("log", "time:", sat, "3h", "ABC-1", "Fixed the upload on the weekend.")
        self.assertEqual(rc, 0, err)
        self.assertIn("2026-10-17 had no message; the next tick sends one", out)
        a = self.agent()
        a.run_sources()
        a.jwl.tick()
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.sent[0].startswith("Update for 17 Oct (weekend)"), self.sent[0][:60])
        self.assertIn("Fixed the upload on the weekend.", self.sent[0])
        self.assertEqual(jiraworklog.load_sheet(sat)["status"], "sent")
        self.assertTrue(os.path.isfile(common.hp("inbox.md")))

    def test_a_worklog_note_found_after_the_send_corrects_the_message(self):
        from chitragupta import jiraworklog
        self.raw(D, "ABC-1", 11, 0, n=20)
        self.clock(D, 20, 5)
        a = self.agent()
        a.jwl.tick()
        note = {"time_entries": [{"date": D, "ticket": "ABC-3", "minutes": 60, "text": "Planned the rollout."}]}
        self.clock(D, 21, 0)
        a = self.agent()
        a.jwl.merge_extraction(D, note, [])
        self.assertTrue(jiraworklog.load_sheet(D).get("pending_correction"))
        self.clock(D, 21, 20)
        a = self.agent()
        a.jwl.tick()
        self.assertEqual(len(self.sent), 2)
        self.assertIn("Planned the rollout.", self.sent[1])
        a.jwl.merge_extraction(D, note, [])  # the same note again (a re-extraction): nothing changed, no new message
        self.assertFalse(jiraworklog.load_sheet(D).get("pending_correction"))


class PreSendRead(Base):
    """attribution#3 / e2e#4: the 20:00 message is built after a fresh attribution read, and a day already messaged
    gets one corrected update once a later read settles the time it left pending."""

    def setUp(self):
        super().setUp()
        from chitragupta import common, jiraworklog, mcpjobs, profile, worklogattr
        self.sent, self.reads = [], []
        self._saved = (jiraworklog.slack.state, jiraworklog.slack.send, mcpjobs.jira_evening,
                       mcpjobs.jira_worklog_tickets, jiraworklog.delivery_block)
        jiraworklog.slack.state = lambda cfg: "ready"
        jiraworklog.slack.send = lambda cfg, text, health: self.sent.append(text) or {"ok": True, "ts": "1.2"}
        mcpjobs.jira_evening = lambda day, tickets, cfg, health: {"comments": [], "worklogs": [], "status_changes": []}
        jiraworklog.delivery_block = lambda store, tickets: ""

        def fake_read(cfg, health, keys=(), priority=()):
            now = common.now()
            old = common.read_json(worklogattr.tickets_path(), {}) or {}
            day = common.workday(now, cfg)
            reads = dict(old.get("reads") or {})
            reads[day] = int(reads.get(day) or 0) + 1
            stamp = now.isoformat(timespec="seconds")
            rec = dict(old, read_at=stamp, last_complete_at=stamp, binding=profile.Policy(cfg).jira_binding(), reads=reads)
            for ev in [r["evidence"] for r in rec["issues"].values() if r.get("evidence")]:  # a version-2 fixture
                ev.update(last_verified_at=stamp, observed_at=stamp)
            common.write_json(worklogattr.tickets_path(), rec)
            self.reads.append(now.strftime("%Y-%m-%d %H:%M"))
            calls = health.setdefault("mcp", {}).setdefault("calls", {})
            calls[day] = int(calls.get(day) or 0) + 1  # one unit of the daily budget, as a real run
            return rec
        mcpjobs.jira_worklog_tickets = fake_read
        self.jira({A: ("In Development", True, [(9, 0, "To Do", "In Development")])}, read_at=aiso(AD, 14, 5))
        rec = common.read_json(worklogattr.tickets_path())
        rec["reads"] = {AD: 6}  # attribution.reads_per_day (6) used by 14:05
        common.write_json(worklogattr.tickets_path(), rec)
        for h in range(9, 19):  # continuous work 09:00-19:00 on your only In Development ticket
            self.turn("s1", h, 0, 60, "feature/ABC-1001-cache", "Continue the cache change on the order list.")
        raw = common.wl("raw", AD, "s1.jsonl")
        t = aat(AD, 19, 0).timestamp()
        os.utime(raw, (t, t))

    def tearDown(self):
        from chitragupta import jiraworklog, mcpjobs
        (jiraworklog.slack.state, jiraworklog.slack.send, mcpjobs.jira_evening, mcpjobs.jira_worklog_tickets,
         jiraworklog.delivery_block) = self._saved
        super().tearDown()

    def test_the_background_read_stops_at_reads_per_day(self):
        a = self.agent()
        self.clock(AD, 19, 30)
        self.assertEqual(a.jobs.worklog_tickets(AD, {}), 0)
        self.assertEqual(self.reads, [])

    def test_the_message_is_built_after_a_fresh_read(self):
        from chitragupta import jiraworklog
        self.clock(AD, 20, 0)
        a = self.agent()
        a.jwl.tick()
        self.assertEqual(self.reads, [AD + " 20:00"])
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("waiting for a Jira read", self.sent[0])
        self.assertIn("ABC-1001", self.sent[0])
        self.assertNotIn("pending_minutes", jiraworklog.load_sheet(AD))
        st = a.state["kbjobs"]["worklog_tickets"]
        self.assertEqual(st["pre_send"], {AD: 1})
        self.clock(AD, 21, 30)  # the evening read is not counted against reads_per_day, but 6 regular reads were made
        self.assertEqual(a.jobs.worklog_tickets(AD, st), 0)

    def test_a_pre_send_read_leaves_room_for_a_regular_read(self):
        from chitragupta import common, worklogattr
        rec = common.read_json(worklogattr.tickets_path())
        rec["reads"] = {AD: 6}  # five regular reads and the pre-send one
        common.write_json(worklogattr.tickets_path(), rec)
        self.clock(AD, 19, 30)
        st = {"worklog_tickets": {"at": aiso(AD, 17, 0), "pre_send": {AD: 1}}}
        self.assertEqual(self.agent().jobs.worklog_tickets(AD, st), 1)
        self.assertEqual(st["worklog_tickets"]["pre_send"], {AD: 1})

    def test_no_pre_send_read_without_its_reserve(self):
        from chitragupta import common
        self.clock(AD, 20, 0)
        a = self.agent()
        a.health.setdefault("mcp", {})["calls"] = {AD: 8}  # 2 of 10 left: the facts call and its retry
        self.assertEqual(a.jobs.pre_send_read(), 0)
        a.health["mcp"]["calls"] = {AD: 7}
        self.assertEqual(a.jobs.pre_send_read(), 1)
        self.assertEqual(self.reads, [AD + " 20:00"])
        self.assertIsNotNone(common.parse_ts(a.state["kbjobs"]["worklog_tickets"]["at"]))

    def test_a_later_read_that_settles_pending_time_sends_one_correction(self):
        from chitragupta import jiraworklog, kbjobs
        self.clock(AD, 20, 0)
        a = self.agent()
        with mock.patch.object(kbjobs.KBJobs, "pre_send_read", return_value=0):  # e.g. no budget left at 20:00
            a.jwl.tick()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("waiting for a Jira read", self.sent[0])
        self.assertGreater(jiraworklog.load_sheet(AD)["pending_minutes"], 0)
        self.clock(NEXT_DAY, 9, 0)
        a = self.agent()
        st = a.state.setdefault("kbjobs", {})
        self.assertEqual(a.jobs.worklog_tickets(NEXT_DAY, st), 1)
        sh = jiraworklog.load_sheet(AD)
        self.assertTrue(sh.get("pending_correction"))
        self.clock(NEXT_DAY, 9, 20)
        a = self.agent()
        a.jwl.tick()
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(self.sent[1].startswith("Corrected update for 4 Nov"), self.sent[1][:60])
        self.assertNotIn("waiting for a Jira read", self.sent[1])
        self.clock(NEXT_DAY, 11, 0)
        a = self.agent()
        self.assertEqual(a.jwl.check_settled(), [])  # one corrected update per day
        a.jwl.tick()
        self.assertEqual(len(self.sent), 2)


if __name__ == "__main__":
    unittest.main()
