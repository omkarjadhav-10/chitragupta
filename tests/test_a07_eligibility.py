"""A07: one eligibility rule after the ticket is chosen (chitragupta/worklogpolicy.py, worklogattr.Resolver._eligible).

The strict pull request rule (authored_same_workday) from captured events to the stubbed Jira post, the Jira evidence and
PR mapping it stands on, the review it is part of, the two choices of the setting and how an upgrade treats them.
Synthetic data only (ABC-…, acme.test): a fake Jira, ledgers as files, a fake gh; nothing reaches a host, Slack or a model.
"""
import datetime as dt
import json
import os
import unittest
from unittest import mock

from tests import test_a02_jira_evidence as a02
from tests import test_a04_pull_requests as a04
from tests.support import Isolated, rd
from tests.test_setup import SetupCase, wr
from tests.test_worklog_attribution import A, B, C, D, DD, GH_ME, ME, REPO, at, iso
from tests.test_worklog_pipeline import Pipeline

STRICT, COMPAT = "authored_same_workday", "completed_only"
DEV, DONE = "In Development", "Development Completed"
PREV, NEXT = "2026-11-03", "2026-11-05"
BRANCH = "feature/ABC-1001-cache"
LINE = "Updated the order form validation."
GITLAB_ME = {"provider": "gitlab", "instance": "gitlab.acme.test", "id": "77", "login": "me-dev"}


def pr(n=7, ticket=A, hh=16, mm=0, day=D, **kw):
    return dict({"number": n, "created_at": iso(day, hh, mm), "branch": "feature/%s-change" % ticket, "target": "main"}, **kw)


def ledger(cfg, items, path=REPO, rid="github:github.com/acme/shop-api", provider="github", instance="github.com",
           by=("github", "github.com", "101"), read=None, status="ok", **prs):
    """A PR ledger as collect_prs keeps it, for a repository of its own."""
    from chitragupta import profile
    name = path.rsplit("/", 1)[-1]
    return {"v": 1, "repo": {"id": rid, "path": path, "name": name, "key": name, "provider": provider, "instance": instance},
            "profile_sig": profile.signature(cfg), "prs": dict({
                "status": status, "fetched_at": read or iso(D, 19, 0),
                "items": {str(p["number"]): dict({"state": "open", "title": "", "by": list(by)}, **p) for p in items}}, **prs)}


class Strict(Pipeline):
    """A12: this configuration is the strict fixture (Base's profile with PR_POLICY below)."""
    PR_POLICY = STRICT

    def again(self):
        """A fresh home inside one test. tearDown puts the real clock back: without it setUp would save the frozen one
        as the real one, and every later test of the run would live in it."""
        self.tearDown()
        self.doCleanups()
        self.setUp()

    def rows(self, day=D, until=None):
        return [(r["start"].strftime("%H:%M"), r["ticket"], r["state"], r["code"])
                for r in self.agent().jwl.attribution(day, until)["intervals"]]

    def kept(self, d=None):
        return sorted((h["ticket"] or "", h["state"], h["code"], h["minutes"]) for h in (d or self.draft())["held"])

    def minutes(self):
        """The entry minutes; the message, the preview and the draft must agree."""
        from chitragupta import jiraworklog
        got = self.jira_minutes(self.build())
        self.assertEqual({e["ticket"]: e["minutes"] for e in jiraworklog.preview(D)["entries"]}, got)
        self.assertEqual(self.draft_minutes(self.draft()), got)
        return got

    def policy(self, value):
        def change(cfg):
            att = cfg["jira_worklog"]["attribution"]
            att.pop("pr_policy", None)
            if value is not None:
                att["pr_policy"] = value
        self.set_cfg(change)

    def leds(self, *leds):
        from chitragupta import common
        for k, led in enumerate(leds):
            common.write_json(common.hp("data", "activity", "repo%d-0000aaaa.json" % k), led)


# =============================================================================== A07-AC01

class AC01BothStatuses(Strict):
    """G03: no automatic time without your own PR of that work day, whatever the development status."""

    CASES = {"In Development": {A: (DEV, True, [(8, 0, "To Do", DEV)])},
             "Development Completed": {A: (DONE, True, [(8, 0, DEV, DONE)])}}

    def setUp(self):
        super().setUp()
        self.my_branch(A, BRANCH)
        self.turn("s1", 10, 0, 60, BRANCH, "Continue the cache change.")
        self.lines(A, [(10, 0, 10, 55, LINE)])

    def test_no_pr_no_entry_and_nothing_is_sent(self):
        for name, issues in self.CASES.items():
            with self.subTest(name):
                self.jira(issues)
                self.prs([])
                d = self.draft()
                self.assertEqual(d["entries"], [])
                self.assertEqual(self.kept(d), [(A, "pending", "pr_wait", 60)])
                self.assertIn("open your own PR that names only ABC-1001 that day", d["held"][0]["reason"])
                self.assertEqual(d["held"][0]["group"], "settles")
                fj = self.fake_jira()
                self.assertEqual(self.post(d["hash"])["results"], [])
                self.assertEqual((fj.posts, fj.jobs), ([], []))

    def test_a_same_day_pr_releases_the_measured_hour_after_a_fresh_review(self):
        for name, issues in self.CASES.items():
            with self.subTest(name):
                from chitragupta import common, jirapost
                for p in (jirapost.ledger_path(), jirapost.draft_path(D)):
                    if os.path.exists(p):
                        os.remove(p)
                self.jira(issues)
                self.prs([])
                before = self.draft()
                self.prs([pr()])  # opened at 16:00: the preparation of that morning counts, the PR adds nothing
                fj = self.fake_jira()
                old = self.post(before["hash"])
                self.assertFalse(old["ok"])
                self.assertIn("changed since you reviewed it", old["error"])
                self.assertEqual(self.minutes(), {A: 60})
                d = self.draft()
                self.assertEqual(d["entries"][0]["start"], "10:00")
                no = jirapost.post({"from": D, "to": None, "hash": d["hash"]}, gate=lambda a: ("not typed", None))
                self.assertEqual((no["ok"], fj.posts), (False, []))  # eligible is not approved
                self.assertTrue(self.post(d["hash"])["ok"])
                self.assertEqual([(p["issue_key"], p["time_spent"]) for p in fj.posts], [(A, "1h")])
                self.post(d["hash"])
                self.assertEqual(len(fj.posts), 1)
                self.assertEqual(self.draft()["entries"][0]["minutes"], 60)
                self.assertEqual(common.read_json(jirapost.ledger_path(), None) is not None, True)

    def test_what_is_not_your_pr_for_it_that_day_releases_nothing(self):
        later = iso(NEXT, 9, 0)
        cases = {
            "a colleague's": ([pr(by=["github", "github.com", "202"])], "pending", "pr_author"),
            "no author recorded": ([pr(by=[])], "pending", "pr_author"),
            "an account on another host": ([pr(by=["gitlab", "gitlab.acme.test", "77"])], "pending", "pr_author"),
            "another ticket's branch": ([pr(ticket=C)], "pending", "pr_wait"),
            "two keys in the branch": ([pr(branch="feature/ABC-1001-and-ABC-1003")], "pending", "pr_link"),
            "branch and title disagree": ([pr(title="ABC-1003 retry")], "pending", "pr_link"),
            "only the target names it": ([pr(branch="feature/cleanup", target="release/ABC-1001")], "pending", "pr_wait"),
            "opened the day before": ([pr(day=PREV)], "pending", "pr_other_day"),
        }
        for name, issues in self.CASES.items():
            self.jira(issues)
            for case, (items, state, code) in cases.items():
                with self.subTest(status=name, case=case):
                    self.prs(items)
                    d = self.draft()
                    self.assertEqual(d["entries"], [])
                    self.assertEqual(self.kept(d), [(A, state, code, 60)])
                    self.assertIn("waiting for authored PR evidence for ABC-1001", d["held"][0]["reason"])
        # the next work day: a PR opened then never reaches back, and the complete read settles it
        self.clock(NEXT, 9, 30)
        self.prs([pr(day=NEXT, hh=9)], fetched_at=later)
        self.assertEqual((self.draft()["entries"], self.kept()), ([], [(A, "held", "pr_missing", 60)]))

    def test_an_unlinked_branch_and_an_unreadable_repository(self):
        from chitragupta import common
        self.jira(self.CASES["In Development"])
        self.prs([pr(branch=BRANCH)])
        self.assertEqual(self.minutes(), {A: 60})
        common.write_json(common.hp("data", "git", "shop-api", "repo.json"),
                          {"path": REPO, "manual": {"unlinks": {BRANCH: [A]}}})
        self.assertEqual(self.draft()["entries"], [])
        os.remove(common.hp("data", "git", "shop-api", "repo.json"))
        for status, code, group in (("error", "pr_stale", "settles"), ("partial", "pr_partial", "you")):
            self.prs([], status=status)
            h = self.draft()["held"][0]
            self.assertEqual((h["ticket"], h["state"], h["code"], h["group"]), (A, "pending", code, group))

    def test_a_failed_read_after_a_complete_one_still_proves_the_day(self):
        from chitragupta import common, worklogattr as W
        cfg = common.load_config()
        for whole, want in ((iso(NEXT, 9, 0), "missing"), (iso(D, 18, 0), "waiting")):
            led = ledger(cfg, [], status="error", last_complete_at=whole)
            self.assertEqual(W.pr_proof(cfg, A, D, leds=[led])[0], want)


class AC01EveryWayIn(Strict):
    """Every path that gives a ticket automatic time: the same ticket with and without the PR, zero minutes without."""

    def scenarios(self):
        """{name: (issues, set-up, the ticket it is for)}"""
        dev, both = {A: (DEV, True, [])}, {A: (DEV, True, []), C: (DEV, True, [])}
        done = {A: (DONE, True, [(8, 0, DEV, DONE)]), C: (DEV, True, [])}
        away = {A: (DEV, True, [(8, 0, "To Do", DEV), (9, 45, DEV, DONE)]), C: (DEV, True, [])}

        def commit(kind):
            from chitragupta.store import Store
            st = Store()
            dd = st.day(D)
            if kind == "commit":
                dd["commits"] = [{"date": iso(D, 10, 30), "ticket": A, "sha": "a" * 40}]
            else:
                dd["outside"] = {"bruno": [{"ts": iso(D, 10, 30), "ticket": A}]}
            st.touch_day(D)
            st.save()
        return {
            "your only ticket": (dev, lambda: self.turn("s1", 10, 0, 30, "main"), A),
            "its branch": (both, lambda: self.turn("s1", 10, 0, 30, BRANCH), A),
            "a pick": (both, lambda: (self.pick("active: 10:00 ABC-1001 in " + REPO), self.turn("s1", 10, 0, 30, "main")), A),
            "a pick held on another's branch": (both, lambda: (self.pick("active: 10:00 ABC-1001 in " + REPO), self.turn(
                "s1", 10, 0, 30, "feature/ABC-1003-retry")), A),
            "a pick that left development": (away, lambda: (self.pick("active: 09:30 ABC-1001 in " + REPO), self.turn(
                "s1", 10, 0, 30, "main")), A),
            "a switch in your words": (both, lambda: self.turn("s1", 10, 0, 30, "main", "Switch my work to ABC-1001."), A),
            "named with nothing active": (both, lambda: self.turn("s1", 10, 0, 30, "main", "ABC-1001: fix the export."), A),
            "completed, named": (done, lambda: self.turn("s1", 10, 0, 30, "main", "Prepare the PR for ABC-1001."), A),
            "carried from yesterday": (both, lambda: (self.turn("s0", 16, 0, 30, "main", "Switch my work to ABC-1001.",
                                                                day=PREV), self.turn("s1", 10, 0, 30, "main")), A),
            "a commit": (both, lambda: commit("commit"), A),
            "a Bruno run": (both, lambda: commit("bruno"), A),
        }

    def test_the_ticket_is_chosen_first_and_then_waits_for_its_pr(self):
        for name in self.scenarios():
            with self.subTest(name):
                self.again()
                issues, go, key = self.scenarios()[name]
                self.jira(issues)
                go()
                self.prs([pr(3, C)])  # another ticket's PR of the day never attracts the time
                without = self.rows()
                self.assertTrue(without and all(r[1:] == (key, "pending", "pr_wait") for r in without), without)
                self.assertEqual(self.draft()["entries"], [])
                self.prs([pr(3, C), pr(4, key)])
                self.assertEqual([(r[0], r[1], r[2]) for r in self.rows()], [(w[0], key, "allocated") for w in without])
                self.assertEqual(set(self.minutes()), {key})

    def test_a_jira_comment_is_no_way_around_it(self):
        self.jira({A: (DEV, True, [])})
        self.prs([])
        got = self.agent().jwl.attribution(D, None, [{"time": iso(D, 11, 0), "ticket": A}])["intervals"]
        self.assertEqual([(r["ticket"], r["state"]) for r in got], [(A, "pending")])

    def test_naming_a_ticket_does_not_depend_on_the_prs_of_the_branch_you_are_on(self):
        """On your completed ticket's branch with nothing active, the ticket you name is chosen, PR there or not."""
        for value in (COMPAT, STRICT):
            for items in ([], [pr(4, A)]):
                with self.subTest(policy=value, prs=len(items)):
                    self.again()
                    self.policy(value)
                    self.jira({A: (DONE, True, [(8, 0, DEV, DONE)]), C: (DEV, True, []), B: (DEV, True, [])})
                    self.my_branch(A, BRANCH)
                    self.prs(items + [pr(5, C)])
                    self.turn("s1", 10, 0, 30, BRANCH, "ABC-1003: does the retry keep its order?")
                    self.assertEqual(self.rows(), [("10:00", C, "allocated", None)])

    def test_the_decision_names_what_it_stands_on(self):
        self.jira({A: (DEV, True, [])})
        self.turn("s1", 10, 0, 30, BRANCH)
        self.prs([])
        row, = self.agent().jwl.attribution(D)["intervals"]
        self.assertEqual(row["proof"], {"policy": STRICT, "kind": "dev", "state": "waiting"})
        self.prs([pr()])
        row, = self.agent().jwl.attribution(D)["intervals"]
        self.assertEqual({k: row["proof"][k] for k in ("state", "number", "repo_id")},
                         {"state": "verified", "number": 7, "repo_id": "github:github.com/acme/shop-api"})
        self.assertTrue(row["proof"]["revision"])
        self.assertIn("your PR #7 for ABC-1001 (shop-api) was opened at 16:00", row["reason"])

    def test_every_pending_reason_has_a_group(self):
        from chitragupta import worklogattr as W
        self.assertEqual(set(W.SETTLES) & set(W.NEEDS_YOU), set())
        self.assertLessEqual({"pr_wait", "pr_stale", "pr_other_day", "pr_author", "pr_repo"}, set(W.SETTLES))
        self.assertLessEqual({"pr_link", "pr_day", "pr_partial"}, set(W.NEEDS_YOU))


# =============================================================================== A07-AC02

class AC02JiraEvidence(a02.Reader):
    """R04 to R06 through the evidence reader the drafts use now, with qualifying PRs so only Jira decides."""
    PR_POLICY = STRICT

    def setUp(self):
        super().setUp()
        self.prs([pr(4, A), pr(5, C)])

    def test_an_incomplete_search_never_picks_the_only_visible_ticket(self):
        self.turn("s1", 10, 0, 30, "main")
        self.turn("s2", 11, 0, 30, BRANCH, repo="C:/work/other")
        self.read([A], [a02.issue(A)], [a02.history(A)], total=..., nextPageToken="more")
        self.assertEqual(self.minutes(), {A: 30})  # the branch names it and its own history is whole
        self.assertEqual([p[:2] for p in self.pending()], [("pending", "jira_missing")])
        self.read([A], [a02.issue(A)], [a02.history(A)])
        self.assertEqual(self.minutes(), {A: 60})

    def test_a_partial_search_after_a_complete_one_says_since_when(self):
        self.turn("s1", 10, 0, 30, "main")
        self.turn("s2", 15, 0, 30, "main", repo="C:/work/other")
        self.clock(D, 12, 0)
        self.read([A], [a02.issue(A)], [a02.history(A)])
        self.clock(D, 19, 30)
        self.read([A], [a02.issue(A)], [a02.history(A)], isLast=False)
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {A: 30})
        self.assertEqual([(h["code"], h["minutes"], h["group"]) for h in d["held"]], [("jira_partial", 30, "settles")])
        self.assertIn("was incomplete", d["held"][0]["reason"])

    def test_a_missing_key_keeps_the_noon_boundary(self):
        self.turn("s1", 10, 0, 30, BRANCH)
        self.turn("s2", 15, 0, 30, BRANCH)
        self.clock(D, 16, 0)
        self.read([A], [a02.issue(A, "In Review")], [a02.history(A, a02.moved(12, 0, DEV, "In Review"))])
        self.clock(D, 20, 0)
        self.read([A], [a02.issue(A, "In Review")], [])
        self.assertEqual(self.minutes(), {A: 30})
        self.assertEqual(self.pending(), [("held", "status_other", 30)])

    def test_a_verified_empty_history_survives_a_failed_refresh_up_to_its_read(self):
        for hh in (10, 18):
            self.turn("s%d" % hh, hh, 0, 30, BRANCH)
        self.turn("s1", 11, 45, 30, BRANCH)  # across the last read that verified it
        self.clock(D, 12, 0)
        self.read([A], [a02.issue(A)], [a02.history(A)])
        self.clock(D, 20, 0)
        self.read([A], [a02.issue(A)], None)
        self.assertEqual(self.minutes(), {A: 45})
        self.assertEqual(self.pending(), [("pending", "history", 45)])

    def test_creation_at_14(self):
        for (hh, mm), want in {(10, 0): {}, (13, 45): {A: 15}, (14, 15): {A: 30}}.items():
            for branch in ("main", BRANCH):
                with self.subTest(at=(hh, mm), branch=branch):
                    from chitragupta import common
                    if os.path.exists(common.wl("raw", D, "s1.jsonl")):
                        os.remove(common.wl("raw", D, "s1.jsonl"))
                    self.turn("s1", hh, mm, 30, branch)
                    self.read([A], [a02.issue(A, created=(14, 0))], [a02.history(A)])
                    self.assertEqual(self.minutes(), want)

    def test_an_unreadable_creation_time_asks_for_your_word(self):
        self.turn("s1", 10, 0, 30, BRANCH)
        self.read([A], [a02.issue(A, created="yesterday")], [a02.history(A)])
        h, = self.draft()["held"]
        self.assertEqual((h["state"], h["code"], h["group"]), ("pending", "created", "you"))
        self.assertIn("`time:` line", h["reason"])

    def test_a_colleagues_ticket_before_it_was_created_is_still_a_colleagues(self):
        self.turn("s1", 10, 0, 30, BRANCH, "Switch my work to ABC-1001.")
        self.turn("s1", 10, 30, 30, "feature/ABC-1002-evict", "See how the eviction is done here.")
        self.read([A, B], [a02.issue(A), a02.issue(B, owner=a02.OTHER, created=(14, 0))], [a02.history(A), a02.history(B)])
        self.assertEqual(self.minutes(), {A: 60})

    def test_a_version_1_record_is_read_for_its_dated_changes_only(self):
        from chitragupta import common, worklogattr as W
        self.turn("s1", 10, 0, 30, BRANCH)
        self.turn("s2", 11, 0, 30, "main", repo="C:/work/other")
        row = {"status": DEV, "status_id": "", "assignee_me": True, "match": True, "history": True, "assignee_history": [],
               "status_history": [{"at": iso(D, 9, 0), "from": "To Do", "to": DEV}]}
        for extra in ({"seen_at": iso(D, 12, 0), "history_at": iso(D, 12, 0)}, {}):  # {}: rows without their own time
            rec = {"v": 1, "read_at": iso(D, 12, 0), "binding": ME, "error": None, "issues": {
                A: dict(row, **extra), C: dict(row, status_history=[], **extra)}}
            common.write_json(W.tickets_path(), rec)
            self.assertEqual(self.minutes(), {A: 30})
            self.assertEqual(self.pending(), [("pending", "jira_missing", 30)])  # never "your only ticket" from it
            ev = W.Evidence(common.load_config())
            self.assertIsNone(ev.state(C, at(D, 10, 0), at(D, 10, 30))[0])  # an undated history proves nothing
        common.write_json(W.tickets_path(), dict(rec, statuses={"dev": ["coding"], "completed": []}))
        self.assertEqual(self.minutes(), {})


# =============================================================================== A07-AC03

class AC03ReviewAndScope(Strict):
    def setUp(self):
        super().setUp()
        self.jira({A: (DEV, True, [])})
        self.turn("s1", 10, 0, 60, BRANCH)
        self.lines(A, [(10, 0, 10, 55, LINE)])
        self.prs([pr()])

    def review(self):
        from chitragupta import jirapost
        d = jirapost.ensure(D, self.cfg())
        self.assertEqual(self.draft_minutes(d), {A: 60})
        return d["hash"]

    def test_changing_only_the_rule_asks_for_a_new_review(self):
        h = self.review()
        self.policy(COMPAT)
        fj = self.fake_jira()
        res = self.post(h)
        self.assertEqual((res["ok"], fj.jobs), (False, []))
        self.assertIn("the worklog rules", res["error"])
        new = self.review()  # the same minutes, another basis
        self.assertNotEqual(new, h)
        self.assertTrue(self.post(new)["ok"])
        self.assertEqual(len(fj.posts), 1)

    def test_the_rule_changed_during_the_check_stops_the_add(self):
        from chitragupta import mcpjobs
        h = self.review()
        fj = self.fake_jira()

        def run(job, *a, **kw):
            res = fj(job, *a, **kw)
            self.policy(COMPAT)
            return res
        mcpjobs.run = run
        res = self.post(h)
        self.assertEqual(([r["status"] for r in res["results"]], fj.posts), (["failed"], []))
        self.assertIn("scope changed", res["results"][0]["why"])

    def test_confirmed_entries_survive_the_change(self):
        from chitragupta import common, jirapost
        self.policy(COMPAT)
        self.prs([])
        h = self.review()
        fj = self.fake_jira()
        self.assertTrue(self.post(h)["ok"])
        before = common.read_json(jirapost.ledger_path())
        self.policy(STRICT)  # no PR: the rule would not offer it now
        d = self.draft()
        self.assertEqual([(jirapost.entry_id(e), e["minutes"]) for e in d["entries"]], [(A, 60)])
        self.assertEqual(self.kept(d), [(A, "pending", "pr_wait", 60)])
        self.assertEqual(common.read_json(jirapost.ledger_path()), before)
        self.assertEqual([r["status"] for r in self.post(d["hash"])["results"]], ["skipped-already-posted"])
        self.assertEqual(len(fj.posts), 1)

    def test_a_removed_project_sends_nothing_even_with_a_valid_pr(self):
        h = self.review()
        self.set_cfg(lambda c: c["profile"].update(jira_projects=["XYZ"]))
        fj = self.fake_jira()
        self.assertFalse(self.post(h)["ok"])
        self.prs([pr()])  # the PR ledger is already read again for the new profile; Jira is not
        d = self.draft()
        self.assertEqual((d["entries"], self.kept(d)), ([], [("", "pending", "jira_missing", 60)]))
        self.jira({A: (DEV, True, [])})
        d = self.draft()
        self.assertEqual((d["entries"], self.kept(d)), ([], [("", "held", "project", 60)]))
        self.assertEqual(self.post(d["hash"])["results"], [])
        self.assertEqual((fj.posts, fj.jobs), ([], []))

    def test_a_changed_account_or_status_set_counts_at_once(self):
        for change in (lambda c: c["profile"]["accounts"][0].update(id="jira-me-2"),
                       lambda c: c["jira_worklog"]["attribution"].update(dev_statuses=["Coding"])):
            self.set_cfg(change)
            self.prs([pr()])
            self.assertEqual(self.draft()["entries"], [])


class AC03OneMapping(a04.Host):
    """R09: the ledger, Home, the worklog's index and its proof give one answer per PR."""

    def test_every_surface_agrees(self):
        from chitragupta import common, worklogattr as W
        self.read([self.pr(7), self.pr(13, "Compare ABC-1001 with ABC-1003", head="fix/retry"),
                   self.pr(17, "ABC-1003 Update order validation", head="feature/ABC-1001-and-ABC-1003"),
                   self.pr(18, "ABC-1003 Retry", head="feature/ABC-1003-retry"),
                   self.pr(19, "Promote", head="integration/next", target="release/ABC-1003")])
        cfg = common.load_config()
        idx = W.PRIndex(cfg)
        credited = {row["number"]: key for key, rows in idx.by_ticket.items() for _, row, _ in rows}
        self.assertEqual(credited, {7: "ABC-1001", 18: "ABC-1003"})
        for n in (7, 13, 17, 18, 19):
            self.assertEqual(credited.get(n), self.item(n)["ticket"], n)
            self.assertEqual(credited.get(n), self.action(n)["ticket"], n)
        for key, n in (("ABC-1001", 7), ("ABC-1003", 18)):
            st, _, row = W.pr_proof(cfg, key, "2026-11-02", index=idx)
            self.assertEqual((st, row["number"]), ("verified", n))
        self.assertEqual({f[1]["number"] for f in idx.near["ABC-1003"]}, {13, 17})

    def test_an_unlink_reaches_all_of_them(self):
        from chitragupta import common, gittrack, worklogattr as W
        from chitragupta.store import Store
        self.read([self.pr(7)])
        ok, why = gittrack.apply_directive({"kind": "branch-unlink", "repo": self.repo, "branch": "feature/ABC-1001",
                                            "ticket": "ABC-1001"}, Store(), self.cfg)
        self.assertTrue(ok, why)
        self.assertIsNone(self.action(7)["ticket"])
        idx = W.PRIndex(common.load_config())
        self.assertEqual((idx.by_ticket, idx.branches), ({}, set()))
        st, why, _ = W.pr_proof(self.cfg, "ABC-1001", "2026-11-02", index=idx)
        self.assertEqual((st, why.code), ("waiting", "pr_link"))
        self.assertIn("/cg:branch link", why)


class AC03Repositories(Strict):
    """Equal ticket ids and PR numbers in other repositories and on other hosts."""

    def setUp(self):
        super().setUp()
        self.set_cfg(lambda c: c["profile"]["accounts"].append(GITLAB_ME))
        self.jira({A: (DEV, True, [])})
        self.turn("s1", 10, 0, 30, BRANCH)

    def test_a_pr_with_the_same_number_and_key_elsewhere_is_not_proof(self):
        cfg = self.cfg()
        lab = dict(rid="gitlab:gitlab.acme.test/acme/shop-api", provider="gitlab", instance="gitlab.acme.test",
                   by=("gitlab", "gitlab.acme.test", "77"))
        here = ledger(cfg, [])
        for name, other in {"a namesake on another host": ledger(cfg, [pr()], path="C:/mirror/shop-api", **lab),
                            "another repository of yours": ledger(cfg, [pr()], path="C:/work/billing",
                                                                  rid="github:github.com/acme/billing")}.items():
            with self.subTest(name):
                self.leds(here, other)
                d = self.draft()
                self.assertEqual((d["entries"], self.kept(d)), ([], [(A, "pending", "pr_repo", 30)]))
        self.my_branch(A, BRANCH)
        self.assertEqual(self.draft()["entries"], [])  # a commit in this repository changes nothing about the other
        self.leds(ledger(cfg, [pr()]), other)
        self.assertEqual(self.minutes(), {A: 30})

    def test_a_second_repository_with_work_of_the_ticket_counts(self):
        from chitragupta.store import Store
        cfg = self.cfg()
        self.leds(ledger(cfg, []), ledger(cfg, [pr()], path="C:/work/billing", rid="github:github.com/acme/billing"))
        self.assertEqual(self.minutes(), {})
        st = Store()
        st.ticket(A)["git"] = {"repos": {"billing": {}}}  # branch tracking found its branch there
        st.touch_ticket(A)
        st.save()
        self.assertEqual(self.minutes(), {A: 30})

    def test_completed_only_keeps_accepting_any_repository_of_yours(self):
        self.policy(COMPAT)
        self.jira({A: (DONE, True, [(8, 0, DEV, DONE)])})
        self.my_branch(A, BRANCH)
        cfg = self.cfg()
        self.leds(ledger(cfg, []), ledger(cfg, [pr()], path="C:/work/billing", rid="github:github.com/acme/billing"))
        self.assertEqual(self.minutes(), {A: 30})


# =============================================================================== A07-AC04

class AC04NoTransfer(Strict):
    """R07 and R08 with the strict rule: each half hour waits for its own ticket's PR."""

    def check(self):
        self.jira({A: (DEV, True, []), C: (DEV, True, [])})
        self.prs([pr(4, A), pr(5, C)])
        self.assertEqual(self.minutes(), {A: 30, C: 30})
        for gone, kept in ((C, A), (A, C)):
            self.prs([pr(4, kept)])
            d = self.draft()
            self.assertEqual(self.draft_minutes(d), {kept: 30})
            self.assertEqual(self.kept(d), [(gone, "pending", "pr_wait", 30)])
        self.prs([])
        self.assertEqual(self.kept(), [(A, "pending", "pr_wait", 30), (C, "pending", "pr_wait", 30)])
        self.clock(NEXT, 9, 30)
        self.prs([pr(4, A)], fetched_at=iso(NEXT, 9, 0))
        d = self.draft()
        self.assertEqual((self.draft_minutes(d), self.kept(d)), ({A: 30}, [(C, "held", "pr_missing", 30)]))

    def test_a_pick_inside_a_turn(self):
        self.turn("s1", 10, 0, 60, "main", "Switch my work to ABC-1001.")
        self.pick("active: 10:30 ABC-1003 in " + REPO)
        self.check()

    def test_a_checkout_without_work(self):
        self.pick("active: 09:00 ABC-1003 in " + REPO)
        self.turn("s1", 9, 0, 30, BRANCH)
        self.nav_turn("s1", 10, 0, "git switch main", "main")
        self.nav_turn("s1", 10, 5, "git switch " + BRANCH, BRANCH)
        self.turn("s1", 11, 0, 30, BRANCH)
        self.check()

    def test_the_minutes_always_add_up(self):
        self.jira({A: (DEV, True, []), C: (DEV, True, [(12, 0, DEV, DONE)])})
        self.turn("s1", 10, 0, 60, "main", "Switch my work to ABC-1001.")
        self.turn("s2", 10, 30, 60, "feature/ABC-1003-retry", repo="C:/work/other")  # overlaps half an hour
        for items in ([], [pr(4, A)], [pr(5, C)], [pr(4, A), pr(5, C)]):
            self.prs(items)
            res = self.build()
            entries = sum(e["minutes"] for e in res["entries"])
            self.assertEqual(entries + sum(h["minutes"] for h in res["attribution"]["held"]), 90, items)
            self.assertEqual(entries == 0, not items)


# =============================================================================== manual time, switched off

class ManualAndOff(Strict):
    def setUp(self):
        super().setUp()
        self.jira({A: (DEV, True, [])})
        self.turn("s1", 10, 0, 60, BRANCH)
        self.prs([])

    def off(self):
        self.set_cfg(lambda c: c["jira_worklog"]["attribution"].update(enabled=False))

    def test_your_own_time_line_needs_no_pr_and_lifts_nothing_else(self):
        self.pick("time: 14:00 30m ABC-1001 Joined the design call.")
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {A: 30})
        self.assertEqual(self.kept(d), [(A, "pending", "pr_wait", 60)])

    def test_switched_off_the_estimate_is_not_offered(self):
        self.pick("time: 14:00 30m ABC-1003 Joined the design call.")
        self.off()
        from chitragupta import jirapost
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {C: 30})
        self.assertEqual([(h["state"], h["ticket"], h["code"]) for h in d["held"]], [("held", A, "estimate")])
        self.assertIn("not offered for Jira", d["estimate_note"])
        self.assertIn("ticket assignment is an estimate", jirapost.table([d], self.cfg()))
        fj = self.fake_jira()
        self.post(d["hash"])
        self.assertEqual({p["issue_key"] for p in fj.posts}, {C})

    def test_the_composed_message_and_leave_with_it_off(self):
        self.off()
        from chitragupta import common
        common.write_json(common.hp("data", "timesheets", D + ".json"), {"day": D, "status": "sent", "entries": [
            {"ticket": A, "minutes": 420, "start_hhmm": "10:30", "desc": "Worked on the cache."},
            {"ticket": B, "minutes": 60, "start_hhmm": "17:30", "desc": "Leave", "manual": True}]})
        self.assertEqual(self.draft_minutes(self.draft()), {B: 60})

    def test_completed_only_keeps_the_measured_duration(self):
        self.off()
        for value, want in ((COMPAT, {A: 60}), (None, {A: 60}), ("sometimes", {})):  # None: not upgraded yet
            self.policy(value)
            self.assertEqual(self.draft_minutes(self.draft()), want, value)

    def test_without_the_jira_connection_only_recorded_time_is_shown(self):
        self.set_cfg(lambda c: c["mcp"]["jira"].update(enabled=False))
        self.assertEqual(self.draft_minutes(self.draft()), {A: 60})

    def test_the_write_switch_is_off_by_default(self):
        from chitragupta import jirapost
        self.set_cfg(lambda c: c["mcp"]["jira"].pop("worklog_post"))
        self.assertEqual(jirapost.state(self.cfg()), "off")


# =============================================================================== A07-AC05: the setting

class TheSetting(Strict):
    def setUp(self):
        super().setUp()
        self.jira({A: (DEV, True, [])})
        self.turn("s1", 10, 0, 60, BRANCH)
        self.prs([])

    def test_the_four_readings(self):
        from chitragupta import worklogpolicy as P
        mark = {"chitragupta_migrations": [P.MIGRATION]}

        def cfg(value, **kw):
            return dict({"jira_worklog": {"attribution": {} if value is None else {"pr_policy": value}}}, **kw)
        for c, want in ((cfg(STRICT), (STRICT, "set")), (cfg(COMPAT, **mark), (COMPAT, "set")),
                        (cfg(None), (COMPAT, "existing")), ({}, (COMPAT, "existing")), (None, (COMPAT, "existing")),
                        (cfg(None, **mark), (None, "removed")), (mark, (None, "removed")), (cfg("strict"), (None, "unknown")),
                        (cfg("Authored_Same_Workday"), (None, "unknown")), (cfg(["completed_only"]), (None, "unknown")),
                        (cfg(True), (None, "unknown")), (cfg(""), (None, "unknown"))):
            e = P.effective(c)
            self.assertEqual((e["value"], e["source"]), want, c)
            self.assertEqual(bool(e["why"]), want[0] is None)

    def test_not_upgraded_yet_is_never_strict(self):
        self.policy(None)
        self.assertEqual(self.minutes(), {A: 60})

    def test_an_unknown_or_removed_value_blocks_with_the_reason(self):
        from chitragupta import jirapost, worklogpolicy
        for value in ("strictest", None):
            self.policy(value)
            self.set_cfg(lambda c: c.update(chitragupta_migrations=[worklogpolicy.MIGRATION]))
            d = self.draft()
            self.assertEqual(d["entries"], [])
            self.assertEqual(self.kept(d), [("", "pending", "blocked", 60)])
            self.assertIn("setup pr-policy", d["blocked"])
            self.assertIn("pull request rule", jirapost.table([d], self.cfg()))
            fj = self.fake_jira()
            self.assertEqual(self.post(d["hash"])["results"], [])
            self.assertEqual(fj.jobs, [])

    def test_a_resolver_given_an_unusable_rule_lets_nothing_in(self):
        from chitragupta import common, worklogattr as W
        cfg = common.load_config()
        ev = W.Evidence(cfg)
        cfg["jira_worklog"]["attribution"]["pr_policy"] = "sometimes"
        iv = {"kind": "commit", "start": at(D, 10, 0), "end": at(D, 10, 15), "explicit": A, "observed": A, "ctx": None}
        row, = W.Resolver(cfg, D, ev=ev, leds=[]).resolve([iv])["intervals"]
        self.assertEqual((row["ticket"], row["state"], row["code"]), (A, "pending", "blocked"))

    def test_the_settings_page_shows_and_validates_it(self):
        from chitragupta import common, configstore, settings, worklogpolicy as P

        def shown():
            g = next(g for g in settings.describe()["groups"] if g["id"] == "jira")
            return next(i for i in g["items"] if i["key"] == P.KEY)
        self.policy(None)
        self.assertEqual((shown()["value"], shown()["set"], shown()["editable"]), (COMPAT, False, True))
        settings.apply({P.KEY: STRICT})
        self.assertEqual((shown()["value"], shown()["set"]), (STRICT, True))
        for bad in ("strict", "", None, 1):
            with self.assertRaises(ValueError):
                settings.apply({P.KEY: bad})
        self.assertEqual(configstore.get(common.load_config(), P.KEY), STRICT)


class Upgrade(Isolated, unittest.TestCase):
    """migrate.py's "worklog-pr-policy": what an existing profile does today, written down once."""

    def setUp(self):
        self.isolate()

    def write(self, attribution=None, **kw):
        from chitragupta import common, migrate
        cfg = dict({"ticket_prefixes": ["ABC"], "mine": {"a.b": 1}}, **kw)
        cfg.setdefault("chitragupta_migrations", [m for m in migrate.all_ids() if m != migrate.POLICY_ID])
        if attribution is not None:
            cfg["jira_worklog"] = {"send_at": "19:00", "attribution": attribution}
        common.write_json(common.wl("config.json"), cfg)
        return cfg

    def cfg(self):
        from chitragupta import common
        return common.read_json(common.wl("config.json"))

    def policy(self):
        from chitragupta import configstore, worklogpolicy
        return configstore.get(self.cfg(), worklogpolicy.KEY)

    def test_an_absent_value_is_written_once_with_a_backup(self):
        from chitragupta import common, migrate
        before = self.write({"carry_days": 2})
        dry = migrate.run(dry_run=True)
        self.assertEqual(dry["applied"], [migrate.POLICY_ID])
        self.assertEqual(self.cfg(), before)
        res = migrate.run(wait_s=0)
        self.assertNotIn("error", res)
        self.assertEqual(self.policy(), COMPAT)
        after = self.cfg()
        self.assertEqual(after["jira_worklog"], {"send_at": "19:00", "attribution": {"carry_days": 2, "pr_policy": COMPAT}})
        self.assertEqual(after["mine"], {"a.b": 1})
        self.assertIn(migrate.POLICY_ID, after["chitragupta_migrations"])
        self.assertEqual(common.read_json(os.path.join(res["backup"], "config.json")), before)
        text = common.read_text(common.wl("config.json"))
        self.assertTrue(migrate.run(wait_s=0)["already"])
        self.assertIsNone(migrate.run_in_tick())
        self.assertEqual(common.read_text(common.wl("config.json")), text)

    def test_a_value_already_set_is_never_overwritten(self):
        from chitragupta import migrate
        for value in (STRICT, COMPAT, "my own word"):
            self.write({"pr_policy": value})
            self.assertNotIn("error", migrate.run(wait_s=0))
            self.assertEqual(self.policy(), value)
            self.assertIn(migrate.POLICY_ID, self.cfg()["chitragupta_migrations"])

    def test_strict_chosen_later_survives_another_run_and_a_lost_marker(self):
        from chitragupta import configstore, migrate, worklogpolicy
        self.write()
        migrate.run(wait_s=0)
        configstore.update({worklogpolicy.KEY: STRICT}, "dashboard")
        migrate.run(wait_s=0)
        self.assertEqual(self.policy(), STRICT)
        configstore.update(lambda c: c["chitragupta_migrations"].remove(migrate.POLICY_ID), "test")
        migrate.run(wait_s=0)
        self.assertEqual(self.policy(), STRICT)

    def test_an_interruption_leaves_the_old_file_and_the_next_run_finishes(self):
        from chitragupta import common, migrate
        before = self.write()
        real = common.write_json

        def stop(path, obj, *a, **kw):
            if path.endswith("config.json"):
                raise OSError("the disk went away")
            return real(path, obj, *a, **kw)
        with mock.patch.object(common, "write_json", stop):
            res = migrate.run(wait_s=0)
        self.assertIn("disk went away", res["error"])
        self.assertEqual(self.cfg(), before)
        self.assertNotIn("error", migrate.run(wait_s=0))
        self.assertEqual(self.policy(), COMPAT)

    def test_a_choice_saved_while_the_upgrade_runs_is_kept(self):
        """The upgrade read the file before you chose strict on the settings page."""
        from chitragupta import configstore, migrate, worklogpolicy
        self.write()
        real = configstore.update

        def late(changes, source, *a, **kw):
            if source == "migrate-pr-policy":
                real({worklogpolicy.KEY: STRICT}, "dashboard")
            return real(changes, source, *a, **kw)
        with mock.patch.object(configstore, "update", late):
            self.assertNotIn("error", migrate.run(wait_s=0))
        self.assertEqual(self.policy(), STRICT)

    def test_together_with_the_older_steps(self):
        from chitragupta import migrate
        self.write(chitragupta_migrations=[])
        res = migrate.run(wait_s=0)
        self.assertNotIn("error", res)
        self.assertEqual((self.cfg()["chitragupta_migrations"], self.policy()), (list(migrate.all_ids()), COMPAT))

    def test_a_section_that_is_no_object_is_left_alone(self):
        from chitragupta import migrate
        self.write(jira_worklog="off")
        self.assertIn("not an object", migrate.run(wait_s=0)["error"])
        self.assertEqual(self.cfg()["jira_worklog"], "off")
        self.assertNotIn(migrate.POLICY_ID, self.cfg()["chitragupta_migrations"])


class Setup(SetupCase):
    def cfg(self):
        return json.loads(rd(os.path.join(self.home, ".worklog", "config.json")))

    def policy(self):
        return ((self.cfg().get("jira_worklog") or {}).get("attribution") or {}).get("pr_policy")

    def line(self, res):
        return next(s["detail"] for s in res["steps"] if s["step"] == "pr-policy")

    def test_a_new_profile_is_strict_and_stays_so(self):
        res = self.apply(prefixes=["ABC"], task=False, run_doctor=False)
        self.assertTrue(res["ok"], res["steps"])
        self.assertEqual(self.policy(), STRICT)
        self.assertIn(STRICT, self.line(res))
        text = rd(os.path.join(self.home, ".worklog", "config.json"))
        self.apply(task=False, run_doctor=False)
        self.assertEqual(rd(os.path.join(self.home, ".worklog", "config.json")), text)

    def test_an_existing_profile_keeps_its_rule_and_is_offered_strict(self):
        wr(os.path.join(self.home, ".worklog", "config.json"), json.dumps({"ticket_prefixes": ["ABC"]}))
        for _ in range(2):
            res = self.apply(task=False, run_doctor=False)
            self.assertEqual(self.policy(), COMPAT)
            self.assertIn("setup pr-policy authored_same_workday", self.line(res))
        self.apply(task=False, run_doctor=False, pr_policy=STRICT)
        self.assertEqual(self.policy(), STRICT)
        self.apply(task=False, run_doctor=False)
        self.assertEqual(self.policy(), STRICT)

    def test_records_without_a_config_are_an_existing_profile(self):
        wr(os.path.join(self.home, "data", "meta.json"), "{}")
        self.apply(prefixes=["ABC"], task=False, run_doctor=False)
        self.assertEqual(self.policy(), COMPAT)

    def test_the_command(self):
        import contextlib
        import io

        def run(*argv):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                return self.setup_mod.main(list(argv)), out.getvalue()
        os.environ["CHITRAGUPTA_HOME"] = self.home
        self.assertEqual(run("pr-policy")[0], 1)  # not set up
        wr(os.path.join(self.home, ".worklog", "config.json"), json.dumps({"ticket_prefixes": ["ABC"]}))
        rc, text = run("pr-policy")
        self.assertEqual((rc, self.policy()), (0, None))  # asking changes nothing
        self.assertIn(COMPAT, text)
        self.assertEqual(run("pr-policy", "strict")[0], 2)
        self.assertIsNone(self.policy())
        self.assertEqual(run("pr-policy", STRICT)[0], 0)
        self.assertEqual(self.policy(), STRICT)
        self.assertFalse(self.apply(task=False, run_doctor=False, pr_policy="maybe")["ok"])
        self.assertEqual(self.policy(), STRICT)


# =============================================================================== A07-AC05: work days and clocks

class Clock(dt.tzinfo):
    """A zone with a one-hour change at one UTC instant (`before`, `after`: hours), so both kinds of clock change can be
    tested on any machine."""

    def __init__(self, change, before, after):
        self.change = dt.datetime.fromisoformat(change)
        self.b, self.a = dt.timedelta(hours=before), dt.timedelta(hours=after)

    def utcoffset(self, d):
        wall = d.replace(tzinfo=None)
        early, late = wall - self.b >= self.change, wall - self.a >= self.change
        return self.a if (early and late or early != late and d.fold) else self.b

    def fromutc(self, d):
        utc = d.replace(tzinfo=None)
        off = self.a if utc >= self.change else self.b
        return (utc + off).replace(tzinfo=self, fold=int(utc >= self.change and self.a < self.b and
                                                         utc < self.change + (self.b - self.a)))

    def dst(self, d):
        return dt.timedelta(0)

    def tzname(self, d):
        return "TEST"


CFG4 = {"day_starts_at": "04:00"}
UTC = dt.timezone.utc


def utc(day, hh, mm=0):
    return dt.datetime.combine(dt.date.fromisoformat(day), dt.time(hh, mm), tzinfo=UTC)


class WorkDays(unittest.TestCase):
    """The configured work day with explicit offsets: no zone switch of this machine is needed."""

    def day_match(self, moment, day, zone):
        from chitragupta import profile, worklogpolicy as P
        with mock.patch.object(profile, "tzinfo", lambda cfg: zone), \
                mock.patch("chitragupta.common.workday", lambda t, cfg: profile.day_of(t, cfg, tz=zone)):
            return P.day_match(moment, day, CFG4), P.day_edges(day, CFG4)

    def test_23_and_25_hour_days(self):
        spring = Clock("2026-03-29T01:00:00", 1, 2)   # 02:00 becomes 03:00 on the 29th
        autumn = Clock("2026-10-25T01:00:00", 2, 1)   # 03:00 becomes 02:00 on the 25th
        for zone, day, hours, first, last in (
                (spring, "2026-03-28", 23, utc("2026-03-28", 3), utc("2026-03-29", 2)),
                (autumn, "2026-10-24", 25, utc("2026-10-24", 2), utc("2026-10-25", 3)),
                (spring, "2026-03-29", 24, utc("2026-03-29", 2), utc("2026-03-30", 2))):
            with self.subTest(day):
                (_, edges) = self.day_match(first, day, zone)
                self.assertEqual([e.astimezone(UTC) for e in edges], [first, last])
                self.assertEqual((edges[1].astimezone(UTC) - edges[0].astimezone(UTC)).total_seconds(), hours * 3600)
                minute = dt.timedelta(minutes=1)
                for moment, want in ((first, "same"), (last - minute, "same"), (first - minute, "other"), (last, "other")):
                    self.assertEqual(self.day_match(moment, day, zone)[0], want, moment)

    def test_the_repeated_hour_belongs_to_one_work_day(self):
        autumn = Clock("2026-10-25T01:00:00", 2, 1)
        for moment in (utc("2026-10-25", 0, 30), utc("2026-10-25", 1, 30)):  # 02:30 twice
            self.assertEqual(moment.astimezone(autumn).strftime("%H:%M"), "02:30")
            self.assertEqual(self.day_match(moment, "2026-10-24", autumn)[0], "same")

    def test_ten_past_midnight_with_a_0400_boundary(self):
        from chitragupta import common, worklogpolicy as P
        for hh, mm, want in ((0, 10, "same"), (3, 59, "same"), (4, 0, "other")):
            self.assertEqual(P.day_match(at(NEXT, hh, mm), D, CFG4), want)
        self.assertEqual(common.workday(at(NEXT, 0, 10), CFG4), D)
        self.assertEqual(P.day_end(D, CFG4), at(NEXT, 4, 0))


class DaysInTheDraft(Strict):
    """Whole builds: work and PRs after midnight, and a profile in another time zone than this machine."""

    def setUp(self):
        super().setUp()
        self.set_cfg(lambda c: c.update(day_starts_at="04:00"))

    def zone(self, hours):
        """A profile zone `hours` away from this machine's own offset that day."""
        off = at(D, 12, 0).utcoffset() + dt.timedelta(hours=hours)
        if off > dt.timedelta(hours=14):
            off -= dt.timedelta(hours=24)
        m = int(off.total_seconds() // 60)
        name = "%s%02d:%02d" % ("-" if m < 0 else "+", abs(m) // 60, abs(m) % 60)
        self.set_cfg(lambda c: c["profile"].update(timezone=name))

    def test_work_and_a_pr_after_midnight(self):
        self.clock(NEXT, 3, 0)
        self.jira({A: (DEV, True, [])}, read_at=iso(NEXT, 2, 30))
        self.turn("s1", 23, 40, 60, BRANCH)
        for hh, mm, want in ((0, 10, {A: 60}), (3, 59, {A: 60}), (4, 0, {})):
            self.prs([pr(day=NEXT, hh=hh, mm=mm)])
            self.assertEqual(self.jira_minutes(self.build()), want, (hh, mm))

    def test_the_profile_zone_agrees(self):
        self.zone(-1)
        self.jira({A: (DEV, True, [])})
        self.turn("s1", 10, 0, 60, BRANCH)
        self.prs([pr()])
        self.assertEqual(self.minutes(), {A: 60})

    def test_a_pr_the_two_clocks_put_on_different_days_waits(self):
        """Six hours apart: a PR at 20:00 here is 02:00 there, still that work day; at 23:00 it is 05:00, the next."""
        for value, issues in ((STRICT, {A: (DEV, True, [])}), (COMPAT, {A: (DONE, True, [(8, 0, DEV, DONE)])})):
            self.policy(value)
            self.zone(6)
            self.my_branch(A, BRANCH)
            self.jira(issues, read_at=iso(D, 23, 30))
            self.clock(D, 23, 45)
            if value == STRICT:
                self.turn("s1", 10, 0, 60, BRANCH)
            self.prs([pr(hh=20)], fetched_at=iso(D, 23, 30))
            self.assertEqual(self.minutes(), {A: 60})
            self.prs([pr(hh=23)], fetched_at=iso(D, 23, 30))
            d = self.draft()
            self.assertEqual((d["entries"], self.kept(d)), ([], [(A, "pending", "pr_day", 60)]))
            self.assertIn("make the two match in /cg:setup", d["held"][0]["reason"])
            self.assertEqual(d["held"][0]["group"], "you")

    def test_work_across_the_other_clocks_boundary_is_split_there(self):
        self.zone(6)  # that day ends at 22:00 here
        self.clock(D, 23, 45)
        self.jira({A: (DEV, True, [])}, read_at=iso(D, 23, 30))
        self.turn("s1", 21, 30, 60, BRANCH)
        self.prs([pr()], fetched_at=iso(D, 23, 30))
        d = self.draft()
        self.assertEqual((self.draft_minutes(d), self.kept(d)), ({A: 30}, [(A, "pending", "pr_day", 30)]))

    def test_the_day_is_over_only_on_both_clocks(self):
        from chitragupta import worklogpolicy as P
        self.zone(-3)
        self.assertEqual(P.day_end(D, self.cfg()), at(NEXT, 7, 0))
        self.zone(3)
        self.assertEqual(P.day_end(D, self.cfg()), at(NEXT, 4, 0))


class PickNote(Strict):
    """/cg:log says what an `active:` pick needs under the rule in effect."""

    def test_an_in_development_pick_names_the_pr_only_under_the_strict_rule(self):
        import contextlib
        import io
        from chitragupta import cli
        self.jira({A: (DEV, True, [])})
        self.turn("s1", 10, 0, 60, "main")
        for value, said in ((STRICT, True), ("completed_only", False)):
            self.policy(value)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(cli.main(["log", "active: %s 10:00 %s in %s" % (D, A, REPO)]), 0)
            self.assertEqual("its time counts only with a PR of yours" in buf.getvalue(), said, buf.getvalue())


if __name__ == "__main__":
    unittest.main()
