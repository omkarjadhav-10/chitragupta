"""The last decision before a Jira add: what you approved is what is still owed, to the place you approved it for.

The reviewed draft carries a review basis (chitragupta/worklogbalance.py): the scope it was made under and the worklogs
of yours it already took off. A post compares both with the configuration and with Jira as they are now, right before
each add. Sections follow the acceptance checks: AC01 time that appears after the review, AC02 time already taken off
at the review, AC03 a scope that changed, AC04 what must stay as it was, AC05 contenders, crashes and lost answers.

Synthetic data only (ABC-…, XYZ-…, acme.test); a fake Jira; no MCP server, Slack or model is called."""
import datetime as dt
import json
import os
import threading
import time
import unittest

from tests.support import write_config
from tests.test_jira_worklog_post import DAY as OFF_DAY, Base as OffBase
from tests.test_worklog_attribution import A, C, D, ME, WT2, at, iso
from tests.test_worklog_pipeline import OTHER, FakeJira, Pipeline

BRANCH = "feature/ABC-1001-cache"
LINE = "Updated the order form validation."


def row(hh, mm, minutes, wid="501", who=ME, seconds=None, day=D, ss=0, author=True):
    """One worklog as jira_get_worklog returns it. author False: no author; a string: the author as a plain name."""
    out = {"id": wid, "started": (at(day, hh, mm) + dt.timedelta(seconds=ss)).isoformat(timespec="seconds"),
           "timeSpentSeconds": minutes * 60 if seconds is None else seconds}
    if author is True:
        out["author"] = {"accountId": who}
    elif author:
        out["author"] = author
    if wid is None:
        out.pop("id")
    return out


def shown(d):
    """[(entry id, minutes, start)] of the entries a post could add."""
    from chitragupta import jirapost
    return [(jirapost.entry_id(e), e["minutes"], e["start"]) for e in d["entries"]
            if not jirapost.frozen_entry(d["day"], e)]


class Flow(Pipeline):
    """An hour of measured, described work on ABC-1001, 10:00-11:00."""

    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, [])})
        self.turn("s1", 10, 0, 60, BRANCH)
        self.lines(A, [(10, 0, 10, 55, LINE)])

    def remote(self, *rows, **kw):
        """A fake Jira holding `rows` on ABC-1001 (kw: more FakeJira arguments, or other tickets' rows)."""
        return self.fake_jira(remote=dict({A: list(rows)}, **kw.pop("more", {})), **kw)

    def statuses(self, res):
        return [r["status"] for r in res["results"]]

    def why(self, res):
        return "%s %s" % (res.get("error") or "", " ".join(r.get("why") or "" for r in res["results"]))

    def table(self, d):
        from chitragupta import jirapost
        return jirapost.table([d], self.cfg())

    def approve(self):
        """What /cg:worklog shows now: the hash to type."""
        from chitragupta import jirapost
        return jirapost.ensure(D, self.cfg())


# =============================================================================== AC01

class AC01TimeThatAppearsAfterTheReview(Flow):
    def test_the_old_approval_is_held_and_the_remainder_needs_a_fresh_one(self):
        d = self.approve()
        self.assertEqual(shown(d), [(A, 60, "10:00")])
        fj = self.remote(row(10, 0, 30))
        res = self.post(d["hash"])
        self.assertEqual(fj.posts, [])
        self.assertFalse(res["ok"])
        self.assertEqual(self.statuses(res), ["failed"])
        self.assertIn("not sent", self.why(res))
        self.assertIn("/cg:worklog", self.why(res))
        again = self.approve()  # no evening read since: the pre-flight's own answer reaches the next review
        self.assertEqual(shown(again), [(A, 30, "10:30")])
        self.assertEqual(again["entries"][0]["comment"], LINE)
        self.assertNotEqual(again["hash"], d["hash"])
        self.assertEqual(self.post(d["hash"])["results"], [])  # the first approval is not one for the remainder
        self.assertEqual(fj.posts, [])
        self.assertTrue(self.post(again["hash"])["ok"])
        self.assertEqual([(p["time_spent"], p["started"][11:16]) for p in fj.posts], [("30m", "10:30")])
        self.assertEqual(self.statuses(self.post(again["hash"])), ["skipped-already-posted"])
        self.assertEqual(len(fj.posts), 1)
        self.assertEqual(shown(self.approve()), [])

    def test_a_shifted_hour_prevents_the_original_add(self):
        d = self.approve()
        fj = self.remote(row(10, 15, 60))
        self.assertFalse(self.post(d["hash"])["ok"])
        self.assertEqual(fj.posts, [])
        again = self.approve()
        self.assertEqual(shown(again), [])  # the ticket's hour is all in Jira
        self.assertIn("in Jira", self.table(again))

    def test_a_worklog_that_left_jira_is_a_change_too(self):
        self.evening(worklogs=[(A, 10, 0, 30, ME)])
        d = self.approve()
        fj = self.remote()  # you deleted it since the evening read
        self.assertFalse(self.post(d["hash"])["ok"])
        self.assertEqual(fj.posts, [])
        again = self.approve()
        self.assertEqual(shown(again), [(A, 60, "10:00")])
        self.assertTrue(self.post(again["hash"])["ok"])
        self.assertEqual([p["time_spent"] for p in fj.posts], ["1h"])

    def test_only_the_changed_ticket_waits(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.my_branch(A, BRANCH)
        self.my_branch(C, "feature/ABC-1003-retry")
        self.turn("s2", 12, 0, 60, "feature/ABC-1003-retry", repo="C:/work/shop-web")
        self.lines(C, [(12, 0, 12, 55, "Added a retry for the payment call.")])
        d = self.approve()
        fj = self.remote(row(10, 0, 30))
        res = self.post(d["hash"])
        self.assertEqual({r["issue_key"]: r["status"] for r in res["results"]}, {A: "failed", C: "posted"})
        self.assertEqual([p["issue_key"] for p in fj.posts], [C])
        self.assertEqual(shown(self.approve()), [(A, 30, "10:30")])


# =============================================================================== AC02

class AC02TimeAlreadyTakenOff(Flow):
    def test_the_remainder_starts_at_its_own_first_minute_and_posts_at_once(self):
        self.evening(worklogs=[(A, 10, 0, 30, ME)])
        d = self.approve()
        self.assertEqual(shown(d), [(A, 30, "10:30")])
        self.assertEqual(d["entries"][0]["comment"], LINE)
        fj = self.remote(row(10, 0, 30))  # the same worklog, now with its id
        res = self.post(d["hash"])
        self.assertTrue(res["ok"], res)
        self.assertEqual([(p["time_spent"], p["started"][11:16], p["comment"]) for p in fj.posts],
                         [("30m", "10:30", LINE)])
        self.assertEqual(shown(self.approve()), [])

    def test_a_worklog_already_taken_off_never_stands_for_the_remainder(self):
        from chitragupta import jirapost
        self.evening(worklogs=[(A, 10, 0, 30, ME)])
        self.approve()
        d = jirapost.edit(D, A, self.cfg(), start="10:00")  # now exactly like the worklog already taken off
        fj = self.remote(row(10, 0, 30))
        res = self.post(d["hash"])
        self.assertEqual(self.statuses(res), ["failed"])  # neither "already in Jira" nor added a second time
        self.assertIn("already taken off", self.why(res))
        self.assertEqual(fj.posts, [])
        self.assertEqual(jirapost.load_ledger(), {})

    def test_time_on_both_sides_of_a_worklog_waits_for_your_start(self):
        """45m left around a 15-minute worklog at 10:15: 10:00-10:45 and 10:30-11:15 would both claim time that is not
        the ticket's own, so the entry waits for a start instead of inventing one."""
        from chitragupta import jirapost
        self.evening(worklogs=[(A, 10, 15, 15, ME)])
        d = self.approve()
        self.assertTrue(d["entries"][0]["needs_timing"])
        self.assertIn("worklog edit %s %s --start" % (D, A), self.table(d))
        fj = self.remote(row(10, 15, 15))
        self.assertEqual(self.statuses(self.post(d["hash"])), ["needs-timing"])
        self.assertEqual(fj.posts, [])
        jirapost.edit(D, A, self.cfg(), time_spent="30m", start="10:30")
        d = self.approve()
        self.assertEqual(shown(d), [(A, 30, "10:30")])
        self.assertTrue(self.post(d["hash"])["ok"])
        self.assertEqual([(p["time_spent"], p["started"][11:16]) for p in fj.posts], [("30m", "10:30")])


# =============================================================================== AC03

class AC03ScopeChanged(Flow):
    """What the review was made for: the Jira server, your account there, your projects."""

    def change(self, fn):
        from chitragupta import common
        cfg = common.read_json(common.wl("config.json"))
        fn(cfg)
        write_config(self.home, cfg)

    CASES = (("the project", lambda c: c["profile"].update(jira_projects=["XYZ"]), "project"),
             ("the account", lambda c: c["profile"]["accounts"][0].update(id="jira-me-2"), "account"),
             ("the instance", lambda c: c["profile"]["accounts"][0].update(instance="acme2.test"), "account"),
             ("the source", lambda c: c["mcp"]["jira"].update(server="other-jira"), "server"))

    def test_a_removed_project_refuses_the_old_review(self):
        from chitragupta import common
        d = self.approve()
        self.change(self.CASES[0][1])
        common.write_json(common.hp("data", "jira", "_worklog", "tickets.json"),
                          {"v": 1, "read_at": iso(D, 19, 20), "binding": ME, "error": None, "issues": {
                              A: {"status": "In Development", "assignee_me": True, "history": True, "match": False,
                                  "status_history": [], "assignee_history": [], "seen_at": iso(D, 19, 0)}}})
        fj = self.remote()
        res = self.post(d["hash"])
        self.assertEqual((fj.posts, fj.jobs), ([], []))
        self.assertIn("scope changed", self.why(res))
        self.assertIn("project", self.why(res))
        new = self.approve()  # the review now offers nothing on it, and says why
        self.assertEqual(shown(new), [])
        self.assertIn("isn't one of your profile's Jira projects", self.table(new))
        res = self.post(d["hash"])  # the old approval after the draft was shown again
        self.assertIn("scope changed", self.why(res))
        self.assertEqual((fj.posts, fj.jobs), ([], []))

    def test_every_part_of_the_scope_refuses_before_any_job(self):
        for name, fn, word in self.CASES:
            with self.subTest(name):
                cfg = json.loads(json.dumps(self.cfg()))
                d = self.approve()
                self.change(fn)
                fj = self.remote()
                res = self.post(d["hash"])
                self.assertEqual((fj.posts, fj.jobs), ([], []))
                self.assertIn("scope changed", self.why(res))
                self.assertIn(word, self.why(res))
                write_config(self.home, cfg)

    def test_a_change_during_the_check_stops_the_add(self):
        from chitragupta import jirapost, mcpjobs
        for name, fn, _ in self.CASES + (("posting", lambda c: c["mcp"]["jira"].update(worklog_post=False), "off"),):
            with self.subTest(name):
                cfg = json.loads(json.dumps(self.cfg()))
                d = self.approve()
                fj = self.remote()

                def run(job, *a, **kw):
                    res = fj(job, *a, **kw)
                    if job == "jira-worklog-check":
                        self.change(fn)
                    return res
                mcpjobs.run = run
                res = self.post(d["hash"])
                self.assertEqual(fj.posts, [])
                self.assertEqual(self.statuses(res), ["failed"])
                self.assertIn("not sent", self.why(res))
                self.assertEqual(jirapost.load_ledger(), {})
                write_config(self.home, cfg)

    def test_an_entry_changed_in_another_window_during_the_check_is_not_added(self):
        from chitragupta import jirapost, mcpjobs
        d = self.approve()
        fj = self.remote()

        def run(job, *a, **kw):
            res = fj(job, *a, **kw)
            if job == "jira-worklog-check":
                jirapost.edit(D, A, self.cfg(), time_spent="15m")
            return res
        mcpjobs.run = run
        res = self.post(d["hash"])
        self.assertEqual((fj.posts, self.statuses(res)), ([], ["failed"]))
        self.assertIn("changed", self.why(res))

    def test_what_was_added_before_the_change_stays_recorded(self):
        from chitragupta import jirapost, mcpjobs
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.my_branch(C, "feature/ABC-1003-retry")
        self.turn("s2", 12, 0, 60, "feature/ABC-1003-retry", repo="C:/work/shop-web")
        self.lines(C, [(12, 0, 12, 55, "Added a retry for the payment call.")])
        cfg, d = json.loads(json.dumps(self.cfg())), self.approve()
        fj = self.remote(more={C: []})

        def run(job, *a, **kw):
            res = fj(job, *a, **kw)
            if job == "jira-worklog-post":
                self.change(self.CASES[0][1])
            return res
        mcpjobs.run = run
        res = self.post(d["hash"])
        self.assertEqual({r["issue_key"]: r["status"] for r in res["results"]}, {A: "posted", C: "failed"})
        self.assertIn("scope changed", self.why(res))
        self.assertEqual([p["issue_key"] for p in fj.posts], [A])
        self.assertEqual([r["status"] for r in jirapost.load_ledger().values()], ["posted"])
        write_config(self.home, cfg)  # back as it was: the same approval adds only the rest
        mcpjobs.run = fj
        self.assertEqual(self.statuses(self.post(d["hash"])), ["skipped-already-posted", "posted"])
        self.assertEqual([p["issue_key"] for p in fj.posts], [A, C])

    def test_a_ticket_you_included_stays_yours_outside_the_projects(self):
        self.change(lambda c: c["profile"].update(jira_projects=["XYZ"], include_tickets={A: "still mine"}))
        d = self.approve()
        self.assertEqual(shown(d), [(A, 60, "10:00")])
        fj = self.remote()
        self.assertTrue(self.post(d["hash"])["ok"])
        self.assertEqual(len(fj.posts), 1)

    def test_a_draft_from_before_the_basis_needs_a_fresh_review(self):
        from chitragupta import common, jirapost
        self.approve()
        raw = common.read_json(jirapost.draft_path(D))
        raw.pop("basis")
        common.write_json(jirapost.draft_path(D), raw)
        old = jirapost.load(D)
        fj = self.remote()
        res = self.post(old["hash"])
        self.assertEqual((fj.posts, fj.jobs), ([], []))
        self.assertIn("review", self.why(res))
        d = self.approve()
        self.assertEqual(d["entries"][0]["hash"], old["entries"][0]["hash"])  # the receipt's identity is unchanged
        self.assertNotEqual(d["hash"], old["hash"])
        self.assertTrue(self.post(d["hash"])["ok"])

    def test_a_receipt_from_before_a_rule_change_still_counts(self):
        from chitragupta import common, jirapost, worklogbalance
        d = self.approve()
        fj = self.remote()
        self.assertTrue(self.post(d["hash"])["ok"])
        real = worklogbalance.RULE_V
        self.addCleanup(setattr, worklogbalance, "RULE_V", real)
        worklogbalance.RULE_V = real + 1
        new = self.approve()
        self.assertNotEqual(new["hash"], d["hash"])
        self.assertEqual(shown(new), [])
        self.assertEqual(self.statuses(self.post(new["hash"])), ["skipped-already-posted"])
        self.assertEqual(len(fj.posts), 1)
        self.assertEqual(len(common.read_json(jirapost.ledger_path())["entries"]), 1)


# =============================================================================== AC04

class AC04WhatStaysAsItWas(Flow):
    def test_an_exact_duplicate_is_still_recognised(self):
        d = self.approve()
        fj = self.remote(row(10, 0, 60))
        res = self.post(d["hash"])
        self.assertTrue(res["ok"], res)
        self.assertEqual([(r["status"], r["worklog_id"]) for r in res["results"]], [("skipped-duplicate", "501")])
        self.assertEqual(self.statuses(self.post(d["hash"])), ["skipped-already-posted"])
        self.assertEqual(fj.posts, [])

    def test_a_colleagues_hour_changes_nothing(self):
        d = self.approve()
        fj = self.remote(row(10, 0, 60, who=OTHER), row(10, 10, 20, wid="502", who=OTHER))
        self.assertTrue(self.post(d["hash"])["ok"])
        self.assertEqual([p["time_spent"] for p in fj.posts], ["1h"])

    def test_the_order_of_the_rows_is_not_a_change(self):
        self.evening(worklogs=[(A, 10, 0, 10, ME), (A, 10, 10, 10, ME)])
        d = self.approve()
        self.assertEqual(shown(d), [(A, 40, "10:20")])
        self.evening(worklogs=[(A, 10, 10, 10, ME), (A, 10, 0, 10, ME)])
        self.assertEqual(self.approve()["hash"], d["hash"])
        fj = self.remote(row(10, 10, 10, wid="2"), row(10, 0, 10, wid="1"))
        self.assertTrue(self.post(d["hash"])["ok"])
        self.assertEqual([p["started"][11:16] for p in fj.posts], ["10:20"])

    def test_a_worklog_without_an_id_counts_like_any_other(self):
        d = self.approve()
        fj = self.remote(row(10, 0, 30, wid=None))
        self.assertFalse(self.post(d["hash"])["ok"])
        d = self.approve()
        self.assertEqual(shown(d), [(A, 30, "10:30")])
        self.assertTrue(self.post(d["hash"])["ok"])
        self.assertEqual(len(fj.posts), 1)

    def test_an_author_that_cannot_be_compared_holds_the_entry(self):
        from chitragupta import common
        for author in (False, "Test Person"):
            with self.subTest(author=author):
                d = self.approve()
                fj = self.remote(row(10, 20, 30, author=author))
                res = self.post(d["hash"])
                self.assertEqual((fj.posts, self.statuses(res)), ([], ["failed"]))
                self.assertIn("author", self.why(res))
                self.assertNotIn("Test Person", self.why(res) + self.table(self.approve()))
        self.assertIn("author", self.table(self.approve()))  # the next review says what it waits for
        # an evening read that knows whose worklog it is (by its id) settles it: a colleague's changes nothing
        for who, want in ((OTHER, ["1h"]), (ME, [])):
            with self.subTest(who=who):
                r = row(10, 20, 30, who=who)
                raw = {"issues": [{"key": A, "id": A, "worklog": {"worklogs": [r], "total": 1}}]}
                facts = {"comments": [], "worklogs": [{"ticket": A, "started": iso(D, 10, 20), "minutes": 30}]
                         if who == ME else [], "status_changes": [], "status_history": []}
                common.write_json(common.hp("data", "jira", "_evening", D + ".json"),
                                  {"day": D, "facts": facts, "fetched_at": iso(D, 20, 0), "raw": raw})
                d = self.approve()
                fj = self.remote(row(10, 20, 30, author="Test Person"))
                if who == ME:
                    self.assertTrue(d["entries"][-1].get("needs_timing") or shown(d) == [])
                self.post(d["hash"])
                self.assertEqual([p["time_spent"] for p in fj.posts], want)
                common.write_json(common.hp("data", "jira", "worklog-posted.json"), {})

    def test_sub_minute_times(self):
        """A worklog that ends at 10:30:30 covers part of 10:30: the remainder starts at 10:31. 1830 seconds taken off
        an hour leave 29 whole minutes, never 30."""
        d = self.approve()
        fj = self.remote(row(10, 0, 0, seconds=1830))
        self.assertFalse(self.post(d["hash"])["ok"])
        d = self.approve()
        self.assertEqual(shown(d), [(A, 29, "10:31")])
        self.assertTrue(self.post(d["hash"])["ok"])
        self.assertEqual([p["time_spent"] for p in fj.posts], ["29m"])

    def test_manual_time_gives_way_after_automatic_time(self):
        """10:00-11:00 measured and a `time:` line 14:00 1h: 90m of yours in Jira take the measured hour first."""
        self.pick("time: 14:00 1h ABC-1001 Reviewed the order form.")
        d = self.approve()
        self.assertEqual(shown(d), [(A, 120, "10:00")])
        fj = self.remote(row(10, 0, 90))
        self.assertFalse(self.post(d["hash"])["ok"])
        d = self.approve()
        self.assertEqual(shown(d), [(A, 30, "14:00")])
        self.assertEqual(d["entries"][0]["comment"], "Reviewed the order form.")
        self.assertTrue(self.post(d["hash"])["ok"])
        self.assertEqual([(p["time_spent"], p["started"][11:16]) for p in fj.posts], [("30m", "14:00")])

    def test_two_tickets_that_shared_the_hour_keep_their_own_shares(self):
        """10:00-11:00 split between two worktrees, 30 minutes each: a worklog on one comes off that one only."""
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.my_branch(C, "feature/ABC-1003-retry")
        self.turn("s2", 10, 0, 60, "feature/ABC-1003-retry", repo=WT2)
        self.lines(C, [(10, 0, 10, 55, "Added a retry for the payment call.")])
        d = self.approve()
        self.assertEqual(shown(d), [(A, 30, "10:00"), (C, 30, "10:00")])
        fj = self.remote(row(10, 0, 15))
        res = self.post(d["hash"])
        self.assertEqual({r["issue_key"]: r["status"] for r in res["results"]}, {A: "failed", C: "posted"})
        d = self.approve()
        self.assertEqual(shown(d), [(A, 15, "10:15")])
        self.assertTrue(self.post(d["hash"])["ok"])
        self.assertEqual([(p["issue_key"], p["time_spent"], p["started"][11:16]) for p in fj.posts],
                         [(C, "30m", "10:00"), (A, "15m", "10:15")])

    def test_your_edited_time_and_comment_stay(self):
        from chitragupta import jirapost
        self.approve()
        d = jirapost.edit(D, A, self.cfg(), time_spent="50m", comment="Reviewed the order form.")
        fj = self.remote(row(10, 0, 30))
        self.assertFalse(self.post(d["hash"])["ok"])
        d = self.approve()
        e = d["entries"][0]
        self.assertEqual((e["minutes"], e["start"], e["comment"]), (50, "10:30", "Reviewed the order form."))
        self.assertEqual(e["edited"], ["comment", "time"])
        self.assertIn("30m", "\n".join(d["jira_notes"]))  # shown beside your own figure, for you to decide
        self.assertTrue(self.post(d["hash"])["ok"])
        self.assertEqual(len(fj.posts), 1)

    def test_a_start_you_set_stays_and_the_review_says_it_runs_into_a_worklog(self):
        from chitragupta import jirapost
        self.approve()
        d = jirapost.edit(D, A, self.cfg(), start="10:00")
        fj = self.remote(row(10, 0, 20))
        self.assertFalse(self.post(d["hash"])["ok"])
        d = self.approve()
        self.assertEqual(shown(d), [(A, 40, "10:00")])
        self.assertIn("40m from 10:00, as you set it, runs into that time", self.table(d))
        self.assertEqual(fj.posts, [])

    def test_a_follow_up_starts_after_your_own_worklog_too(self):
        d = self.approve()
        fj = self.remote()
        self.assertTrue(self.post(d["hash"])["ok"])  # 10:00-11:00
        self.turn("s1", 13, 0, 60, BRANCH)
        self.lines(A, [(13, 0, 13, 55, "Added the missing check to the order form.")])
        d = self.approve()
        self.assertEqual(shown(d), [(A + "#2", 60, "13:00")])
        fj.remote[A].append(row(13, 0, 20, wid="502"))
        self.assertFalse(self.post(d["hash"])["ok"])
        d = self.approve()
        self.assertEqual(shown(d), [(A + "#2", 40, "13:20")])
        self.assertTrue(self.post(d["hash"])["ok"])
        self.assertEqual([(p["time_spent"], p["started"][11:16]) for p in fj.posts],
                         [("1h", "10:00"), ("40m", "13:20")])
        self.assertEqual(shown(self.approve()), [])

    def test_a_range_of_fourteen_days(self):
        from chitragupta import common, jirapost
        days = [(dt.date.fromisoformat(D) - dt.timedelta(days=i)).isoformat() for i in range(13, -1, -1)]
        for i, day in enumerate(days[:-1]):
            self.turn("d%d" % i, 10, 0, 30, BRANCH, day=day)
            self.lines(A, [(10, 0, 10, 25, LINE)], day=day)
        drafts = jirapost.ensure_range(days, self.cfg())
        self.assertEqual(sum(len(d["entries"]) for d in drafts), 14)
        self.assertTrue(all(d["basis"]["token"] for d in drafts))
        fj = self.remote(row(10, 0, 15, day=days[3]))  # one day changed: its entry waits, the other thirteen post
        args = {"from": days[0], "to": days[-1], "hash": jirapost.range_hash(drafts)}
        res = jirapost.post(args, gate=lambda a: (None, {}))
        self.assertEqual({r["day"]: r["status"] for r in res["results"]},
                         {x: "failed" if x == days[3] else "posted" for x in days})
        self.assertEqual((len(fj.posts), len(fj.reads)), (13, 1))
        with self.assertRaises(jirapost.DraftError):
            jirapost.days_of((dt.date.fromisoformat(D) - dt.timedelta(days=14)).isoformat(), D, common.load_config())


class OffModeKeepsItsEstimate(OffBase):
    """With attribution off the entries are an estimate, not measured time: nothing can be subtracted from them, so
    time that appears in Jira is shown and the entry waits for a time or start of yours."""

    def test_time_that_appears_holds_the_estimate_until_you_set_it(self):
        from chitragupta import jirapost
        write_config(self.home, dict(self.cfg(), profile={"accounts": [
            {"provider": "jira", "instance": "acme.test", "id": ME}], "jira_projects": ["ABC"]}))
        self.draft()
        d = jirapost.edit(OFF_DAY, "ABC-1002", self.cfg(), drop=True)
        from chitragupta import mcpjobs
        fj = mcpjobs.run = FakeJira(remote={"ABC-1001": [row(10, 45, 30, day=OFF_DAY)]})

        def post(h):
            return jirapost.post({"from": OFF_DAY, "to": OFF_DAY, "hash": h}, gate=lambda a: (None, {}))
        self.assertEqual([r["status"] for r in post(d["hash"])["results"]], ["failed"])
        d = self.draft()
        self.assertTrue(d["entries"][0]["needs_timing"])
        self.assertIn("30m", jirapost.table([d], self.cfg()))
        self.assertEqual([r["status"] for r in post(d["hash"])["results"]], ["needs-timing"])
        d = jirapost.edit(OFF_DAY, "ABC-1001", self.cfg(), time_spent="2h", start="11:15")
        self.assertTrue(post(d["hash"])["ok"])
        self.assertEqual([(p["time_spent"], p["started"][11:16]) for p in fj.posts], [("2h", "11:15")])


class TheRules(unittest.TestCase):
    """worklogbalance on its own: rows in, minutes and starts out."""

    def r(self, hh, mm, minutes, wid="", mine=True, ss=0):
        return {"id": wid, "at": at(D, hh, mm) + dt.timedelta(seconds=ss), "seconds": minutes * 60, "mine": mine}

    def place(self, windows, rows, minutes, **kw):
        from chitragupta import worklogbalance as B
        wins = [(at(D, *a), at(D, *b)) for a, b in windows]
        got, sure = B.place(wins, rows, minutes, wins[0][0] if wins else at(D, 10, 30), **kw)
        return got.strftime("%H:%M"), sure

    def test_place(self):
        r = self.r
        hour = [((10, 0), (11, 0))]
        far = hour + [((14, 0), (15, 0))]
        pause = [((10, 0), (10, 30)), ((10, 40), (11, 0))]
        for name, windows, rows, minutes, kw, want in (
                ("after the first half", hour, [r(10, 0, 30)], 30, {}, ("10:30", True)),
                ("before the second half", hour, [r(10, 30, 30)], 30, {}, ("10:00", True)),
                ("a shifted worklog", hour, [r(9, 45, 30)], 45, {}, ("10:15", True)),
                ("two worklogs that overlap", hour, [r(10, 0, 20), r(10, 10, 20)], 30, {}, ("10:30", True)),
                ("pieces on both sides", hour, [r(10, 20, 20)], 40, {}, ("10:00", False)),
                ("a later block that holds it", far, [r(10, 10, 40)], 60, {}, ("14:00", True)),
                ("two far blocks, neither holds it", far, [r(10, 0, 15)], 90, {}, ("10:15", False)),
                ("a short pause is one block", pause, [r(10, 0, 10)], 40, {}, ("10:10", True)),
                ("a worklog in the pause is a gap", pause, [r(10, 32, 5)], 45, {}, ("10:00", False)),
                ("outside: a block holds it", hour + [((14, 0), (16, 0))], [r(18, 0, 30)], 120, {}, ("14:00", True)),
                ("outside: scattered time adds up", far, [r(18, 0, 30)], 90, {}, ("10:00", True)),
                ("outside, but in its way", far, [r(11, 0, 30)], 90, {}, ("10:00", False)),
                ("a line without a start", [], [r(10, 30, 30)], 30, {}, ("11:00", True)),
                ("what a post covers is taken too", [((10, 0), (12, 0))], [r(11, 0, 20)], 40,
                 {"covered": [(at(D, 10, 0), at(D, 11, 0))]}, ("11:20", True)),
                ("a second into the next minute", hour, [r(10, 0, 30, ss=1)], 29, {}, ("10:31", True))):
            with self.subTest(name):
                self.assertEqual(self.place(windows, rows, minutes, **kw), want)

    def test_deduct_takes_automatic_time_first_and_drops_what_is_used_up(self):
        from chitragupta import worklogbalance as B
        rows = [{"minutes": 30, "manual": True, "desc": "m"}, {"minutes": 60, "manual": False, "desc": "a"}]

        def left(n):
            return [(r["desc"], r["minutes"]) for r in B.deduct(rows, n)]
        self.assertEqual(left(50), [("m", 30), ("a", 20)])
        self.assertEqual(left(20), [("m", 20)])
        self.assertEqual(left(0), [])
        self.assertEqual(left(100), [("m", 30), ("a", 70)])
        more = B.deduct([rows[0]], 40)  # the measured time is back, and nothing describes it
        self.assertEqual([(r["minutes"], bool(r.get("needs_description"))) for r in more], [(30, False), (10, True)])
        self.assertEqual(rows[1]["minutes"], 60)  # the rows handed in are never changed

    def test_an_id_counts_once_and_parts_of_a_minute_are_added_up_first(self):
        from chitragupta import worklogbalance as B
        a, b = self.r(10, 0, 30, wid="7"), self.r(11, 0, 30, wid="8")
        self.assertEqual(B.unique([b, a, dict(a)]), ([a, b], False))
        self.assertTrue(B.unique([a, dict(a, seconds=60)])[1])
        self.assertEqual(B.minutes_of([dict(a, seconds=90)] * 3), 5)  # 4.5 minutes, not three times two
        self.assertEqual(B.minutes_of([]), 0)

    def test_compare(self):
        from chitragupta import worklogbalance as B
        mine, other = self.r(10, 0, 30, wid="7"), self.r(11, 0, 30, wid="8")
        sig = B.signature([other, mine])
        self.assertEqual(sig, B.signature([dict(mine, id=""), other]))  # neither the order nor an id is a change
        same = B.compare(sig, [mine, other])
        self.assertEqual((len(same["counted"]), same["new"], same["unknown"], same["gone"]), (2, [], [], 0))
        unnamed = dict(mine, mine=None)
        self.assertEqual(B.compare(B.signature([mine]), [unnamed])["counted"], [unnamed])
        self.assertEqual(B.compare(B.signature([mine]), [unnamed, mine])["unknown"], [unnamed])
        self.assertEqual(B.compare(sig, [mine])["gone"], 1)
        self.assertEqual(B.compare([], [mine])["new"], [mine])

    def test_the_basis_follows_what_matters_and_nothing_else(self):
        from chitragupta import worklogbalance as B
        cfg = {"profile": {"accounts": [{"provider": "jira", "instance": "acme.test", "id": ME}],
                           "jira_projects": ["ABC", "XYZ"]}, "day_starts_at": "04:00"}

        def prof(**kw):
            return dict(cfg, profile=dict(cfg["profile"], **kw))

        def tok(c=cfg, source="srv|user||f1", policy="on", rules="balance=1", offset="5:30:00", rows=()):
            return B.review_basis(B.scope_parts(c, source, policy, rules, offset), {A: list(rows)})["token"]
        base = tok()
        self.assertEqual(tok(dict(prof(jira_projects=["XYZ", "ABC"]), git_author_emails=["d@acme.test"])), base)
        elsewhere = [{"provider": "jira", "instance": "b.test", "id": ME}]
        for name, other in (("projects", tok(prof(jira_projects=["XYZ"]))),
                            ("instance", tok(prof(accounts=elsewhere))),
                            ("work day", tok(dict(cfg, day_starts_at="05:00"))),
                            ("statuses", tok(dict(cfg, jira_worklog={"attribution": {"dev_statuses": ["Doing"]}}))),
                            ("source", tok(source="srv|user||f2")), ("policy", tok(policy="off")),
                            ("rules", tok(rules=B.rule_version(eligibility=2))), ("offset", tok(offset="1:00:00")),
                            ("a worklog", tok(rows=[self.r(10, 0, 30)]))):
            with self.subTest(name):
                self.assertNotEqual(other, base)
        scope = json.dumps(B.scope_parts(cfg, "srv|user||f1", "on", "r", "0"))
        for private in (ME, "acme.test", "XYZ", "srv"):
            self.assertNotIn(private, scope)  # opaque: a draft never spells out your account or server


class Golden(unittest.TestCase):
    """Fixed inputs and their digests, for whoever reads or writes these records next. The entry hashes are the ones
    version 0.6.0 gives: they are the receipts' identity and must never move."""

    ENTRY = {"issue_key": A, "comment": LINE, "time_spent": "30m", "started": "2026-11-04T10:30:00.000+0530"}

    def test_digests(self):
        from chitragupta import jirapost, worklogbalance as B
        edited = dict(self.ENTRY, time_spent="50m", comment="Reviewed the order form.")
        follow_up = dict(self.ENTRY, part=2, time_spent="40m", started="2026-11-04T13:20:00.000+0530")
        self.assertEqual([jirapost.entry_hash(D, e) for e in (self.ENTRY, edited, follow_up)],
                         ["36e16385055c", "fbe8dcf9ace1", "9f227427e5ca"])
        basis = {"v": 1, "scope": {k: B.digest([k, "synthetic"]) for k in (
            "source", "accounts", "projects", "statuses", "workday", "policy", "rules")},
            "rows": {A: [["2026-11-04T04:30Z", 30]]}}
        self.assertEqual(B.token(basis), "d83bea965571")
        whole = {"day": D, "entries": ["36e16385055c"], "basis": B.token(basis)}
        self.assertEqual(B.digest(whole), "0cd114b5263e")  # the draft hash you type
        self.assertEqual(jirapost.range_hash([{"day": "2026-11-03", "hash": "0123456789ab"},
                                              {"day": D, "hash": B.digest(whole)}]), "26410c965d01")


@unittest.skipUnless(hasattr(time, "tzset"), "needs a POSIX time zone switch")
class WorkdaysWhenTheClockMoves(unittest.TestCase):
    def test_23_and_25_hours(self):
        from chitragupta import jirapost
        old = os.environ.get("TZ")

        def back():
            os.environ.pop("TZ", None)
            if old is not None:
                os.environ["TZ"] = old
            time.tzset()
        self.addCleanup(back)
        os.environ["TZ"] = "CET-1CEST,M3.5.0,M10.5.0/3"
        time.tzset()
        for day, hours in (("2026-03-28", 23), ("2026-10-24", 25), ("2026-06-01", 24)):
            lo, hi = jirapost._bounds(day, {"day_starts_at": "04:00"})
            utc = [x.astimezone(dt.timezone.utc) for x in (lo, hi)]
            self.assertEqual((utc[1] - utc[0]).total_seconds() / 3600, hours, day)
            self.assertEqual((lo.strftime("%H:%M"), hi.strftime("%H:%M")), ("04:00", "04:00"))


# =============================================================================== AC05

class AC05ContendersCrashesAndLostAnswers(Flow):
    def test_two_posts_at_once_add_one_worklog(self):
        d = self.approve()
        fj = self.fake_jira(slow=0.2)
        out, start = [], threading.Barrier(2)

        def go():
            start.wait()
            out.append(self.post(d["hash"]))
        ts = [threading.Thread(target=go) for _ in range(2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(fj.posts), 1)
        self.assertEqual(sorted(self.statuses(r)[0] for r in out if r["results"]),
                         ["posted", "skipped-already-posted"])

    def test_the_lock_is_held_before_the_approval_is_used(self):
        """Everything the post decides from is read under the agent lock, the approval included: a busy agent leaves
        the typed command unused."""
        from chitragupta import agent, jirapost
        d = self.approve()
        fj, used = self.remote(), []
        lock = agent.Lock()
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        res = jirapost.post({"from": D, "to": None, "hash": d["hash"]}, gate=lambda a: used.append(a) or (None, {}),
                            wait_s=0)
        self.assertIn("busy", res["error"])
        self.assertEqual((used, fj.jobs), ([], []))

    def test_a_lost_lock_before_the_add_sends_nothing(self):
        from chitragupta import common, mcpjobs
        d = self.approve()
        fj = self.remote(row(10, 0, 30))

        def run(job, *a, **kw):
            res = fj(job, *a, **kw)
            common.write_text(common.wl("locks", "agent.lock"), "another run")
            return res
        mcpjobs.run = run
        res = self.post(d["hash"])
        self.assertEqual((fj.posts, self.statuses(res)), ([], ["failed"]))
        self.assertIn("took over the agent lock", self.why(res))
        self.assertEqual(shown(self.approve()), [(A, 60, "10:00")])  # a run without the lock publishes nothing

    def crash(self, fj, after):
        """The process dies around the add: before the call reaches Jira, or right after Jira took it."""
        from chitragupta import mcpjobs

        def run(job, *a, **kw):
            if job != "jira-worklog-post":
                return fj(job, *a, **kw)
            if after:
                fj(job, *a, **kw)
            raise KeyboardInterrupt
        mcpjobs.run = run

    def test_a_crash_before_the_add_freezes_the_entry_until_you_type_again(self):
        from chitragupta import jirapost, mcpjobs
        d = self.approve()
        fj = self.remote()
        self.crash(fj, after=False)
        with self.assertRaises(KeyboardInterrupt):
            self.post(d["hash"])
        self.assertEqual([r["status"] for r in jirapost.load_ledger().values()], ["pending"])
        self.assertEqual(self.approve()["hash"], d["hash"])  # frozen as sent; showing the draft sends nothing
        self.assertEqual(fj.posts, [])
        with self.assertRaises(jirapost.DraftError):
            jirapost.edit(D, A, self.cfg(), time_spent="30m")
        fj.remote[A].append(row(10, 30, 15, wid="502"))  # and Jira changed meanwhile: nothing proves what happened
        mcpjobs.run = fj
        self.assertEqual(self.statuses(self.post(d["hash"])), ["unknown"])
        self.assertEqual(fj.posts, [])

    def test_a_crash_after_the_add_is_reconciled_by_the_next_read(self):
        from chitragupta import jirapost, mcpjobs
        d = self.approve()
        fj = self.remote()
        self.crash(fj, after=True)
        with self.assertRaises(KeyboardInterrupt):
            self.post(d["hash"])
        self.assertEqual(len(fj.posts), 1)
        mcpjobs.run = fj
        res = self.post(d["hash"])
        self.assertEqual([(r["status"], r["worklog_id"]) for r in res["results"]], [("skipped-duplicate", "70001")])
        self.assertEqual(len(fj.posts), 1)
        self.assertEqual(jirapost.ledger_groups(D)[(A, 1)]["state"], "posted")

    def test_an_incomplete_check_proves_nothing_to_the_next_review(self):
        from chitragupta import common, jirapost, mcpjobs
        d = self.approve()
        fj = self.remote(row(10, 0, 30))

        def run(job, *a, **kw):
            res = fj(job, *a, **kw)
            if job == "jira-worklog-check":
                res["calls"][0]["result"] = json.dumps(dict(json.loads(res["calls"][0]["result"]), total=2))
            return res
        mcpjobs.run = run
        self.assertEqual(self.statuses(self.post(d["hash"])), ["failed"])
        self.assertEqual(common.read_json(jirapost.observed_path(D), {}).get("issues"), {})
        self.assertEqual(self.approve()["hash"], d["hash"])
        self.assertEqual(fj.posts, [])

    def test_a_kept_read_names_nobody_else_and_belongs_to_its_scope(self):
        from chitragupta import common, jirapost
        d = self.approve()
        self.remote(row(10, 0, 30), row(10, 5, 45, wid="502", who=OTHER))
        self.post(d["hash"])
        text = common.read_text(jirapost.observed_path(D))
        self.assertIn('"501"', text)
        for private in ('"502"', OTHER, ME, "acme.test"):
            self.assertNotIn(private, text)
        self.assertEqual(shown(self.approve()), [(A, 30, "10:30")])
        self.set_cfg(lambda c: c["mcp"]["jira"].update(server="other-jira"))  # another Jira: that read says nothing
        self.assertEqual(shown(self.approve()), [(A, 60, "10:00")])

    def test_an_unreadable_check_keeps_an_unknown_entry_unknown(self):
        from chitragupta import jirapost
        d = self.approve()
        fj = self.fake_jira(lose=True)
        self.assertEqual(self.statuses(self.post(d["hash"])), ["unknown"])
        self.assertEqual(len(fj.posts), 1)
        real = fj.__class__.__call__
        self.addCleanup(setattr, fj.__class__, "__call__", real)

        def unreadable(s, job, *a, **kw):
            res = real(s, job, *a, **kw)
            if job == "jira-worklog-check":
                res["calls"][0]["result"] = "no luck"
            return res
        fj.__class__.__call__ = unreadable
        self.assertEqual(self.statuses(self.post(d["hash"])), ["unknown"])
        self.assertEqual(jirapost.ledger_groups(D)[(A, 1)]["state"], "unresolved")
        fj.__class__.__call__ = real
        self.assertEqual(self.statuses(self.post(d["hash"])), ["skipped-duplicate"])
        self.assertEqual(len(fj.posts), 1)

    def test_a_new_review_cannot_change_a_posted_part(self):
        from chitragupta import jirapost
        d = self.approve()
        fj = self.remote()
        self.assertTrue(self.post(d["hash"])["ok"])
        self.lines(A, [(10, 5, 10, 50, "Reworded by a later extraction.")])
        self.pick("untime: ABC-1001")
        again = self.draft()
        self.assertEqual(again["entries"][0], d["entries"][0])
        self.assertEqual(self.statuses(self.post(again["hash"])), ["skipped-already-posted"])
        with self.assertRaises(jirapost.DraftError):
            jirapost.edit(D, A, self.cfg(), time_spent="2h")
        self.assertEqual(len(fj.posts), 1)

    def test_off_or_not_typed_sends_nothing(self):
        from chitragupta import jirapost
        d = self.approve()
        fj = self.remote()
        res = jirapost.post({"from": D, "to": None, "hash": d["hash"]})  # the real gate: nobody typed the command
        self.assertIn("/cg:worklog-post command you type", res["error"])
        self.set_cfg(lambda c: c["mcp"]["jira"].update(worklog_post=False))
        used = []
        res = jirapost.post({"from": D, "to": None, "hash": d["hash"]}, gate=lambda a: used.append(a) or (None, {}))
        self.assertIn("is off", res["error"])
        self.assertEqual((fj.posts, fj.jobs, used), ([], [], []))


if __name__ == "__main__":
    unittest.main()
