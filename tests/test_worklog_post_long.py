"""A long typed /cg:worklog-post: the agent lock it holds, its time budget, and another run meanwhile.

One typed command may run many post jobs. It keeps the agent lock fresh before each job and stops when another run has
taken the lock over; it starts no new job once its time (jirapost.POST_BUDGET_S) is used, and the entries it did not
start stay free (no ledger record); and right before an entry's post it reads the ledger again, so an entry another
run posted or tried meanwhile is never sent twice.

Synthetic data only (ABC-…, acme.test); a fake Jira; no MCP server, Slack or model is called."""
import json
import os
import time
import unittest

from tests.test_jira_worklog_post import DAY, Base

ADD = "mcp__mcp-atlassian__jira_add_worklog"
GET = "mcp__mcp-atlassian__jira_get_worklog"


class LongPost(Base):
    def setUp(self):
        super().setUp()
        from chitragupta import jirapost
        self.now = [1000.0]
        real = jirapost._clock
        jirapost._clock = lambda: self.now[0]
        self.addCleanup(setattr, jirapost, "_clock", real)

    def fake(self, read_s=10, post_s=60, during=None):
        """mcpjobs.run as a fake Jira: the read job takes read_s, each post job post_s (on the test clock); during(n,
        args) runs inside the n-th post job (1-based), before Jira answers."""
        from chitragupta import common, mcpjobs
        self.jobs, self.posts = [], []
        wids = iter(range(50001, 50100))

        def run(job, servers, reads, writes, task, schema, cfg, health, day=None, max_turns=5, **kw):
            self.jobs.append(job)
            if job == "jira-worklog-check":
                self.now[0] += read_s
                return {"calls": [{"name": GET, "input": {"issue_key": k}, "is_error": False,
                                   "result": json.dumps({"worklogs": []})} for k in ("ABC-1001", "ABC-1002")],
                        "result": '{"done": true}'}
            args = common.read_json(kw["post_pin"])["args"]
            self.posts.append(args["issue_key"])
            if during:
                during(len(self.posts), args)
            self.now[0] += post_s
            return {"calls": [{"name": ADD, "input": args, "is_error": False,
                               "result": json.dumps({"worklog": {"id": str(next(wids))}})}], "result": '{"done": true}'}
        mcpjobs.run = run

    def post(self, h):
        from chitragupta import jirapost
        return jirapost.post({"from": DAY, "to": DAY, "hash": h}, gate=lambda a: (None, {}))

    def lock_path(self):
        from chitragupta import common
        return common.wl("locks", "agent.lock")

    def ledger_of(self, key):
        from chitragupta import jirapost
        return [r for r in jirapost.load_ledger().values() if r.get("issue_key") == key]


class LockKeptAndChecked(LongPost):
    def test_the_lock_is_refreshed_before_each_job(self):
        ages = []

        def during(n, args):
            p = self.lock_path()
            ages.append(time.time() - os.path.getmtime(p))
            old = time.time() - 25 * 60  # this job ran long: the lock looks 25 minutes old when it ends
            os.utime(p, (old, old))
        d = self.draft()
        self.fake(during=during)
        res = self.post(d["hash"])
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(ages), 2)
        self.assertLess(ages[1], 60)  # refreshed before the second job, so it never reaches LOCK_STALE_S

    def test_a_run_whose_lock_was_taken_over_stops_and_saves_nothing(self):
        from chitragupta import agent, common
        other = []

        def during(n, args):
            if n == 1:  # this run looked stale: another run deletes its lock and takes it
                old = time.time() - agent.LOCK_STALE_S - 60
                os.utime(self.lock_path(), (old, old))
                b = agent.Lock()
                self.assertTrue(b.acquire())
                other.append(b)
                common.write_json(common.wl("health.json"), {"by": "the other run"})
        d = self.draft()
        self.fake(during=during)
        res = self.post(d["hash"])
        self.addCleanup(lambda: other and other[0].release())
        self.assertFalse(res["ok"])
        st = {r["issue_key"]: r for r in res["results"]}
        self.assertEqual(st["ABC-1001"]["status"], "unknown")  # cannot save a receipt after losing the lock
        self.assertEqual(st["ABC-1002"]["status"], "failed")
        self.assertIn("not sent", st["ABC-1002"]["why"])
        self.assertEqual(self.posts, ["ABC-1001"])  # no job after the takeover
        self.assertEqual([r["status"] for r in self.ledger_of("ABC-1001")], ["pending"])
        self.assertEqual(self.ledger_of("ABC-1002"), [])  # never started: nothing freezes it
        self.assertTrue(os.path.exists(self.lock_path()))  # the other run's lock stays
        self.assertEqual(common.read_json(common.wl("health.json")), {"by": "the other run"})  # not overwritten


class TimeBudget(LongPost):
    def test_no_job_starts_once_the_time_is_up_and_the_rest_stays_free(self):
        from chitragupta import jirapost
        d = self.draft()
        self.fake(post_s=jirapost.POST_BUDGET_S)  # the first post uses up the command's time
        res = self.post(d["hash"])
        self.assertFalse(res["ok"])
        st = {r["issue_key"]: r for r in res["results"]}
        self.assertEqual(st["ABC-1001"]["status"], "posted")
        self.assertEqual(st["ABC-1002"]["status"], "failed")
        self.assertIn("not sent", st["ABC-1002"]["why"])
        self.assertIn("type the command again", st["ABC-1002"]["why"])
        self.assertIn("not sent", jirapost.report(res))
        self.assertEqual(self.posts, ["ABC-1001"])
        self.assertEqual(self.ledger_of("ABC-1002"), [])
        # the same reviewed draft, typed again, posts only the rest
        self.assertEqual(jirapost.range_hash([jirapost.load(DAY)]), d["hash"])
        self.fake()
        res = self.post(d["hash"])
        self.assertTrue(res["ok"], res)
        self.assertEqual([r["status"] for r in res["results"]], ["skipped-already-posted", "posted"])
        self.assertEqual(self.posts, ["ABC-1002"])

    def test_an_entry_that_may_be_in_jira_stays_unknown_when_the_time_is_up(self):
        from chitragupta import jirapost
        d = self.draft()
        b = d["entries"][1]
        jirapost._ledger_put(b["hash"], {"day": DAY, "issue_key": b["issue_key"], "time_spent": b["time_spent"],
                                         "started": b["started"], "status": "pending"})
        self.fake(post_s=jirapost.POST_BUDGET_S)
        res = self.post(d["hash"])
        st = {r["issue_key"]: r["status"] for r in res["results"]}
        self.assertEqual(st, {"ABC-1001": "posted", "ABC-1002": "unknown"})
        self.assertEqual([r["status"] for r in self.ledger_of("ABC-1002")], ["pending"])  # kept as it was


class AnotherRunMeanwhile(LongPost):
    def test_an_entry_posted_meanwhile_is_not_posted_again(self):
        from chitragupta import jirapost
        d = self.draft()
        b = d["entries"][1]

        def during(n, args):
            if n == 1:  # another run posts ABC-1002 while this run posts ABC-1001
                jirapost._ledger_put("other-" + b["hash"], {"day": DAY, "issue_key": b["issue_key"],
                                                            "time_spent": b["time_spent"], "started": b["started"],
                                                            "status": "posted", "worklog_id": "47001"})
        self.fake(during=during)
        res = self.post(d["hash"])
        st = {r["issue_key"]: (r["status"], r["worklog_id"]) for r in res["results"]}
        self.assertEqual(st["ABC-1002"], ("skipped-already-posted", "47001"))
        self.assertEqual(self.posts, ["ABC-1001"])
        self.assertTrue(res["ok"], res)

    def test_an_entry_another_run_started_meanwhile_is_left_to_it(self):
        from chitragupta import jirapost
        d = self.draft()
        b = d["entries"][1]

        def during(n, args):
            if n == 1:  # another run has sent ABC-1002 and waits for Jira's answer
                jirapost._ledger_put("other-" + b["hash"], {"day": DAY, "issue_key": b["issue_key"],
                                                            "time_spent": b["time_spent"], "started": b["started"],
                                                            "status": "pending"})
        self.fake(during=during)
        res = self.post(d["hash"])
        st = {r["issue_key"]: r["status"] for r in res["results"]}
        self.assertEqual(st["ABC-1002"], "unknown")
        self.assertEqual(self.posts, ["ABC-1001"])
        self.assertEqual([(h, r["status"]) for h, r in jirapost.load_ledger().items() if r["issue_key"] == "ABC-1002"],
                         [("other-" + b["hash"], "pending")])  # the other run's record, untouched


if __name__ == "__main__":
    unittest.main()
