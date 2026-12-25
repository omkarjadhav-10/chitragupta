"""A03: ticket choices in event order. A checkout, a switch in your own words and an `active:` pick take effect once, at
their time, also inside a running turn and also when the turn that made them measured no work.

Synthetic data only (ABC-…, acme.test). `Timeline` is the reusable fixture: hook-shaped events (a checkout's prompt row
still has the old branch, its tool row the new one), and the interval and control rows they give.
"""
import datetime as dt
import json
import os
import random
import unittest

from tests.test_worklog_attribution import A, B, C, D, DD, REPO, WT2, at, iso
from tests.test_worklog_selection import LONG, PREV, Selection

BRANCH = "feature/ABC-1001-cache"  # your branch of A
C_BRANCH = "feature/ABC-1003-retry"
IN_REPO = " in " + REPO
SWITCH_A = "Switch my work to ABC-1001 now: the cache change."
SWITCH_C = "Switch my work to ABC-1003 now: the retry change."


class Timeline(Selection):
    """Both A and C are yours and In Development; A's branch is verified as yours."""

    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.my_branch(A, BRANCH)

    # ------------------------------------------------------------------ fixtures
    def events(self, sid, rows, repo=REPO, day=D, source="hook", raw_day=None):
        """Raw rows as the hook writes them: [(hh, mm, ss, event, branch, prompt | command | None)]."""
        from chitragupta import common
        p = common.wl("raw", raw_day or day, sid + ".jsonl")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            for hh, mm, ss, event, branch, text in rows:
                payload = {"prompt": text} if event == "user-prompt" else \
                    {"tool": "Bash", "input": {"command": text}} if event == "post-tool" else {}
                ts = (at(day, hh, mm) + dt.timedelta(seconds=ss)).isoformat()
                f.write(json.dumps({"ts": ts, "event": event, "session_id": sid, "source": source, "branch": branch,
                                    "repo_root": repo, "cwd": repo, "payload": payload}) + "\n")

    def checkout(self, sid, hh, mm, old, new, command=None, prompt=None, repo=REPO, day=D):
        """A turn that only checked a branch out: the prompt sees `old`, the tool event after it `new`."""
        command = command or "git switch " + new
        self.events(sid, [(hh, mm, 0, "user-prompt", old, prompt or "run it"), (hh, mm, 20, "post-tool", new, command),
                          (hh, mm, 30, "stop", new, None)], repo=repo, day=day)

    def recovered(self, sid, day=D, seconds=30):
        """The session's hook rows again, as the transcript recovery writes them after a restart."""
        from chitragupta import common
        p = common.wl("raw", day, sid + ".jsonl")
        with open(p, encoding="utf-8") as f:
            rows = [json.loads(x) for x in f if x.strip()]
        with open(p, "a", encoding="utf-8") as f:
            for r in rows:
                ts = dt.datetime.fromisoformat(r["ts"]) + dt.timedelta(seconds=seconds)
                f.write(json.dumps(dict(r, source="transcript", ts=ts.isoformat())) + "\n")

    def forget_day(self):
        from chitragupta import common
        folder = common.wl("raw", D)
        for fn in os.listdir(folder) if os.path.isdir(folder) else []:
            os.remove(os.path.join(folder, fn))
        common.write_json(common.hp("data", "calendar.json"), {})

    # ------------------------------------------------------------------ what came out
    def minutes(self):
        """The entry minutes: the same from the message, the preview and the draft, and from a second build."""
        from chitragupta import jiraworklog
        first, again = self.build(), self.build()
        got = self.jira_minutes(first)
        self.assertEqual(self.jira_minutes(again), got)
        self.assertEqual(self.rows(again), self.rows(first))
        pv = jiraworklog.preview(D)
        self.assertEqual({e["ticket"]: e["minutes"] for e in pv["entries"]}, got)
        d1, d2 = self.draft(), self.draft()
        self.assertEqual((self.draft_minutes(d1), d1["hash"]), (got, d2["hash"]))
        return got

    def controls(self, day=D):
        """[(HH:MM:SS, kind, from, branch, ticket)] of a day."""
        return [(c["at"].strftime("%H:%M:%S"), c["kind"], c["from"], c["branch"], c["ticket"])
                for c in self.agent().jwl.controls(day)]

    def moves(self, day=D):
        return [c for c in self.controls(day) if c[1] == "branch" and c[2]]


# =============================================================================== A03-AC01: a correction inside a turn

class CorrectionInsideATurn(Timeline):
    """R07: a switch is consumed once, at its prompt; a later part of the same turn never replays it."""

    def switch_then_pick(self):
        self.turn("s1", 10, 0, 60, "main", SWITCH_A)
        self.pick("active: 10:30 " + C + IN_REPO)

    def test_a_pick_at_half_past_splits_the_hour(self):
        self.switch_then_pick()
        self.assertEqual(self.minutes(), {A: 30, C: 30})
        self.assertEqual(self.rows(self.build()), [("10:00", A, "allocated"), ("10:30", C, "allocated")])

    def test_the_same_on_your_own_tickets_branch(self):
        self.turn("s1", 10, 0, 60, BRANCH, SWITCH_A)
        self.pick("active: 10:30 " + C + IN_REPO)
        self.assertEqual(self.minutes(), {A: 30, C: 30})

    def test_the_words_stay_on_the_later_part_as_evidence(self):
        self.switch_then_pick()
        rows = self.agent().jwl.attribution(D)["intervals"]
        self.assertEqual([(r["explicit"], r["intent"], r["ticket"]) for r in rows],
                         [(A, "switch", A), (A, "switch", C)])

    def test_a_later_status_change_re_evaluates_only_the_later_part(self):
        self.switch_then_pick()
        self.jira({A: ("In Review", True, [(10, 45, "In Development", "In Review")]), C: ("In Development", True, [])})
        self.assertEqual(self.minutes(), {A: 30, C: 30})  # not the selected ticket any more
        self.jira({A: ("In Development", True, []), C: ("In Review", True, [(10, 45, "In Development", "In Review")])})
        self.assertEqual(self.minutes(), {A: 30, C: 15})
        self.assertEqual(self.rows(self.build()), [("10:00", A, "allocated"), ("10:30", C, "allocated"),
                                                   ("10:45", C, "held")])

    def test_an_ordinary_turn_still_splits(self):
        self.turn("s1", 10, 0, 60, BRANCH, LONG)
        self.pick("active: 10:30 " + C + IN_REPO)
        self.assertEqual(self.minutes(), {A: 30, C: 30})

    def test_a_pause_inside_the_turn_does_not_replay_it_either(self):
        self.events("s1", [(10, 0, 0, "user-prompt", "main", SWITCH_A)] +
                    [(10, 5 * k, 0, "post-tool", "main", "npm test") for k in range(1, 6)] +
                    [(11, 5 * k, 0, "post-tool", "main", "npm test") for k in range(5)])
        self.pick("active: 10:40 " + C + IN_REPO)
        self.assertEqual(self.minutes(), {A: 30, C: 25})

    def test_a_pick_overrides_a_ticket_named_earlier_in_the_turn(self):
        self.turn("s1", 9, 0, 60, BRANCH, LONG)
        self.turn("s1", 10, 0, 60, BRANCH, "Does ABC-1003 have the same bug?")  # waits for you
        self.pick("active: 10:30 " + A + IN_REPO)
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 90})
        self.assertEqual([(h["ticket"], h["minutes"]) for h in res["attribution"]["held"]], [(C, 30)])

    def test_a_switch_typed_after_the_pick_wins(self):
        self.pick("active: 10:00 " + C + IN_REPO)
        self.turn("s1", 10, 0, 30, "main", LONG)
        self.turn("s1", 10, 30, 30, "main", SWITCH_A)
        self.assertEqual(self.minutes(), {A: 30, C: 30})

    def test_without_a_correction_a_status_cut_keeps_the_switch(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, []),
                   DD: ("In Review", True, [(10, 20, "To Do", "In Review")])})
        self.turn("s1", 10, 0, 60, BRANCH, SWITCH_C)
        self.assertEqual(self.minutes(), {C: 60})


# =============================================================================== A03-AC02 and AC03: a checkout ends a hold

class CheckoutWithoutWork(Timeline):
    """R08: the checkout itself ends the hold, whether or not anything was measured on the detour."""

    def around(self, detour=None):
        self.pick("active: 09:00 " + C + IN_REPO)
        self.turn("s1", 9, 0, 30, BRANCH, LONG)
        if detour:
            detour()
        self.turn("s1", 11, 0, 30, BRANCH, LONG)

    def there_and_back(self):
        self.checkout("s1", 10, 0, BRANCH, "main")
        self.checkout("s1", 10, 30, "main", BRANCH)

    def test_main_and_back_without_work(self):
        self.around(self.there_and_back)
        self.assertEqual(self.minutes(), {C: 30, A: 30})
        self.assertEqual(self.rows(self.build()), [("09:00", C, "allocated"), ("11:00", A, "allocated")])
        self.assertEqual(self.moves(), [("10:00:20", "branch", BRANCH, "main", None),
                                        ("10:30:20", "branch", "main", BRANCH, None)])

    def test_the_same_after_a_switch_in_your_own_words(self):
        self.turn("s1", 9, 0, 30, BRANCH, SWITCH_C)
        self.there_and_back()
        self.turn("s1", 11, 0, 30, BRANCH, LONG)
        self.assertEqual(self.minutes(), {C: 30, A: 30})

    def test_both_checkouts_in_one_turn(self):
        self.around(lambda: self.events("s1", [
            (10, 0, 0, "user-prompt", BRANCH, "run it"), (10, 0, 20, "post-tool", "main", "git switch main"),
            (10, 0, 40, "post-tool", BRANCH, "git switch -")]))
        self.assertEqual(self.minutes(), {C: 30, A: 30})

    def test_listing_fetching_and_status_keep_the_choice(self):
        def detour():
            for k, cmd in enumerate(("git branch --list", "git status", "git fetch origin", "git stash list")):
                self.checkout("s1", 10, k, BRANCH, BRANCH, command=cmd)
        self.around(detour)
        self.assertEqual(self.minutes(), {C: 60})
        self.assertEqual(self.moves(), [])

    def test_a_failed_switch_keeps_the_choice(self):
        self.around(lambda: self.checkout("s1", 10, 0, BRANCH, BRANCH, command="git switch main"))
        self.assertEqual(self.minutes(), {C: 60})
        self.assertEqual(self.moves(), [])

    def test_an_unknown_branch_is_not_a_checkout(self):
        def detour():
            self.checkout("s1", 10, 0, None, None, command="git switch main")
            self.checkout("s1", 10, 5, "", "", command="git switch main")
        self.around(detour)
        self.assertEqual(self.minutes(), {C: 60})
        self.assertEqual(self.moves(), [])

    def test_ten_minutes_of_work_on_the_detour(self):
        def detour():
            self.checkout("s1", 10, 0, BRANCH, "main")
            self.turn("s1", 10, 10, 10, "main", LONG)
            self.checkout("s1", 10, 30, "main", BRANCH)
        self.around(detour)
        self.assertEqual(self.minutes(), {C: 40, A: 30})

    def test_a_checkout_in_another_worktree_or_repository_ends_nothing(self):
        def detour():
            self.checkout("s2", 10, 0, BRANCH, "main", repo=WT2)
            self.checkout("s1", 10, 10, BRANCH, "main", repo="C:/work/billing")
        self.around(detour)
        self.assertEqual(self.minutes(), {C: 60})

    def test_a_checkout_in_another_session_of_the_worktree_ends_it(self):
        def detour():
            self.checkout("s2", 10, 0, BRANCH, "main")
            self.checkout("s2", 10, 30, "main", BRANCH)
        self.around(detour)
        self.assertEqual(self.minutes(), {C: 30, A: 30})

    def test_a_pick_after_the_return_holds_again(self):
        self.around(self.there_and_back)
        self.pick("active: 10:45 " + C + IN_REPO)
        self.assertEqual(self.minutes(), {C: 60})

    def test_a_switch_whose_turn_only_checked_a_branch_out(self):
        self.turn("s1", 9, 0, 30, BRANCH, LONG)
        self.checkout("s1", 10, 0, BRANCH, "fix/retry", prompt=SWITCH_C)
        self.turn("s1", 10, 5, 30, "fix/retry", LONG)
        self.assertEqual(self.minutes(), {A: 30, C: 30})

    def test_a_branch_name_in_a_checkout_prompt_selects_nothing(self):
        self.jira({A: ("In Development", True, []), B: ("In Development", True, []), C: ("In Development", True, [])})
        self.around(lambda: self.checkout("s1", 10, 0, BRANCH, BRANCH, command="git status",
                                          prompt="run git checkout feature/ABC-1002-rules"))
        self.assertEqual(self.minutes(), {C: 60})


class CheckoutInsideATurn(Timeline):
    """The part of a measured turn after a checkout is decided on the new branch."""

    def test_the_branch_changes_during_the_turn(self):
        self.events("s1", [(10, 0, 0, "user-prompt", BRANCH, LONG), (10, 10, 0, "post-tool", BRANCH, "npm test"),
                           (10, 20, 0, "post-tool", C_BRANCH, "git switch " + C_BRANCH)] +
                    [(10, 25 + 5 * k, 0, "post-tool", C_BRANCH, "npm test") for k in range(7)])
        self.assertEqual(self.minutes(), {A: 20, C: 40})
        self.assertEqual([(r["from"], r["branch"], r["ticket"]) for r in self.build()["attribution"]["intervals"]],
                         [("10:00", BRANCH, A), ("10:20", C_BRANCH, C)])

    def test_a_checkout_as_the_last_step_moves_nothing(self):
        self.events("s1", [(10, 0, 0, "user-prompt", BRANCH, LONG), (10, 15, 0, "post-tool", BRANCH, "npm test"),
                           (10, 24, 0, "post-tool", C_BRANCH, "git switch " + C_BRANCH),
                           (10, 25, 0, "stop", C_BRANCH, None)])
        self.assertEqual(self.minutes(), {A: 30})  # reading the answer is still this turn's time

    def test_a_switch_and_its_checkout_in_one_turn(self):
        self.events("s1", [(10, 0, 0, "user-prompt", BRANCH, SWITCH_C)] +
                    [(10, 5 * k, 0, "post-tool", "fix/retry", "npm test") for k in range(1, 12)])
        self.assertEqual(self.minutes(), {C: 60})

    def test_your_own_branch_decides_after_a_checkout_in_the_switch_turn(self):
        self.events("s1", [(10, 0, 0, "user-prompt", "main", SWITCH_C)] +
                    [(10, 5 * k, 0, "post-tool", "main", "npm test") for k in range(1, 6)] +
                    [(10, 30 + 5 * k, 0, "post-tool", BRANCH, "npm test") for k in range(6)])
        self.assertEqual(self.minutes(), {C: 30, A: 30})


class NextDay(Timeline):
    """A hold is carried within carry_days; a checkout after yesterday's last work ends it just the same."""

    def yesterday(self, back):
        self.pick("active: %s 16:00 ABC-1003%s" % (PREV, IN_REPO), day=PREV)
        self.turn("s1", 16, 0, 30, BRANCH, LONG, day=PREV)
        if back:
            self.checkout("s1", 17, 0, BRANCH, "main", day=PREV)
            self.checkout("s1", 17, 5, "main", BRANCH, day=PREV)

    def today(self, carry=3):
        self.turn("s2", 9, 0, 30, BRANCH, LONG)
        jwl = self.agent().jwl
        jwl.cfg["jira_worklog"]["attribution"]["carry_days"] = carry
        return jwl.attribution(D)["intervals"][0]["ticket"]

    def test_the_hold_is_carried(self):
        self.yesterday(back=False)
        self.assertEqual(self.today(), C)

    def test_it_expires_with_carry_days(self):
        self.yesterday(back=False)
        self.assertEqual(self.today(carry=0), A)

    def test_a_checkout_after_the_last_work_ended_it(self):
        self.yesterday(back=True)
        self.assertEqual(self.today(), A)

    def test_a_checkout_this_morning_ended_it(self):
        self.yesterday(back=False)
        self.checkout("s2", 8, 0, BRANCH, "main")
        self.checkout("s2", 8, 5, "main", BRANCH)
        self.assertEqual(self.today(), A)

    def test_a_day_with_only_a_checkout_ended_it(self):
        first = "2026-11-02"
        self.pick("active: %s 16:00 ABC-1003%s" % (first, IN_REPO), day=first)
        self.turn("s1", 16, 0, 30, BRANCH, LONG, day=first)
        self.checkout("s1", 10, 0, BRANCH, "main", day=PREV)
        self.checkout("s1", 10, 5, "main", BRANCH, day=PREV)
        self.assertEqual(self.today(), A)

    def test_a_pick_after_yesterdays_last_work_is_carried(self):
        self.turn("s1", 16, 0, 30, BRANCH, LONG, day=PREV)
        self.pick("active: %s 18:00 ABC-1003%s" % (PREV, IN_REPO), day=PREV)
        self.assertEqual(self.today(), C)


# =============================================================================== A03-AC04: stable results

class StableOrder(Timeline):
    def test_recovered_copies_do_not_switch_again(self):
        self.turn("s1", 10, 0, 60, "main", SWITCH_A)
        self.pick("active: 10:30 " + C + IN_REPO)
        self.recovered("s1")
        self.assertEqual(self.minutes(), {A: 30, C: 30})

    def test_a_transcript_recovered_twice_counts_once(self):
        from chitragupta import common
        self.turn("s1", 10, 0, 60, "main", SWITCH_A)
        self.pick("active: 10:30 " + C + IN_REPO)
        p = common.wl("raw", D, "s1.jsonl")
        with open(p, encoding="utf-8") as f:
            rows = [json.dumps(dict(json.loads(x), source="transcript")) for x in f if x.strip()]
        with open(p, "w", encoding="utf-8") as f:  # only the transcript, read twice
            f.write("\n".join(rows + rows) + "\n")
        self.assertEqual(self.minutes(), {A: 30, C: 30})
        self.assertEqual(len(self.agent().jwl.intervals(D)), 1)

    def test_a_recovered_checkout_is_one_checkout(self):
        self.pick("active: 09:00 " + C + IN_REPO)
        self.turn("s1", 9, 0, 30, BRANCH, LONG)
        self.checkout("s1", 10, 0, BRANCH, "main")
        self.checkout("s1", 10, 30, "main", BRANCH)
        self.pick("active: 10:31 " + C + IN_REPO)  # after the return: a replayed checkout would end it
        self.turn("s1", 11, 0, 30, BRANCH, LONG)
        self.recovered("s1", seconds=45)
        self.assertEqual(self.minutes(), {C: 60})
        self.assertEqual(len(self.moves()), 2)

    def test_a_transcript_row_beside_hook_rows_is_no_branch_evidence(self):
        self.pick("active: 09:00 " + C + IN_REPO)
        self.turn("s1", 9, 0, 60, BRANCH, LONG)
        self.events("s1", [(9, 30, 5, "stop", "main", None)], source="transcript")  # its branch lags the hook's
        self.events("s1", [(9, 40, 5, "stop", "HEAD", None)], source="transcript")  # a rebase, as transcripts say it
        self.assertEqual(self.moves(), [])
        self.assertEqual(self.minutes(), {C: 60})

    def test_two_worktrees_are_independent(self):
        self.pick("active: 09:00 " + C + IN_REPO)
        self.turn("s1", 9, 0, 30, BRANCH, LONG)
        self.turn("s2", 9, 30, 30, "main", SWITCH_A, repo=WT2)
        self.pick("active: 10:00 " + C + " in " + WT2)
        self.turn("s2", 10, 0, 30, "main", LONG, repo=WT2)
        self.turn("s1", 10, 30, 30, BRANCH, LONG)
        self.assertEqual(self.minutes(), {C: 90, A: 30})

    def test_a_switch_reaches_the_other_session_at_its_time(self):
        """The same split with or without an unrelated status change that happens to cut the running turn."""
        self.turn("s1", 10, 0, 60, "main", LONG)
        self.pick("active: 10:00 " + A + IN_REPO)
        self.turn("s2", 10, 30, 30, "main", SWITCH_C)
        self.assertEqual(self.minutes(), {A: 30, C: 30})
        self.jira({A: ("In Development", True, []), C: ("In Development", True, []),
                   DD: ("In Review", True, [(10, 45, "To Do", "In Review")])})
        self.assertEqual(self.minutes(), {A: 30, C: 30})

    def test_two_sessions_that_each_said_their_ticket_keep_it(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, []),
                   DD: ("In Review", True, [(10, 45, "To Do", "In Review")])})
        self.turn("s1", 10, 0, 60, "main", SWITCH_A)
        self.turn("s2", 10, 30, 30, "main", SWITCH_C)
        self.turn("s1", 11, 0, 30, "main", LONG)  # the worktree's latest choice: s1's part from 10:45 made none
        self.assertEqual(self.minutes(), {A: 45, C: 45})

    def test_a_detached_head(self):
        self.pick("active: 09:00 " + C + IN_REPO)
        self.turn("s1", 9, 0, 30, BRANCH, LONG)
        self.checkout("s1", 10, 0, BRANCH, "detached@1a2b3c4d", command="git checkout 1a2b3c4d")
        self.turn("s1", 10, 5, 25, "detached@1a2b3c4d", LONG)
        self.checkout("s1", 10, 35, "detached@1a2b3c4d", BRANCH)
        self.turn("s1", 11, 0, 30, BRANCH, LONG)
        self.assertEqual(self.minutes(), {C: 55, A: 30})

    def test_a_comparison_never_selects(self):
        self.pick("active: 09:00 " + C + IN_REPO)
        self.turn("s1", 9, 0, 30, BRANCH, LONG)
        self.turn("s1", 9, 30, 30, BRANCH, "Compare ABC-1001 with ABC-1003.")
        self.turn("s1", 10, 0, 30, BRANCH, LONG)
        self.assertEqual(self.minutes(), {C: 90})

    def test_a_pick_after_midnight(self):
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])},
                  read_at=iso("2026-11-05", 6, 0))
        self.clock("2026-11-05", 6, 30)  # still D's work day (day_starts_at 07:00)
        self.turn("s1", 23, 45, 60, "main", SWITCH_A)
        self.pick("active: 00:15 " + C + IN_REPO)
        self.assertEqual(self.minutes(), {A: 30, C: 30})

    def test_a_turn_that_crossed_the_day_boundary_does_not_switch_again(self):
        """The switch was typed before day_starts_at (07:00) and corrected there, on the work day before."""
        self.events("s1", [(6, 0, 0, "user-prompt", "main", SWITCH_A)] +
                    [(6, 5 * k, 0, "post-tool", "main", "npm test") for k in range(1, 12)], raw_day=PREV)
        self.pick("active: %s 06:30 ABC-1003%s" % (PREV, IN_REPO), day=PREV)
        self.events("s1", [(7, 5 * k, 0, "post-tool", "main", "npm test") for k in range(6)])
        self.assertEqual(self.minutes(), {C: 30})


class EqualTimes(Timeline):
    """At one instant: the checkout, then the prompt, then a pick for every folder, then a pick for this one."""

    def test_the_scoped_pick_wins_over_the_other_pick_in_either_order(self):
        lines = ["active: 10:00 " + A, "active: 10:00 " + C + IN_REPO]
        for order in (lines, lines[::-1]):
            with self.subTest(order):
                self.forget_day()
                self.turn("s1", 10, 0, 30, "main", LONG)
                for line in order:
                    self.pick(line)
                self.assertEqual(self.minutes(), {C: 30})

    def test_a_pick_at_the_moment_of_a_switch_wins(self):
        self.turn("s1", 10, 0, 30, "main", SWITCH_A)
        self.pick("active: 10:00 " + C + IN_REPO)
        self.assertEqual(self.minutes(), {C: 30})

    def test_a_checkout_at_the_moment_of_a_pick_comes_first(self):
        self.turn("s1", 9, 0, 30, "main", LONG)
        self.events("s1", [(10, 0, 0, "user-prompt", BRANCH, "run it"), (10, 0, 5, "post-tool", BRANCH, "git status")])
        self.pick("active: 10:00 " + C + IN_REPO)
        self.turn("s1", 10, 5, 30, BRANCH, LONG)
        res = self.build()
        self.assertEqual([r["ticket"] for r in res["attribution"]["intervals"] if r["from"] >= "10:00"], [C])

    def test_a_prompt_choice_does_not_depend_on_the_session_name(self):
        for plain, typed in (("s1", "s2"), ("s9", "s8")):
            with self.subTest(plain=plain):
                self.forget_day()
                self.turn(plain, 10, 0, 30, "main", LONG)
                self.turn(typed, 10, 0, 30, "main", SWITCH_C)
                self.assertEqual(self.minutes(), {C: 30})

    def test_two_different_picks_at_one_time_ask(self):
        self.turn("s1", 10, 0, 60, BRANCH, LONG)
        self.pick("active: 10:30 " + C + IN_REPO)
        self.pick("active: 10:30 " + A + IN_REPO)
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 30})
        held = res["attribution"]["held"]
        self.assertEqual([(h["state"], h["minutes"], h["code"], h["group"]) for h in held],
                         [("pending", 30, "choose", "you")])
        self.assertIn("two picks at 10:30", held[0]["reason"])
        self.assertIn("`active: 2026-11-04 10:31 ABC-1003 in %s`" % REPO, held[0]["hint"])
        self.pick("active: 2026-11-04 10:31 ABC-1003" + IN_REPO)  # as the hint gives it
        self.assertEqual(self.minutes(), {A: 30, C: 29})

    def test_the_question_is_settled_in_full_when_work_began_later(self):
        self.turn("s1", 10, 0, 60, "main", LONG)
        self.pick("active: 09:00 " + C + IN_REPO)
        self.pick("active: 09:00 " + A + IN_REPO)
        self.assertIn("`active: 2026-11-04 10:00 ABC-1003", self.build()["attribution"]["held"][0]["hint"])
        self.pick("active: 10:00 " + C + IN_REPO)
        self.assertEqual(self.minutes(), {C: 60})

    def test_a_pick_that_cannot_count_is_no_contradiction(self):
        self.jira({A: ("In Development", True, []), B: ("In Development", False, []), C: ("In Development", True, [])})
        self.turn("s1", 10, 0, 30, "main", LONG)
        self.pick("active: 10:00 " + C + IN_REPO)
        self.pick("active: 10:00 " + B + IN_REPO)  # a colleague's ticket, a typo
        self.assertEqual(self.minutes(), {C: 30})

    def test_your_own_branch_still_decides_over_two_picks_for_every_folder(self):
        self.turn("s1", 10, 0, 30, BRANCH, LONG)
        self.pick("active: 10:00 " + C)
        self.pick("active: 10:00 " + A)
        self.assertEqual(self.minutes(), {A: 30})


# =============================================================================== A03-AC05: every minute accounted for

class Conservation(Timeline):
    """Allocated, pending and held shares add up to the measured time; navigation adds none."""

    def test_navigation_adds_no_minutes(self):
        self.checkout("s1", 10, 0, BRANCH, "main")
        self.checkout("s1", 10, 30, "main", BRANCH, prompt=SWITCH_C)
        jwl = self.agent().jwl
        self.assertEqual((jwl.intervals(D), jwl.points(D)), ([], []))
        res = jwl.attribution(D)
        self.assertEqual((res["intervals"], res["blocks"], res["held"]), ([], [], []))

    PROMPTS = (LONG, SWITCH_A, SWITCH_C, "Does ABC-1003 have the same bug?", "Compare ABC-1001 with ABC-1003.",
               "Keep going.", "Does ABC-1002 do the same?")
    BRANCHES = (BRANCH, C_BRANCH, "main", "detached@1a2b3c4d", "feature/ABC-1002-rules")

    def random_day(self, rnd):
        self.forget_day()
        for sid, repo in (("s1", REPO), ("s2", REPO), ("s3", WT2)):
            minute, branch = 9 * 60 + rnd.randrange(30), BRANCH
            while minute < 15 * 60:
                rows = [(minute, "user-prompt", branch, rnd.choice(self.PROMPTS))]
                for _ in range(rnd.randrange(1, 9)):
                    minute += rnd.choice((1, 3, 7, 22))
                    command = "npm test"
                    if rnd.random() < .3:
                        branch = rnd.choice(self.BRANCHES)
                        command = "git switch " + branch
                    rows.append((minute, "post-tool", branch, command))
                self.events(sid, [(m // 60, m % 60, rnd.randrange(60) if e == "post-tool" else 0, e, b, x)
                                  for m, e, b, x in rows], repo=repo)
                minute += rnd.randrange(2, 40)
        for _ in range(4):
            self.pick("active: %02d:%02d %s%s" % (rnd.randrange(9, 15), rnd.randrange(60), rnd.choice((A, C)),
                                                  rnd.choice(("", IN_REPO, " in " + WT2))))

    def test_random_days_add_up(self):
        from chitragupta import timesheet as T
        rnd = random.Random(1001)
        self.jira({A: ("In Development", True, []), B: ("In Development", False, []),
                   C: ("In Review", True, [(12, 7, "In Development", "In Review")])}, read_at=iso(D, 14, 0))
        states = set()
        for case in range(12):
            with self.subTest(case):
                self.random_day(rnd)
                jwl = self.agent().jwl
                res = jwl.attribution(D)
                measured = sum(T.union_minutes([(i["start"], i["end"], "x") for i in jwl.intervals(D)]).values())
                shares = T.union_minutes([(r["start"], r["end"], r["ticket"] if r["state"] == "allocated" else
                                           "~" + r["id"]) for r in res["intervals"]])
                kept = sum(m for k, m in shares.items() if k.startswith("~"))
                self.assertAlmostEqual(sum(b["minutes"] for b in res["blocks"]) + kept, measured, places=6)
                states |= {r["state"] for r in res["intervals"]}
                rows = sorted(res["intervals"], key=lambda r: (r["id"].split("#")[0], r["start"]))
                for x, y in zip(rows, rows[1:]):  # half-open parts: no gap and no overlap inside one interval
                    if x["id"].split("#")[0] == y["id"].split("#")[0]:
                        self.assertEqual(x["end"], y["start"])
                again = self.agent().jwl.attribution(D)["intervals"]
                self.assertEqual([(r["id"], r["ticket"], r["state"]) for r in again],
                                 [(r["id"], r["ticket"], r["state"]) for r in res["intervals"]])
        self.assertEqual(states, {"allocated", "pending", "held"})

    def test_a_manual_window_still_takes_only_its_share(self):
        self.turn("s1", 10, 0, 60, "main", SWITCH_A)
        self.pick("active: 10:30 " + C + IN_REPO)
        self.pick("time: 2026-11-04 10:30 15m ABC-1004 Reviewed the plan")
        self.assertEqual(self.jira_minutes(self.build()), {A: 30, C: 15, DD: 15})

    def test_an_observed_ticket_stays_knowledge_only(self):
        self.jira({A: ("In Development", True, []), B: ("In Development", False, []), C: ("In Development", True, [])})
        self.pick("active: 09:00 " + C + IN_REPO)
        self.turn("s1", 9, 0, 30, BRANCH, LONG)
        self.checkout("s1", 9, 40, BRANCH, "feature/ABC-1002-rules")
        self.turn("s1", 9, 45, 30, "feature/ABC-1002-rules", LONG)
        rows = self.agent().jwl.attribution(D)["intervals"]
        self.assertEqual([(r["observed"], r["ticket"]) for r in rows], [(A, C), (B, C)])
        self.assertIn(B, self.agent().jwl.attribution_tickets(D))
        self.assertEqual(self.minutes(), {C: 60})


# =============================================================================== the row shapes (contract C3)

class RowShapes(Timeline):
    """The dedicated fixture for the control and interval rows A07, A08 and A11 read."""

    def day(self):
        self.turn("s1", 10, 0, 30, BRANCH, SWITCH_C)
        self.checkout("s1", 10, 40, BRANCH, "main", prompt="Switch my work to ABC-1001 now.")

    def test_controls(self):
        from chitragupta import common
        self.day()
        got = self.agent().jwl.controls(D)
        ctx = common.norm_path(REPO)
        self.assertEqual(self.controls(), [("10:00:00", "branch", None, BRANCH, None),
                                           ("10:00:00", "prompt", None, BRANCH, C),
                                           ("10:40:00", "prompt", None, BRANCH, A),
                                           ("10:40:20", "branch", BRANCH, "main", None)])
        self.assertEqual({tuple(sorted(c)) for c in got}, {(
            "at", "branch", "ctx", "from", "id", "intent", "kind", "measured", "repo", "seq", "session", "source",
            "ticket")})
        self.assertEqual([(c["ctx"], c["session"], c["seq"], c["source"], c["measured"]) for c in got],
                         [(ctx, "s1", 0, None, True), (ctx, "s1", 0, None, True), (ctx, "s1", 6, "hook", False),
                          (ctx, "s1", 7, "hook", False)])
        self.assertEqual(len({c["id"] for c in got}), 4)

    def test_intervals_keep_their_fields_and_name_their_turn(self):
        self.day()
        iv = self.agent().jwl.intervals(D)
        self.assertEqual(len(iv), 1)
        self.assertEqual((iv[0]["start"], iv[0]["end"], iv[0]["asked"], iv[0]["worked"]),
                         (at(D, 10, 0), at(D, 10, 30), at(D, 10, 0), at(D, 10, 25)))
        for k in ("id", "kind", "observed", "explicit", "ctx", "session", "branch", "repo", "intent", "refs", "turn"):
            self.assertIn(k, iv[0])

    def test_callers_get_copies(self):
        self.day()
        jwl = self.agent().jwl
        jwl.controls(D)[0]["branch"] = "changed"
        self.assertEqual(jwl.controls(D)[0]["branch"], BRANCH)

    def test_the_signature_moves_with_work_and_choices_only(self):
        from chitragupta import worktimeline as L

        def sig():
            jwl = self.agent().jwl
            return L.signature(jwl.intervals(D), jwl.controls(D))
        self.day()
        first = sig()
        self.assertEqual(sig(), first)
        self.checkout("s1", 11, 0, "main", "main", command="git status")
        self.assertEqual(sig(), first)  # a listing is no activity
        self.recovered("s1")
        self.assertEqual(sig(), first)
        self.checkout("s1", 11, 5, "main", BRANCH)
        moved = sig()
        self.assertNotEqual(moved, first)
        self.turn("s1", 12, 0, 10, BRANCH, LONG)
        self.assertNotEqual(sig(), moved)


if __name__ == "__main__":
    unittest.main()
