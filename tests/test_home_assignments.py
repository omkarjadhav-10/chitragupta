"""Active tickets must follow Jira, independent of branch and worklog activity."""
import datetime as dt
import json
import os
import time
import unittest
from unittest import mock

from tests.support import Isolated, write_config
from chitragupta import common, jiraserver, mcpjobs, store
from chitragupta.dashboard import actions, api, assignments


def issue(key, status="In development", owner="test-account"):
    return {"key": key, "fields": {"summary": "New title", "status": {"name": status},
                                   "assignee": {"accountId": owner} if owner else None}}


class ActiveTickets(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        self.cfg = {"ticket_prefixes": ["ABC"], "mcp": {"jira": {"enabled": True, "account_id": "test-account"}},
                    "profile": {"include_tickets": {"ABC-1001": "following"}}}
        write_config(self.home, self.cfg)
        self.server = {"status": "resolved", "source": "synthetic", "server": "fake", "instance": "acme.test"}
        self.page = {"issues": [issue("ABC-1002")]}
        for patcher in (mock.patch.object(jiraserver, "resolve", return_value=self.server),
                        mock.patch.object(mcpjobs, "run", side_effect=self.search)):
            self.job = patcher.start()
            self.addCleanup(patcher.stop)

    def search(self, job, servers, reads, writes, task, *args, **kwargs):
        self.assertEqual(servers, {"fake": ["jira_search"]})
        self.assertFalse(kwargs["keep_stream"])
        query = json.JSONDecoder().raw_decode(task.split('jql=')[1])[0]
        self.assertIn('assignee = currentUser() AND statusCategory != Done AND project in (ABC)', query)
        return {"calls": [{"name": "mcp__fake__jira_search", "input": {"jql": query}, "result": json.dumps(self.page)}]}

    def refresh(self, force=False):
        code, result = actions.active_tickets_refresh({"force": force})
        self.assertEqual(code, 200)
        self.assertTrue(result["ok"], result)
        return api.home("tickets")

    def test_only_current_assignments_and_jira_status(self):
        common.write_json(store.ticket_path("ABC-1001"), {"title": "Manual"})
        common.write_json(store.ticket_path("ABC-1002"), {"status": "Old", "title": "Old title"})
        self.page["issues"] += [issue("ABC-1003", owner="someone-else"), issue("ABC-1004", owner=None),
                                issue("ABC-1005", "Closed"), issue("XYZ-1006"), issue("ABC-1007", ""),
                                {"key": "ABC-1008", "status": "In Review", "assignee": {"account_id": "test-account"}},
                                issue("ABC-1009", "Shipped")]
        self.page["issues"][-1]["fields"]["status"]["statusCategory"] = {"key": "done"}
        self.assertEqual(api.home("tickets")["state"], "due")
        self.job.assert_not_called()
        data = self.refresh()
        self.assertEqual([(t["key"], t["status"]) for t in data["current"]],
                         [("ABC-1002", "In development"), ("ABC-1008", "In Review")])
        self.assertEqual(data["current"][0]["title"], "New title")
        self.assertNotIn("test-account", json.dumps(data))
        self.assertTrue(data["partial"])
        self.refresh()
        self.assertEqual(self.job.call_count, 1)
        self.page["issues"] = [issue("ABC-1002", "Ready for QA")]
        self.assertEqual(self.refresh(True)["current"][0]["status"], "Ready for QA")
        self.page["issues"] = []
        self.assertEqual(self.refresh(True)["current"], [])

    def test_expiry_source_account_and_failure(self):
        data = self.refresh()
        later = common.parse_ts(data["checked_at"]) + dt.timedelta(seconds=assignments.TTL)
        self.assertFalse(api.home("tickets", now=later)["current"])
        self.server["source"] = "changed"
        self.assertFalse(api.home("tickets")["current"])
        self.server["source"] = "synthetic"
        self.cfg["mcp"]["jira"]["account_id"] = "different"
        write_config(self.home, self.cfg)
        self.assertFalse(api.home("tickets")["current"])
        self.cfg["mcp"]["jira"]["account_id"] = "test-account"
        write_config(self.home, self.cfg)
        self.page = {"errorMessages": ["unavailable"], "issues": []}
        self.assertFalse(actions.active_tickets_refresh({"force": True})[1]["ok"])
        self.assertEqual(api.home("tickets")["state"], "failed")
        self.assertFalse(api.home("tickets")["current"])

    def test_newer_jira_evidence_invalidates_assignment_or_status(self):
        data = self.refresh()
        now = common.parse_ts(data["checked_at"]) + dt.timedelta(seconds=20)
        own = {"account": "test-account", "state": "other", "checked_at": now.isoformat()}
        common.write_json(store.ticket_path("ABC-1002"), {"ownership": own})
        self.assertFalse(api.home("tickets", now=now)["current"])
        own["state"] = "you"
        common.write_json(store.ticket_path("ABC-1002"), {"ownership": own})
        common.write_json(common.hp("data", "jira", "ABC-1002.json"),
                          {"raw": issue("ABC-1002", "In Review"), "fetched_at": now.isoformat()})
        self.assertEqual(api.home("tickets", now=now)["state"], "due")

    def test_newer_jira_card_without_local_ticket_disqualifies_old_snapshot(self):
        data = self.refresh()
        now = common.parse_ts(data["checked_at"]) + dt.timedelta(seconds=20)
        path = common.hp("data", "jira", "ABC-1002.json")
        before = api.changes(max_age=0)["cursor"]
        for newer in (issue("ABC-1002", "In Review"), issue("ABC-1002", owner="other"),
                      issue("ABC-1002", owner=None)):
            with self.subTest(card=newer):
                common.write_json(path, {"raw": newer, "fetched_at": now.isoformat()})
                result = api.home("tickets", now=now)
                self.assertEqual(result["state"], "due")
                self.assertFalse(result["current"])
        self.assertNotEqual(before, api.changes(max_age=0)["cursor"])
        self.job.assert_called_once()

    def test_reopen_replaces_recent_search_with_three_current_assignments(self):
        self.page["issues"].append(issue("ABC-1003", "In Review"))
        self.refresh()
        self.page["issues"] = [issue("ABC-1003", "Ready for QA"), issue("ABC-1004", "To Do"),
                               issue("ABC-1005", "In Development"), issue("ABC-1002", owner="someone-else"),
                               issue("ABC-1006", "Done")]
        data = self.refresh(force=True)
        self.assertEqual(data["count"], 3)
        self.assertEqual([(t["key"], t["status"]) for t in data["current"]],
                         [("ABC-1003", "Ready for QA"), ("ABC-1004", "To Do"), ("ABC-1005", "In Development")])
        self.assertEqual(self.job.call_count, 2)

    def test_busy_agent_defers_without_a_search_or_cache_write(self):
        from chitragupta import agent
        lock = agent.Lock()
        self.assertTrue(lock.acquire())
        try:
            code, result = actions.active_tickets_refresh({"force": True})
            self.assertEqual(code, 200)
            self.assertFalse(result["ok"])
            self.assertTrue(result.get("busy"), result)
            self.assertTrue(api.home("tickets")["agent_busy"])
            self.assertTrue(lock.held())
            self.assertFalse(common.read_json(assignments.path()))
            self.job.assert_not_called()
        finally:
            lock.release()
        self.assertFalse(api.home("tickets")["agent_busy"])
        self.assertEqual(self.refresh(force=True)["count"], 1)
        self.job.assert_called_once()

    def test_read_only_busy_hint_does_not_block_reclaiming_a_stale_lock(self):
        from chitragupta import agent
        lock = agent.Lock()
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        old = time.time() - lock.stale_s - 1
        os.utime(lock.path, (old, old))
        self.assertFalse(api.home("tickets")["agent_busy"])
        self.assertTrue(lock.held())
        self.job.assert_not_called()
        self.assertEqual(self.refresh()["count"], 1)
        self.assertFalse(lock.held())

    def test_no_search_when_preview_is_disabled(self):
        self.cfg["dashboard"] = {"preview_buttons": False}
        write_config(self.home, self.cfg)
        self.assertEqual(api.home("tickets")["state"], "setup")
        self.assertFalse(actions.active_tickets_refresh({"force": True})[1]["ok"])
        self.job.assert_not_called()

    def test_no_job_without_identity_or_budget(self):
        with mock.patch.object(mcpjobs, "budget_left", return_value=3):
            self.assertFalse(actions.active_tickets_refresh({})[1]["ok"])
        self.cfg["mcp"]["jira"]["account_id"] = ""
        write_config(self.home, self.cfg)
        self.assertEqual(api.home("tickets")["state"], "setup")
        self.assertFalse(actions.active_tickets_refresh({})[1]["ok"])
        self.job.assert_not_called()
