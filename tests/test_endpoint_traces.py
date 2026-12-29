"""Source-cited endpoint bindings through session capture, storage and the knowledge dashboard."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import support
from tests.test_upgrade01 import Up01Case
from chitragupta import blocks, common, dbflow, endpoint_traces, store
from chitragupta.dashboard import api

T = "ABC-1001"
SHA = "1a2b" * 10
ACCESS = {"table": "shop.orders", "operation": "update", "at": "src/repo.py:20-23",
          "via": ["src/handlers.py:10"], "mapping_at": "src/order.py:3"}
TRACE = {"repo": "shop-api", "revision": SHA, "method": "PATCH", "path": "/orders/{id}", "host": "shop.acme.test",
         "handler": "Orders.update", "route_at": "src/routes.py:4", "handler_at": "src/handlers.py:8-12",
         "accesses": [ACCESS]}


class EndpointTraces(support.Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        self.addCleanup(self.restore)
        self.store = store.Store()

    def capture(self, *rows, cfg=None):
        endpoint_traces.merge(self.store, T, rows, cfg or {})
        return endpoint_traces.visible(self.store.ticket(T))

    def test_repeat_updates_and_revisions(self):
        rows = self.capture(dict(TRACE, accesses=[]), TRACE, TRACE)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(rows[0]["accesses"]), 1)
        self.store.dirty_tickets.clear()
        self.capture(TRACE)
        self.assertFalse(self.store.dirty_tickets)
        rows = self.capture(dict(TRACE, revision="b" * 40, accesses=[dict(ACCESS, table="shop.history")]),
                            dict(TRACE, repo="legacy-shop", accesses=[]), dict(TRACE, path="/Orders/{id}", accesses=[]))
        self.assertEqual(len(rows), 4)
        self.assertEqual([a["table"] for a in rows[0]["accesses"]], ["shop.orders"])
        self.assertEqual([a["table"] for a in rows[1]["accesses"]], ["shop.history"])
        self.store.save()
        reloaded = store.Store().ticket(T)
        self.assertCountEqual(endpoint_traces.visible(reloaded), rows)
        self.assertIn("No table access cited.", dbflow.render_ticket(T, reloaded, "notes"))

    def test_search_finds_the_route_its_handler_and_table(self):
        from chitragupta import searchidx
        self.capture(TRACE)
        units = [u for u in searchidx.ticket_units(T, self.store.ticket(T)) if "/trace/" in u["ref"]]
        self.assertEqual(len(units), 1)
        u = units[0]
        self.assertEqual((u["type"], u["title"], u["ticket"]), ("api", "PATCH /orders/{id}", T))
        for word in ("Orders.update", "shop.orders", "shop-api"):
            self.assertIn(word, u["body"])
        self.assertEqual(u["href"], "#/knowledge?tab=connections")

    def test_trace_only_ticket_counts_its_traces(self):
        from chitragupta import cli
        self.capture(TRACE)
        tk = self.store.ticket(T)
        self.assertEqual(api._counts(tk)["traces"], 1)
        self.assertEqual(cli.ticket_summary(T, tk)["endpoint_traces"], 1)
        self.assertEqual(api._counts({})["traces"], 0)

    def test_unsupported_access_does_not_hide_valid_siblings_or_invent_edges(self):
        rows = self.capture(dict(TRACE, accesses=[dict(ACCESS, via=[]), dict(ACCESS, at="/tmp/query.sql:5"),
            dict(ACCESS, via=["src/repo.py:1"]), dict(ACCESS, operation=""), dict(ACCESS, via=["src/handlers.py:10", ""]),
            dict(ACCESS, mapping_at="bad"), dict(ACCESS, via=["src/handlers.py:20"]), ACCESS]))
        self.assertEqual(len(rows[0]["accesses"]), 1)
        access = rows[0]["accesses"][0]
        self.assertEqual(access["at"]["at"], ACCESS["at"])
        self.assertEqual(access["mapping_at"]["at"], ACCESS["mapping_at"])
        self.assertEqual(access["via"], [{"at": "src/handlers.py:10"}])
        for invalid in ({"route_at": "../secret.txt:1"}, {"handler_at": "x.py:5-2"}, {"method": "other"},
                        {"host": "user:pwd@a.test"}, {"path": "/route?q=secret"}, {"revision": "main"},
                        {"revision": "worktree"}, {"revision": "abc1234"}, {"repo": "../shop"}):
            self.assertEqual(self.capture(dict(TRACE, **invalid)), rows)
        tk = self.store.ticket(T)
        tk["tables"]["shop.orders"] = {"name": "shop.orders", "review": {"why": "other ticket"}}
        self.assertEqual(endpoint_traces.visible(tk)[0]["accesses"], [])
        tk["apis"]["PATCH /orders/{id}"] = dict(method="PATCH", path=TRACE["path"], relevance="noise")
        self.assertEqual(endpoint_traces.visible(tk), [])
        hidden = next(iter(tk["apis"].values()))
        hidden.update(host_or_service="other.test", hosts=["other.test", TRACE["host"]])
        self.assertEqual(endpoint_traces.visible(tk), [])
        self.assertEqual(self.capture(dict(TRACE, host="visible.test"))[0]["host"], "visible.test")

    def test_file_based_route_and_inline_handler(self):
        location = "app/(shop)/orders/[id]/+server.ts"
        rows = self.capture(dict(TRACE, path="/orders/[id]", route_at=location + ":4", handler_at=location + ":4-9",
                                 accesses=[{"table": "shop.orders", "operation": "select", "at": location + ":6"}]))
        self.assertEqual(rows[0]["accesses"][0]["at"]["at"], location + ":6")

    def test_existing_ticket_is_backed_up_once(self):
        path = Path(store.ticket_path(T))
        common.write_json(str(path), {"id": T, "problem": "Original investigation"})
        original = path.read_bytes()
        backup = Path(common.wl("backups", "endpoint-traces", T + ".json"))
        self.capture(dict(TRACE, route_at="unknown"))
        self.assertFalse(backup.exists())
        self.capture(TRACE)
        self.store.save()
        self.store = store.Store()
        self.capture(dict(TRACE, handler="Another.update"))
        self.store.save()
        self.assertEqual(backup.read_bytes(), original)
        self.assertEqual(self.store.ticket(T)["problem"], "Original investigation")

    def test_worktree_fingerprints_and_code_scope(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / TRACE["repo"]
            (root / "src").mkdir(parents=True)
            body = "line\n" * 30
            for name in ("routes", "handlers", "repo", "order"):
                (root / "src" / (name + ".py")).write_bytes(body.encode())
            cfg = {"watched_repos": [str(root)]}
            record = dict(TRACE, revision="worktree")
            rows = self.capture(record, cfg=cfg)
            self.assertEqual(len(rows), 1)
            fingerprint = hashlib.sha256(body.encode()).hexdigest()
            row = rows[0]
            for s in [row["route_at"], row["handler_at"], row["accesses"][0]["at"],
                      row["accesses"][0]["via"][0], row["accesses"][0]["mapping_at"]]:
                self.assertEqual(s["sha256"], fingerprint)
            def check(config):
                return endpoint_traces.worktree_checker(config)(row["repo"], [row["route_at"]])
            self.assertEqual(check(cfg), "Cited files unchanged")
            self.assertEqual(check({}), "Checkout unavailable")
            self.assertEqual(check(dict(cfg, profile={"repos": [td]})), "Checkout unavailable")
            self.assertEqual(self.capture(dict(record, handler_at="src/handlers.py:40"), cfg=cfg), rows)
            (root / "src" / "routes.py").write_bytes((body + "change").encode())
            self.assertEqual(check(cfg), "Source changed")
            self.assertEqual(len(self.capture(record, cfg=cfg)), 2)
            (root / "src" / ".worklog-ignore").touch()
            self.assertEqual(check(cfg), "Citation unavailable")
            self.assertEqual(len(self.capture(dict(record, path="/ignored"), cfg=cfg)), 2)
            other = Path(td) / "other" / root.name
            other.mkdir(parents=True)
            self.assertEqual(len(self.capture(dict(record, path="/ambiguous"), cfg={"watched_repos": [str(root), str(other)]})), 2)

    def test_dashboard_projects_owners_and_empty_legacy_records(self):
        self.assertNotIn("endpoint_traces", api.knowledge())
        self.capture(TRACE)
        self.store.save()
        rows = api.knowledge()["endpoint_traces"]
        self.assertEqual([(r["ticket"], r["handler"]) for r in rows], [(T, "Orders.update")])
        with mock.patch.object(api, "scope_index", return_value={T: {"visible": False}}):
            self.assertNotIn("endpoint_traces", api.knowledge())

    def test_schemas_preserve_receipts_through_coercion(self):
        from chitragupta import extract
        for kind in ("extract", "extract_delta"):
            schema = json.loads(Path(common.prompt_path("schemas/" + kind + ".json")).read_text())
            result = extract.coerce({"endpoint_traces": [dict(TRACE, ticket=T)]}, schema)
            self.assertEqual(extract.validate(result["endpoint_traces"], schema["properties"]["endpoint_traces"]), [])
            self.assertEqual(self.capture(*result["endpoint_traces"])[0]["accesses"][0]["operation"], "update")
        self.assertFalse(blocks.parse("dbflow", json.dumps({"ticket": T, "data_flow": [], "endpoint_traces": [TRACE]}))[1])


class TraceCapture(Up01Case):
    def test_stop_block_and_session_extractor_reach_the_ticket_and_dashboard(self):
        block = {"ticket": T, "data_flow": [], "endpoint_traces": [TRACE]}
        self.s.prompt(T + " map the endpoint to its table")
        self.s.stop("Mapped the route.\n```worklog-dbflow\n" + json.dumps(block) + "\n```")
        self.s.end()
        self.tick({"endpoint_traces": [dict(TRACE, ticket=T),
            dict(TRACE, path="/orders/summary", ticket=None, accesses=[])]})
        tk = store.Store().ticket(T)
        rows = endpoint_traces.visible(tk)
        self.assertEqual({r["path"]: len(r["accesses"]) for r in rows}, {"/orders/{id}": 1, "/orders/summary": 0})
        body = Path(common.hp("tickets", T, "db-flow.md")).read_text()
        self.assertIn("PATCH /orders/{id} → Orders.update → shop.orders", dbflow.summary_line(tk))
        self.assertIn("src/routes.py:4", body)
        self.assertIn("src/order.py:3", body)
        self.assertEqual(len(api.knowledge()["endpoint_traces"]), 2)
