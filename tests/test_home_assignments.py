"""Active tickets must follow Jira, independent of branch and worklog activity."""
import datetime as dt
import json
import os
import time
import unittest
from unittest import mock

from tests.support import Isolated, write_config
from chitragupta import agent, assignment_sync, common, jiraserver, mcpjobs, store
from chitragupta.dashboard import api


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
        self.now = common.now().replace(hour=9, minute=0, second=0, microsecond=0)
        for patcher in (mock.patch.object(common, "now", side_effect=lambda: self.now),
                        mock.patch.object(jiraserver, "resolve", return_value=self.server),
                        mock.patch.object(mcpjobs, "run", side_effect=self.search)):
            self.job = patcher.start()
            self.addCleanup(patcher.stop)

    def search(self, job, servers, reads, writes, task, *args, **kwargs):
        self.assertEqual(servers, {"fake": ["jira_search"]})
        self.assertFalse(kwargs["keep_stream"])
        query = json.JSONDecoder().raw_decode(task.split('jql=')[1])[0]
        self.assertIn('assignee = currentUser() AND statusCategory != Done AND project in (ABC)', query)
        page = dict({"total": len(self.page["issues"])}, **self.page)
        return {"calls": [{"name": "mcp__fake__jira_search", "result": json.dumps(page),
                           "input": {"jql": query, "fields": "summary,status,assignee", "limit": 50}}]}

    def tick(self, **later):
        """Home's part of one background run, `later` after the last one."""
        self.now += dt.timedelta(**later)
        a = agent.Agent()
        assignment_sync.run(a.jobs, lambda: mcpjobs.budget_left(a.health, a.cfg, common.workday(self.now, a.cfg)))
        agent.save_state(a)
        return api.home("tickets")

    def refresh(self, **later):
        """A check that is due and succeeds."""
        jobs = self.job.call_count
        data = self.tick(**later)
        self.assertEqual((self.job.call_count, data["reason"]), (jobs + 1, "fresh"), data)
        return data

    def test_only_current_assignments_and_jira_status(self):
        common.write_json(store.ticket_path("ABC-1001"), {"title": "Manual"})
        common.write_json(store.ticket_path("ABC-1002"), {"status": "Old", "title": "Old title"})
        self.page["issues"] += [issue("ABC-1003", owner="someone-else"), issue("ABC-1004", owner=None),
                                issue("ABC-1005", "Closed"), issue("XYZ-1006"), issue("ABC-1007", ""),
                                {"key": "ABC-1008", "status": "In Review", "assignee": {"account_id": "test-account"}},
                                issue("ABC-1009", "Shipped")]
        self.page["issues"][-1]["fields"]["status"]["statusCategory"] = {"key": "done"}
        self.assertEqual(api.home("tickets")["state"], "first_use")
        self.job.assert_not_called()
        data = self.refresh()
        self.assertEqual([(t["key"], t["status"]) for t in data["current"]],
                         [("ABC-1002", "In development"), ("ABC-1008", "In Review")])
        self.assertEqual(data["current"][0]["title"], "New title")
        self.assertNotIn("test-account", json.dumps(data))
        self.assertTrue(data["partial"])
        self.tick(minutes=5)
        self.assertEqual(self.job.call_count, 1)
        self.page["issues"] = [issue("ABC-1002", "Ready for QA")]
        self.assertEqual(self.refresh(hours=3)["current"][0]["status"], "Ready for QA")
        self.page["issues"] = []
        self.assertEqual(self.refresh(hours=3)["current"], [])

    def test_due_time_source_account_and_failure(self):
        data = self.refresh()
        later = common.parse_ts(data["checked_at"]) + dt.timedelta(seconds=assignment_sync.EVERY_S)
        due = api.home("tickets", now=later)
        self.assertEqual((due["state"], due["count"], due["checked_at"]), ("waiting", 1, data["checked_at"]))
        self.server["source"] = "changed"
        self.assertFalse(api.home("tickets")["current"])
        self.server["source"] = "synthetic"
        self.cfg["mcp"]["jira"]["account_id"] = "different"
        write_config(self.home, self.cfg)
        self.assertFalse(api.home("tickets")["current"])
        self.cfg["mcp"]["jira"]["account_id"] = "test-account"
        write_config(self.home, self.cfg)
        self.page = {"errorMessages": ["unavailable"], "issues": []}
        failed = self.tick(hours=3)
        self.assertEqual((failed["state"], failed["reason"], failed["checked_at"]), ("stale", "failed", data["checked_at"]))
        self.assertEqual([t["key"] for t in failed["current"]], ["ABC-1002"])
        self.assertEqual(self.job.call_count, 2)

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
        result = api.home("tickets", now=now)
        self.assertEqual((result["current"], result["hidden"]), ([], 1))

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
                self.assertEqual(result["hidden"], 1)
                self.assertFalse(result["current"])
        self.assertNotEqual(before, api.changes(max_age=0)["cursor"])
        self.job.assert_called_once()

    def test_the_next_check_replaces_the_list_with_three_current_assignments(self):
        self.page["issues"].append(issue("ABC-1003", "In Review"))
        self.refresh()
        self.page["issues"] = [issue("ABC-1003", "Ready for QA"), issue("ABC-1004", "To Do"),
                               issue("ABC-1005", "In Development"), issue("ABC-1002", owner="someone-else"),
                               issue("ABC-1006", "Done")]
        data = self.refresh(hours=3)
        self.assertEqual(data["count"], 3)
        self.assertEqual([(t["key"], t["status"]) for t in data["current"]],
                         [("ABC-1003", "Ready for QA"), ("ABC-1004", "To Do"), ("ABC-1005", "In Development")])
        self.assertEqual(self.job.call_count, 2)

    def test_busy_agent_keeps_the_list_without_a_search_or_a_write(self):
        self.refresh()
        saved = common.read_text(assignment_sync.path())
        lock = agent.Lock()
        self.assertTrue(lock.acquire())
        try:
            self.now += dt.timedelta(hours=4)
            self.assertEqual((agent.cmd_tick(), api.home("tickets")["count"]), (0, 1))
            self.assertTrue(lock.held())
            self.assertEqual(common.read_text(assignment_sync.path()), saved)
            self.job.assert_called_once()
        finally:
            lock.release()
        self.assertEqual(self.refresh()["count"], 1)
        self.assertEqual(self.job.call_count, 2)

    def test_reading_never_touches_a_stale_lock(self):
        lock = agent.Lock()
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        old = time.time() - lock.stale_s - 1
        os.utime(lock.path, (old, old))
        self.assertEqual(api.home("tickets")["state"], "first_use")
        self.assertTrue(lock.held())
        self.job.assert_not_called()

    def test_no_search_when_preview_is_disabled(self):
        self.cfg["dashboard"] = {"preview_buttons": False}
        write_config(self.home, self.cfg)
        self.assertEqual(self.tick()["state"], "setup")
        self.job.assert_not_called()

    def test_no_job_without_identity_or_budget(self):
        with mock.patch.object(mcpjobs, "budget_left", return_value=3):
            self.assertEqual(self.tick()["state"], "budget")
        self.cfg["mcp"]["jira"]["account_id"] = ""
        write_config(self.home, self.cfg)
        self.assertEqual(self.tick()["state"], "setup")
        self.job.assert_not_called()
