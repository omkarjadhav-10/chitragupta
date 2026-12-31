"""Ticket list and palette use the same personal scope as the full legacy read."""
import http.client
import json
from pathlib import Path
import unittest
from unittest import mock

from tests.support import Isolated, write_config
from chitragupta import common, companionviews
from chitragupta.dashboard import api, server, ticketlist


class TicketPages(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        self.config = {"git_author_emails": ["developer@acme.test"], "profile": {"include_tickets": {"ABC-999": "pairing"}}}
        write_config(self.home, self.config)
        self.folder = Path(self.home) / "data" / "tickets"
        self.folder.mkdir(parents=True)
        self.put(999, first="2026-03-01", last=common.now().date().isoformat(), title="Order details",
                 jira={"parent": "ABC-1003", "status": "In Progress"}, repos=["shop-api"],
                 git={"alerts": [{"kind": "gap", "text": "Check delivery"}]})
        self.put(1002, first="2026-03-01", last="2026-03-02", title="Order total", repos=["shop-ui"],
                 branches=["feature/ABC-1002"], timeline={"2026-03-01": {"minutes": 40}})
        self.put(1001, first="2026-02-01", last="2026-05-01", status="Done", tldr="Applied twice",
                 title="Refund", title_hint="Rounding", items={"i1": {"kind": "finding"}})
        self.put(1003, title="Epic")
        self.put(1004, title="Outside", status="Private status", repos=["hidden-repo"])

    def put(self, n, **data):
        key = "ABC-%d" % n
        (self.folder / (key + ".json")).write_text(json.dumps(dict(data, id=key, title_source="jira")), encoding="utf-8")

    def read(self, **params):
        return ticketlist.read(common.load_config(), params)

    def keys(self, **params):
        return [t["key"] for t in self.read(**params)["tickets"]]

    def test_palette_only_builds_key_title_pairs_and_never_caches_full_records(self):
        for n in range(1100, 1112):
            self.put(n, title="More orders", last="2026-01-01")
        with mock.patch.object(api, "ticket_summary", side_effect=AssertionError), \
                mock.patch.object(api, "_linked_branches", side_effect=AssertionError), \
                mock.patch.object(api, "_release_line", side_effect=AssertionError), \
                mock.patch.object(api, "list_counts", side_effect=AssertionError), \
                mock.patch.object(api, "read_json_cached", side_effect=AssertionError), \
                mock.patch.object(companionviews, "TicketTasks", side_effect=AssertionError):
            recent = self.read(view="palette")["tickets"]
            self.assertEqual(len(recent), 5)
            self.assertTrue(all(set(t) == {"key", "title"} for t in recent))
            self.assertEqual(self.keys(view="palette", q="tOTAL aBc"), ["ABC-1002"])
            self.assertEqual(len(self.keys(view="palette", q="More")), 8)
            self.assertEqual(self.keys(view="palette", q="Outside"), [])
            self.assertEqual(self.keys(view="palette", q="Epic"), ["ABC-1003"])
        self.assertEqual([t["key"] for t in recent], [t["key"] for t in api.tickets()["tickets"][:5]])

    def test_global_sort_filter_facets_and_numeric_ties(self):
        with mock.patch.object(api, "ticket_summary", side_effect=AssertionError):
            self.assertEqual(self.keys(page_size="2"), ["ABC-1002", "ABC-999"])
            self.assertEqual(self.keys(page_size="2", page="2"), ["ABC-1001", "ABC-1003"])
            self.assertEqual(self.keys(page_size="2", page="999"), self.keys(page_size="2", page="2"))
            self.assertEqual(self.keys(page_size="1", sort="minutes:desc"), ["ABC-1002"])
            self.assertEqual(self.keys(page_size="1", sort="title:asc"), ["ABC-1003"])
            self.assertEqual(self.keys(page_size="1", sort="findings:desc"), ["ABC-1001"])
            self.assertEqual(self.keys(mine="context"), ["ABC-1003"])
            self.assertEqual(self.keys(mine="history", phase="done", q="twice"), ["ABC-1001"])
            self.assertEqual(self.keys(phase="active"), ["ABC-1002", "ABC-999", "ABC-1003"])
            self.assertEqual(self.read(phase="active", page_size="1")["total"], 3)
            self.assertEqual(self.keys(q="rounding"), ["ABC-1001"])
            self.assertEqual(self.keys(mine="1", since="7", repo="shop-api", alerts="1", status="In Progress"),
                             ["ABC-999"])
            data = self.read(q="order", page_size="1", page="2")
            self.assertEqual((data["visible"], data["total"], data["count"], data["pages"]), (4, 2, 1, 2))
            self.assertEqual(data["facets"]["phases"]["done"], 1)
            self.assertNotIn("hidden-repo", json.dumps(data))
            self.assertNotIn("Private status", json.dumps(data))
            self.assertEqual(self.read(repo="hidden-repo")["total"], 0)

    def test_planner_filter_covers_later_pages_and_matches_planner(self):
        for n in range(1200, 1270):
            self.put(n, first="2026-03-01", title="Task")
        self.assertEqual(self.keys(stage="in_development"), ["ABC-1002"])
        data = self.read(stage="new", page="2")
        self.assertEqual(data["total"], 73)
        self.assertEqual(data["count"], 23)
        self.assertEqual(data["tickets"][0]["task"]["action"], "Set up task")
        groups = {r["id"]: r["count"] for r in data["facets"]["groups"]}
        self.assertEqual(groups, {r["id"]: r["count"] for r in companionviews.planner()["groups"]})

    def test_next_step_keeps_jira_priority_and_due_date_on_the_returned_page(self):
        folder = Path(self.home) / "data" / "jira"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "ABC-1002.json").write_text(json.dumps({"card": {"priority": "High", "due": "2026-12-31"}}),
                                               encoding="utf-8")
        with mock.patch.object(api, "read_json_cached", wraps=api.read_json_cached) as reads:
            task = self.read(page_size="1")["tickets"][0]["task"]
        self.assertEqual((task["priority"], task["due"]), ("High", "2026-12-31"))
        self.assertEqual([Path(c.args[0]).name for c in reads.call_args_list if Path(c.args[0]).parent == folder],
                         ["ABC-1002.json"])

    def test_cache_rechecks_scope_parents_edits_and_deletion(self):
        self.assertEqual(set(self.keys()), {r["key"] for r in api.tickets()["tickets"]})
        with mock.patch.object(common, "read_json", wraps=common.read_json) as reads:
            self.assertEqual(self.keys(view="palette", q="refund"), ["ABC-1001"])
            self.assertFalse(any(Path(c.args[0]).parent == self.folder for c in reads.call_args_list))
        (self.folder / "ABC-999.json").unlink()
        self.assertEqual(self.keys(view="palette", q="epic"), [])
        self.put(1001, title="Changed", first="2026-05-01")
        self.assertEqual(self.keys(q="Changed"), ["ABC-1001"])
        self.config["profile"]["include_tickets"] = {"ABC-1004": "review"}
        write_config(self.home, self.config)
        self.assertEqual(self.keys(view="palette", q="Outside"), ["ABC-1004"])
        write_config(self.home, {})
        self.assertEqual(self.keys(view="palette", q="Outside"), [])
        with self.assertRaises(PermissionError):
            ticketlist.read(self.config, {"view": "list"})

    def test_http_validation_and_compatibility(self):
        srv, thread = server.start_in_thread(0)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.remove_token)
        self.addCleanup(thread.join)
        self.addCleanup(srv.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        self.addCleanup(conn.close)

        def get(query, status=200):
            conn.request("GET", "/api/tickets" + query)
            response = conn.getresponse()
            body = json.loads(response.read())
            self.assertEqual(response.status, status, query)
            return body

        self.assertIn("branches", get("?q=order")["tickets"][0])
        self.assertEqual(get("?page=2&page_size=2")["count"], 2)
        self.assertEqual(get("?view=palette&q=Refund")["tickets"], [{"key": "ABC-1001", "title": "Refund"}])
        for bad in ("page=0", "page=-1", "page_size=101", "page_size=abc", "phase=bad", "stage=unknown",
                    "mine=any", "sort=madeup:asc", "view=other", "since=-1"):
            get("?" + bad, 400)
