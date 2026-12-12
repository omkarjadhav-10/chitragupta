"""Jira draft and post correctness: never double-post, never lose time that should reach Jira.

Follow-up ("top-up") entries for time measured after a ticket's entry was posted, the cross-ticket cap when the rules
move posted time to another ticket, the unresolved lock keyed by (day, ticket), "nothing sent" outcomes, typed posts
counted apart from the background MCP budget with a per-command cap, start times compared as work-day instants,
manual time windows cutting parallel blocks by their share only, and the off-mode draft refresh.

Synthetic data only (ABC-…, acme.test); a fake Jira; no MCP server, Slack or model is called."""
import contextlib
import io
import json
import os
import unittest

from tests.test_jira_worklog_post import DAY as OFF_DAY, Base as OffBase
from tests.test_worklog_attribution import A, B, C, D, DD, ME, REPO, WT2, at, iso
from tests.test_worklog_pipeline import Pipeline

PREV = "2026-11-03"


def postable(d):
    """{entry id: minutes} of the entries not yet in Jira (no ledger record that freezes them)."""
    from chitragupta import jirapost
    return {jirapost.entry_id(e): e["minutes"] for e in d["entries"] if not jirapost.frozen_entry(d["day"], e)}


def ids(d):
    from chitragupta import jirapost
    return [(jirapost.entry_id(e), e["minutes"]) for e in d["entries"]]


# =============================================================================== cross-ticket cap (e2e#1)

class CrossTicketCap(Pipeline):
    def test_time_posted_on_one_ticket_is_not_offered_again_on_another(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.turn("s0", 15, 0, 60, "feature/ABC-1003-retry", "Let's work on ABC-1003: start the retry change.", day=PREV)
        self.turn("s1", 9, 0, 60, "feature/order-validation", "Add validation for the order form fields please.")
        self.turn("s1", 10, 0, 60, "feature/order-validation", "Now cover the empty basket case and write the tests for it.")
        self.lines(A, [(9, 0, 10, 55, "Added validation for the order form fields.")])
        self.lines(C, [(9, 0, 10, 55, "Started the retry change.")])
        fj = self.fake_jira()
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {C: 120})  # yesterday's selection in this worktree
        self.assertTrue(self.post(d["hash"])["ok"])
        self.pick("active: %s 09:00 %s in %s" % (D, A, REPO))  # a later pick: the day is decided again
        d2 = self.draft()
        self.assertEqual(postable(d2), {})  # the 2h already in Jira on ABC-1003 is not offered again on ABC-1001
        notes = "\n".join(d2.get("posted_notes") or [])
        self.assertIn(C, notes)
        self.assertIn(A, notes)
        r = self.post(d2["hash"])
        self.assertEqual(len(fj.posts), 1)
        self.assertTrue(all(x["status"] == "skipped-already-posted" for x in r["results"]), r)

    def test_new_time_after_the_posted_window_is_still_offered(self):
        """C posted 2h (09:00-11:00); the rules now give all of 09:00-12:00 to A: 1h of A is new time, 2h is the time
        already in Jira on C."""
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.turn("s0", 15, 0, 60, "feature/ABC-1003-retry", "Let's work on ABC-1003: start the retry change.", day=PREV)
        self.turn("s1", 9, 0, 60, "feature/order-validation", "Add validation for the order form fields please.")
        self.turn("s1", 10, 0, 60, "feature/order-validation", "Now cover the empty basket case and write the tests for it.")
        self.lines(A, [(9, 0, 11, 55, "Added validation for the order form fields.")])
        self.lines(C, [(9, 0, 10, 55, "Started the retry change.")])
        fj = self.fake_jira()
        d = self.draft()
        self.assertTrue(self.post(d["hash"])["ok"])
        self.pick("active: %s 09:00 %s in %s" % (D, A, REPO))
        self.turn("s1", 11, 0, 60, "feature/order-validation", "Switch my work to ABC-1001: finish the validation.")
        d2 = self.draft()
        self.assertEqual(postable(d2), {A: 60})
        r = self.post(d2["hash"])
        self.assertEqual([(p["issue_key"], p["time_spent"], p["started"][11:16]) for p in fj.posts],
                         [(C, "2h", "09:00"), (A, "1h", "11:00")])  # A starts after the time already in Jira
        self.assertTrue(r["ok"], r)

    def test_only_the_surplus_is_held_back(self):
        """C posted 2h (09:00-11:00); the rules now give C 1h (11:00-12:00) and A 2h (09:00-11:00): 1h of C's posted
        time is A's, so A offers only 1h, starting after the posted window."""
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.turn("s0", 15, 0, 60, "feature/ABC-1003-retry", "Let's work on ABC-1003: start the retry change.", day=PREV)
        self.turn("s1", 9, 0, 60, "feature/order-validation", "Add validation for the order form fields please.")
        self.turn("s1", 10, 0, 60, "feature/order-validation", "Now cover the empty basket case and write the tests for it.")
        self.lines(A, [(9, 0, 10, 55, "Added validation for the order form fields.")])
        self.lines(C, [(9, 0, 10, 55, "Started the retry change.")])
        fj = self.fake_jira()
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {C: 120})
        self.assertTrue(self.post(d["hash"])["ok"])
        self.pick("active: %s 09:00 %s in %s" % (D, A, REPO))
        self.my_branch(C, "feature/ABC-1003-retry")
        self.turn("s1", 11, 0, 60, "feature/ABC-1003-retry", "Back to ABC-1003: finish the retry change.")
        d2 = self.draft()
        self.assertEqual(postable(d2), {A: 60})
        self.assertIn("rules now give it 1h", "\n".join(d2.get("posted_notes") or []))
        r = self.post(d2["hash"])
        self.assertTrue(r["ok"], r)
        self.assertEqual([(p["issue_key"], p["time_spent"], p["started"][11:16]) for p in fj.posts],
                         [(C, "2h", "09:00"), (A, "1h", "11:00")])  # not on top of the posted 09:00-11:00

    def test_an_edited_time_does_not_bypass_the_cap(self):
        from chitragupta import jirapost
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.turn("s0", 15, 0, 60, "feature/ABC-1003-retry", "Let's work on ABC-1003: start the retry change.", day=PREV)
        self.turn("s1", 9, 0, 60, "feature/order-validation", "Add validation for the order form fields please.")
        self.turn("s1", 10, 0, 60, "feature/order-validation", "Now cover the empty basket case and write the tests for it.")
        self.lines(A, [(9, 0, 11, 55, "Added validation for the order form fields.")])
        self.lines(C, [(9, 0, 10, 55, "Started the retry change.")])
        self.fake_jira()
        d = self.draft()
        self.assertTrue(self.post(d["hash"])["ok"])  # C 2h
        self.pick("active: %s 09:00 %s in %s" % (D, A, REPO))
        self.turn("s1", 11, 0, 60, "feature/order-validation", "Keep going with the validation.")
        self.assertEqual(postable(self.draft()), {A: 60})  # 3h on A now, 2h of it already in Jira on C
        jirapost.edit(D, A, self.cfg(), time_spent="3h")
        d = self.draft()
        self.assertEqual(postable(d), {A: 60})
        self.assertEqual(d["edits"], {A: {"time": 180}})  # your edit is kept as you gave it
        self.assertEqual(self.draft()["hash"], d["hash"])  # and a rebuild doesn't cut it again
        self.assertEqual(postable(self.draft()), {A: 60})
        d = jirapost.edit(D, A, self.cfg(), comment="Added the order form validation.")  # a later edit keeps the 3h
        self.assertEqual(d["edits"][A], {"time": 180, "comment": "Added the order form validation."})
        self.assertEqual(postable(self.draft()), {A: 60})

    def test_the_edit_command_shows_the_draft_a_post_accepts(self):
        from chitragupta import cli
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.turn("s0", 15, 0, 60, "feature/ABC-1003-retry", "Let's work on ABC-1003: start the retry change.", day=PREV)
        self.turn("s1", 9, 0, 60, "feature/order-validation", "Add validation for the order form fields please.")
        self.turn("s1", 10, 0, 60, "feature/order-validation", "Now cover the empty basket case and write the tests for it.")
        self.lines(A, [(9, 0, 11, 55, "Added validation for the order form fields.")])
        self.lines(C, [(9, 0, 10, 55, "Started the retry change.")])
        self.fake_jira()
        self.assertTrue(self.post(self.draft()["hash"])["ok"])  # C 2h
        self.pick("active: %s 09:00 %s in %s" % (D, A, REPO))
        self.turn("s1", 11, 0, 60, "feature/order-validation", "Keep going with the validation.")
        self.draft()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(cli.main(["worklog", "edit", D, A, "--time", "3h", "--json"]), 0)
        shown = json.loads(buf.getvalue())
        self.assertEqual(postable(shown["drafts"][0]), {A: 60})
        self.assertEqual(shown["hash"], self.draft()["hash"])


# =============================================================================== top-up entries (compose#1, post#3, e2e#5, attribution#4)

class TopUpAfterPost(Pipeline):
    def setUp(self):
        super().setUp()
        self.hist = [(9, 0, "To Do", "In Development"), (12, 0, "In Development", "Development Completed")]
        self.jira({DD: ("Development Completed", True, self.hist)})
        self.turn("s1", 10, 0, 35, "feature/ABC-1004-export", "Work on ABC-1004: the export.")
        self.turn("s1", 14, 0, 20, "feature/ABC-1004-export", "Prepare the PR for ABC-1004.")
        self.lines(DD, [(10, 0, 10, 30, "Updated the export mapping."),
                        (14, 0, 14, 15, "Prepared the export change for review.")])

    def test_time_settled_after_the_post_becomes_a_second_entry_posted_once(self):
        from chitragupta import jirapost
        self.prs([], status="partial")
        d1 = self.draft()
        fj = self.fake_jira()
        self.assertTrue(self.post(d1["hash"])["ok"])
        self.prs([{"number": 21, "created_at": iso(D, 14, 25), "branch": "feature/ABC-1004-export", "target": "main"}])
        d2 = self.draft()
        self.assertEqual(ids(d2), [(DD, 35), (DD + "#2", 20)])
        top = d2["entries"][1]
        self.assertEqual((top["part"], top["start"], top["comment"]), (2, "14:00", "Prepared the export change for review."))
        self.assertFalse(top.get("needs_comment"))
        # the evening read now shows the posted 35m: it is Chitragupta's own post, so the 20m is still offered
        self.evening(worklogs=[(DD, 10, 0, 35, ME)])
        d3 = self.draft()
        self.assertEqual(postable(d3), {DD + "#2": 20})
        self.assertEqual(d3["hash"], self.draft()["hash"])  # stable on rebuild
        r = self.post(d3["hash"])
        self.assertTrue(r["ok"], r)
        self.assertEqual([(p["issue_key"], p["time_spent"], p["started"][11:16]) for p in fj.posts],
                         [(DD, "35m", "10:00"), (DD, "20m", "14:00")])
        r = self.post(self.draft()["hash"])
        self.assertEqual([x["status"] for x in r["results"]], ["skipped-already-posted"] * 2)
        self.assertEqual(len(fj.posts), 2)
        led = jirapost.load_ledger()
        self.assertEqual(sorted(v.get("part", 1) for v in led.values()), [1, 2])

    def test_a_time_line_after_the_post_adds_to_the_second_entry(self):
        self.prs([], status="partial")
        d1 = self.draft()
        fj = self.fake_jira()
        self.assertTrue(self.post(d1["hash"])["ok"])
        self.prs([{"number": 21, "created_at": iso(D, 14, 25), "branch": "feature/ABC-1004-export", "target": "main"}])
        self.evening(worklogs=[(DD, 10, 0, 35, ME)])
        self.pick("time: 2026-11-04 16:00 30m ABC-1004 Wrote the export notes.")
        d = self.draft()
        self.assertEqual(postable(d), {DD + "#2": 50})
        self.assertEqual(d["entries"][1]["start"], "14:00")
        self.assertTrue(self.post(d["hash"])["ok"])
        self.assertEqual([p["time_spent"] for p in fj.posts], ["35m", "50m"])

    def test_the_second_entry_can_be_edited_and_dropped_by_its_id(self):
        from chitragupta import jirapost
        self.prs([], status="partial")
        d1 = self.draft()
        self.fake_jira()
        self.assertTrue(self.post(d1["hash"])["ok"])
        self.prs([{"number": 21, "created_at": iso(D, 14, 25), "branch": "feature/ABC-1004-export", "target": "main"}])
        d2 = self.draft()
        d3 = jirapost.edit(D, DD + "#2", self.cfg(), comment="Prepared the export PR.")
        self.assertNotEqual(d3["hash"], d2["hash"])
        self.assertEqual(self.draft()["entries"][1]["comment"], "Prepared the export PR.")  # kept through rebuilds
        with self.assertRaises(jirapost.DraftError):
            jirapost.edit(D, DD, self.cfg(), time_spent="1h")  # the posted part is changed in Jira
        d4 = jirapost.edit(D, DD + "#2", self.cfg(), drop=True)
        self.assertEqual(ids(d4), [(DD, 35)])
        self.assertEqual(ids(self.draft()), [(DD, 35)])
        d5 = jirapost.edit(D, DD + "#2", self.cfg(), restore=True)
        self.assertEqual(ids(d5), [(DD, 35), (DD + "#2", 20)])
        self.assertEqual(d5["entries"][1]["comment"], "Prepared the export change for review.")  # the edit is undone


class TopUpMoreWorkLater(Pipeline):
    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, [])})
        self.turn("s1", 10, 0, 120, "feature/ABC-1001-x", "Continue the cache work on the order list.")
        self.lines(A, [(10, 0, 11, 55, "Updated the cache expiry for the order list.")])
        self.clock(D, 17, 0)
        self.fj = self.fake_jira()
        self.assertTrue(self.post(self.draft()["hash"])["ok"])
        self.turn("s1", 17, 30, 60, "feature/ABC-1001-x", "Now handle the empty cache case please.")
        self.lines(A, [(17, 30, 18, 25, "Updated the empty cache handling for the order list.")])
        self.clock(D, 19, 30)

    def test_more_work_on_a_posted_ticket_is_offered_after_the_evening_read(self):
        self.evening(worklogs=[(A, 10, 0, 120, ME)])
        d = self.draft()
        self.assertEqual(postable(d), {A + "#2": 60})
        top = d["entries"][1]
        self.assertEqual((top["start"], top["comment"]), ("17:30", "Updated the empty cache handling for the order list."))
        self.assertTrue(self.post(d["hash"])["ok"])
        self.assertEqual([(p["time_spent"], p["started"][11:16]) for p in self.fj.posts], [("2h", "10:00"), ("1h", "17:30")])

    def test_your_own_other_jira_worklog_is_not_offered_again(self):
        self.evening(worklogs=[(A, 10, 0, 120, ME), (A, 16, 0, 30, ME), (A, 16, 0, 45, "jira-other")])
        self.assertEqual(postable(self.draft()), {A + "#2": 30})  # 3h measured - 2h posted - your 30m

    def test_a_remainder_under_five_minutes_is_left_out(self):
        self.evening(worklogs=[(A, 10, 0, 120, ME), (A, 16, 0, 56, ME)])
        d = self.draft()
        self.assertEqual(postable(d), {})
        self.assertEqual([e["minutes"] for e in d["entries"]], [120])


class TopUpUnknownSize(Pipeline):
    def test_a_posted_entry_of_unknown_size_gets_no_follow_up(self):
        """A ledger record without its time and no saved draft to say it: how much is in Jira is unknown, so nothing
        of that ticket is offered again."""
        from chitragupta import jirapost
        self.jira({A: ("In Development", True, [])})
        self.turn("s1", 10, 0, 120, "feature/ABC-1001-x", "Continue the cache work on the order list.")
        self.lines(A, [(10, 0, 11, 55, "Updated the cache expiry for the order list.")])
        d = self.draft()
        jirapost._ledger_put(d["entries"][0]["hash"], {"day": D, "issue_key": A, "status": "posted", "worklog_id": "1"})
        os.remove(jirapost.draft_path(D))
        self.assertEqual(postable(self.draft()), {})


class TopUpOffMode(OffBase):
    def test_off_mode_keeps_one_entry_and_says_so(self):
        from chitragupta import common, jirapost
        d = self.draft()
        jirapost._ledger_put(d["entries"][0]["hash"], {"day": OFF_DAY, "issue_key": "ABC-1001", "status": "posted",
                                                       "worklog_id": "50001", "time_spent": "2h 30m",
                                                       "started": d["entries"][0]["started"]})
        rows = json.loads(json.dumps(common.read_json(common.hp("data", "timesheets", OFF_DAY + ".json"))))
        rows["entries"][0]["minutes"] = 150  # ABC-1001: 3h 30m now
        common.write_json(common.hp("data", "timesheets", OFF_DAY + ".json"), rows)
        d2 = jirapost.ensure(OFF_DAY, self.cfg())
        self.assertEqual([jirapost.entry_id(e) for e in d2["entries"]], ["ABC-1001", "ABC-1002"])
        self.assertEqual(d2["entries"][0]["minutes"], 150)  # the posted entry, as posted
        note = "\n".join(d2.get("posted_notes") or [])
        self.assertIn("1h more", note)
        self.assertIn("in Jira yourself", note)
        self.assertNotIn("/cg:log", note)


# =============================================================================== the unresolved lock (post#2)

class UnresolvedLock(Pipeline):
    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, [(9, 0, "To Do", "In Development")])})
        self.turn("s1", 10, 0, 90, "feature/ABC-1001-validation", "Start the order form validation change.")
        self.lines(A, [(10, 0, 10, 45, "Reproduced the issue in QA and traced where the order stopped.")])

    def test_a_comment_edit_keeps_the_lock_and_the_retry_finds_the_lost_post(self):
        from chitragupta import jirapost
        d = self.draft()
        fj = self.fake_jira(lose=True)
        self.assertEqual([x["status"] for x in self.post(d["hash"])["results"]], ["unknown"])
        jirapost.edit(D, A, self.cfg(), comment="Reproduced the issue in QA and traced the stuck order.")
        for kw in ({"time_spent": "1h"}, {"start": "09:00"}):
            with self.subTest(kw=kw), self.assertRaises(jirapost.DraftError):
                jirapost.edit(D, A, self.cfg(), **kw)
        self.turn("s1", 14, 0, 30, "feature/ABC-1001-validation", "Continue the validation.")  # a measured rebuild
        d2 = self.draft()
        self.assertEqual(d2["entries"][0]["minutes"], 90)  # the unresolved entry stays as it was sent
        self.assertIn("outcome unknown", jirapost.table([d2], self.cfg()).split("\n")[1])
        r = self.post(d2["hash"])
        self.assertEqual(r["results"][0]["status"], "skipped-duplicate")
        self.assertEqual(len([w for w in fj.remote[A] if w["started"][11:16] == "10:00"]), 1)
        self.assertEqual(len(fj.posts), 2)  # the lost one and the 30m follow-up; never the 90m twice

    def test_a_dropped_unknown_entry_comes_back_exactly_as_sent(self):
        from chitragupta import jirapost
        d = self.draft()
        fj = self.fake_jira(lose=True)
        self.post(d["hash"])
        sent = d["entries"][0]
        d1 = jirapost.edit(D, A, self.cfg(), drop=True)
        self.assertEqual(d1["entries"], [])
        self.assertEqual(self.draft()["entries"], [])  # dropped: no follow-up either
        with self.assertRaises(jirapost.DraftError):
            jirapost.edit(D, A, self.cfg(), time_spent="1h")  # not in the draft
        d2 = jirapost.edit(D, A, self.cfg(), restore=True)
        e = d2["entries"][0]
        self.assertEqual((e["start"], e["minutes"], e["started"]), (sent["start"], sent["minutes"], sent["started"]))
        self.assertTrue(e.get("needs_comment"))  # the comment sent isn't in the ledger
        with self.assertRaises(jirapost.DraftError):
            jirapost.edit(D, A, self.cfg(), start="09:00")
        d3 = jirapost.edit(D, A, self.cfg(), comment="Reproduced the issue in QA.")
        r = self.post(d3["hash"])
        self.assertEqual([x["status"] for x in r["results"]], ["skipped-duplicate"])
        self.assertEqual(len(fj.posts), 1)


# =============================================================================== "nothing sent" (post#4) and the budget (post#1)

class NotSent(OffBase):
    def fake(self, post_raise=None, post_error=None, budget=False):
        from chitragupta import common, mcpjobs
        self.jobs = []
        ids_ = iter(range(50001, 50100))

        def run(job, servers, reads, writes, task, schema, cfg, health, day=None, max_turns=5, **kw):
            day = day or common.workday(common.now(), cfg)
            if budget:  # the real budget check (mcpjobs.run)
                manual = common.env("MCP_MANUAL") == "1"
                if not manual and mcpjobs.budget_left(health, cfg, day) <= 0:
                    raise mcpjobs.JobError("daily MCP call budget used up", skip=True)
                ck = "manual_calls" if manual else "calls"
                c = health.setdefault("mcp", {}).setdefault(ck, {})
                c[day] = int(c.get(day) or 0) + 1
            self.jobs.append(job)
            if job == "jira-worklog-check":
                keys = ["ABC-1001", "ABC-1002"]
                return {"calls": [{"name": "mcp__mcp-atlassian__jira_get_worklog", "input": {"issue_key": k},
                                   "is_error": False, "result": json.dumps({"worklogs": []})} for k in keys],
                        "result": '{"done": true}'}
            if post_raise:
                raise post_raise
            args = common.read_json(kw["post_pin"])["args"]
            if post_error:
                return {"calls": [{"name": "mcp__mcp-atlassian__jira_add_worklog", "input": args, "is_error": True,
                                   "result": post_error}], "result": ""}
            return {"calls": [{"name": "mcp__mcp-atlassian__jira_add_worklog", "input": args, "is_error": False,
                               "result": json.dumps({"worklog": {"id": str(next(ids_))}})}], "result": '{"done": true}'}
        mcpjobs.run = run

    def post(self, h):
        from chitragupta import jirapost
        return jirapost.post({"from": OFF_DAY, "to": OFF_DAY, "hash": h}, gate=lambda a: (None, {}))

    def test_refused_before_any_call_is_not_frozen_or_locked(self):
        from chitragupta import jirapost, mcpjobs
        d = self.draft()
        self.fake(post_raise=mcpjobs.JobError("daily MCP call budget used up", skip=True))
        r = self.post(d["hash"])
        self.assertFalse(r["ok"])
        self.assertTrue(all(x["status"] == "failed" and "nothing reached Jira" in x["why"] for x in r["results"]), r)
        recs = list(jirapost.load_ledger().values())
        self.assertEqual({(x["status"], x.get("sent")) for x in recs}, {("failed", False)})
        self.assertIn("nothing sent", jirapost.table([jirapost.load(OFF_DAY)], self.cfg()))
        d2 = jirapost.edit(OFF_DAY, "ABC-1001", self.cfg(), time_spent="1h")  # nothing is in Jira: it can change
        self.assertEqual(d2["entries"][0]["minutes"], 60)

    def test_a_guard_refusal_is_not_sent_and_a_jira_error_still_locks(self):
        from chitragupta import jirapost
        d = self.draft()
        self.fake(post_error="Chitragupta safety guard (read-only): jira_add_worklog comment differs")
        self.post(d["hash"])
        self.assertEqual({x.get("sent") for x in jirapost.load_ledger().values()}, {False})
        jirapost.edit(OFF_DAY, "ABC-1001", self.cfg(), time_spent="1h")
        d = jirapost.load(OFF_DAY)
        self.fake(post_error="Jira answered 500")
        self.post(d["hash"])
        with self.assertRaises(jirapost.DraftError):
            jirapost.edit(OFF_DAY, "ABC-1001", self.cfg(), time_spent="2h")

    def test_a_typed_post_is_counted_apart_from_the_background_budget(self):
        from chitragupta import cli, common
        d = self.draft()
        self.fake(budget=True)
        today = common.workday(common.now(), self.cfg())
        common.write_json(common.wl("health.json"), {"mcp": {"calls": {today: 10}}})  # the day's budget is used up
        self.expand("%s %s" % (OFF_DAY, d["hash"]), sid="s-9")
        self.assertEqual(self.session_hook(self.helper("%s %s" % (OFF_DAY, d["hash"])), sid="s-9"), (0, None))
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-9"
        self.addCleanup(os.environ.pop, "CLAUDE_CODE_SESSION_ID", None)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(cli.main(["worklog", "post", OFF_DAY, d["hash"]]), 0)
        self.assertEqual(buf.getvalue().count("posted (worklog"), 2)
        mcp = common.read_json(common.wl("health.json"))["mcp"]
        self.assertEqual(mcp["calls"][today], 10)
        self.assertEqual(mcp["manual_calls"][today], 3)  # one read, two posts

    def test_a_skip_after_the_run_made_a_call_still_locks(self):
        """A server found not connected after the run (a skip) whose run did call jira_add_worklog: it may be in Jira."""
        from chitragupta import jirapost, mcpjobs
        d = self.draft()
        ex = mcpjobs.JobError("server mcp-atlassian unreachable: pending", skip=True, transient=True)
        ex.calls = 1
        self.fake(post_raise=ex)
        r = self.post(d["hash"])
        self.assertEqual({x["status"] for x in r["results"]}, {"unknown"})
        self.assertEqual({x.get("sent") for x in jirapost.load_ledger().values()}, {None})
        with self.assertRaises(jirapost.DraftError):
            jirapost.edit(OFF_DAY, "ABC-1001", self.cfg(), time_spent="1h")

    def test_a_command_with_too_many_entries_is_refused_up_front(self):
        from chitragupta import jirapost
        d = self.draft()
        self.fake()
        real = jirapost.MAX_POSTS
        jirapost.MAX_POSTS = 1
        self.addCleanup(setattr, jirapost, "MAX_POSTS", real)
        r = self.post(d["hash"])
        self.assertFalse(r["ok"])
        self.assertIn("2 entries", r["error"])
        self.assertEqual(self.jobs, [])


class NotSentMeasured(Pipeline):
    def test_an_entry_nothing_was_sent_for_follows_the_worklog(self):
        from chitragupta import jirapost, mcpjobs
        self.jira({A: ("In Development", True, [])})
        self.turn("s1", 10, 0, 60, "feature/ABC-1001-x", "Continue the cache work on the order list.")
        self.lines(A, [(10, 0, 10, 55, "Updated the cache expiry for the order list.")])
        fj = self.fake_jira()

        def run(job, *a, **kw):
            if job == "jira-worklog-post":
                raise mcpjobs.JobError("server mcp-atlassian unreachable: failed", skip=True)
            return fj(job, *a, **kw)
        mcpjobs.run = run
        r = self.post(self.draft()["hash"])
        self.assertEqual([x["status"] for x in r["results"]], ["failed"])
        self.assertIn("nothing reached Jira", r["results"][0]["why"])
        self.turn("s1", 14, 0, 30, "feature/ABC-1001-x", "Now handle the empty cache case please.")
        d = self.draft()
        self.assertEqual(ids(d), [(A, 90)])  # not frozen at the 60 that was never sent, and no follow-up
        self.assertIn("nothing sent", jirapost.table([d], self.cfg()))


class NotSentRealJob(OffBase):
    """post_one through the real mcpjobs.run: only the process behind the command guard is faked."""

    def setUp(self):
        super().setUp()
        from chitragupta import mcpjobs, plugin
        from chitragupta.safety import commands
        from tests.test_jira_server_resolve import mcp_atlassian
        mcpjobs.claude_json = self._real_mcp[1]
        mcpjobs.run = self._real_mcp[0]
        cj = plugin.claude_json_path()
        os.makedirs(os.path.dirname(cj), exist_ok=True)
        with open(cj, "w", encoding="utf-8") as f:
            json.dump({"mcpServers": {"jira": mcp_atlassian()}, "projects": {}}, f)
        real_exe, real_run = mcpjobs.claude_exe, commands.run
        self.addCleanup(setattr, mcpjobs, "claude_exe", real_exe)
        self.addCleanup(setattr, commands, "run", real_run)
        mcpjobs.claude_exe = lambda cfg: ["claude"]
        self.status, self.result = "connected", None

        def fake_run(argv, purpose, cwd=None, input_text=None, timeout=120, env_extra=None, cfg=None):
            from chitragupta import common
            pin = common.read_json(env_extra[common.JIRA_POST_PIN_ENV])
            ev = [{"type": "system", "subtype": "init", "tools": [],
                   "mcp_servers": [{"name": "jira", "status": self.status}]}]
            if self.result is not None:
                ev += [{"type": "assistant", "message": {"content": [
                           {"type": "tool_use", "id": "t0", "name": "mcp__jira__jira_add_worklog", "input": pin["args"]}]}},
                       {"type": "user", "message": {"content": [
                           {"type": "tool_result", "tool_use_id": "t0", "content": self.result, "is_error": True}]}}]
            ev.append({"type": "result", "subtype": "success", "usage": {}, "total_cost_usd": 0, "result": ""})
            return 0, "\n".join(json.dumps(e) for e in ev), ""
        commands.run = fake_run

    def test_a_server_down_before_any_call_is_not_sent(self):
        from chitragupta import jirapost
        self.status = "failed"
        self.assertEqual(jirapost.post_one(self.draft()["entries"][0], self.cfg(), {})[0], "not-sent")

    def test_a_call_made_while_the_server_was_still_connecting_may_be_in_jira(self):
        from chitragupta import jirapost
        self.status, self.result = "pending", "Jira did not answer in time"
        self.assertEqual(jirapost.post_one(self.draft()["entries"][0], self.cfg(), {})[0], "unknown")


# =============================================================================== start times (post#10, e2e#11)

class StartTimes(OffBase):
    def test_after_midnight_rows_do_not_move_the_start(self):
        from chitragupta import jirapost
        from tests.support import write_config
        write_config(self.home, {"ticket_prefixes": ["ABC"], "day_starts_at": "04:00",
                                 "jira_worklog": {"attribution": {"enabled": False}},
                                 "mcp": {"jira": {"enabled": True, "worklog_post": True}}})
        d = jirapost.build(OFF_DAY, self.cfg(), rows=[
            {"ticket": "ABC-1001", "minutes": 90, "start": "22:00", "desc": "Supported the night release."},
            {"ticket": "ABC-1001", "minutes": 60, "start": "00:30", "desc": "Checked the release afterwards."}])
        e = d["entries"][0]
        self.assertEqual(e["start"], "22:00")
        self.assertTrue(e["started"].startswith("2026-11-02T22:00"), e["started"])


class StartTimesMeasured(Pipeline):
    def test_time_lines_after_midnight_or_without_a_start(self):
        self.jira({A: ("In Development", True, [])})
        self.turn("s1", 11, 0, 60, "feature/ABC-1001-x", "Continue the cache work on the order list.")
        self.lines(A, [(11, 0, 11, 55, "Updated the cache expiry for the order list.")])
        self.pick("time: 23:30 1h ABC-1001 Supported the night release.")
        self.pick("time: 00:30 30m ABC-1001 Checked the release afterwards.")
        self.pick("time: 1h ABC-1001 Paired on the cache change.")  # no start: shown at day_start (10:30)
        e = self.draft()["entries"][0]
        self.assertEqual(e["start"], "11:00")
        self.assertTrue(e["started"].startswith(D + "T11:00"), e["started"])


# =============================================================================== descriptions (e2e#8, post#11)

class Descriptions(Pipeline):
    def test_a_time_line_does_not_describe_undescribed_measured_time(self):
        self.jira({A: ("In Development", True, [])})
        self.turn("s1", 10, 0, 120, "feature/ABC-1001-x", "Continue the cache work on the order list.")
        self.pick("time: 1h ABC-1001 Paired on the cache change.")
        d = self.draft()
        e = d["entries"][0]
        self.assertEqual(e["minutes"], 180)
        self.assertTrue(e.get("needs_comment"))
        fj = self.fake_jira()
        r = self.post(d["hash"])
        self.assertEqual([x["status"] for x in r["results"]], ["needs-description"])
        self.assertEqual(fj.jobs, [])

    def test_a_masked_line_is_never_a_jira_comment(self):
        from chitragupta import jirapost
        rows = jirapost._rows_of({"kind": "message", "measured": True, "entries": [
            {"ticket": A, "minutes": 60, "start": "10:00", "description": "Fixed the retry timeout for order XXXXXX.",
             "description_masked": True, "start_known": True}]})
        d = jirapost.build(D, self.cfg(), info={"source": "attributed worklog", "rows": rows, "held": [],
                                                 "attributed": True, "mode": "on", "why": ""})
        e = d["entries"][0]
        self.assertEqual(e["comment"], "")
        self.assertTrue(e.get("needs_comment"))
        self.assertEqual(d["lines_held_back"], 1)

    def test_a_line_with_a_mask_is_held_back_without_the_flag_too(self):
        from chitragupta import jirapost
        for desc in ("Fixed the retry timeout for order XXXXXX.", "Rotated the [GITHUB-TOKEN] for the export job."):
            with self.subTest(desc=desc):
                d = jirapost.build(D, self.cfg(), info={
                    "source": "attributed worklog", "held": [], "attributed": True, "mode": "on", "why": "",
                    "rows": [{"ticket": A, "minutes": 60, "start": "10:00", "desc": desc}]})
                self.assertEqual((d["entries"][0]["comment"], d["lines_held_back"]), ("", 1))
                self.assertTrue(d["entries"][0].get("needs_comment"))
                off = jirapost.build(D, self.cfg(), rows=[{"ticket": A, "minutes": 60, "start": "10:00", "desc": desc}])
                self.assertEqual(off["entries"][0]["comment"], "Worked on %s." % A)  # off: the generic line

    def test_the_preview_marks_masked_descriptions(self):
        from chitragupta import jiraworklog
        pv = jiraworklog.preview_view({"kind": "message", "entries": [
            {"ticket": A, "minutes": 60, "start_hhmm": "10:00", "desc": "Fixed the retry timeout for order 123456."},
            {"ticket": B, "minutes": 30, "start_hhmm": "11:00", "desc": "Checked the export job logs."}]}, {})
        self.assertEqual([e["description_masked"] for e in pv["entries"]], [True, False])
        self.assertNotIn("123456", json.dumps(pv))


# =============================================================================== manual time windows (e2e#7, compose#9, compose#13)

class ManualWindows(unittest.TestCase):
    def blk(self, ticket, wins, minutes):
        return {"ticket": ticket, "start": wins[0][0], "end": wins[-1][1], "minutes": float(minutes),
                "alloc": list(wins), "lines": [], "spans": list(wins)}

    def man(self, ticket, hh, mm, minutes, text="Design review meeting."):
        return {"ticket": ticket, "minutes": minutes, "text": text, "start_dt": at(D, hh, mm) if hh is not None else None}

    def run_(self, blocks, manual, already=None):
        from chitragupta import timesheet as T
        gross = {}
        out = {}
        for e in T.measured_entries(blocks, manual, already, gross=gross):
            out[e["ticket"]] = out.get(e["ticket"], 0) + e["minutes"]
        return out, gross

    def test_parallel_blocks_lose_only_their_share(self):
        w = [(at(D, 10, 0), at(D, 12, 0))]
        got, gross = self.run_([self.blk(A, w, 60), self.blk(C, w, 60)], [self.man(B, 10, 0, 60)])
        self.assertEqual(got, {A: 30, C: 30, B: 60})
        self.assertEqual(gross, {A: 30, C: 30, B: 60})

    def test_a_block_keeps_the_time_it_had_alone(self):
        got, _ = self.run_([self.blk("ABC-1", [(at(D, 10, 0), at(D, 12, 0))], 90),
                            self.blk("ABC-2", [(at(D, 10, 0), at(D, 11, 0))], 30)], [self.man("ABC-3", 10, 0, 60)])
        self.assertEqual(got, {"ABC-1": 60, "ABC-3": 60})

    def test_single_session_unchanged(self):
        got, _ = self.run_([self.blk(A, [(at(D, 10, 0), at(D, 11, 30))], 90)],
                           [self.man(A, 11, 0, 30, "Synced with the team.")])
        self.assertEqual(got, {A: 90})

    def test_time_already_in_jira_comes_off_manual_time_too(self):
        blocks = [self.blk(A, [(at(D, 10, 0), at(D, 12, 0))], 120)]
        manual = [self.man(A, 15, 0, 60, "Sprint meeting.")]
        got, gross = self.run_(blocks, manual, [(A, 180)])
        self.assertEqual(got, {})
        self.assertEqual(gross, {A: 180})
        got, _ = self.run_(blocks, manual, [(A, 150)])
        self.assertEqual(got, {A: 30})


class ManualWindowsPipeline(Pipeline):
    def test_parallel_sessions_lose_only_their_share(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.my_branch(A, "feature/ABC-1001-cache")
        self.my_branch(C, "feature/ABC-1003-retry")
        self.turn("s1", 10, 0, 120, "feature/ABC-1001-cache", "Continue the cache work on the order list.")
        self.turn("s2", 10, 0, 120, "feature/ABC-1003-retry", "Start the retry change for the payment call.", repo=WT2)
        self.pick("time: 10:00 1h ABC-1002 Design review meeting.")
        self.assertEqual(self.jira_minutes(self.build()), {A: 30, C: 30, B: 60})


# =============================================================================== off-mode refresh and restore (post#5, post#6)

class OffModeRefresh(OffBase):
    def test_a_draft_from_the_preview_follows_the_evening_message(self):
        from chitragupta import common, jirapost
        p = common.hp("data", "timesheets", OFF_DAY + ".json")
        sheet = common.read_json(p)
        os.remove(p)
        d0 = jirapost.ensure(OFF_DAY, self.cfg())
        self.assertEqual((d0["source"], d0["entries"]), ("preview", []))
        common.write_json(p, sheet)
        d1 = jirapost.ensure(OFF_DAY, self.cfg())
        self.assertEqual(d1["source"], "evening message")
        self.assertEqual([e["issue_key"] for e in d1["entries"]], ["ABC-1001", "ABC-1002"])
        self.assertNotEqual(d1["hash"], d0["hash"])
        jirapost.edit(OFF_DAY, "ABC-1001", self.cfg(), comment="Retested the upload fix and wrote the RCA.")
        sheet["entries"][1]["minutes"] = 90
        sheet["status"] = "composed"
        common.write_json(p, sheet)
        os.utime(p, (os.path.getmtime(p) + 5, os.path.getmtime(p) + 5))
        d2 = jirapost.ensure(OFF_DAY, self.cfg())
        self.assertEqual(d2["entries"][0]["comment"], "Retested the upload fix and wrote the RCA.")
        self.assertEqual(d2["entries"][1]["minutes"], 90)


class Restore(OffBase):
    def test_restore_undoes_a_drop_and_an_edit(self):
        from chitragupta import jirapost
        d0 = self.draft()
        d1 = jirapost.edit(OFF_DAY, "ABC-1002", self.cfg(), drop=True)
        self.assertEqual([e["issue_key"] for e in d1["entries"]], ["ABC-1001"])
        self.assertEqual(jirapost.ensure(OFF_DAY, self.cfg(), rebuild=True)["dropped"], ["ABC-1002"])  # draft keeps it
        d2 = jirapost.edit(OFF_DAY, "ABC-1002", self.cfg(), restore=True)
        self.assertEqual([e["issue_key"] for e in d2["entries"]], ["ABC-1001", "ABC-1002"])
        self.assertEqual(d2["dropped"], [])
        self.assertEqual(d2["hash"], d0["hash"])
        jirapost.edit(OFF_DAY, "ABC-1001", self.cfg(), time_spent="1h")
        d3 = jirapost.edit(OFF_DAY, "ABC-1001", self.cfg(), restore=True)
        self.assertEqual(d3["entries"][0]["minutes"], 150)
        self.assertNotIn("edited", d3["entries"][0])
        with self.assertRaises(jirapost.DraftError):
            jirapost.edit(OFF_DAY, "ABC-1001", self.cfg(), restore=True)  # nothing to undo
        jirapost._ledger_put(d3["entries"][0]["hash"], {"day": OFF_DAY, "issue_key": "ABC-1001", "status": "posted",
                                                        "worklog_id": "1"})
        with self.assertRaises(jirapost.DraftError):
            jirapost.edit(OFF_DAY, "ABC-1001", self.cfg(), restore=True)

    def test_cli_restore(self):
        from chitragupta import cli
        self.draft()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["worklog", "edit", OFF_DAY, "ABC-1002", "--drop"]), 0)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(cli.main(["worklog", "edit", OFF_DAY, "ABC-1002", "--restore"]), 0)
        self.assertIn("ABC-1002", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
