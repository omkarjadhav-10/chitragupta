"""Synthetic Worklog days without Jira attribution. No provider calls."""
from tests.test_cli import run_cli
from tests.test_upgrade02 import AgentCase, at, blk

from chitragupta import common, jirapost, jiraworklog, timesheet as T
from chitragupta.dashboard import api

DAY = "2026-10-16"
KEY = "ABC-1001"


class WorklogInbox(AgentCase):
    def capture(self, ticket=0, other=0):
        self.clock(DAY, 20, 5)
        if ticket:
            self.raw(DAY, KEY, 9, 0, n=ticket // 5)
        if other:
            self.raw(DAY, None, 10, 0, n=other // 5, sid="s2")
        a = self.agent()
        a.recompute_minutes(DAY)
        a.store.save()
        return a

    def test_unticketed_activity_is_not_an_empty_day(self):
        a = self.capture(other=90)
        view = api.today()
        pv = view["worklog_preview"]
        self.assertEqual(view["total_minutes"], 90)
        self.assertEqual(pv["kind"], "message")
        self.assertEqual(pv["entries"], [])
        self.assertEqual(pv["unassigned"], 90)
        self.assertIn("1h 30m", pv["text"])
        self.assertNotIn("Nothing was tracked", pv["text"])
        self.assertEqual(api.day_summary(view)["unassigned_minutes"], 90)
        self.assertEqual(view["unassigned"][0]["minutes"], 90)
        self.assertEqual(a.jwl.run_day(DAY, "first", send=False)["versions"][-1]["text"], pv["text"])
        self.assertFalse(jirapost.build(DAY, common.load_config())["entries"])

    def test_unrelated_time_never_becomes_a_ticket_entry(self):
        a = self.capture(ticket=60, other=420)
        view = api.today()
        pv = view["worklog_preview"]
        self.assertFalse(pv["attribution"]["on"])
        self.assertEqual([(e["ticket"], e["minutes"]) for e in pv["entries"]], [(KEY, 60)])
        self.assertEqual((view["total_minutes"], view["target_minutes"], view["unassigned_minutes"]), (480, 480, 420))
        self.assertEqual((pv["tracked"], pv["unassigned"]), ({KEY: 60}, 420))
        self.assertIn("7h", pv["note"])
        self.assertEqual(jirapost.build(DAY, common.load_config())["entries"][0]["minutes"], 60)
        sh = a.jwl.run_day(DAY, "first", send=False)
        self.assertEqual(sh["entries"][0]["minutes"], 60)
        self.assertEqual(jirapost.build(DAY, common.load_config())["entries"][0]["minutes"], 60)

        info = jirapost.source_info(DAY, common.load_config())
        self.assertEqual([(h["code"], h["minutes"]) for h in info["held"]], [("unassigned", 420)])

    def test_padded_history_is_preserved_but_does_not_seed_a_draft(self):
        a = self.capture(ticket=60, other=420)
        saved = a.jwl.run_day(DAY, "first", send=False)
        saved["entries"][0]["minutes"] = 480
        saved["versions"][-1]["text"] = "Historical estimate"
        jiraworklog.save_sheet(DAY, saved)
        view = api.day(DAY)
        self.assertTrue(view["worklog_saved"]["estimated"])
        self.assertEqual(view["worklog_preview"]["entries"][0]["minutes"], 60)
        self.assertEqual(jirapost.build(DAY, common.load_config())["entries"][0]["minutes"], 60)
        self.assertEqual(jiraworklog.load_sheet(DAY)["versions"][-1]["text"], "Historical estimate")

    def test_raw_activity_before_the_first_rollup(self):
        self.clock(DAY, 20, 5)
        self.raw(DAY, None, 10, 0, n=18)
        view = api.today()
        self.assertEqual((view["total_minutes"], view["unassigned_minutes"]), (90, 90))
        _, text, _ = run_cli("today", "--date", DAY)
        self.assertIn("about 1h 30m tracked", text)
        self.assertNotIn("Nothing tracked", text)

    def test_manual_window_only_consumes_its_overlap(self):
        blocks = [blk(None, at(DAY, 10, 0), 90)]
        manual = [{"ticket": KEY, "minutes": 30, "start": "10:30", "text": "Reviewed release"}]
        ts = dict(T.settings({}), unassigned_time="ABC-1002")
        res = T.compose(DAY, DAY, blocks, manual, {}, ts)
        self.assertEqual([(e["ticket"], e["minutes"]) for e in res["entries"]], [(KEY, 30)])
        self.assertEqual(res["unassigned"], 60)
        self.assertTrue(res["measured"])

    def test_only_day_totals_remain(self):
        self.clock(DAY, 20, 5)
        a = self.agent()
        a.store.day(DAY)["other"] = {"shop / main": {"minutes": 90}, "old": {"minutes": 0}}
        a.store.touch_day(DAY)
        a.store.save()
        view = api.day(DAY)
        self.assertEqual(view["unassigned"], [{"group": "shop / main", "minutes": 90}])
        self.assertNotIn("Nothing was tracked", view["worklog_preview"]["text"])
        self.assertEqual(jiraworklog.preview(DAY)["unassigned"], 90)

    def test_empty_day_still_prompts(self):
        self.clock(DAY, 20, 5)
        self.assertEqual(jiraworklog.preview(DAY)["kind"], "nudge")

    def test_exact_minutes_and_jira_deductions(self):
        blocks = [blk(KEY, at(DAY, 9, 0), 61), blk(None, at(DAY, 11, 0), 419)]
        res = T.compose(DAY, DAY, blocks, [], {}, T.settings({}), already=[(KEY, 20), ("ABC-1002", 30)])
        self.assertEqual([(e["ticket"], e["minutes"]) for e in res["entries"]], [(KEY, 41)])
        self.assertEqual(res["unassigned"], 419)
