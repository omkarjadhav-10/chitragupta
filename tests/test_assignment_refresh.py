"""Dashboard requests are cheap and cannot authorize a new type of Jira call."""
import concurrent.futures
import json
from unittest import mock

from tests.test_a10_home_sync import Home, Http, D, issue
from chitragupta import assignment_sync as sync, common, mcpjobs, settings


class Requests(Http, Home):
    def request(self):
        return sync.request_refresh(self.cfg, self.now)

    def test_write_protection_and_coalescing(self):
        self.serve()
        name = "assignment-refresh"
        self.assertEqual(self.post(name, {})[0], 403)
        self.assertEqual(self.post(name, {"force": True}, self.token())[0], 400)
        self.tick(9)
        self.assertEqual(self.request()[1]["state"], "fresh")
        self.clock(9, 6)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(lambda _: self.request(), range(8)))
        self.assertEqual(sum(not r[1]["duplicate"] for r in responses), 1)
        self.assertTrue(self.post(name, {}, self.token())[1]["duplicate"])
        self.assertEqual(self.view()["sync"], "queued")
        self.assertEqual(self.jira.count(), 1)

        def running():
            self.assertEqual(self.view()["sync"], "running")
            self.assertEqual(self.request()[1]["state"], "running")
        self.jira.during = running
        self.jira.rows = [issue("ABC-1003")]
        self.tick(9, 10)
        self.tick(9, 15)
        self.assertEqual((self.jira.count(), self.keys(), self.view()["sync"]), (2, ["ABC-1003"], "success"))

    def test_retry_and_scope(self):
        self.tick(9)
        self.clock(9, 6)
        self.request()
        with mock.patch.object(mcpjobs, "jira_active", side_effect=mcpjobs.JobError("429 retry-after: 1200")):
            self.tick(9, 10)
        view = self.view()
        self.assertEqual((view["sync"], view["failure"]), ("failed", "rate"))
        self.assertEqual(len(view["current"]), 2)
        self.assertEqual(self.request()[0], 409)
        self.tick(9, 15)
        self.assertEqual(self.jira.count(), 1)
        self.tick(9, 30)
        self.assertEqual(self.jira.count(), 2)
        self.clock(9, 40)
        self.request()
        self.cfg["profile"]["jira_projects"] = ["XYZ"]
        self.save_cfg()
        self.assertNotIn("ABC-1001", json.dumps(self.view()))
        self.assertNotEqual(self.view()["sync"], "queued")

    def test_budget_and_auth(self):
        self.tick(9)
        self.clock(10, 0)
        self.spend(self.BUDGET)
        self.assertEqual(self.request()[0], 409)
        self.spend(1)
        self.request()
        with mock.patch.object(mcpjobs, "jira_active", side_effect=mcpjobs.JobError("401 SecretExample")):
            self.tick(10, 5)
        self.assertEqual(self.view()["failure"], "auth")
        self.assertNotIn("SecretExample", json.dumps(self.view()))
        self.assertEqual(len(self.keys()), 2)

    def test_refresh_after_reconnecting_does_not_wait_for_the_retry(self):
        self.tick(9)
        self.clock(9, 6)
        self.request()
        answer = self.jira.page
        self.jira.page = {"error": "HTTP 401"}
        self.tick(9, 10)
        self.assertEqual((self.view()["sync"], self.view()["failure"]), ("failed", "auth"))
        self.tick(9, 20)
        self.assertEqual(self.jira.count(), 2)  # the scheduled retry still waits an hour
        self.assertTrue(self.view()["refresh_available"])
        self.jira.page = answer
        self.assertEqual(self.request()[1]["state"], "queued")
        self.assertTrue(self.request()[1]["duplicate"])
        self.assertEqual((self.view()["sync"], self.view()["refresh_available"]), ("queued", False))
        self.tick(9, 25)
        self.assertEqual((self.jira.count(), self.view()["sync"]), (3, "success"))

    def test_duplicate_and_invalid_results_keep_the_last_good_rows(self):
        self.tick(9)
        original = self.keys()
        for minute, rows in [(10, [issue("ABC-1001"), issue("ABC-1001")]), (20, [issue("ABC-1002", "")])]:
            self.clock(9, minute)
            self.request()
            self.jira.rows = rows
            self.tick()
            self.assertEqual(self.keys(), original)
            self.assertEqual(self.view()["failure"], "invalid")

    def test_provider_page_rate_limit_backoff(self):
        self.tick(9)
        self.clock(9, 6)
        self.request()
        self.jira.page = {"error": "HTTP 429", "retryAfter": 1200}
        self.tick(9, 10)
        self.assertEqual(self.view()["failure"], "rate")
        self.assertEqual(len(self.keys()), 2)
        self.jira.page = {}
        self.tick(9, 25)
        self.assertEqual(self.jira.count(), 2)
        self.tick(9, 30)
        self.assertEqual(self.view()["sync"], "success")

    def test_mcp_tool_error_auth_never_exposes_provider_text(self):
        self.tick(9)
        self.clock(9, 6)
        self.request()
        def denied(*args, **kwargs):
            response = self.jira(*args, **kwargs)
            response["calls"][0].update(is_error=True, result="401 Unauthorized private-provider-message")
            return response
        with mock.patch.object(mcpjobs, "run", side_effect=denied):
            self.tick(9, 10)
        self.assertEqual(self.view()["failure"], "auth")
        self.assertNotIn("private-provider-message", json.dumps(self.view()))
        self.assertEqual(len(self.keys()), 2)

    def test_timeout_interruption_and_recovery(self):
        self.tick(9)
        self.clock(9, 6)
        self.request()
        with mock.patch.object(mcpjobs, "jira_active", side_effect=TimeoutError):
            self.tick(9, 10)
        self.assertEqual(self.view()["failure"], "timeout")
        self.assertEqual(self.view()["sync"], "failed")
        self.tick(9, 15)
        self.assertEqual(self.view()["sync"], "success")
        self.assertEqual(self.jira.count(), 2)

    def test_settings(self):
        key = "mcp.jira.assignment_refresh_minutes"
        for value in (5, -1, True, 1441):
            self.assertIn(key, settings.validate({key: value}, self.cfg)[1])
        self.assertFalse(settings.validate({key: 30}, self.cfg)[1])
        self.cfg["mcp"]["jira"]["assignment_refresh_minutes"] = 30
        self.save_cfg()
        self.tick(9)
        self.tick(9, 29)
        self.tick(9, 30)
        self.assertEqual(self.jira.at(), ["09:00", "09:30"])
