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

    def test_a_pick_without_a_folder_holds_too(self):
        self.turn("s1", 10, 0, 40, "feature/ABC-1001-cache", "Continue the order export work.")
        self.turn("s1", 10, 40, 50, "feature/ABC-1001-cache", LONG)
        self.pick("active: 10:40 ABC-1003")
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

    def test_your_ticket_still_in_to_do_is_held_on_it(self):
        self.jira({A: ("To Do", True, []), C: ("In Development", True, [])})
        self.turn("s0", 16, 0, 30, "main", "Let's work on ABC-1003: the retry change.", day=PREV)
        self.turn("s1", 9, 0, 60, "feature/ABC-1001-x", "Start the cache expiry change for the order list.")
        res = self.build()
        self.assertNotIn(C, self.jira_minutes(res))
        held = [h for h in res["attribution"]["held"] if h.get("ticket") == A]
        self.assertEqual([(h["state"], h["minutes"]) for h in held], [("held", 60)])
        self.assertIn("ABC-1001 was To Do", held[0]["reason"])
        self.assertIn("`time: 2026-11-04 09:00 1h <KEY> <what you did>`", held[0]["reason"])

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
        from chitragupta import common
        rec = common.read_json(common.hp("data", "jira", "_worklog", "tickets.json"))
        rec["issues"][key].update(fields)
        common.write_json(common.hp("data", "jira", "_worklog", "tickets.json"), rec)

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


if __name__ == "__main__":
    unittest.main()
