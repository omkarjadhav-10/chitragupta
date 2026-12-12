"""The Jira worklog pipeline end to end: captured events -> attribution -> description -> draft -> stubbed Jira post.

Acceptance scenarios AC-01..AC-12 of the attribution, description and performance work. Synthetic data only (ABC-…,
acme.test); a frozen clock; separate identities (you: jira-me / github 101, a colleague: jira-other / github 202); a fake
Jira (mcpjobs.run) and Git-host ledgers as files. No MCP server, Git host, Slack or model is called: a call that isn't
faked is recorded by tests.support.Isolated and fails the test.
"""
import datetime as dt
import itertools
import json
import os
import re
import threading
import time
import unittest

from tests.support import write_config
from tests.test_worklog_attribution import A, B, C, D, DD, GH_ME, ME, REPO, WT2, Base, at, iso

OTHER = "jira-other"
NEXT = "2026-11-05"
EXAMPLES = os.path.join(os.path.dirname(__file__), "fixtures", "worklog_descriptions.json")


class FakeJira:
    """mcpjobs.run for the two Jira jobs the post path runs: jira-worklog-check (reads the issue's worklogs) and
    jira-worklog-post (adds exactly the pinned worklog). `remote` is Jira's side: a post that reaches it is kept even
    when its answer is lost (lose=True: the job ends with no answer after Jira added it)."""

    def __init__(self, remote=None, lose=False, slow=0.0):
        self.remote = {k: list(v) for k, v in (remote or {}).items()}
        self.lose, self.slow = lose, slow
        self.posts, self.reads, self.jobs = [], [], []
        self.ids = itertools.count(70001)
        self.lock = threading.Lock()

    def __call__(self, job, servers, reads, writes, task, schema, cfg, health, day=None, max_turns=5, **kw):
        from chitragupta import common, mcpjobs
        srv = mcpjobs.server_name(cfg, "jira")
        with self.lock:
            self.jobs.append(job)
        if job == "jira-worklog-check":
            keys = re.findall(r"[A-Z]+-\d+", task)
            with self.lock:
                self.reads.append(keys)
                calls = [{"name": mcpjobs.mcp_tool(srv, "jira_get_worklog"), "input": {"issue_key": k},
                          "is_error": False, "result": json.dumps({"worklogs": self.remote.get(k, [])})} for k in keys]
            return {"calls": calls, "result": '{"done": true}'}
        if job == "jira-worklog-post":
            args = common.read_json(kw["post_pin"])["args"]
            time.sleep(self.slow)
            with self.lock:
                wid = str(next(self.ids))
                self.posts.append(dict(args))
                self.remote.setdefault(args["issue_key"], []).append(
                    {"id": wid, "started": args["started"], "time_spent": args["time_spent"],
                     "author": {"account_id": ME}, "comment": args["comment"]})
                lose, self.lose = self.lose, False
            if lose:
                raise mcpjobs.JobError("the job timed out before Jira answered")
            return {"calls": [{"name": mcpjobs.mcp_tool(srv, "jira_add_worklog"), "input": args, "is_error": False,
                               "result": json.dumps({"message": "Worklog added", "worklog": {"id": wid}})}],
                    "result": '{"done": true}'}
        raise AssertionError("unexpected job %s" % job)


class Pipeline(Base):
    def setUp(self):
        super().setUp()
        from chitragupta import extract
        self.model_calls = []
        self.model_answer = None

        def fake_model(prompt, stdin, cfg, timeout=None, **kw):
            self.model_calls.append((prompt, stdin))
            return (self.model_answer(stdin) if self.model_answer else {"descriptions": []}), 0.0
        extract.call_claude = fake_model

    # ------------------------------------------------------------------ fixtures
    def lines(self, ticket, rows, day=D):
        """Worklog lines the extraction wrote for `ticket`: [(hh, mm, hh2, mm2, text)] (the window each covers)."""
        from chitragupta.store import Store
        st = Store()
        dd = st.day(day)
        lst = dd.setdefault("worklog_lines", {}).setdefault(ticket, [])
        for h, m, h2, m2, text in rows:
            lst.append({"from": iso(day, h, m), "to": iso(day, h2, m2), "line": text})
        st.touch_day(day)
        st.save()

    def nav_turn(self, sid, hh, mm, command, branch, repo=REPO):
        """A turn whose only tool call is a branch command (checkout, switch, branch listing)."""
        from chitragupta import common
        p = common.wl("raw", D, sid + ".jsonl")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        t0 = at(D, hh, mm)
        rows = [{"ts": t0.isoformat(), "event": "user-prompt", "session_id": sid, "branch": branch, "repo_root": repo,
                 "cwd": repo, "payload": {"prompt": "run %s" % command}},
                {"ts": (t0 + dt.timedelta(seconds=40)).isoformat(), "event": "post-tool", "session_id": sid,
                 "branch": branch, "repo_root": repo, "cwd": repo,
                 "payload": {"tool": "Bash", "input": {"command": command}}}]
        with open(p, "a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def recovered_copy(self, sid, day=D):
        """The session's events again, as the transcript recovery writes them after a restart (30 s later)."""
        from chitragupta import common
        p = common.wl("raw", day, sid + ".jsonl")
        rows = [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]
        with open(p, "a", encoding="utf-8") as f:
            for r in rows:
                if r.get("source") == "transcript":
                    continue
                c = dict(r, source="transcript", transcript_path="C:/t/%s.jsonl" % sid,
                         ts=(dt.datetime.fromisoformat(r["ts"]) + dt.timedelta(seconds=30)).isoformat())
                f.write(json.dumps(c) + "\n")

    def pick(self, line):
        from chitragupta import common, timesheet as T
        cal = common.read_json(common.hp("data", "calendar.json"), {}) or {}
        T.apply_directive(cal, T.parse_directive(line, D))
        common.write_json(common.hp("data", "calendar.json"), cal)

    def evening(self, worklogs=(), comments=(), status=(), day=D):
        """The evening-facts cache, made by mcpjobs.evening_facts from a Jira search answer: worklogs [(key, hh, mm,
        minutes, author id)], comments [(key, hh, mm, text, author id)], status [(key, hh, mm, from, to, author id)]."""
        from chitragupta import common, mcpjobs
        issues = {}
        for k, h, m, mins, who in worklogs:
            issues.setdefault(k, {"key": k, "id": k, "comments": [], "worklog": {"worklogs": []}})["worklog"][
                "worklogs"].append({"started": iso(day, h, m), "timeSpentSeconds": mins * 60,
                                    "author": {"accountId": who}})
        for k, h, m, text, who in comments:
            issues.setdefault(k, {"key": k, "id": k, "comments": [], "worklog": {"worklogs": []}})["comments"].append(
                {"created": iso(day, h, m), "body": text, "author": {"accountId": who}})
        changes = [{"issue_key": k, "changelogs": [{"created": iso(day, h, m), "author": {"accountId": who},
                                                     "items": [{"field": "status", "from_string": f, "to_string": t}]}]}
                   for k, h, m, f, t, who in status]
        for k, *_ in status:
            issues.setdefault(k, {"key": k, "id": k, "comments": [], "worklog": {"worklogs": []}})
        facts = mcpjobs.evening_facts(day, {"issues": list(issues.values())}, changes, common.load_config())
        common.write_json(common.hp("data", "jira", "_evening", day + ".json"),
                          {"day": day, "facts": facts, "fetched_at": iso(day, 19, 10)})
        return facts

    def fake_jira(self, **kw):
        from chitragupta import mcpjobs
        fj = FakeJira(**kw)
        mcpjobs.run = fj
        return fj

    def post(self, h, day=D):
        from chitragupta import jirapost
        return jirapost.post({"from": day, "to": None, "hash": h}, gate=lambda a: (None, {}))

    def cfg(self):
        from chitragupta import common
        return common.load_config()

    def set_cfg(self, fn):
        from chitragupta import common
        cfg = common.read_json(common.wl("config.json"))
        fn(cfg)
        common.write_json(common.wl("config.json"), cfg)

    def comment(self, d, key):
        return next(e["comment"] for e in d["entries"] if e["issue_key"] == key)


# =============================================================================== AC-01

class AC01ComparisonForA(Pipeline):
    """50 min on A, 25 min comparing B for A (the prompt names B first), 15 min on A: one A entry of 90 minutes whose
    comment describes the comparison; no B row, no B key, none of B's claims; through to the stubbed Jira post."""

    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, [(9, 0, "To Do", "In Development")]),
                   B: ("In Development", False, [])})  # B is a colleague's ticket
        self.turn("s1", 10, 0, 50, "feature/ABC-1001-validation", "Start the order form validation change.")
        self.turn("s1", 10, 50, 25, "feature/ABC-1002-rules",
                  "Check ABC-1002 to confirm how the validation works for ABC-1001.")
        self.turn("s1", 11, 15, 15, "feature/ABC-1001-validation", "Apply the missing check here.")
        self.lines(A, [(10, 0, 10, 45, "Updated the order form validation."),
                       (11, 15, 11, 28, "Added the missing check to the order form.")])
        self.lines(B, [(10, 50, 11, 10, "Checked how the validation works on a related branch and identified the "
                                        "missing check."),
                       (10, 52, 11, 12, "Fixed the rule engine and raised a PR for ABC-1002.")])

    def test_minutes_rows_and_comment(self):
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 90})
        self.assertEqual([(r["ticket"], r["state"]) for r in res["attribution"]["intervals"]], [(A, "allocated")] * 3)
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {A: 90})
        self.assertEqual(d.get("held"), [])
        c = self.comment(d, A)
        self.assertEqual(c, "Updated the order form validation. Checked how the validation works on a related branch "
                            "and identified the missing check. Added the missing check to the order form.")
        for bad in (B, "1002", "Fixed", "PR", "rule engine"):
            self.assertNotIn(bad, c)

    def test_captured_events_through_the_stubbed_jira_post(self):
        d = self.draft()
        fj = self.fake_jira()
        res = self.post(d["hash"])
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(fj.posts), 1)
        sent = fj.posts[0]
        self.assertEqual((sent["issue_key"], sent["time_spent"]), (A, "1h 30m"))
        self.assertEqual(sent["started"][:16], "2026-11-04T10:00")
        self.assertEqual(sent["comment"], self.comment(d, A))
        self.assertNotIn(B, json.dumps(fj.posts) + json.dumps(fj.reads))
        self.assertEqual(fj.reads, [[A]])  # only the allocated ticket is read or written


# =============================================================================== AC-02

class AC02AccidentalCheckout(Pipeline):
    def test_checkout_switch_back_and_idle_add_nothing(self):
        self.jira({A: ("In Development", True, []), B: ("In Development", False, [])})
        self.turn("s1", 10, 0, 30, "feature/ABC-1001-validation", "Continue the order form validation.")
        self.nav_turn("s1", 10, 30, "git checkout feature/ABC-1002-rules", "feature/ABC-1002-rules")
        self.nav_turn("s1", 10, 32, "git switch feature/ABC-1001-validation", "feature/ABC-1001-validation")
        self.nav_turn("s1", 10, 34, "git branch --list && git status", "feature/ABC-1001-validation")
        # then the window stays open with nothing happening until 12:00 (idle), and A again
        self.turn("s1", 12, 0, 20, "feature/ABC-1001-validation", "Keep going with the validation.")
        self.lines(A, [(10, 0, 10, 25, "Updated the order form validation.")])
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 50})
        self.assertEqual(sum(h["minutes"] for h in res["attribution"]["held"]), 0)
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {A: 50})
        self.assertEqual(self.comment(d, A), "Updated the order form validation.")
        self.assertNotIn(B, json.dumps(d))

    def test_navigation_commands(self):
        from chitragupta import jiraworklog as J
        for cmd in ("git checkout feature/ABC-1002-rules", "git switch -", "git branch -a", "git status",
                    "git fetch origin", "cd ../shop-api && git status", "git -C ../wt2 checkout main"):
            self.assertTrue(J.nav_command(cmd), cmd)
        for cmd in ("git checkout -- src/app.py", "git checkout main && npm test", "git commit -m x", "pytest",
                    "git branch -D old", "git branch --delete old", "git branch -m new", "git status; rm -rf build",
                    "git stash", ""):
            self.assertFalse(J.nav_command(cmd), cmd)


# =============================================================================== AC-03

class AC03TwoDevTickets(Pipeline):
    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.my_branch(A, "feature/ABC-1001-validation")
        self.my_branch(C, "feature/ABC-1003-retry")

    def test_pasted_url_then_explicit_switch(self):
        self.turn("s1", 10, 0, 20, "feature/ABC-1001-validation", "Continue the order form validation.")
        self.turn("s1", 10, 20, 20, "feature/ABC-1001-validation", "See https://acme.test/browse/ABC-1003 for context.")
        self.turn("s1", 10, 40, 20, "feature/ABC-1001-validation", "Switch my work to ABC-1003.")
        self.assertEqual(self.jira_minutes(self.build()), {A: 40, C: 20})
        self.assertEqual(self.draft_minutes(self.draft()), {A: 40, C: 20})

    def test_compare_keeps_A_active(self):
        self.turn("s1", 10, 0, 20, "feature/ABC-1001-validation", "Continue the order form validation.")
        self.turn("s1", 10, 20, 20, "feature/ABC-1001-validation", "Compare ABC-1003 with ABC-1001.")
        self.turn("s1", 10, 40, 20, "feature/ABC-1001-validation", "Keep going.")
        self.assertEqual(self.jira_minutes(self.build()), {A: 60})

    def test_no_clear_initial_selection_stays_pending_with_the_smallest_fix(self):
        self.turn("s1", 10, 0, 20, "main", "Continue the order form validation.")
        self.turn("s1", 10, 20, 20, "main", "See https://acme.test/browse/ABC-1003 for context.")
        self.turn("s1", 10, 40, 20, "main", "Switch my work to ABC-1003.")
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {C: 20})
        pend = [h for h in res["attribution"]["held"] if h["state"] == "pending"]
        self.assertEqual(sum(h["minutes"] for h in pend), 40)
        self.assertIn("active:", pend[0]["reason"])  # the smallest existing way to confirm: an active: line
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {C: 20})
        self.assertEqual(sum(h["minutes"] for h in d["held"]), 40)

    def test_a_named_ticket_while_another_is_active_asks_instead_of_switching(self):
        self.turn("s1", 10, 0, 30, "feature/ABC-1001-validation", "Continue the order form validation.")
        self.turn("s1", 10, 30, 20, "feature/ABC-1001-validation", "Does ABC-1003 have the same bug?")
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 30})
        pend = [h for h in res["attribution"]["held"] if h["state"] == "pending"]
        self.assertEqual(sum(h["minutes"] for h in pend), 20)
        self.assertIn("active: 2026-11-04 10:30 ABC-1003 in %s" % REPO, pend[0]["reason"])  # ready to paste
        self.pick("active: 2026-11-04 10:30 ABC-1003 in %s" % REPO)  # as the hint gives it
        self.assertEqual(self.jira_minutes(self.build()), {A: 30, C: 20})


# =============================================================================== AC-04

class AC04WorktreesRestartRecovery(Pipeline):
    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, []), C: ("In Development", True, [])})
        self.my_branch(A, "feature/ABC-1001-validation")

    def scenario(self):
        self.turn("s1", 10, 0, 30, "feature/ABC-1001-validation", "Continue the order form validation.")
        self.turn("s2", 10, 0, 30, "main", "Look at the retry flow.", repo=WT2)
        self.turn("s3", 11, 0, 30, "main", "Keep going.", repo=WT2)  # WT2 restarted: a new session
        self.turn("s4", 11, 0, 30, "main", "Check how main does it.")  # REPO restarted too
        self.recovered_copy("s1")
        self.recovered_copy("s3")

    def test_selections_stay_per_worktree_and_minutes_count_once(self):
        self.scenario()
        self.pick("active: 2026-11-04 10:00 ABC-1003 in %s" % WT2)  # chosen in WT2 only
        res = self.build()
        mins = self.jira_minutes(res)
        self.assertEqual(mins, {A: 30, C: 30})
        self.assertLessEqual(sum(mins.values()), 60)  # the union of the busy time: 10:00-10:30 and 11:00-11:30
        again = self.build()
        self.assertEqual([(e["ticket"], e["minutes"], e.get("start_hhmm")) for e in again["entries"]],
                         [(e["ticket"], e["minutes"], e.get("start_hhmm")) for e in res["entries"]])
        d1, d2 = self.draft(), self.draft()
        self.assertEqual(d1["hash"], d2["hash"])
        self.assertEqual(self.draft_minutes(d1), {A: 30, C: 30})

    def test_without_the_scoped_pick_the_other_worktree_waits(self):
        self.scenario()
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 30})
        self.assertEqual(sum(h["minutes"] for h in res["attribution"]["held"] if h["state"] == "pending"), 30)

    def test_recovered_copies_add_no_turns(self):
        self.turn("s1", 10, 0, 30, "feature/ABC-1001-validation", "Continue the order form validation.")
        before = self.jira_minutes(self.build())
        self.recovered_copy("s1")
        a = self.agent()
        self.assertEqual(len([e for e in a.day_events(D) if e.get("event") == "user-prompt"]), 1)
        self.assertEqual(self.jira_minutes(self.build()), before)

    def test_log_scopes_the_pick_to_the_worktree_it_runs_in(self):
        from chitragupta import cli, common, timesheet as T
        wt = os.path.join(self.home, "wt-c")
        os.makedirs(os.path.join(wt, ".git"))
        sub = os.path.join(wt, "src")
        os.makedirs(sub)
        old = os.getcwd()
        os.chdir(sub)
        try:
            self.assertEqual(cli.main(["log", "active:", "2026-11-04", "10:00", "ABC-1003"]), 0)
        finally:
            os.chdir(old)
        text = open(common.hp("inbox.md"), encoding="utf-8").read()
        line = [x for x in text.splitlines() if x.startswith("active:")][-1]
        d = T.parse_directive(line, D)
        self.assertEqual(common.norm_path(d["ctx"]), common.norm_path(wt))
        cal = {}
        T.apply_directive(cal, d)
        self.assertEqual(cal["active"][D][0]["ctx"], d["ctx"])


# =============================================================================== AC-05

class AC05CompletedTicketPR(Pipeline):
    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, []),
                   DD: ("Development Completed", True, [(9, 0, "In Development", "Development Completed")])})
        self.turn("s1", 10, 0, 60, "feature/ABC-1001-validation", "Work on the order form validation.")

    def prep(self):
        self.turn("s2", 11, 0, 10, "feature/ABC-1004-export", "Prepare the PR for ABC-1004.")
        self.turn("s2", 11, 10, 10, "feature/ABC-1004-export", "Push it and open the PR.")

    def test_my_pr_that_day_any_target(self):
        self.prep()
        for target in ("release/2026.11", "feature/ABC-1004-base"):
            with self.subTest(target=target):
                self.prs([{"number": 7, "created_at": iso(D, 11, 18), "ticket": DD, "branch": "feature/ABC-1004-export",
                           "target": target}])
                self.assertEqual(self.draft_minutes(self.draft()), {A: 60, DD: 20})

    def test_an_unambiguous_title_links_it(self):
        self.prep()
        self.prs([{"number": 11, "created_at": iso(D, 11, 18), "title": "ABC-1004 Export the order list",
                   "branch": "feature/export-list", "target": "main"}])
        self.assertEqual(self.draft_minutes(self.draft()), {A: 60, DD: 20})

    def test_zero_for_d_without_a_qualifying_pr(self):
        self.prep()
        cases = {
            "someone else's PR": [{"number": 8, "created_at": iso(D, 11, 18), "branch": "feature/ABC-1004-export",
                                   "target": "main", "by": ["github", "github.com", "202"]}],
            "my old PR": [{"number": 5, "created_at": iso("2026-10-28", 15, 0), "branch": "feature/ABC-1004-export",
                           "target": "main"}],
            "a target-only match": [{"number": 9, "created_at": iso(D, 11, 18), "branch": "feature/cleanup",
                                     "target": "release/ABC-1004"}],
            "a title naming two tickets": [{"number": 10, "created_at": iso(D, 11, 18), "branch": "feature/both",
                                            "title": "ABC-1004 and ABC-1001 together", "target": "main"}],
        }
        for name, items in cases.items():
            with self.subTest(name):
                self.prs(items)
                d = self.draft()
                self.assertEqual(self.draft_minutes(d), {A: 60})
                self.assertNotIn(DD, json.dumps(d["entries"]))

    def test_the_pr_itself_adds_no_minutes(self):
        self.prs([{"number": 7, "created_at": iso(D, 11, 18), "branch": "feature/ABC-1004-export", "target": "main"}])
        self.assertEqual(self.draft_minutes(self.draft()), {A: 60})  # no measured preparation: nothing for D


# =============================================================================== AC-06

class AC06StatusChangesAndRefresh(Pipeline):
    def setUp(self):
        super().setUp()
        self.hist = [(9, 0, "To Do", "In Development"), (12, 0, "In Development", "Development Completed")]
        self.jira({DD: ("Development Completed", True, self.hist)})
        self.turn("s1", 10, 0, 35, "feature/ABC-1004-export", "Work on ABC-1004: the export.")
        self.turn("s1", 14, 0, 20, "feature/ABC-1004-export", "Prepare the PR for ABC-1004.")

    def test_morning_kept_afternoon_pending_until_proof_then_once(self):
        self.prs([], status="partial")
        d1 = self.draft()
        self.assertEqual(self.draft_minutes(d1), {DD: 35})
        held = [h for h in d1["held"] if h.get("ticket") == DD]
        self.assertEqual([(h["state"], h["minutes"]) for h in held], [("pending", 20)])
        self.assertIn("incomplete PR read", held[0]["reason"])
        self.prs([{"number": 21, "created_at": iso(D, 14, 25), "branch": "feature/ABC-1004-export",
                   "target": "release/2026.11"}])
        d2, d3 = self.draft(), self.draft()
        self.assertEqual(self.draft_minutes(d2), {DD: 55})
        self.assertEqual(len(d2["entries"]), 1)
        self.assertEqual(d2["hash"], d3["hash"])
        self.assertNotEqual(d1["hash"], d2["hash"])

    def test_a_posted_morning_is_not_posted_again_on_refresh(self):
        self.lines(DD, [(10, 0, 10, 30, "Updated the export mapping.")])
        self.prs([], status="partial")
        d1 = self.draft()
        fj = self.fake_jira()
        self.assertTrue(self.post(d1["hash"])["ok"])
        self.prs([{"number": 21, "created_at": iso(D, 14, 25), "branch": "feature/ABC-1004-export", "target": "main"}])
        d2 = self.draft()
        self.assertEqual(d2["entries"][0]["minutes"], 35)  # the posted entry stays as it was posted
        # the 20m settled since is a follow-up entry; nothing describes it yet, so it needs a description first
        from chitragupta import jirapost
        self.assertEqual([(jirapost.entry_id(e), e["minutes"]) for e in d2["entries"]], [(DD, 35), (DD + "#2", 20)])
        self.assertTrue(d2["entries"][1].get("needs_comment"))
        r = self.post(d2["hash"])
        self.assertEqual([x["status"] for x in r["results"]], ["skipped-already-posted", "needs-description"])
        self.assertEqual(len(fj.posts), 1)

    def test_an_assignment_transfer(self):
        from chitragupta import common
        rec = common.read_json(common.hp("data", "jira", "_worklog", "tickets.json"))
        rec["issues"][A] = {"status": "In Development", "status_id": "", "assignee_me": False, "history": True,
                            "status_history": [],
                            "assignee_history": [{"at": iso(D, 13, 0), "from_id": ME, "to_id": OTHER}]}
        common.write_json(common.hp("data", "jira", "_worklog", "tickets.json"), rec)
        self.turn("s2", 11, 0, 30, "feature/ABC-1001-validation", "Work on ABC-1001: the validation.")
        self.turn("s2", 15, 0, 30, "feature/ABC-1001-validation", "Continue ABC-1001.")
        self.prs([], status="partial")
        res = self.build()
        self.assertEqual(self.jira_minutes(res).get(A), 30)  # before 13:00 it was yours, after it is a colleague's
        later = [h for h in res["attribution"]["held"] if A in h["reason"]]  # not yours: kept out, no ticket
        self.assertEqual([(h["state"], h["ticket"], h["minutes"]) for h in later], [("held", None, 30)])


class AC06WorkdayCrossingMidnight(Pipeline):
    def test_after_midnight_is_the_same_workday_and_status_at_the_time_counts(self):
        from chitragupta import common
        self.clock(NEXT, 7, 30)  # the work day (07:00 to 07:00) is over
        common.write_json(common.hp("data", "jira", "_worklog", "tickets.json"), {
            "v": 1, "read_at": iso(NEXT, 7, 10), "binding": ME, "complete": True, "error": None, "issues": {
                A: {"status": "Development Completed", "status_id": "", "assignee_me": True, "history": True,
                    "assignee_history": [], "status_history": [
                        {"at": iso(D, 9, 0), "from": "To Do", "to": "In Development"},
                        {"at": iso(NEXT, 0, 0), "from": "In Development", "to": "Development Completed"}]}}})
        self.turn("s1", 23, 30, 60, "feature/ABC-1001-validation", "Work on ABC-1001: the late fix.")
        self.prs([], fetched_at=iso(NEXT, 7, 15))  # a complete read after the day: no PR of yours
        res = self.agent().jwl.build(D, facts=None, condense=False, delivery=False)
        self.assertEqual(self.jira_minutes(res), {A: 30})
        held = [h for h in res["attribution"]["held"] if h.get("ticket") == A]
        self.assertEqual([(h["state"], h["minutes"]) for h in held], [("held", 30)])
        self.assertEqual(res["entries"][0]["start_hhmm"], "23:30")

    def test_a_pick_and_a_manual_start_after_midnight(self):
        from chitragupta import common, worklogattr
        cal = {"active": {D: [{"ticket": C, "start": "00:10"}]}}
        p = worklogattr.picks(cal, D, common.load_config())
        self.assertEqual(p[0]["at"], at(NEXT, 0, 10))
        self.assertEqual(common.workday_instant(D, "06:59", {"day_starts_at": "07:00"}), at(NEXT, 6, 59))
        self.assertEqual(common.workday_instant(D, "07:00", {"day_starts_at": "07:00"}), at(D, 7, 0))


# =============================================================================== AC-07

class AC07UnconfirmedOrStale(Pipeline):
    LEGACY = [{"ticket": A, "minutes": 360, "start_hhmm": "10:30", "desc": "Worked on the order form."},
              {"ticket": B, "minutes": 120, "start_hhmm": "16:30", "desc": "Reviewed the rule engine."}]

    def setUp(self):
        super().setUp()
        from chitragupta import common
        self.turn("s1", 10, 0, 50, "feature/ABC-1001-validation", "Start the order form validation change.")
        self.turn("s1", 10, 50, 25, "feature/ABC-1002-rules", "Check how the rules work on their branch.")
        self.turn("s1", 11, 15, 15, "feature/ABC-1001-validation", "Apply it here.")
        common.write_json(common.hp("data", "timesheets", D + ".json"),
                          {"day": D, "status": "sent", "entries": self.LEGACY})

    def test_unconfirmed_profile_blocks_and_explains(self):
        from chitragupta import jirapost
        self.set_cfg(lambda c: c["profile"].update(accounts=[GH_ME]))
        self.jira({A: ("In Development", True, []), B: ("In Development", False, [])})
        d = self.draft()
        self.assertEqual(d["entries"], [])
        self.assertIn("no Jira account is confirmed", d["blocked"])
        table = jirapost.table([d], self.cfg())
        self.assertIn("no Jira account is confirmed", table)
        self.assertEqual(sum(h["minutes"] for h in d["held"]), 90)  # measured, never 480
        fj = self.fake_jira()
        r = self.post(d["hash"])
        self.assertEqual(fj.posts, [])
        self.assertEqual(r["results"], [])
        self.set_cfg(lambda c: c["profile"].update(accounts=[{"provider": "jira", "instance": "acme.test", "id": ME},
                                                             GH_ME]))
        self.assertEqual(self.draft_minutes(self.draft()), {A: 90})  # fresh evidence resolves it

    def test_stale_evidence_keeps_everything_pending(self):
        self.jira({A: ("In Development", True, []), B: ("In Development", False, [])}, read_at=iso(D, 10, 30))
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {A: 30})  # 10:00-10:30 is covered by the 10:30 read
        self.assertNotIn(B, json.dumps(d["entries"]))
        pend = [h for h in d["held"] if h["state"] == "pending"]
        self.assertEqual(sum(h["minutes"] for h in pend), 60)
        self.assertIn("waiting for a Jira read", pend[0]["reason"])
        self.jira({A: ("In Development", True, []), B: ("In Development", False, [])}, read_at=iso(D, 19, 0))
        self.assertEqual(self.draft_minutes(self.draft()), {A: 90})

    def test_the_legacy_sheet_never_reaches_a_post(self):
        self.jira({A: ("In Development", True, []), B: ("In Development", False, [])})
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {A: 90})
        self.assertNotIn("Worked on the order form", json.dumps(d))
        fj = self.fake_jira()
        self.assertTrue(self.post(d["hash"])["ok"])
        self.assertEqual([(p["issue_key"], p["time_spent"]) for p in fj.posts], [(A, "1h 30m")])

    def test_disabled_integration_is_labelled_an_estimate(self):
        self.set_cfg(lambda c: c["jira_worklog"]["attribution"].update(enabled=False))
        d = self.draft()
        self.assertIn("estimate", d.get("estimate_note") or "")
        self.set_cfg(lambda c: c["jira_worklog"]["attribution"].update(enabled=True) or
                     c["mcp"]["jira"].update(enabled=False))
        d = self.draft()
        self.assertIn("the Jira MCP is off", d.get("estimate_note") or "")


# =============================================================================== AC-08

class AC08DescriptionsFromTodaysEvidenceOnly(Pipeline):
    def setUp(self):
        super().setUp()
        from chitragupta import common, jirapost
        from chitragupta.store import Store
        self.jira({A: ("In Development", True, [])})
        self.turn("s1", 10, 0, 60, "feature/ABC-1001-validation", "Trace where the order stops.")
        st = Store()  # an older finding says it was fixed
        st.ticket(A).setdefault("items", {})["i1"] = {"kind": "fix", "title": "Fixed the export retry",
                                                      "date": "2026-10-20", "time": "11:00"}
        st.touch_ticket(A)
        st.save()
        self.evening(status=[(A, 15, 0, "In Development", "QA", OTHER)])  # a colleague moved it to QA
        old = jirapost.build("2026-11-03", common.load_config(), rows=[
            {"ticket": A, "minutes": 60, "start": "10:00", "desc": "Checked the export."}], source="given")
        jirapost.save(old)
        jirapost.edit("2026-11-03", A, common.load_config(), comment="Verified the fix in QA and documented it.")

    def test_only_the_investigation_is_described(self):
        self.lines(A, [(10, 0, 10, 55, "Compared the existing implementation with the current flow.")])
        d = self.draft()
        c = self.comment(d, A)
        self.assertEqual(c, "Compared the existing implementation with the current flow.")
        for bad in ("Fixed", "fix", "QA", "Verified", "verified"):
            self.assertNotIn(bad, c)

    def test_the_model_cannot_add_claims_from_examples_or_history(self):
        from chitragupta import common
        common.write_json(common.wl("config.json"), dict(self.cfg(), jira_worklog=dict(
            self.cfg()["jira_worklog"], description_examples=["Raised a PR to the release branch."])))
        from chitragupta.store import Store
        st = Store()  # only a session note: it needs condensing
        st.day(D).setdefault("tickets", {})[A] = {"minutes": 60, "what_i_did": [
            {"time": "10:10", "text": "looked at the export job logs to see where the stuck order stops"}]}
        st.touch_day(D)
        st.save()
        self.model_answer = lambda stdin: {"descriptions": [{"i": 0, "text": "Verified the fix in QA and raised a PR."}]}
        res = self.agent().jwl.build(D, facts="cached", condense="model", delivery=False)
        self.assertEqual(len(self.model_calls), 1)
        stdin = self.model_calls[0][1]
        self.assertIn("Verified the fix in QA and documented it.", stdin)  # your edited wording, as an example
        self.assertIn("Raised a PR to the release branch.", stdin)
        self.assertIn("take no facts from them", stdin)
        e = res["entries"][0]
        self.assertTrue(e.get("needs_description"))  # the claim was rejected and nothing else describes it
        d = self.draft()
        self.assertTrue(d["entries"][0].get("needs_comment"))
        self.assertEqual(d["entries"][0]["comment"], "")
        self.model_answer = lambda stdin: {"descriptions": [{"i": 0, "text": "Checked the export job logs for the "
                                                                              "stuck order."}]}
        from chitragupta import common as cm
        os.remove(cm.wl("cache", "condense", D + ".json"))  # the rejected answer was cached as "nothing usable"
        self.agent().jwl.build(D, facts="cached", condense="model", delivery=False)
        self.assertEqual(self.comment(self.draft(), A), "Checked the export job logs for the stuck order.")

    def test_a_comment_edit_survives_rebuilds_and_review_is_required_when_content_changes(self):
        from chitragupta import jirapost
        self.lines(A, [(10, 0, 10, 55, "Compared the existing implementation with the current flow.")])
        d0 = self.draft()
        d1 = jirapost.edit(D, A, self.cfg(), comment="Compared the export flow with the current implementation.")
        self.assertNotEqual(d0["hash"], d1["hash"])
        d2 = self.draft()  # rebuild
        self.assertEqual(self.comment(d2, A), "Compared the export flow with the current implementation.")
        self.assertEqual(d2["hash"], d1["hash"])
        self.turn("s1", 14, 0, 30, "feature/ABC-1001-validation", "Continue the trace.")  # content changes
        d3 = self.draft()
        self.assertEqual(self.comment(d3, A), "Compared the export flow with the current implementation.")
        self.assertEqual(self.draft_minutes(d3), {A: 90})
        self.assertNotEqual(d3["hash"], d2["hash"])  # the old hash no longer posts
        fj = self.fake_jira()
        self.assertFalse(self.post(d2["hash"])["ok"])
        self.assertEqual(fj.jobs, [])

    def test_an_evidence_free_row_needs_a_description_before_posting(self):
        from chitragupta import jirapost
        d = self.draft()
        e = d["entries"][0]
        self.assertTrue(e.get("needs_comment"))
        self.assertEqual(e["comment"], "")
        self.assertIn("Add a description", jirapost.table([d], self.cfg()))
        pv = __import__("chitragupta.jiraworklog", fromlist=["x"]).preview(D)
        self.assertEqual(pv["entries"][0]["description"], "Add a description")
        fj = self.fake_jira()
        r = self.post(d["hash"])
        self.assertFalse(r["ok"])
        self.assertEqual([x["status"] for x in r["results"]], ["needs-description"])
        self.assertEqual(fj.jobs, [])  # nothing is read or written
        with self.assertRaises(jirapost.DraftError):
            jirapost.edit(D, A, self.cfg(), comment="Add a description")
        d2 = jirapost.edit(D, A, self.cfg(), comment="Traced where the order stopped.")
        self.assertTrue(self.post(d2["hash"])["ok"])
        self.assertEqual(fj.posts[0]["comment"], "Traced where the order stopped.")


class DescriptionFixtures(Pipeline):
    """The synthetic evidence -> description examples (tests/fixtures/worklog_descriptions.json): a single allocated
    line is used as it is, and each example passes the claim guard against its own evidence and only that."""

    def test_examples(self):
        from chitragupta import jiraworklog as J
        cases = json.load(open(EXAMPLES, encoding="utf-8"))
        self.assertEqual([c["description"] for c in cases], list(J.EXAMPLES))
        for c in cases:
            with self.subTest(c["description"]):
                self.assertEqual(J.unsupported_claims(c["description"], " | ".join(c["evidence"])), [])
                self.assertFalse(J.line_ok(c["description"], A))
                verb = c["description"].split()[0]
                self.assertIn(verb, ("Checked", "Traced", "Reproduced", "Updated", "Verified", "Documented", "Raised",
                                     "Compared"))
                self.assertLessEqual(len(re.findall(r"[.!?](?:\s|$)", c["description"])), 2)  # one or two sentences
        self.assertEqual(J.unsupported_claims("Raised a PR to the release branch.", "Checked the release changes."),
                         ["PR"])
        self.assertEqual(J.unsupported_claims("Verified the fix.", "status moved to Ready for Testing"),
                         ["fix", "test"])


# =============================================================================== AC-09

class AC09AlreadyLogged(Pipeline):
    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, [])})
        self.turn("s1", 10, 0, 90, "feature/ABC-1001-validation", "Work on ABC-1001: the validation.")
        self.lines(A, [(10, 0, 11, 25, "Updated the mapping and verified that the sample order completed locally.")])

    def test_my_logged_time_is_taken_off_a_colleagues_is_not(self):
        facts = self.evening(worklogs=[(A, 9, 0, 30, ME), (A, 10, 0, 60, OTHER)])
        self.assertEqual([(w["ticket"], w["minutes"]) for w in facts["worklogs"]], [(A, 30)])
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {A: 60})
        e = d["entries"][0]
        # Jira also holds the colleague's 1h at 10:00: never your duplicate; your 30m at 09:00 is not this entry
        fj = self.fake_jira(remote={A: [
            {"id": "1", "started": iso(D, 9, 0), "time_spent_seconds": 1800, "author": {"account_id": ME}},
            {"id": "2", "started": e["started"], "time_spent_seconds": 3600, "author": {"account_id": OTHER}}]})
        r = self.post(d["hash"])
        self.assertTrue(r["ok"], r)
        self.assertEqual([(p["issue_key"], p["time_spent"]) for p in fj.posts], [(A, "1h")])

    def test_manual_time_with_a_start_does_not_double_count(self):
        self.pick_time = "time: 2026-11-04 11:00 30m ABC-1001 Synced with the team on the rollout."
        from chitragupta import common, timesheet as T
        cal = {}
        T.apply_directive(cal, T.parse_directive(self.pick_time, D))
        common.write_json(common.hp("data", "calendar.json"), cal)
        res = self.build()
        self.assertEqual(self.jira_minutes(res), {A: 90})  # 60 measured outside 11:00-11:30 + your 30
        manual = [e for e in res["entries"] if e.get("manual")]
        self.assertEqual([e["minutes"] for e in manual], [30])


# =============================================================================== AC-10

class AC10ViewsReviewAndPosting(Pipeline):
    def setUp(self):
        super().setUp()
        self.jira({A: ("In Development", True, [(9, 0, "To Do", "In Development")]),
                   B: ("In Development", False, [])})
        self.turn("s1", 10, 0, 50, "feature/ABC-1001-validation", "Start the order form validation change.")
        self.turn("s1", 10, 50, 25, "feature/ABC-1002-rules",
                  "Check ABC-1002 to confirm how the validation works for ABC-1001.")
        self.turn("s1", 11, 15, 15, "feature/ABC-1001-validation", "Apply the missing check here.")
        self.lines(A, [(10, 0, 10, 45, "Reproduced the issue in QA and traced where the order stopped.")])

    def test_every_exit_shows_the_same_decision(self):
        from chitragupta import cli, jirapost, jiraworklog, mcpjobs, mcpserver
        real = mcpjobs.jira_evening
        mcpjobs.jira_evening = lambda day, tickets, cfg, health: {"comments": [], "worklogs": [], "status_changes": []}
        self.addCleanup(setattr, mcpjobs, "jira_evening", real)
        pv = jiraworklog.preview(D)
        self.assertEqual([(e["ticket"], e["minutes"]) for e in pv["entries"]], [(A, 90)])
        sheet = self.agent().jwl.run_day(D, "first", send=False)
        self.assertEqual([(e["ticket"], e["minutes"]) for e in sheet["entries"]], [(A, 90)])
        text, _ = cli.preview(D, self.cfg())
        self.assertIn("ABC-1001", text)
        self.assertNotIn(B, text)
        d = self.draft()
        self.assertEqual(self.draft_minutes(d), {A: 90})
        self.assertIn("1h 30m", jirapost.table([d], self.cfg()))
        day = mcpserver.tool_get_day({"date": D}, self.cfg())
        part = day.split("attributed now", 1)[1]
        self.assertIn("ABC-1001 1h 30m", part)
        self.assertNotIn(B + " ", part)
        self.assertEqual(pv["entries"][0]["description"], self.comment(d, A))

    def test_edit_old_hash_lost_answer_retry_and_concurrent_submit(self):
        from chitragupta import jirapost
        d0 = self.draft()
        d1 = jirapost.edit(D, A, self.cfg(), comment="Reproduced the issue in QA and traced where the order stopped, "
                                                      "comparing it with a related branch.")
        self.assertNotEqual(d0["hash"], d1["hash"])
        fj = self.fake_jira(lose=True)
        r = self.post(d0["hash"])  # the hash you reviewed before the edit
        self.assertFalse(r["ok"])
        self.assertIn("changed since you reviewed it", r["error"])
        self.assertEqual(fj.jobs, [])
        r = self.post(d1["hash"])  # Jira adds it, the answer is lost
        self.assertEqual([x["status"] for x in r["results"]], ["unknown"])
        self.assertEqual(len(fj.remote[A]), 1)
        with self.assertRaises(jirapost.DraftError):  # an unresolved entry can't be retimed
            jirapost.edit(D, A, self.cfg(), time_spent="1h")
        r = self.post(d1["hash"])  # retry: Jira is read first and the entry is found
        self.assertEqual([x["status"] for x in r["results"]], ["skipped-duplicate"])
        self.assertEqual(len(fj.posts), 1)
        self.assertEqual(len(fj.remote[A]), 1)

    def test_concurrent_submits_post_once(self):
        d = self.draft()
        fj = self.fake_jira(slow=0.3)
        out = []
        ts = [threading.Thread(target=lambda: out.append(self.post(d["hash"]))) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(30)
        self.assertEqual(len(fj.posts), 1)
        self.assertEqual(sorted(r["results"][0]["status"] for r in out), ["posted", "skipped-already-posted"])


# =============================================================================== AC-11 / AC-12

class AC11CachedPathsAndCallCounts(Pipeline):
    def setUp(self):
        super().setUp()
        from chitragupta.safety import commands
        self.cmds = []
        real = commands.run

        def counted(argv, purpose, *a, **k):
            self.cmds.append(list(argv))
            return real(argv, purpose, *a, **k)
        commands.run = counted
        self.addCleanup(setattr, commands, "run", real)

    def busy_completed_day(self, n=100):
        """n completed tickets, each with a short measured preparation interval and a PR of yours that day."""
        issues = {A: ("In Development", True, [])}
        prs = []
        for k in range(n):
            key = "ABC-%d" % (2000 + k)
            issues[key] = ("Development Completed", True, [(8, 0, "In Development", "Development Completed")])
            h, m = divmod(9 * 60 + k * 5, 60)
            self.turn("p%d" % k, h, m, 5, "feature/%s-prep" % key, "Prepare the PR for %s." % key)
            prs.append({"number": 100 + k, "created_at": iso(D, 18, 0), "branch": "feature/%s-prep" % key,
                        "target": "main"})
        self.jira(issues)
        self.prs(prs)

    def test_a_hundred_completed_intervals_read_the_ledgers_once(self):
        self.busy_completed_day()
        a = self.agent()
        res = a.jwl.build(D, facts=None, condense=False, delivery=False)
        self.assertEqual(len(res["entries"]), 100)
        self.assertEqual(a.jwl.ledger_reads, 1)
        a.jwl.build(D, facts=None, condense=False, delivery=False)  # unchanged rebuild: nothing read again
        self.assertEqual(a.jwl.ledger_reads, 1)
        self.assertEqual(self.forbidden, [])
        self.assertEqual(self.model_calls, [])
        self.assertEqual(self.cmds, [])

    def test_cached_preview_and_unchanged_rebuild_make_no_calls_and_match_a_clean_rebuild(self):
        from chitragupta import jirapost, jiraworklog
        self.jira({A: ("In Development", True, [])})
        self.turn("s1", 10, 0, 60, "feature/ABC-1001-validation", "Work on ABC-1001: the validation.")
        self.lines(A, [(10, 0, 10, 55, "Checked the release changes and raised a PR to the release branch.")])
        self.prs([])
        d1 = self.draft()
        p1 = jiraworklog.preview(D)
        d2 = jirapost.ensure(D, self.cfg())
        p2 = jiraworklog.preview(D)
        self.assertEqual(d1["hash"], d2["hash"])
        self.assertEqual(p1["text"], p2["text"])
        self.assertEqual((self.forbidden, self.model_calls, self.cmds), ([], [], []))
        # a change appears on the next rebuild
        self.turn("s1", 14, 0, 30, "feature/ABC-1001-validation", "Continue ABC-1001.")
        d3 = jirapost.ensure(D, self.cfg())
        self.assertEqual(self.draft_minutes(d3), {A: 90})
        # and equals a clean rebuild from nothing saved
        os.remove(jirapost.draft_path(D))
        clean = jirapost.ensure(D, self.cfg())
        self.assertEqual(clean["hash"], d3["hash"])

    def test_a_range_reads_shared_inputs_once(self):
        """AC-12: /cg:worklog --from --to (jirapost.ensure_range) builds every day from one Agent: one PR-ledger
        read and one Jira-record read for the range, the same drafts as day by day."""
        from chitragupta import agent, jirapost, worklogattr
        self.busy_completed_day(n=20)
        days = ["2026-11-02", "2026-11-03", D]
        one_by_one = [jirapost.ensure(d, self.cfg(), rebuild=True)["hash"] for d in days]
        counts = {"ledgers": 0, "evidence": 0, "agents": 0}
        real = (worklogattr.ledgers, worklogattr.Evidence.__init__, agent.Agent.__init__)

        def ledgers():
            counts["ledgers"] += 1
            return real[0]()

        def evidence(s, *a, **k):
            counts["evidence"] += 1
            return real[1](s, *a, **k)

        def agent_init(s, *a, **k):
            counts["agents"] += 1
            return real[2](s, *a, **k)
        worklogattr.ledgers, worklogattr.Evidence.__init__, agent.Agent.__init__ = ledgers, evidence, agent_init
        try:
            ranged = jirapost.ensure_range(days, self.cfg(), rebuild=True)
        finally:
            worklogattr.ledgers, worklogattr.Evidence.__init__, agent.Agent.__init__ = real
        self.assertEqual([d["hash"] for d in ranged], one_by_one)
        self.assertEqual(counts, {"ledgers": 1, "evidence": 1, "agents": 1})
        self.assertEqual((self.forbidden, self.model_calls, self.cmds), ([], [], []))

    def test_the_benchmark_dataset_is_deterministic(self):
        from scripts import bench_worklog
        a = bench_worklog.dataset_signature(days=2, seed=7)
        b = bench_worklog.dataset_signature(days=2, seed=7)
        self.assertEqual(a, b)


# =============================================================================== resolver and intent units

class IntentUnits(unittest.TestCase):
    def test_worklog_intent(self):
        from chitragupta import common
        P = ["ABC"]
        cases = {
            "Switch my work to ABC-1003.": ("switch", "ABC-1003"),
            "Switching to ABC-1003 now: start the retry change.": ("switch", "ABC-1003"),
            "Continue the ABC-1004 cleanup.": ("switch", "ABC-1004"),
            "Compare ABC-1003 with ABC-1001.": ("reference", None),
            "Check ABC-1002 to confirm how the validation works for ABC-1001.": ("reference", None),
            "Look at ABC-1003": ("reference", None),
            "Prepare the PR for ABC-1004.": ("named", "ABC-1004"),
            "Does ABC-1003 have the same bug?": ("named", "ABC-1003"),
            "See https://acme.test/browse/ABC-1003 for context.": (None, None),
            "Run `pytest -k ABC-1003`": (None, None),
            "Why?\n<pasted_content>Switch to ABC-1003 now</pasted_content>": (None, None),
        }
        for text, want in cases.items():
            with self.subTest(text):
                self.assertEqual(common.worklog_intent(text, P)[:2], want)


if __name__ == "__main__":
    unittest.main()
