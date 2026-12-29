"""Time on your ticket from your first work on it, although you moved it to In Development later (chitragupta/worklogstart.py,
worklogattr.Resolver): what proves it, what it never touches, and what the day says while nothing proves it yet.

Synthetic data only (ABC-…, acme.test) on one fixed work day; Jira, the Git host and Slack are fixtures or stubs.
"""
import unittest
from unittest import mock

from tests.test_a02_jira_evidence import DEV, DONE, TODO, given, moved
from tests.test_a08_background_work import NEXT, Background
from tests.test_worklog_attribution import A, B, C, D, REPO, WT2, at, iso
from tests.test_worklog_selection import Selection, run_log

BRANCH = "feature/ABC-1001-cache"
TESTING = "Ready for Testing"


class Late(Selection):
    def ticket(self, status, *moves, read_at=None, mine=True, created=None, given=(), others=None):
        """A's Jira record: `moves` [((hh, mm) or an instant, from, to)], `given` [((hh, mm), from id, to id)]. `others`:
        more tickets, {KEY: (status, mine)}, each in that status all along."""
        def when(t):
            return iso(D, *t) if isinstance(t, tuple) else t
        rec = {A: {"status": status, "assignee_me": mine, "history": True, "created": created,
                   "status_history": [{"at": when(t), "from": f, "to": to} for t, f, to in moves],
                   "assignee_history": [{"at": when(t), "from_id": f, "to_id": to} for t, f, to in given]}}
        for k, (st, own) in (others or {}).items():
            rec[k] = {"status": st, "assignee_me": own, "history": True, "status_history": [], "assignee_history": []}
        self.put_jira({"read_at": read_at or iso(D, 19, 0), "issues": rec})

    def my_commit(self, hh, mm, ticket=A, day=D):
        """A commit of yours on `day`, as the commit scan records it."""
        from chitragupta.store import Store
        st = Store()
        sha = "%040x" % (hh * 100 + mm)
        st.day(day)["commits"].append({"sha": sha, "short": sha[:8], "repo_name": "shop-api", "date": iso(day, hh, mm),
                                       "ref": BRANCH, "subject": "Work on the change", "ticket": ticket})
        st.touch_day(day)
        st.save()

    def day(self, **kw):
        return self.agent().jwl.attribution(D, **kw)

    def counted(self, res=None):
        out = {}
        for b in (res or self.day())["blocks"]:
            out[b["ticket"]] = out.get(b["ticket"], 0) + b["minutes"]
        return out

    def out(self, res=None):
        return [(h["state"], h["code"], h["ticket"], h["minutes"]) for h in (res or self.day())["held"]]


class MovedLaterThatDay(Late):
    """You start on your ticket at 09:00 while it is To Do, and move it to In Development at 16:00."""

    def setUp(self):
        super().setUp()
        self.ticket(DEV, ((16, 0), TODO, DEV))
        self.turn("s1", 9, 0, 60, "main", "Start with ABC-1001: how the order list is cached.")
        self.turn("s1", 10, 0, 60, BRANCH)
        self.turn("s1", 17, 0, 30, BRANCH)

    def test_it_counts_from_the_first_work(self):
        res = self.day()
        self.assertEqual((self.counted(res), self.out(res)), ({A: 150}, []))
        rows = {r["start"].strftime("%H:%M"): r["reason"] for r in res["intervals"]}
        said = "it was To Do then and counts from your first work on it that day (09:00): it moved to In Development at 16:00"
        self.assertIn(said, rows["09:00"])
        self.assertIn(said, rows["10:00"])
        self.assertNotIn("first work", rows["17:00"])  # In Development by then: nothing to explain
        self.assertEqual(self.draft_minutes(self.draft()), {A: 150})

    def test_other_work_before_it_stays_out(self):
        self.turn("s0", 8, 0, 30, "main", "Run the whole suite on main.")
        self.assertEqual((self.counted(), self.out()), ({A: 150}, [("held", "no_dev", None, 30)]))

    def test_another_worktree_does_not_inherit_the_late_ticket(self):
        self.turn("separate", 12, 0, 90, "main", "Run maintenance in this other project.", repo=WT2)
        self.assertEqual((self.counted(), self.out()), ({A: 150}, [("held", "no_dev", None, 90)]))

    def test_a_continuation_in_the_same_worktree_still_counts(self):
        self.turn("s2", 12, 0, 30, "main", "Keep going with the change.")
        self.assertEqual((self.counted(), self.out()), ({A: 180}, []))

    def test_every_build_of_the_day_says_the_same(self):
        """A build up to noon, one with your Jira comments and a repeated one agree on the minutes they share."""
        def rows(res):
            return [(r["start"], r["end"], r["ticket"], r["state"], r["reason"]) for r in res["intervals"]
                    if r["kind"] == "turn" and r["end"] <= at(D, 12, 0)]
        whole = rows(self.day())
        self.assertEqual(len(whole), 2)
        self.assertEqual(rows(self.day(until=at(D, 12, 0))), whole)
        self.assertEqual(rows(self.day(jira_comments=[{"ticket": A, "time": iso(D, 8, 30), "text": "On it."}])), whole)
        self.assertEqual(rows(self.day()), whole)

    def test_the_next_days_carry_over_sees_it_too(self):
        """The folder leaves the day on A, so a morning without a ticket name goes on with it."""
        self.turn("s1", 9, 0, 30, "main", "Keep going with the change.", day=NEXT)
        self.ticket(DEV, ((16, 0), TODO, DEV), read_at=iso(NEXT, 12, 0), others={C: (DEV, True)})
        rows = self.agent().jwl.attribution(NEXT)["intervals"]
        self.assertEqual([(r["ticket"], r["state"]) for r in rows], [(A, "allocated")])


class WhoseAndSinceWhen(Late):
    def test_never_before_it_was_yours(self):
        self.ticket(DEV, ((16, 0), TODO, DEV), given=[((10, 0), "", "jira-me")])
        self.turn("s1", 9, 0, 120, BRANCH, "Start the cache expiry change for the order list.")
        self.assertEqual(self.counted(), {A: 60})

    def test_never_before_it_was_created(self):
        self.ticket(DEV, ((16, 0), TODO, DEV), created=iso(D, 9, 30))
        self.turn("s1", 9, 0, 120, "main", "Start with ABC-1001: how the order list is cached.")
        self.assertEqual(self.counted(), {A: 90})

    def test_a_colleagues_ticket_never_counts(self):
        self.ticket(DEV, ((16, 0), TODO, DEV), mine=False)
        self.turn("s1", 9, 0, 60, BRANCH, "Start the cache expiry change for the order list.")
        self.my_commit(9, 30)
        self.assertEqual(self.counted(), {})

    def test_looking_at_it_is_no_first_work(self):
        """A comparison with it and a checkout of its branch that did nothing: its time starts with the work at 11:00."""
        self.ticket(DEV, ((16, 0), TODO, DEV))
        self.turn("s1", 9, 0, 30, "main", "Compare this with how ABC-1001 does it.")
        self.turn("s1", 11, 0, 60, BRANCH, "Start the cache expiry change for the order list.")
        self.assertEqual((self.counted(), self.out()), ({A: 60}, [("held", "no_dev", None, 30)]))

    def test_another_day_is_no_proof(self):
        """Moved the next morning: that day's work counts from then on, this day's stays out."""
        self.ticket(DEV, (iso(NEXT, 9, 0), TODO, DEV), read_at=iso(NEXT, 12, 0))
        self.turn("s1", 9, 0, 60, BRANCH, "Start the cache expiry change for the order list.")
        self.assertEqual((self.counted(), self.out()), ({}, [("held", "status_other", A, 60)]))


class OtherTickets(Late):
    """C is In Development all day: its time never becomes a question, or A's, because A was moved late."""

    def setUp(self):
        super().setUp()
        self.ticket(DEV, ((16, 0), TODO, DEV), others={C: (DEV, True)})
        self.turn("s1", 9, 0, 30, "main", "Run the whole suite on main.")
        self.turn("s2", 10, 0, 60, BRANCH, "Start the cache expiry change for the order list.", repo=WT2)
        self.turn("s1", 11, 0, 30, "main", "Keep going with the change.")

    def test_each_keeps_its_own(self):
        self.assertEqual((self.counted(), self.out()), ({A: 60, C: 60}, []))

    def test_a_comparison_on_no_branch_of_it_stays_with_the_active_ticket(self):
        self.turn("s1", 12, 0, 30, "main", "Compare this with how ABC-1001 does it.")
        self.assertEqual(self.counted(), {A: 60, C: 90})


class YourCommitOrPR(Late):
    """The ticket is To Do all day; your own commit or pull request of that day shows the work."""

    def setUp(self):
        super().setUp()
        self.ticket(TODO)
        self.turn("s1", 9, 0, 60, BRANCH, "Start the cache expiry change for the order list.")

    def test_neither(self):
        self.assertEqual((self.counted(), self.out()), ({}, [("pending", "not_moved", A, 60)]))

    def test_a_commit(self):
        self.my_commit(9, 45)
        res = self.day()
        self.assertEqual((self.counted(res), self.out(res)), ({A: 60}, []))
        self.assertIn("To Do then and counts from your first work on it that day (09:00): you committed to it at 09:45",
                      res["intervals"][0]["reason"])

    def test_a_commit_for_another_ticket_or_day(self):
        self.my_commit(9, 45, ticket=B)
        self.my_commit(9, 50, day="2026-11-03")
        self.assertEqual(self.counted().get(A), None)

    def test_evidence_before_creation_is_ignored_without_hiding_a_later_commit(self):
        self.ticket(TODO, created=iso(D, 8, 30))
        self.my_commit(8, 0)
        self.prs([{"number": 7, "branch": BRANCH, "ticket": A, "created_at": iso(D, 8, 15)}])
        self.assertEqual(self.counted(), {})
        self.my_commit(9, 45)
        self.assertEqual(self.counted(), {A: 60})

    def test_a_commit_after_completion_does_not_prove_earlier_work(self):
        self.ticket(DONE, ((11, 0), TODO, DONE))
        self.my_commit(12, 0)
        self.assertEqual(self.counted(), {})

    def test_a_commit_on_another_profile_workday_is_not_proof(self):
        from chitragupta import profile
        self.my_commit(9, 45)
        with mock.patch.object(profile, "day_of", return_value=NEXT):
            self.assertEqual(self.counted(), {})

    def test_a_pull_request(self):
        self.prs([{"number": 7, "branch": BRANCH, "ticket": A, "created_at": iso(D, 11, 0)}])
        res = self.day()
        self.assertEqual((self.counted(res), self.out(res)), ({A: 60}, []))
        self.assertIn("you opened PR #7 for it at 11:00 (shop-api)", res["intervals"][0]["reason"])

    def test_a_pull_request_of_a_colleague_or_another_day(self):
        self.prs([{"number": 7, "branch": BRANCH, "ticket": A, "created_at": iso(D, 11, 0), "by": ["github", "github.com", "9"]},
                  {"number": 5, "branch": BRANCH, "ticket": A, "created_at": iso("2026-11-02", 11, 0)}])
        self.assertEqual((self.counted(), self.out()), ({}, [("pending", "not_moved", A, 60)]))


class PastDevelopment(Late):
    """In testing since 08:00. Work on it then isn't development by itself: it counts once you move it back that day."""

    def setUp(self):
        super().setUp()
        self.turn("s1", 9, 0, 60, BRANCH, "Look into the failing order list test.")
        self.my_commit(9, 45)

    def test_a_commit_alone_is_not_enough(self):
        self.ticket(TESTING, ((8, 0), DEV, TESTING))
        self.assertEqual((self.counted(), self.out()), ({}, [("held", "status_other", A, 60)]))

    def test_moved_back_the_same_day(self):
        self.ticket(DEV, ((8, 0), DEV, TESTING), ((15, 0), TESTING, DEV))
        self.assertEqual((self.counted(), self.out()), ({A: 60}, []))

    def test_straight_to_completed(self):
        """Never In Development: the work before the move needs your commit or PR, the work after it your PR as always."""
        self.ticket(DONE, ((11, 0), TODO, DONE))
        self.turn("s1", 12, 0, 30, BRANCH)
        self.assertEqual(self.counted(), {A: 60})
        self.assertEqual([h["minutes"] for h in self.day()["held"]], [30])


class NotMovedYet(Late):
    """Nothing shows it yet: the day says what to do while it still helps, then keeps the time out with the way to log it."""

    def setUp(self):
        super().setUp()
        self.turn("s1", 9, 0, 60, BRANCH, "Start the cache expiry change for the order list.")
        self.turn("s1", 10, 0, 30, "main", "Keep going with the change.")

    def test_while_the_day_runs(self):
        self.ticket(TODO)
        res = self.day()
        self.assertEqual(self.out(res)[0], ("pending", "not_moved", A, 60))
        self.assertEqual((res["held"][0]["group"], res["held"][0]["reason"]), (
            "you", "ABC-1001 was To Do: move it to In Development the same day, or commit to it, and this time counts"))
        self.assertIn("Needs you: 1h on ABC-1001 from 09:00 (ABC-1001 was To Do: move it", self.build()["note"])

    def test_after_a_read_past_the_day(self):
        self.ticket(TODO, read_at=iso(NEXT, 9, 0))
        res = self.day()
        self.assertIn(("held", "status_other", A, 60), self.out(res))
        self.assertIn("to log it anyway, or for another ticket, add `time: 2026-11-04 09:00 1h ABC-1001 <what you did>`",
                      next(h["reason"] for h in res["held"] if h["ticket"] == A))

    def test_a_pick_of_it_says_what_it_needs(self):
        self.ticket(TODO)
        self.assertIn("ABC-1001 was To Do at 09:00, not In Development, so its time counts only if you move it to In "
                      "Development that same day or have a commit or PR of yours for it that day.",
                      run_log(self, "active: 2026-11-04 09:00 ABC-1001 in " + REPO))
        self.ticket(TESTING, ((8, 0), DEV, TESTING))
        self.assertIn("so its time counts only if you move it back to In Development that same day.",
                      run_log(self, "active: 2026-11-04 09:05 ABC-1001 in " + REPO))


class StrictPolicy(Late):
    """authored_same_workday: a late start counts as In Development, so it needs your PR of that day as well."""
    PR_POLICY = "authored_same_workday"

    def setUp(self):
        super().setUp()
        self.turn("s1", 9, 0, 60, BRANCH, "Start the cache expiry change for the order list.")

    def test_the_move_alone_waits_for_the_pull_request(self):
        self.ticket(DEV, ((16, 0), TODO, DEV))
        self.prs([])
        self.assertEqual((self.counted(), [o[:3] for o in self.out()]), ({}, [("pending", "pr_wait", A)]))
        self.prs([{"number": 7, "branch": BRANCH, "ticket": A, "created_at": iso(D, 11, 0)}])
        self.assertEqual((self.counted(), self.out()), ({A: 60}, []))

    def test_the_note_names_both(self):
        self.ticket(TODO)
        self.assertIn("and this time counts (your own PR for it that day is needed too)", self.day()["held"][0]["reason"])


class AfterTheEveningMessage(Background):
    """You read the 20:00 message, move the ticket, and the time follows in the one corrected update."""

    def test_move_after_the_last_session_is_seen_before_sending(self):
        self.jira_server.add(A, TODO)
        self.turn("s1", 9, 0, 60, BRANCH)
        self.read(D, 11, 0)
        self.jira_server.add(A, DEV, moved(16, 0, TODO, DEV))
        self.tick(D, 20, 1)
        self.assertEqual(self.jira_server.at, ["11:00", "20:01"])
        self.assertEqual(self.draft_minutes(self.draft()), {A: 60})
        self.assertFalse(self.sheet().get("pending_minutes"))
        self.assertIn(A, self.sent[0])

    def test_move_after_the_message_without_any_more_work(self):
        self.jira_server.add(A, TODO)
        self.turn("s1", 9, 0, 60, BRANCH)
        self.tick(D, 20, 1)
        self.assertEqual(self.sheet()["pending_minutes"], 60)
        self.jira_server.add(A, DEV, moved(20, 30, TODO, DEV))
        for hh, mm in ((9, 0), (9, 20), (10, 30)):
            self.tick(NEXT, hh, mm)
        self.assertEqual(self.jira_server.at, ["20:01", "+09:00"])
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.draft_minutes(self.draft()), {A: 60})

    def test_no_move_closes_the_wait_once_without_another_message(self):
        self.jira_server.add(A, TODO)
        self.turn("s1", 9, 0, 60, BRANCH)
        self.tick(D, 20, 1)
        for hh, mm in ((9, 0), (9, 20), (10, 30)):
            self.tick(NEXT, hh, mm)
        self.assertEqual(self.jira_server.at, ["20:01", "+09:00"])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.draft()["held"][0]["state"], "held")

    def test_moved_after_the_message(self):
        self.jira_server.add(A, TODO)
        self.turn("s1", 18, 0, 60, "main", "Start with ABC-1001: how the order list is cached.")
        for hh, mm in ((19, 10), (20, 1)):
            self.tick(D, hh, mm)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("move it to In Development the same day", self.sent[0])
        self.assertEqual(self.sheet()["pending_minutes"], 60)
        self.jira_server.add(A, DEV, moved(20, 30, TODO, DEV))
        self.turn("s2", 9, 0, 30, "main", "Keep going with the change.", day=NEXT)
        for hh, mm in ((9, 40), (9, 50), (10, 10)):
            self.tick(NEXT, hh, mm)
        self.assertEqual(len(self.sent), 2)
        self.assertIn(A, self.sent[1])
        self.assertEqual(self.draft_minutes(self.draft()), {A: 60})


class StaleMorningRead(Background):
    def test_afternoon_assignment_and_move_after_the_daily_budget_is_spent(self):
        from chitragupta import common, jiraworklog
        self.read(D, 10, 56)
        self.turn("s1", 12, 35, 225, BRANCH)
        self.turn("s2", 16, 21, 235, BRANCH)  # a one-minute gap, then the preview cuts the reading tail
        self.jira_server.add(A, DEV, given(12, 29, "", "jira-me"), moved(16, 18, TODO, DEV))
        health = common.read_json(common.wl("health.json"))
        health["mcp"]["calls"][D] = 10
        common.write_json(common.wl("health.json"), health)
        self.clock(D, 20, 12)
        self.assertIn("waiting for a Jira read after the last one at 10:56", jiraworklog.preview(D)["note"])
        r = jiraworklog.refresh_facts(D, wait_s=1)
        self.assertTrue(r["ok"], r)
        self.assertEqual([(e["ticket"], e["start"], e["minutes"]) for e in r["preview"]["entries"]],
                         [(A, "12:35", 456)])

    def test_exact_preview_leaves_the_reserved_status_reads(self):
        from chitragupta import jiraworklog
        a = self.agent()
        for used, blocked in ((3, False), (4, True)):
            a.health.setdefault("mcp", {})["calls"] = {D: used}
            self.assertEqual(jiraworklog._over_budget(a), blocked)


class RefreshFromJira(Background):
    """The button reads the status of your tickets as well, now and outside the daily budget."""

    def setUp(self):
        super().setUp()
        from chitragupta import common
        self.jira_server.add(A, TODO)
        self.turn("s1", 10, 0, 60, BRANCH, "Start the cache expiry change for the order list.")
        self.read(D, 11, 5)
        self.jira_server.at.clear()
        self.jira_server.add(A, DEV, moved(16, 0, TODO, DEV))
        h = common.read_json(common.wl("health.json"), {})
        h.setdefault("mcp", {})["calls"] = {D: 10}  # the day's budget is used up
        common.write_json(common.wl("health.json"), h)
        self.clock(D, 16, 10)

    def refresh(self, day=D):
        from chitragupta import jiraworklog
        return jiraworklog.refresh_facts(day, wait_s=1)

    def health(self):
        from chitragupta import common
        return common.read_json(common.wl("health.json"))

    def test_a_ticket_you_just_moved_counts_without_new_work(self):
        self.assertEqual(self.draft_minutes(self.draft()), {})
        r = self.refresh()
        self.assertTrue(r["ok"], r)
        self.assertEqual((self.jira_server.at, self.jira_server.batches[-1], self.facts_jobs), (["16:10"], [A], 1))
        self.assertEqual({e["ticket"]: e["minutes"] for e in r["preview"]["entries"]}, {A: 60})
        self.assertEqual(self.draft_minutes(self.draft()), {A: 60})

    def test_it_takes_nothing_from_the_background(self):
        from chitragupta import kbjobs, mcpjobs
        before = self.health()["mcp"]["calls"], self.record()["reads"], kbjobs.status_reads_kept(self.agent().cfg, D)
        seen = []
        real = self.jira_server.__class__.__call__

        def run(stub, *a, **k):
            seen.append(mcpjobs.asked())
            return real(stub, *a, **k)
        with mock.patch.object(self.jira_server.__class__, "__call__", run):
            for _ in range(3):
                self.assertTrue(self.refresh()["ok"])
        self.assertEqual(seen, [True] * 3)  # mcpjobs.run counts those apart: test_git_host_mcp.OneJob
        self.assertEqual((self.record()["reads"], kbjobs.status_reads_kept(self.agent().cfg, D)), before[1:])
        self.assertFalse(mcpjobs.asked())

    def test_the_day_you_look_at_is_read_whatever_was_read_before(self):
        """An earlier day's ticket is asked for again first, although no work of today or yesterday names it."""
        self.jira_server.add(B, DEV)
        self.turn("old", 10, 0, 30, "feature/ABC-1002-evict", day="2026-10-29")
        self.assertTrue(self.refresh("2026-10-29")["ok"])
        self.assertEqual(self.jira_server.batches[-1][0], B)

    def test_selected_day_gets_first_place_even_with_a_full_queue(self):
        for i in range(1100, 1141):
            key = "ABC-%d" % i
            self.jira_server.add(key, TODO)
            self.turn(str(i), 10, 0, 15, "feature/" + key, day=NEXT)
        self.clock(NEXT, 16, 0)
        r = self.refresh()
        self.assertTrue(r["ok"], r)
        self.assertEqual((len(self.jira_server.batches[-1]), self.jira_server.batches[-1][0]), (40, A))
        self.assertEqual(self.draft_minutes(self.draft()), {A: 60})

    def test_more_than_one_batch_on_the_requested_day_rotates(self):
        for i in range(1100, 1140):
            key = "ABC-%d" % i
            self.jira_server.add(key, TODO)
            self.turn(str(i), 10, 0, 15, "feature/" + key)
        r = self.refresh()
        self.assertFalse(r["ok"])
        self.assertIn("40", r["skipped"])
        first = set(self.jira_server.batches[-1])
        self.clock(D, 16, 15)
        self.refresh()
        second = set(self.jira_server.batches[-1])
        self.assertEqual((len(first), len(second), len(first | second)), (40, 40, 41))

    def test_worklogs_include_the_ticket_selected_over_the_observed_branch(self):
        from chitragupta import mcpjobs
        self.jira_server.add(C, DEV)
        self.pick("active: 09:00 ABC-1003 in " + REPO)
        with mock.patch.object(mcpjobs, "jira_evening") as facts:
            r = self.refresh()
        self.assertEqual(r["preview"]["entries"][0]["ticket"], C)
        self.assertIn(C, facts.call_args.args[1])

    def test_an_omitted_history_does_not_report_success(self):
        self.jira_server.omit = {A}
        r = self.refresh()
        self.assertFalse(r["ok"])
        self.assertIn(A, r["skipped"])
        self.assertEqual((r["preview"]["entries"], self.facts_jobs), ([], 1))
        self.jira_server.omit.clear()
        self.assertTrue(self.refresh()["ok"])

    def test_incomplete_search_preserves_the_useful_part(self):
        self.jira_server.page = {"total": 70}
        r = self.refresh()
        self.assertFalse(r["ok"])
        self.assertIn("incomplete", r["skipped"])
        self.assertEqual(self.facts_jobs, 1)
        self.assertEqual(self.draft_minutes(self.draft()), {A: 60})

    def test_losing_the_lock_stops_before_the_second_job(self):
        from chitragupta import common
        real = self.jira_server.__class__.__call__

        def lose(stub, *a, **kw):
            answer = real(stub, *a, **kw)
            common.write_text(common.wl("locks", "agent.lock"), "another run")
            return answer
        with mock.patch.object(self.jira_server.__class__, "__call__", lose):
            r = self.refresh()
        self.assertFalse(r["ok"])
        self.assertIn("another run", r["skipped"])
        self.assertEqual(self.facts_jobs, 0)

    def test_a_failed_read_says_so_and_holds_nothing_back(self):
        self.jira_server.down = True
        r = self.refresh()
        self.assertFalse(r["ok"])
        self.assertEqual(r["skipped"], "the status of your tickets was not read (the Jira server is not reachable)")
        self.assertEqual(self.facts_jobs, 1)  # the comments and worklogs were read all the same
        self.assertIn("text", r["preview"])
        self.assertFalse((self.health()["mcp"].get("skip") or {}).get("jira"))
        self.jira_server.down = False
        self.assertTrue(self.refresh()["ok"])

    def test_without_attribution_only_the_days_facts_are_read(self):
        self.config(lambda c: c["jira_worklog"]["attribution"].update(enabled=False))
        self.assertTrue(self.refresh()["ok"])
        self.assertEqual((self.jira_server.at, self.facts_jobs), ([], 1))


if __name__ == "__main__":
    unittest.main()
