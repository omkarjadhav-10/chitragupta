"""Jira-aware worklog attribution: which selection wins, your own tickets' branches, robust evidence and the kept-out
note (stdlib unittest, synthetic data only: ABC-…, acme.test).

The precedence under test (docs/worklog-planning.md, "Jira-aware attribution", rule 2): a pick or a switch in your
own words holds on the branch it was made on; otherwise your own ticket's branch decides; otherwise the selection
(a colleague's branch is inspected for it); with none, your only In Development ticket, else you choose.
"""
import datetime as dt
import json
import os
import unittest

from tests.test_worklog_attribution import A, B, C, D, DD, REPO, WT2, Base, at, iso

LONG = "Now add a unit test covering the retry with exponential backoff and the jitter configuration we discussed"
PREV = "2026-11-03"  # the Tuesday before D


class Selection(Base):
    def pick(self, line, day=D):
        from chitragupta import common, timesheet as T
        cal = common.read_json(common.hp("data", "calendar.json"), {}) or {}
        T.apply_directive(cal, T.parse_directive(line, day))
        common.write_json(common.hp("data", "calendar.json"), cal)

    def rows(self, res):
        return [(r["from"], r["ticket"], r["state"]) for r in res["attribution"]["intervals"]]

    def comments(self):
        return " ".join(e["comment"] for e in self.draft()["entries"])


# =============================================================================== a pick or a switch holds on its branch

class PickAndSwitchHold(Selection):
    """attribution#1, branch#4, e2e#3: A's branch is verified (your commit); C is In Development too."""

    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.my_branch(A, "feature/ABC-1001-cache")

    def test_a_pick_on_another_tickets_branch_holds(self):
        self.turn("s1", 10, 0, 30, "feature/ABC-1001-cache", "Continue the order export work.")
        self.turn("s1", 10, 30, 20, "feature/ABC-1001-cache", "Start the retry change.")
        self.turn("s1", 10, 50, 20, "feature/ABC-1001-cache", "Keep going with the change.")
        self.pick("active: 2026-11-04 10:30 ABC-1003 in %s" % REPO)
        self.assertEqual(self.jira_minutes(self.build()), {A: 30, C: 40})

    def test_a_pick_without_a_folder_never_takes_over_your_own_branch(self):
        """attr#1: a line without `in` applies to every context and holds on no branch, so your own ticket's
        branch still decides in a worktree on it (it used to hold there as if made on that branch)."""
        self.turn("s1", 10, 0, 40, "feature/ABC-1001-cache", "Continue the order export work.")
        self.turn("s1", 10, 40, 50, "feature/ABC-1001-cache", LONG)
        self.pick("active: 10:40 ABC-1003")
        self.assertEqual(self.jira_minutes(self.build()), {A: 90})
        self.pick("active: 10:40 ABC-1003 in %s" % REPO)  # the same pick for this worktree holds on its branch
        self.assertEqual(self.jira_minutes(self.build()), {A: 40, C: 50})

    def test_a_switch_holds_after_a_long_unnamed_prompt(self):
        self.turn("s1", 10, 0, 40, "feature/ABC-1001-cache", "Continue the order export work.")
        self.turn("s1", 10, 40, 20, "feature/ABC-1001-cache", "Switching to ABC-1003 now: start the retry change.")
        self.turn("s1", 11, 0, 30, "feature/ABC-1001-cache", LONG)
        self.turn("s1", 11, 30, 30, "feature/ABC-1001-cache", "Run the tests.")
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 40, C: 80})
        later = [r for r in res["attribution"]["intervals"] if r["from"] >= "11:00"]
        self.assertTrue(all("ABC-1001's branch" in r["reason"] for r in later), [r["reason"] for r in later])
        self.assertNotIn("another branch", self.comments())  # your own work there is never "inspected"

    def test_a_switch_holds_after_a_break(self):
        self.turn("s1", 10, 0, 40, "feature/ABC-1001-cache", "Continue the order export work.")
        self.turn("s1", 10, 40, 20, "feature/ABC-1001-cache", "Switching to ABC-1003 now: start the retry change.")
        self.turn("s1", 12, 0, 30, "feature/ABC-1001-cache", "Run the tests.")
        self.assertEqual(self.jira_minutes(self.build()), {A: 40, C: 50})

    def test_a_checkout_after_the_switch_lets_the_branch_decide_again(self):
        self.turn("s1", 10, 0, 40, "feature/ABC-1001-cache", "Continue the order export work.")
        self.turn("s1", 10, 40, 20, "feature/ABC-1001-cache", "Switching to ABC-1003 now: start the retry change.")
        self.turn("s1", 11, 0, 30, "main", LONG)  # long prompts: no continuation of your words
        self.turn("s1", 11, 30, 30, "feature/ABC-1001-cache", LONG)
        res = self.build()
        self.assertEqual([t for _, t, _ in self.rows(res)], [A, C, C, A])
        self.assertEqual(self.jira_minutes(res), {A: 70, C: 50})


class PicksOncePerContext(Selection):
    """attribution#6: a pick is applied once per context at its time; a later switch wins, also for new sessions."""

    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})

    def test_a_restart_after_a_later_switch_keeps_the_switch(self):
        self.pick("active: 2026-11-04 10:00 ABC-1001 in %s" % REPO)
        self.turn("s1", 10, 0, 30, "main", "Start the cache change.")
        self.turn("s1", 10, 30, 30, "main", "Switch my work to ABC-1003 now: the retry change.")
        self.turn("s2", 11, 30, 30, "main", "Keep going with the change.")  # Claude restarted: a new session
        self.assertEqual(self.jira_minutes(self.build()), {A: 30, C: 60})

    def test_a_session_running_at_the_pick_switches_at_the_pick(self):
        self.turn("s1", 9, 30, 20, "main", "Switch my work to ABC-1003 now: the retry change.")
        self.turn("s1", 9, 50, 40, "main", LONG)
        self.pick("active: 2026-11-04 10:00 ABC-1001 in %s" % REPO)
        self.assertEqual(self.jira_minutes(self.build()), {A: 30, C: 30})

    def test_a_checkout_ends_the_hold_for_other_sessions_in_the_worktree(self):
        branch = "feature/ABC-1001-cache"
        self.pick("active: 09:00 ABC-1003 in " + REPO)
        self.turn("s1", 9, 0, 30, branch, LONG)
        self.turn("s2", 10, 0, 30, "main", LONG)
        self.turn("s1", 11, 0, 30, branch, LONG)
        self.assertEqual([t for _, t, _ in self.rows(self.build())], [C, C, A])

    def test_a_switch_reaches_an_already_running_session(self):
        self.turn("s1", 9, 0, 30, "main", "Switch my work to ABC-1001.")
        self.turn("s2", 10, 0, 30, "main", "Switch my work to ABC-1003.")
        self.turn("s1", 11, 0, 30, "main", LONG)
        self.assertEqual([t for _, t, _ in self.rows(self.build())], [A, C, C])


# =============================================================================== your own tickets' branches

class YourOwnTicketsBranch(Selection):
    """branch#1, e2e#2: work on a branch of another ticket of yours is that ticket's, never an "inspection"."""

    def test_a_new_branch_of_your_other_ticket_without_a_commit(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.my_branch(A, "feature/ABC-1001-cache")
        self.turn("s1", 9, 0, 30, "feature/ABC-1001-cache", "Continue the cache change.")
        self.turn("s1", 9, 30, 45, "feature/ABC-1003-retry", "Implement the retry backoff for the payment call.")
        self.turn("s1", 10, 15, 45, "feature/ABC-1003-retry", "Now add unit tests")
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 30, C: 90})
        self.assertNotIn("another branch", self.comments())

    def test_a_selection_carried_from_yesterday_gives_way_to_your_branch(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.turn("s0", 16, 0, 30, "main", "Let's work on ABC-1003: the retry change.", day=PREV)
        self.turn("s1", 9, 0, 60, "feature/ABC-1001-x", "Start the cache expiry change for the order list.")
        self.turn("s1", 10, 0, 60, "feature/ABC-1001-x", "Keep going with the change.")
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 120})
        self.assertNotIn("another branch", self.comments())
        self.turn("s1", 11, 0, 30, "main", "Run the whole suite on main.")  # the carried C no longer applies
        self.assertEqual(self.jira_minutes(self.build()), {A: 150})

    def test_your_explicit_words_on_that_branch_win(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.turn("s1", 9, 0, 30, "feature/ABC-1001-x", "Switch my work to ABC-1003: the retry change.")
        self.turn("s1", 9, 30, 30, "feature/ABC-1001-x", "Keep going with the change.")
        self.assertEqual(self.jira_minutes(self.build()), {C: 60})

    def test_your_ticket_still_in_to_do_keeps_its_time(self):
        """Never C's, your only In Development ticket. The day still running: the note says to move A (what a move does:
        tests/test_late_status.py). The day read to its end without one: held, with the line that logs it anyway."""
        self.turn("s0", 16, 0, 30, "main", "Let's work on ABC-1003: the retry change.", day=PREV)
        self.turn("s1", 9, 0, 60, "feature/ABC-1001-x", "Start the cache expiry change for the order list.")
        for read_at, want, text in ((iso(D, 19, 0), ("pending", "not_moved", 60), "move it to In Development the same day"),
                                    (iso("2026-11-05", 9, 0), ("held", "status_other", 60),
                                     "`time: 2026-11-04 09:00 1h ABC-1001 <what you did>`")):
            with self.subTest(read_at=read_at):
                self.jira({A: ("To Do", True, []), C: ("In Development", True, [])}, read_at=read_at)
                res = self.build()
                self.assertNotIn(C, self.jira_minutes(res))
                held = [h for h in res["attribution"]["held"] if h.get("ticket") == A]
                self.assertEqual([(h["state"], h["code"], h["minutes"]) for h in held], [want])
                self.assertIn("ABC-1001 was To Do", held[0]["reason"])
                self.assertIn(text, held[0]["reason"])

    def test_a_colleagues_branch_is_still_inspected_for_the_active_ticket(self):
        self.jira({A: ("In Development", True, []), B: ("In Development", False, [])})
        self.turn("s1", 10, 0, 30, "feature/ABC-1001-cache", "Continue the cache change.")
        self.turn("s1", 10, 30, 30, "feature/ABC-1002-evict", "See how the eviction is done here.")
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 60})
        self.assertIn("ABC-1001 was active while ABC-1002 was inspected", res["attribution"]["intervals"][1]["reason"])


class YourCompletedTicketsBranch(Selection):
    """attribution#2: work on your Development Completed ticket's verified branch follows the PR rule."""

    def setUp(self):
        super().setUp()
        self.jira({A: ("Development Completed", True, [(9, 0, "To Do", "In Development"),
                                                       (12, 0, "In Development", "Development Completed")]),
                   C: ("In Development", True, [])})
        self.my_branch(A, "feature/ABC-1001-cache")
        self.turn("s1", 10, 0, 60, "feature/ABC-1001-cache", "Continue the cache change.")
        self.turn("s1", 12, 20, 40, "feature/ABC-1001-cache",
                  "Rebase on main, run the full test suite and then open the pull request.")

    def test_with_your_pr_that_day_it_is_the_tickets(self):
        self.prs([{"number": 7, "created_at": iso(D, 12, 50), "branch": "feature/ABC-1001-cache", "target": "main"}])
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 100})
        self.assertNotIn("another branch", self.comments())

    def test_without_it_the_time_waits_and_never_goes_to_another_ticket(self):
        self.prs([])
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 60})
        pend = [h for h in res["attribution"]["held"] if h["state"] == "pending"]
        self.assertEqual([(h["ticket"], h["minutes"]) for h in pend], [(A, 40)])
        self.assertIn("waiting for authored PR evidence for ABC-1001", pend[0]["reason"])

    def test_an_unverified_branch_of_it_waits_with_the_link_hint(self):
        from chitragupta import common
        from chitragupta.store import Store
        st = Store()
        st.ticket(A)["commits"] = {}
        st.touch_ticket(A)
        st.save()
        self.prs([])
        res = self.build()
        pend = [h for h in res["attribution"]["held"] if h["state"] == "pending"]
        self.assertEqual(sum(h["minutes"] for h in pend), 40)
        self.assertIn("/cg:branch link shop-api feature/ABC-1001-cache ABC-1001", pend[0]["reason"])
        self.assertEqual(pend[0]["group"], "you")
        self.assertNotIn(C, self.jira_minutes(res))
        common.write_json(common.hp("data", "git", "shop-api", "repo.json"),
                          {"manual": {"links": {"feature/ABC-1001-cache": A}}})  # your link: the branch is yours
        self.prs([{"number": 7, "created_at": iso(D, 12, 50), "branch": "feature/ABC-1001-cache", "target": "main"}])
        self.assertEqual(self.jira_minutes(self.build()), {A: 100})


class NamingWithNothingActive(Selection):
    """e2e#6: naming your own In Development ticket while nothing is active selects it."""

    def setUp(self):
        super().setUp()
        self.jira({B: ("In Development", True, []), C: ("In Development", True, [])})

    def test_named_with_nothing_active(self):
        self.turn("s1", 9, 0, 30, "feature/order-export", "ABC-1002: the order export drops the last row, fix it.")
        self.turn("s1", 9, 30, 60, "feature/order-export", "Now add a test for it.")
        self.turn("s1", 10, 30, 30, "feature/order-export", "Run the tests.")
        self.assertEqual(self.jira_minutes(self.build()), {B: 120})

    def test_named_while_another_is_active_still_asks(self):
        self.turn("s0", 16, 0, 30, "main", "Let's work on ABC-1003: the retry change.", day=PREV)
        self.turn("s1", 9, 0, 30, "feature/order-export", "ABC-1002: the order export drops the last row, fix it.")
        res = self.build()
        self.assertNotIn(B, self.jira_minutes(res))
        pend = [h for h in res["attribution"]["held"] if h["state"] == "pending"]
        self.assertEqual([(h["ticket"], h["minutes"], h["code"]) for h in pend], [(B, 30, "named")])


# =============================================================================== evidence that isn't complete

class MissingHistory(Selection):
    """attribution#7: one ticket without history doesn't block the others; a kept history holds up to its read."""

    def edit(self, key, **fields):
        self.jira_rec["issues"][key].update(fields)
        self.put_jira(self.jira_rec)

    def test_a_ticket_found_just_now_does_not_block_your_branch(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, []),
                   DD: ("Development Completed", True, [])})
        self.edit(DD, history=False, status_history=[], assignee_history=[])
        self.my_branch(A, "feature/ABC-1001-cache")
        self.turn("s1", 10, 0, 60, "feature/ABC-1001-cache", "Continue the cache change.")
        self.assertEqual(self.jira_minutes(self.build()), {A: 60})

    def test_the_pending_reason_names_the_ticket_it_waits_for(self):
        self.jira({A: ("In Development", True, []), DD: ("Development Completed", True, [])})
        self.edit(DD, history=False, status_history=[], assignee_history=[])
        self.turn("s1", 10, 0, 60, "main", "Continue the cache change.")
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {})
        why = res["attribution"]["held"][0]["reason"]
        self.assertIn("status history of ABC-1004", why)
        self.assertIn("whether ABC-1001 is your only In Development ticket", why)
        self.assertEqual(res["attribution"]["held"][0]["group"], "settles")

    def test_a_failed_changelog_keeps_the_history_read_before(self):
        self.jira({A: ("In Development", True, [(9, 0, "To Do", "In Development")])})
        self.edit(A, history=False, history_at=iso(D, 12, 0), history_error="the changelog of this read failed")
        self.turn("s1", 10, 0, 60, "feature/ABC-1001-cache", "Continue the cache change.")
        self.turn("s1", 13, 0, 30, "feature/ABC-1001-cache", "Keep going with the change.")
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 60})
        pend = [h for h in res["attribution"]["held"] if h["state"] == "pending"]
        self.assertEqual([(h["minutes"], h["code"]) for h in pend], [(30, "history")])
        self.assertIn("status history of ABC-1001", pend[0]["reason"])


class CarryOverDaysOff(Selection):
    """attribution#9: carry_days counts work days, so a long weekend keeps the worktree's selection."""

    def test_friday_switch_reaches_tuesday_after_a_monday_holiday(self):
        from chitragupta import common
        fri, tue = "2026-11-06", "2026-11-10"
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])}, read_at=iso(tue, 19, 0))
        common.write_json(common.hp("data", "calendar.json"), {"holiday": {"2026-11-09": "Holiday"}})
        self.turn("s1", 15, 0, 30, "main", "Switch my work to ABC-1003 now: the retry change.", day=fri)
        self.turn("s2", 10, 0, 30, "main", "Keep going with the change.", day=tue)
        self.clock(tue, 19, 30)
        res = self.agent().jwl.build(tue, facts=None, condense=False, delivery=False)
        self.assertEqual(self.jira_minutes(res), {C: 30})
        self.assertIn("your earlier selection", res["attribution"]["intervals"][0]["reason"])


# =============================================================================== PR evidence

class AccountKeysAndScopedReads(Selection):
    """branch#3 (login-only accounts) and branch#5 (repositories without a Git host, scoped completeness)."""

    def ledger(self, name, status="ok", provider="github", items=(), by=("github", "github.com", "101"),
               instance="github.com"):
        from chitragupta import common, profile
        return {"v": 1, "repo": {"id": "%s:%s/acme/%s" % (provider, instance, name) if provider else "",
                                 "path": "C:/work/" + name, "name": name, "key": name, "provider": provider,
                                 "instance": instance if provider else ""},
                "profile_sig": profile.signature(common.load_config()),
                "prs": {"status": status, "fetched_at": iso("2026-11-05", 9, 0),
                        "items": {str(p["number"]): dict({"state": "open", "title": "", "by": list(by)}, **p)
                                  for p in items}}}

    def test_namesake_read_order(self):
        from chitragupta import common, profile, worklogattr as W
        cfg = common.load_config()
        cfg["watched_repos"] = ["C:/team-a/shop", "C:/team-b/shop"]
        a, b = self.ledger("shop", status="partial"), self.ledger("shop")
        for led, team in [(a, "team-a"), (b, "team-b")]:
            led["repo"].update(path="C:/" + team + "/shop", id="github:github.com/" + team + "/shop")
            led["profile_sig"] = profile.signature(cfg)
        reasons = []
        for order in ([a, b], [b, a]):
            state, reason, _ = W.pr_proof(cfg, DD, D, leds=order, repos={"shop"})
            self.assertEqual(state, "waiting")
            reasons.append(str(reason))
            self.assertEqual(W.pr_proof(cfg, DD, D, leds=order, repos={b["repo"]["id"]})[0], "missing")
            self.assertEqual(W.pr_proof(cfg, DD, D, leds=order)[0], "waiting")
        self.assertEqual(*reasons)
        a["prs"]["status"] = "ok"
        self.assertEqual(W.pr_proof(cfg, DD, D, leds=[a, b])[0], "missing")

    def test_a_login_only_account_owns_its_prs(self):
        from chitragupta import common, profile, worklogattr as W
        cfg = common.read_json(common.wl("config.json"))
        acct = {"provider": "azure", "instance": "dev.azure.com/acme", "id": "", "login": "dev@acme.test"}
        cfg["profile"]["accounts"].append(acct)
        common.write_json(common.wl("config.json"), cfg)
        cfg = common.load_config()
        by = list(profile.account_key(acct))
        led = self.ledger("shop-api", provider="azure", instance="dev.azure.com/acme", by=by, items=[
            {"number": 7, "created_at": iso(D, 11, 0), "branch": "refs/heads/feature/ABC-1004-export"}])
        idx = W.PRIndex(cfg, [led])
        self.assertIn(DD, idx.by_ticket)
        self.assertEqual(W.pr_proof(cfg, DD, D, index=idx)[0], "verified")
        other = dict(acct, login="someone@acme.test")
        led2 = self.ledger("shop-api", provider="azure", instance="dev.azure.com/acme",
                           by=list(profile.account_key(other)), items=[
                               {"number": 8, "created_at": iso(D, 11, 0), "branch": "feature/ABC-1004-export"}])
        self.assertNotIn(DD, W.PRIndex(cfg, [led2]).by_ticket)

    def test_a_repository_without_a_git_host_does_not_block_the_proof(self):
        from chitragupta import common, worklogattr as W
        cfg = common.load_config()
        self.clock("2026-11-05", 9, 30)
        leds = [self.ledger("shop-api"), self.ledger("scripts", status="unavailable", provider="")]
        st, why, _ = W.pr_proof(cfg, DD, D, leds=leds)
        self.assertEqual((st, why), ("missing", "no PR of yours for ABC-1004 was opened that day"))

    def test_a_matching_branch_in_another_repository_is_not_proof(self):
        branch = "feature/ABC-1004-export"
        self.jira({DD: ("Development Completed", True, [])})
        self.prs([{"number": 7, "created_at": iso(D, 11, 0), "branch": "refs/heads/" + branch}])
        self.turn("s1", 9, 0, 30, branch, LONG, repo="C:/work/shop-web")
        self.turn("s2", 10, 0, 30, branch, LONG, repo="C:/other/shop-api")
        self.turn("s3", 11, 0, 30, branch, LONG, repo=REPO)
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {DD: 30})
        self.assertEqual(self.rows(res), [("09:00", None, "pending"), ("10:00", None, "pending"),
                                          ("11:00", DD, "allocated")])
        self.assertEqual({r["code"] for r in res["attribution"]["held"]}, {"branch_unverified"})
        self.my_branch(DD, branch)
        self.assertEqual(self.draft_minutes(self.draft()), {DD: 30})  # a commit in shop-api cannot verify shop-web

    def test_a_cached_link_from_another_folder_with_the_same_name_does_not_verify(self):
        from chitragupta import common
        branch = "feature/ABC-1004-export"
        common.write_json(common.hp("data", "git", "shop-api", "repo.json"),
                          {"path": REPO, "manual": {"links": {branch: DD}}})
        jwl = self.agent().jwl
        self.assertTrue(jwl.verified_branch(DD, branch, REPO))
        self.assertFalse(jwl.verified_branch(DD, branch, "C:/other/shop-api"))

    def test_completeness_counts_only_the_tickets_repositories(self):
        from chitragupta import common, worklogattr as W
        cfg = common.load_config()
        self.clock("2026-11-05", 9, 30)
        leds = [self.ledger("shop-api"), self.ledger("billing", status="partial")]
        self.assertEqual(W.pr_proof(cfg, DD, D, leds=leds, repos={"shop-api"})[0], "missing")
        st, why, _ = W.pr_proof(cfg, DD, D, leds=leds, repos={"billing"})
        self.assertEqual(st, "waiting")
        self.assertIn("incomplete PR read: billing (partial)", why)
        self.assertIn("/cg:setup", why)  # what settles it
        self.assertEqual(why.code, "pr_partial")


# =============================================================================== the kept-out note

class KeptOutNote(Selection):
    """attribution#5, e2e#12: grouped by cause, minutes summed, earliest time, hints ready to paste."""

    def test_time_after_the_last_read_is_one_item(self):
        self.jira({A: ("In Development", True, [])}, read_at=iso(D, 14, 0))
        for k in range(12):
            self.turn("s1", 14, 5 * k, 5, "feature/ABC-1001-cache", "Next step.")
        res = self.build()
        held = res["attribution"]["held"]
        self.assertEqual([(h["state"], h["minutes"], h["group"], h["since"]) for h in held],
                         [("pending", 60, "settles", "14:00")])
        self.assertIn("Settles by itself: 1h from 14:00 (waiting for a Jira read after the last one at 14:00).",
                      res["text"])

    def test_named_turns_are_one_item_on_that_ticket_with_one_hint(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.my_branch(A, "feature/ABC-1001-cache")
        self.turn("s1", 10, 0, 30, "feature/ABC-1001-cache", "Continue the cache change.")
        self.turn("s1", 10, 30, 20, "feature/ABC-1001-cache", "Does ABC-1003 have the same bug?")
        self.turn("s1", 10, 50, 20, "feature/ABC-1001-cache", "Does ABC-1003 also fail on a retry?")
        res = self.build()
        pend = [h for h in res["attribution"]["held"] if h["state"] == "pending"]
        self.assertEqual([(h["ticket"], h["minutes"], h["since"]) for h in pend], [(C, 40, "10:30")])
        self.assertIn("`active: 2026-11-04 10:30 ABC-1003 in %s`" % REPO, pend[0]["hint"])
        self.assertIn("and another for ABC-1001", pend[0]["hint"])
        self.assertIn("Needs you: 40m on ABC-1003 from 10:30", res["text"])

    def test_choose_is_one_item_with_the_day_and_the_folder(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.turn("s1", 9, 0, 30, "main", "Look at the failing build.")
        self.turn("s1", 9, 30, 30, "main", "Run the tests.")
        self.turn("s1", 10, 30, 30, "main", "Run them again.")
        self.turn("s2", 12, 0, 30, "main", "Look at the other build.", repo=WT2)
        res = self.build()
        pend = res["attribution"]["held"]
        self.assertEqual([(h["minutes"], h["code"], h["since"]) for h in pend],
                         [(90, "choose", "09:00"), (30, "choose", "12:00")])
        self.assertIn("`active: 2026-11-04 09:00 ABC-1001 in %s`" % REPO, pend[0]["reason"])
        self.assertIn("`active: 2026-11-04 12:00 ABC-1003 in %s`" % WT2, pend[1]["reason"])
        # pasting the hint settles that worktree's time
        self.pick("active: 2026-11-04 09:00 ABC-1001 in %s" % REPO)
        self.assertEqual(self.jira_minutes(self.build()), {A: 90})

    def test_held_rows_keep_their_reason_and_ticket(self):
        from chitragupta import worklogattr as W
        held = [{"state": "held", "ticket": DD, "minutes": 20, "reason": "no PR of yours for ABC-1004 was opened "
                 "that day", "code": "pr_missing", "group": "kept", "since": "11:00", "hint": None}]
        self.assertEqual(W.note_text(held), "Not in the Jira entries (20m): Kept out: 20m on ABC-1004 from 11:00 "
                                            "(no PR of yours for ABC-1004 was opened that day).")


class LogReportsWhatAPickReaches(Selection):
    """e2e#12: /cg:log says how much pending time a pick reaches in its folder, or that it reaches none there."""

    def log(self, *argv):
        import contextlib
        import io
        from chitragupta import cli
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(cli.main(["log"] + list(argv)), 0)
        return buf.getvalue()

    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.turn("s1", 9, 0, 30, "main", "Look at the failing build.")
        self.turn("s1", 9, 30, 60, "main", LONG)

    def test_a_pick_for_the_worktree_with_the_work(self):
        text = self.log("active:", "2026-11-04", "09:00", "ABC-1001", "in", REPO)
        self.assertIn("2026-11-04 in %s has 1h 30m waiting for a pick from 09:00 on." % REPO, text)

    def test_a_pick_typed_in_another_folder_says_it_changes_nothing(self):
        wt = os.path.join(self.home, "wt-other")
        os.makedirs(os.path.join(wt, ".git"))
        old = os.getcwd()
        os.chdir(wt)
        try:
            text = self.log("active:", "2026-11-04", "09:00", "ABC-1001")
        finally:
            os.chdir(old)
        self.assertIn("Note: no work of 2026-11-04 in %s was recorded after 09:00" % wt, text)


# =============================================================================== branch tracking's links

class BranchLinks(Selection):
    """branch#2 (scoped): branch tracking's link, read from its cached records, decides the branch's ticket."""

    def record(self, branch, ticket=None, how=None, own=()):
        from chitragupta import common
        p = common.hp("data", "git", "shop-api", "branches.json")
        recs = common.read_json(p, {}) or {}
        recs[branch] = {"branch": branch, "ticket": ticket, "link": {"how": how} if ticket else None, "local": True,
                        "own": [{"sha": "%040d" % k, "date": iso(D, 9, 0), "subject": "Change", "mine": m}
                                for k, m in enumerate(own)]}
        common.write_json(p, recs)

    def directive(self, line):
        from chitragupta import common, gittrack
        from chitragupta.store import Store
        st = Store()
        ok, msg = gittrack.apply_directive(gittrack.parse_directive(line), st, common.load_config())
        st.save()
        self.assertTrue(ok, msg)

    def test_branch_link_reads_the_cached_records(self):
        from chitragupta import common, gittrack
        cfg = common.load_config()
        self.assertEqual(gittrack.branch_link(REPO, "feature/ABC-1001-cache", cfg), (A, "branch name", False))
        self.assertEqual(gittrack.branch_link(REPO, "main", cfg), (None, None, False))
        self.assertEqual(gittrack.branch_link(REPO, "release/2026.11", cfg), (None, None, False))
        self.record("fix/retry-backoff", C, "commit message", own=[True])
        self.assertEqual(gittrack.branch_link(REPO, "fix/retry-backoff", cfg), (C, "commit message", True))
        self.record("fix/old", C, "patch-id")
        self.assertEqual(gittrack.branch_link(REPO, "fix/old", cfg), (None, None, False))
        self.directive("branch-link: ABC-1003 shop-api misc-work")
        self.assertEqual(gittrack.branch_link(REPO, "misc-work", cfg), (C, "manual", True))
        self.directive("branch-unlink: ABC-1001 shop-api feature/ABC-1001-cache")
        self.assertEqual(gittrack.branch_link(REPO, "feature/ABC-1001-cache", cfg), (None, None, False))

    def test_your_link_decides_the_worklog_ticket(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.turn("s0", 16, 0, 30, "main", "Let's work on ABC-1001: the cache change.", day=PREV)
        self.directive("branch-link: ABC-1003 shop-api misc-work")
        self.turn("s1", 10, 0, 60, "misc-work", "Implement the retry backoff for the payment call.")
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {C: 60})
        self.assertIn("your working branch", res["attribution"]["intervals"][0]["reason"])

    def test_an_unlinked_name_no_longer_selects(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.directive("branch-unlink: ABC-1001 shop-api feature/ABC-1001-cache")
        self.turn("s1", 10, 0, 60, "feature/ABC-1001-cache", "Continue the change.")
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {})
        self.assertEqual(res["attribution"]["held"][0]["code"], "choose")

    def test_commits_of_yours_on_a_renamed_branch_verify_it(self):
        self.jira({A: ("In Development", True, []),
                   DD: ("Development Completed", True, [(9, 0, "In Development", "Development Completed")])})
        self.record("feature/ABC-1004-export", DD, "branch name", own=[True])  # renamed since its commit was recorded
        self.turn("s1", 10, 0, 30, "feature/ABC-1004-export", "Prepare the pull request.")
        self.prs([{"number": 7, "created_at": iso(D, 10, 25), "branch": "feature/ABC-1004-export", "target": "main"}])
        self.assertEqual(self.jira_minutes(self.build()), {DD: 30})


# =============================================================================== time-only sessions

class TimeOnlyContinuation(Selection):
    """A time-only row continues the ticket you named only within 30 minutes, and never as a new switch."""

    def test_the_continuation_is_bounded_and_a_plain_mention(self):
        from chitragupta import common
        p = common.wl("raw", D, "time", "t1.jsonl")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        rows = [{"ts": iso(D, 9, 0), "event": "user-prompt", "session_id": "t1", "source": "time-only", "ticket": C,
                 "ticket_src": "prompt", "intent": ["switch", C, []]},
                {"ts": iso(D, 9, 20), "event": "user-prompt", "session_id": "t1", "source": "time-only",
                 "ticket": None},
                {"ts": iso(D, 11, 0), "event": "user-prompt", "session_id": "t1", "source": "time-only",
                 "ticket": None}]
        with open(p, "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows))
        got = [(i["start"].strftime("%H:%M"), i["explicit"], i["intent"])
               for i in self.agent().jwl.intervals(D) if i["kind"] == "turn"]
        self.assertEqual(got, [("09:00", C, "switch"), ("09:20", C, "named"), ("11:00", None, None)])


# =============================================================================== review fixes (attr#1 … attr#8)

def run_log(test, line, cwd=None):
    """`/cg:log <line>` through the CLI, run in `cwd` (default: a new folder outside any repository)."""
    import contextlib
    import io
    import tempfile
    from chitragupta import cli, common
    from tests.support import rmtree
    if cwd is None:
        cwd = tempfile.mkdtemp(prefix="cg-outside-")
        test.addCleanup(rmtree, cwd)
    old = os.getcwd()
    os.chdir(cwd)
    try:
        test.assertIsNone(common.find_repo_root(cwd))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            test.assertEqual(cli.main(["log", line]), 0)
    finally:
        os.chdir(old)
    return buf.getvalue()


def tick_inbox(test):
    """The tick's inbox step: every new inbox.md line applied as the agent applies it."""
    from chitragupta import sources
    ag = test.agent()
    for n in sources.scan_inbox(ag.cfg, {}):
        ag._inbox_line(n)
    ag.store.save()


class PicksOutsideARepository(Selection):
    """attr#1: a session outside a repository has its own pick target (`in session:<id>`), and a pick without `in`
    applies to every context but holds on no branch, so it never takes over your own ticket's branch."""

    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.turn("s9", 9, 0, 60, "", "Draft the design notes for the retry change.", repo="")
        self.turn("s1", 9, 0, 120, "feature/ABC-1001-x", "Continue the cache change.")

    def check_hint_settles_only_the_session(self):
        import re
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 90})
        hint = [h for h in res["attribution"]["held"] if h["code"] == "choose"][0]["hint"]
        self.assertIn("`active: 2026-11-04 09:00 ABC-1003 in session:s9`", hint)
        line = re.findall(r"`(active: [^`]*ABC-1003[^`]*)`", hint)[0]
        text = run_log(self, line)
        self.assertIn("Added to inbox.md: `%s`" % line, text)  # kept as it is: no folder added, none needed
        self.assertIn("2026-11-04 in session:s9 has 30m waiting for a pick from 09:00 on.", text)  # as the note counts
        self.assertNotIn("names no folder", text)
        tick_inbox(self)
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 90, C: 30})
        self.assertEqual([h for h in res["attribution"]["held"] if h["state"] == "pending"], [])
        self.assertEqual(self.draft_minutes(self.draft()), {A: 90, C: 30})

    def test_the_hint_for_the_session_settles_only_it(self):
        self.check_hint_settles_only_the_session()

    def test_the_hint_for_the_session_settles_only_it_with_a_verified_branch(self):
        self.my_branch(A, "feature/ABC-1001-x")
        self.check_hint_settles_only_the_session()

    def test_a_pick_without_a_folder_says_where_it_applies_and_keeps_your_branch(self):
        self.my_branch(A, "feature/ABC-1001-x")
        self.turn("s2", 9, 0, 60, "main", "Look at the failing build.", repo=WT2)
        text = run_log(self, "active: 2026-11-04 09:00 ABC-1003")
        self.assertIn("Added to inbox.md: `active: 2026-11-04 09:00 ABC-1003`", text)
        self.assertIn("this line names no folder, so it applies to every worktree and session of 2026-11-04", text)
        self.assertIn(REPO, text)
        self.assertIn("session:s9", text)
        self.assertIn("2026-11-04 has 40m waiting for a pick from 09:00 on.", text)  # each minute once, as the note
        tick_inbox(self)
        res = self.build()
        got = {r["branch"]: r["ticket"] for r in res["attribution"]["intervals"]}
        self.assertEqual(got, {"feature/ABC-1001-x": A,  # your own ticket's branch still decides
                               "main": C,  # a worktree on a base branch takes the pick
                               "": C})  # and so does the session outside a repository
        self.assertNotIn("your pick), on ABC-1001's branch", " ".join(r["reason"] for r in res["attribution"]
                                                                     ["intervals"]))

    def test_a_pick_names_a_session_in_any_case(self):
        from chitragupta import worklogattr as W
        self.assertEqual(W.ctx_key("Session:S9"), "session:s9")
        self.assertEqual(W.ctx_key("session:s9"), W.ctx_key("session:S9 "))
        self.pick("active: 2026-11-04 09:00 ABC-1003 in Session:S9")
        self.assertEqual(self.jira_minutes(self.build()), {A: 90, C: 30})


class PlainMentionsNeverPin(Selection):
    """attr#2: naming the selected ticket plainly (or continuing it) never makes the selection yours or pins it to
    the current branch: your own ticket's branch and a checkout still decide."""

    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})

    def pending(self, res):
        return [(h["ticket"], h["minutes"], h["code"]) for h in res["attribution"]["held"] if h["state"] == "pending"]

    def carried_then_mention(self, verified):
        if verified:
            self.my_branch(A, "feature/ABC-1001-x")
        self.turn("s0", 16, 0, 30, "main", "Let's work on ABC-1003: the retry change.", day=PREV)
        self.turn("s1", 9, 0, 30, "feature/ABC-1001-x", "Does ABC-1003 have the same bug?")
        self.turn("s1", 9, 30, 120, "feature/ABC-1001-x", LONG)
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 120})
        self.assertEqual(self.pending(res), [(C, 30, "named")])
        self.assertEqual(self.draft_minutes(self.draft()), {A: 120})

    def test_carried_selection_named_first_on_your_branch(self):
        self.carried_then_mention(verified=False)

    def test_carried_selection_named_first_on_your_verified_branch(self):
        self.carried_then_mention(verified=True)

    def switch_checkout_mention(self, verified, prompt):
        if verified:
            self.my_branch(A, "feature/ABC-1001-x")
        self.turn("s1", 9, 0, 30, "main", "Switch my work to ABC-1003 now: the retry change.")
        self.turn("s1", 9, 30, 30, "feature/ABC-1001-x", prompt)
        self.turn("s1", 10, 0, 90, "feature/ABC-1001-x", LONG)
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {C: 30, A: 90})
        self.assertEqual(self.pending(res), [(C, 30, "named")])

    def test_switch_checkout_then_a_mention(self):
        self.switch_checkout_mention(False, "Is ABC-1003 broken here as well?")

    def test_switch_checkout_then_a_mention_on_a_verified_branch(self):
        self.switch_checkout_mention(True, "Is ABC-1003 broken here as well?")

    def test_switch_checkout_then_a_short_continuation(self):
        self.switch_checkout_mention(False, "Keep going.")

    def test_switch_checkout_then_a_short_continuation_on_a_verified_branch(self):
        self.switch_checkout_mention(True, "Keep going.")

    def test_a_mention_of_the_held_ticket_on_its_branch_still_counts(self):
        self.my_branch(A, "feature/ABC-1001-x")
        self.turn("s1", 9, 0, 30, "feature/ABC-1001-x", "Switch my work to ABC-1003 now: the retry change.")
        self.turn("s1", 9, 30, 30, "feature/ABC-1001-x", "Does ABC-1003 fail on a retry too?")
        self.turn("s1", 10, 0, 30, "feature/ABC-1001-x", LONG)
        self.assertEqual(self.jira_minutes(self.build()), {C: 90})

    def test_a_typed_switch_to_the_selected_ticket_reads_as_a_switch(self):
        self.turn("s0", 16, 0, 30, "main", "Let's work on ABC-1003: the retry change.", day=PREV)  # carried C
        self.turn("s1", 9, 30, 30, "feature/ABC-1001-x", "Switch my work to ABC-1003 now: the retry change.")
        self.turn("s1", 10, 0, 30, "feature/ABC-1001-x", LONG)
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {C: 60})
        self.assertIn("you switched to it", res["attribution"]["intervals"][-1]["reason"])


class CheckoutEndsTheHoldOnEveryPath(Selection):
    """attr#3: a checkout ends a pick's or switch's hold whatever the detour turn names."""

    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, []), C: ("In Development", True, []),
                   B: ("In Development", False, []), DD: ("In Development", True, [])})

    def detour(self, prompt):
        self.turn("s1", 9, 0, 30, "feature/ABC-1001-x", "Switch my work to ABC-1003 now: the retry change.")
        self.turn("s1", 9, 30, 30, "main", prompt)
        self.turn("s1", 10, 0, 60, "feature/ABC-1001-x", LONG)
        res = self.build()
        back = [r for r in res["attribution"]["intervals"] if r["from"] == "10:00"]
        self.assertEqual([(r["ticket"], r["state"]) for r in back], [(A, "allocated")], back)
        return res

    def test_a_detour_naming_a_colleagues_ticket(self):
        res = self.detour("Does ABC-1002 handle the retry the same way?")
        self.assertEqual(self.jira_minutes(res), {C: 30, A: 60})

    def test_a_detour_naming_another_ticket_of_yours_in_development(self):
        res = self.detour("Does ABC-1004 have the same bug?")
        self.assertEqual(self.jira_minutes(res), {C: 30, A: 60})

    def test_a_detour_naming_your_development_completed_ticket(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, []),
                   DD: ("Development Completed", True, [])})
        self.detour("Does ABC-1004 have the same bug?")

    def test_a_detour_naming_your_ticket_in_another_status(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, []), DD: ("In Review", True, [])})
        self.detour("Does ABC-1004 have the same bug?")

    def test_a_detour_after_a_pick(self):
        self.turn("s1", 9, 0, 30, "feature/ABC-1001-x", "Start on the cache change.")
        self.turn("s1", 9, 30, 30, "main", "Does ABC-1002 handle the retry the same way?")
        self.turn("s1", 10, 0, 60, "feature/ABC-1001-x", LONG)
        self.pick("active: 2026-11-04 09:00 ABC-1003 in %s" % REPO)
        res = self.build()
        self.assertEqual([r["ticket"] for r in res["attribution"]["intervals"] if r["from"] == "10:00"], [A])

    def test_a_named_ticket_keeps_the_selection_your_branch_made(self):
        self.turn("s0", 16, 0, 30, "main", "Let's work on ABC-1003: the retry change.", day=PREV)
        self.turn("s1", 9, 0, 60, "feature/ABC-1001-x", "Does ABC-1004 have the same bug?")
        self.turn("s1", 10, 0, 60, "main", "Run the tests on main.")
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 60})  # the 10:00 main turn: A's branch made A the selection
        self.assertEqual([(h["ticket"], h["code"]) for h in res["attribution"]["held"]], [(DD, "named")])


class WorktreesOfOneRepository(Selection):
    """attr#4: a /cg:branch link or unlink covers every worktree of the repository (a linked worktree's `.git` file
    leads to its repository through `commondir`; files only, no git call)."""

    def setUp(self):
        import tempfile
        from tests.support import rmtree
        super().setUp()
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        box = tempfile.mkdtemp(prefix="cg-repos-")
        self.addCleanup(rmtree, box)
        self.main = os.path.join(box, "shop-api").replace("\\", "/")
        self.wt = os.path.join(box, "shop-api-wt2").replace("\\", "/")
        os.makedirs(os.path.join(self.main, ".git", "worktrees", "shop-api-wt2"))
        with open(os.path.join(self.main, ".git", "worktrees", "shop-api-wt2", "commondir"), "w") as f:
            f.write("../..\n")
        os.makedirs(self.wt)
        with open(os.path.join(self.wt, ".git"), "w") as f:
            f.write("gitdir: %s/.git/worktrees/shop-api-wt2\n" % self.main)

    def directive(self, line):
        from chitragupta import common, gittrack
        from chitragupta.store import Store
        st = Store()
        ok, msg = gittrack.apply_directive(gittrack.parse_directive(line), st, common.load_config())
        st.save()
        self.assertTrue(ok, msg)

    def test_the_worktree_leads_to_its_repository(self):
        from chitragupta import common, gittrack
        cfg = common.load_config()
        self.assertEqual(gittrack.main_worktree(self.wt).replace("\\", "/"), self.main)
        self.assertIsNone(gittrack.main_worktree(self.main))  # the main worktree itself
        self.assertIsNone(gittrack.main_worktree(self.wt + "-gone"))
        self.assertEqual(gittrack.repo_keys(self.wt, cfg), ["shop-api-wt2", "shop-api"])
        self.assertEqual(gittrack.repo_keys(self.main, cfg), ["shop-api"])
        with open(os.path.join(self.wt, ".git"), "w") as f:
            f.write("gitdir: \x00broken\n")
        self.assertEqual(gittrack.repo_keys(self.wt, cfg), ["shop-api-wt2"])

    def test_linked_worktrees_share_commit_and_pr_evidence(self):
        from chitragupta import common
        branch = "feature/ABC-1004-export"
        self.my_branch(A, "feature/ABC-1001-cache")
        self.prs([{"number": 7, "created_at": iso(D, 11, 0), "branch": branch}])
        path = common.hp("data", "activity", "shop-api-0000aaaa.json")
        ledger = common.read_json(path)
        ledger["repo"]["path"] = self.main
        common.write_json(path, ledger)
        jwl = self.agent().jwl
        self.assertTrue(jwl.verified_branch(A, "feature/ABC-1001-cache", self.wt))
        self.assertTrue(jwl.verified_branch(DD, branch, self.wt))

    def test_an_unlink_covers_every_worktree(self):
        self.directive("branch-unlink: ABC-1001 shop-api feature/ABC-1001-old")
        self.turn("s1", 9, 0, 30, "feature/ABC-1001-old", "Continue the change.", repo=self.main)
        self.turn("s2", 10, 0, 30, "feature/ABC-1001-old", "Continue the change.", repo=self.wt)
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {})
        self.assertEqual([(h["minutes"], h["code"]) for h in res["attribution"]["held"]],
                         [(30, "choose"), (30, "choose")])

    def test_a_link_covers_every_worktree(self):
        self.turn("s0", 16, 0, 30, "main", "Let's work on ABC-1001: the cache change.", day=PREV, repo=self.wt)
        self.directive("branch-link: ABC-1003 shop-api misc-work")
        self.turn("s1", 10, 0, 60, "misc-work", "Implement the retry backoff for the payment call.", repo=self.wt)
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {C: 60})
        self.assertIn("your working branch", res["attribution"]["intervals"][0]["reason"])

    def test_a_decision_under_the_worktrees_own_name_still_counts(self):
        self.directive("branch-unlink: ABC-1001 shop-api-wt2 feature/ABC-1001-old")
        self.turn("s2", 10, 0, 30, "feature/ABC-1001-old", "Continue the change.", repo=self.wt)
        self.turn("s1", 11, 0, 30, "feature/ABC-1001-old", "Continue the change.", repo=self.main)
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 30})  # the worktree's unlink: that folder only
        self.directive("branch-link: ABC-1003 shop-api-wt2 feature/ABC-1001-old")
        self.directive("branch-unlink: ABC-1003 shop-api feature/ABC-1001-old")  # ruled out for the repository
        self.assertEqual(self.jira_minutes(self.build()), {A: 30})

    def test_the_link_hint_names_the_repository(self):
        self.jira({A: ("In Development", True, []),
                   DD: ("Development Completed", True, [(8, 0, "In Development", "Development Completed")])})
        self.turn("s2", 10, 0, 30, "feature/ABC-1004-export", "Prepare the pull request.", repo=self.wt)
        res = self.build()
        pend = [h for h in res["attribution"]["held"] if h["code"] == "branch_unverified"]
        self.assertIn("/cg:branch link shop-api feature/ABC-1004-export ABC-1004", pend[0]["reason"])


class AnotherRepositoryInTheSession(Selection):
    """attr#5: a turn in another repository of the same session (an added directory) checks nothing out in the
    worktree, so a pick or switch made there keeps holding."""

    def other_repo_turn(self, prompt):
        from chitragupta import common
        p = common.wl("raw", D, "s1.jsonl")
        t0 = at(D, 9, 30)
        with open(p, "a", encoding="utf-8") as f:
            for i in range(6):
                ev = {"ts": (t0 + dt.timedelta(minutes=5 * i)).isoformat(), "session_id": "s1", "branch": "main",
                      "repo_root": "C:/work/billing", "cwd": "C:/work/billing", "event": "post-tool", "payload": {}}
                if not i:
                    ev.update(event="user-prompt", payload={"prompt": prompt})
                f.write(json.dumps(ev) + "\n")

    def check(self, prompt):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.my_branch(A, "feature/ABC-1001-x")
        self.turn("s1", 9, 0, 30, "feature/ABC-1001-x", "Switch my work to ABC-1003 now: the retry change.")
        self.other_repo_turn(prompt)
        self.turn("s1", 10, 0, 60, "feature/ABC-1001-x", LONG)
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {C: 120})
        self.assertIn("you switched to it", res["attribution"]["intervals"][-1]["reason"])

    def test_a_short_continuation_in_another_repository(self):
        self.check("Look at how billing does it.")

    def test_a_long_prompt_in_another_repository(self):
        self.check(LONG)


class HoldOnTheNextWorkDay(Selection):
    """attr#6: a pick or a switch holds on its branch until that context checks out another branch, the next work
    day included; a selection carried from another branch still gives way to your own ticket's branch."""

    def test_yesterdays_switch_on_the_same_branch_holds(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.turn("s0", 16, 0, 60, "feature/ABC-1001-x", "Switch my work to ABC-1003 now: the retry change.", day=PREV)
        self.turn("s1", 9, 0, 60, "feature/ABC-1001-x", LONG)
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {C: 60})
        self.assertIn("your earlier selection", res["attribution"]["intervals"][0]["reason"])
        self.turn("s1", 10, 0, 30, "main", "Run the whole suite on main.")  # a checkout ends it
        self.turn("s1", 10, 30, 30, "feature/ABC-1001-x", LONG)
        self.assertEqual(self.jira_minutes(self.build()), {C: 90, A: 30})

    def test_yesterdays_pick_for_the_worktree_holds(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.my_branch(A, "feature/ABC-1001-x")
        self.turn("s0", 16, 0, 60, "feature/ABC-1001-x", "Continue the cache change.", day=PREV)
        self.pick("active: %s 16:00 ABC-1003 in %s" % (PREV, REPO), day=PREV)
        self.turn("s1", 9, 0, 60, "feature/ABC-1001-x", LONG)
        self.assertEqual(self.jira_minutes(self.build()), {C: 60})

    def test_third_day_replays_the_pick_only_within_the_carry_window(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.pick("active: 2026-11-02 09:00 ABC-1003 in " + REPO)
        for day in ("2026-11-02", PREV, D):
            self.turn("s1", 9, 0, 30, "feature/ABC-1001-cache", LONG, day=day)
        jwl = self.agent().jwl
        for limit, expected in ((2, C), (1, A), (0, A), (3, C)):
            jwl.cfg["jira_worklog"]["attribution"]["carry_days"] = limit
            self.assertEqual(jwl.attribution(D)["intervals"][0]["ticket"], expected)

    def test_completed_pick_stays_pending_until_its_own_pr(self):
        self.jira({A: ("In Development", True, []),
                   C: ("Development Completed", True, [(8, 0, "In Development", "Development Completed")])})
        self.pick("active: %s 09:00 ABC-1003 in %s" % (PREV, REPO))
        for day in (PREV, D):
            self.turn("s1", 9, 0, 30, "feature/ABC-1001-cache", LONG, day=day)
        self.prs([])
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {})
        self.assertEqual(self.rows(res), [("09:00", C, "pending")])
        self.assertEqual(res["attribution"]["held"][0]["code"], "pr_wait")
        self.prs([{"number": 7, "created_at": iso(D, 10, 0), "branch": "feature/ABC-1003-retry"}])
        self.assertEqual(self.draft_minutes(self.draft()), {C: 30})

    def test_a_carried_pick_without_a_branch_does_not_fall_back_to_the_only_dev_ticket(self):
        self.jira({A: ("In Development", True, []), C: ("In Review", True, [(8, 0, "In Development", "In Review")])})
        self.pick("active: %s 09:00 ABC-1003" % PREV)
        for day in (PREV, D):
            self.turn("s1", 9, 0, 30, "main", LONG, day=day)
        self.assertEqual(self.rows(self.build()), [("09:00", C, "held")])


class NoGitHostAnywhere(Selection):
    """attr#7: with no repository on a Git host, completed-ticket time is held once the day is over (no PR can be
    shown), instead of waiting for ever; a Git host without your confirmed account names the fix."""

    def ledger(self, name, status, provider, fetched_at=None):
        from chitragupta import common, profile
        return {"v": 1, "repo": {"id": "github:github.com/acme/%s" % name if provider else "", "path": "C:/work/" + name,
                                 "name": name, "key": name, "provider": provider,
                                 "instance": "github.com" if provider else ""},
                "profile_sig": profile.signature(common.load_config()),
                "prs": {"status": status, "fetched_at": fetched_at or iso("2026-11-05", 9, 0), "items": {}}}

    def test_every_repository_without_a_git_host(self):
        from chitragupta import common, worklogattr as W
        cfg = common.load_config()
        during = [self.ledger("scripts", "unavailable", "", iso(D, 18, 0))]
        st, why, _ = W.pr_proof(cfg, DD, D, leds=during)  # read before the day was over
        self.assertEqual((st, why.code), ("waiting", "pr_wait"))
        leds = [self.ledger("scripts", "unavailable", ""), self.ledger("tools", "unavailable", "")]
        st, why, _ = W.pr_proof(cfg, DD, D, leds=leds)
        self.assertEqual((st, why.code), ("missing", "pr_missing"))
        self.assertIn("none of your repositories has a Git host", why)

    def test_no_ledger_yet_still_waits(self):
        from chitragupta import common, worklogattr as W
        st, why, _ = W.pr_proof(common.load_config(), DD, D, leds=[])
        self.assertEqual((st, why.code), ("waiting", "pr_wait"))

    def test_a_git_host_without_your_account_names_the_fix(self):
        from chitragupta import common, worklogattr as W
        leds = [self.ledger("shop-api", "unconfigured", "github")]
        st, why, _ = W.pr_proof(common.load_config(), DD, D, leds=leds)
        self.assertEqual((st, why.code), ("waiting", "pr_partial"))
        self.assertIn("shop-api (unconfigured)", why)
        self.assertIn("/cg:setup", why)
        self.assertEqual(W._group_of("pending", why.code), "you")


class PickOfATicketNotInDevelopment(Selection):
    """attr#8: a pick of your ticket that isn't In Development never gives its time to your only In Development
    ticket: Development Completed follows the PR rule, another status is held on it."""

    def test_a_pick_of_your_development_completed_ticket(self):
        self.jira({A: ("In Development", True, []),
                   DD: ("Development Completed", True, [(8, 0, "In Development", "Development Completed")])})
        self.turn("s1", 9, 0, 60, "main", "Rebase and prepare the pull request.")
        text = run_log(self, "active: 2026-11-04 09:00 ABC-1004 in %s" % REPO, cwd=None)
        self.assertIn("ABC-1004 was Development Completed at 09:00, so its time counts only with a PR of yours", text)
        tick_inbox(self)
        res = self.build()
        self.assertNotIn(A, self.jira_minutes(res))
        pend = [h for h in res["attribution"]["held"] if h["ticket"] == DD]
        self.assertEqual([(h["state"], h["minutes"], h["code"]) for h in pend], [("pending", 60, "pr_wait")])
        self.prs([{"number": 7, "created_at": iso(D, 9, 50), "branch": "feature/ABC-1004-export", "target": "main"}])
        self.assertEqual(self.jira_minutes(self.build()), {DD: 60})

    def test_a_picked_ticket_moved_to_another_status_is_held_on_it(self):
        self.jira({A: ("In Development", True, []), C: ("In Review", True, [(10, 0, "In Development", "In Review")])})
        self.turn("s1", 9, 0, 60, "main", "Start the retry change.")
        self.turn("s1", 10, 0, 60, "main", LONG)
        self.pick("active: 2026-11-04 09:00 ABC-1003 in %s" % REPO)
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {C: 60})
        held = [h for h in res["attribution"]["held"] if h["ticket"] == C]
        self.assertEqual([(h["state"], h["minutes"], h["code"]) for h in held], [("held", 60, "status_other")])
        self.assertIn("ABC-1003 was In Review", held[0]["reason"])


if __name__ == "__main__":
    unittest.main()
