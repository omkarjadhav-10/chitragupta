"""The persistent search index (chitragupta/searchidx.py): every unit type, FTS5 and the scan agree on the top
result, filters, the exact-key rule, incremental updates by content hash, rebuilds (schema change, a damaged file),
readers that never write, the render hook and `cli search`.

Synthetic home of test_dashboard / test_dashboard_v2 plus one ticket with a branch and a PR (repo `shop-web`).
"""
import contextlib
import io
import json
import os
import time
import unittest

from tests.test_dashboard import TICKET, _w
from tests.test_dashboard_v2 import V2Base

QUERIES = [  # (query, (type, ref)) — the overall best match, the same for both engines
    ("abc-1005", ("ticket", "ABC-1005")),
    ("create order", ("request", TICKET + "/step-2")),
    ("flaky cart", ("branch", "ABC-1005/shop-web/bugfix/ABC-1005-flaky-cart")),
    ("gateway timeout", ("pr", "ABC-1005/shop-web/pr-17")),
    ("orderquery", ("dblink", "shop.orders.customer_id -> customers.id")),
    ("payment_ledger", ("table", "shop.payment_ledger")),
    ("applied twice", ("finding", TICKET + "/i1")),
    ("/refunds/batch", ("api", "POST api.acme.test /v2/refunds/batch")),
    ("gateway sandbox", ("integration", "pay")),
    ("orders where", ("query", TICKET + "/q1")),
]


class IdxBase(V2Base):
    def setUp(self):
        super().setUp()
        _w(os.path.join(self.home, "data", "tickets", "ABC-1005.json"), {
            "id": "ABC-1005", "title": "Badge count", "last": self.days["yday"], "repos": ["C:/src/shop-web"],
            "git": {"repos": {"shop-web": {
                "branches": [{"branch": "bugfix/ABC-1005-flaky-cart", "parent": "main", "status": "open",
                              "last_commit": self.days["yday"] + "T10:00:00+00:00",
                              "commits": [{"sha": "b1", "subject": "Stabilise the badge"}]}],
                "prs": [{"number": 17, "title": "Raise the gateway timeout", "source": "bugfix/ABC-1005-flaky-cart",
                         "target": "main", "state": "active", "created_at": self.days["yday"] + "T11:00:00+00:00"}]}}}})
        from chitragupta import searchidx
        self.ix = searchidx

    def db(self):
        return os.path.join(self.home, ".worklog", "cache", "search.sqlite")

    def top(self, q, engine, **kw):
        res = self.ix.search(q, limit=1, engine=engine, **kw)
        self.assertEqual(res["engine"], engine)
        hits = [r for g in res["groups"] for r in g["results"]]
        return hits[0] if hits else None

    def engines(self):
        return ("fts5", "scan") if self.ix.fts5_available() else ("scan",)

    def all_results(self, q, **kw):
        return [r for g in self.ix.search(q, limit=200, **kw)["groups"] for r in g["results"]]


class TestPaging(IdxBase):
    def test_all_matches_and_disjoint_pages(self):
        _w(os.path.join(self.home, "data", "tickets", "ABC-1006.json"), {
            "id": "ABC-1006", "title": "Batch", "queries": {
                "q%02d" % i: {"purpose": "Reconciliation batch"} for i in range(25)}})
        self.ix.update()
        for engine in self.engines():
            def page(offset=0, limit=200):
                return self.ix.search("reconciliation", types=["query"], engine=engine, limit=limit, offset=offset)

            def refs(p):
                return [r["ref"] for g in p["groups"] for r in g["results"]]

            full = page()
            self.assertEqual((full["total"], len(refs(full))), (25, 25))
            self.assertEqual(len(set(refs(full))), 25)
            pages = [page(i, 8) for i in (0, 8, 16, 24)]
            self.assertEqual([p["next_offset"] for p in pages], [8, 16, 24, None])
            self.assertEqual([p["groups"][0]["count"] for p in pages], [25] * 4)
            self.assertEqual(sum(map(refs, pages), []), refs(full))
            self.assertEqual(page(25)["groups"], [])
            self.assertEqual(page(250)["total"], 25)
            with self.assertRaises(ValueError):
                page(-1)

    def test_page_past_old_match_ceiling(self):
        _w(os.path.join(self.home, "data", "tickets", "ABC-1006.json"), {
            "id": "ABC-1006", "queries": {"q%d" % i: {"purpose": "Reconciliation"} for i in range(2001)}})
        self.ix.update()
        for engine in self.engines():
            last = self.ix.search("reconciliation", engine=engine, offset=2000, limit=250)
            self.assertEqual((last["total"], last["limit"], last["has_more"]), (2001, 200, False))
            self.assertEqual(len(last["groups"][0]["results"]), 1)

    def test_mixed_types_keep_counts_across_pages(self):
        for engine in self.engines():
            whole = self.ix.search("order", engine=engine, limit=200)
            ids = lambda p: [(r["type"], r["ref"]) for g in p["groups"] for r in g["results"]]
            seen = []
            for n in range(0, whole["total"], 3):
                part = self.ix.search("order", engine=engine, limit=3, offset=n)
                self.assertEqual(part["facets"], whole["facets"])
                seen.extend(ids(part))
            self.assertCountEqual(seen, ids(whole))


class TestBadRecords(IdxBase):
    """One record that can't be read never takes the index down with it."""
    BAD = "https://[truncated"  # urlsplit refuses it

    def bad_call(self, name=""):
        p = os.path.join(self.home, "data", "tickets", "ABC-1005.json")
        with open(p, encoding="utf-8") as f:
            tk = json.load(f)
        tk["api_calls"] = {"c1": {"id": "c1", "method": "GET", "url": self.BAD, "name": name, "purpose": "probe the badge"}}
        _w(p, tk)

    def test_an_unreadable_url_is_indexed_as_it_is(self):
        self.bad_call()
        res = self.ix.update()
        self.assertEqual(res["failed"], {})
        for engine in self.engines():
            hit = self.top("probe badge", engine)
            self.assertEqual((hit["type"], hit["ref"], hit["title"]), ("request", "ABC-1005/call-c1", "GET " + self.BAD))

    def break_units(self, key="ABC-1005"):
        from unittest import mock
        real = self.ix.ticket_units
        self.broken = True

        def units(k, tk, md=""):
            if k == key and self.broken:
                raise ValueError("bad record")
            return real(k, tk, md)
        p = mock.patch.object(self.ix, "ticket_units", units)
        p.start()
        self.addCleanup(p.stop)

    def test_a_bad_source_is_left_out_named_and_tried_again(self):
        from chitragupta import render
        self.break_units()
        src, health = "data/tickets/ABC-1005.json", {"step_errors": {"other": {"error": "x"}}}
        render.update_search_index(health)
        self.assertEqual(health["step_errors"]["search"]["error"], "left out %s: ValueError: bad record" % src)
        self.assertEqual(self.top("gateway sandbox", self.engines()[0])["type"], "integration")  # the rest is there
        self.assertEqual(self.all_results("flaky cart"), [])
        self.assertEqual(self.ix.view().kind, "disk")  # and searches read the file, not a copy built each time
        again = self.ix.update()
        self.assertEqual((again["changed"], list(again["failed"])), (0, [src]))  # still named, nothing rewritten
        self.broken = False
        render.update_search_index(health)  # the same file, readable now (after an update of the plugin)
        self.assertEqual(health["step_errors"], {"other": {"error": "x"}})
        self.assertTrue(self.all_results("flaky cart"))

    def test_a_failed_update_shows_in_health(self):
        from unittest import mock
        from chitragupta import render
        health = {}
        with mock.patch.object(self.ix, "update", side_effect=OSError("disk full")):
            render.update_search_index(health)
        self.assertEqual(health["step_errors"]["search"]["error"], "OSError: disk full")
        self.assertEqual(health["step_errors"]["search"]["label"], "search index")
        render.update_search_index(health)
        self.assertEqual(health["step_errors"], {})


class TestUnitsAndRanking(IdxBase):
    def test_every_type_is_indexed(self):
        self.ix.update()
        con = self.ix.paths.sqlite_connect(self.db(), readonly=True)
        try:
            types = {r[0] for r in con.execute("SELECT DISTINCT type FROM units")}
            row = con.execute("SELECT ticket, repo, href, path FROM units WHERE type = 'pr'").fetchone()
            calls = con.execute("SELECT COUNT(*) FROM units WHERE type = 'request' AND ref LIKE '%/call-%'").fetchone()[0]
        finally:
            con.close()
        # this home holds no database-flow records: their three types are indexed in test_db_drift.Search
        self.assertEqual(types, set(self.ix.TYPE_ORDER) - set(self.ix.DB_TYPES))
        self.assertEqual(row, ("ABC-1005", "shop-web", "#/tickets/ABC-1005?tab=branches", "data/tickets/ABC-1005.json"))
        self.assertEqual(calls, 1)  # the captured API call, next to the two saved steps

    def test_fts_and_scan_agree(self):
        self.ix.update()
        for q, (typ, ref) in QUERIES:
            for engine in self.engines():
                top = self.top(q, engine)
                self.assertIsNotNone(top, (q, engine))
                self.assertEqual((top["type"], top["ref"]), (typ, ref), (q, engine))

    def test_result_fields_and_paths(self):
        for engine in self.engines():
            r = self.top("create order", engine)
            self.assertEqual(r["path"], "tickets/%s/requests.md" % TICKET)
            self.assertEqual(r["href"], "#/tickets/%s?tab=requests" % TICKET)
            self.assertEqual(r["repo"], "shop-api")
            art = self.top("order trace", engine, types=["artifact"])
            self.assertEqual(art["path"], "tickets/%s/artifacts/%s_order-trace.md" % (TICKET, self.days["yday"]))
            day = self.top("zeppelin", engine)
            d = self.days["day"]
            self.assertEqual((day["href"], day["path"]), ("#/day/" + d, "daily/%s/%s/%s.md" % (d[:4], d[5:7], d)))

    def test_scope_keeps_a_shared_unit_for_any_ticket_in_scope(self):
        from unittest import mock
        fn = self.ix._scope_fn(["ABC-1005"])
        self.assertEqual(fn("ABC-1005", "ABC-1005"), 0)  # tied only to an out-of-scope ticket
        self.assertEqual(fn("ABC-1005", "ABC-1005,ABC-1001"), 1)  # a table two tickets touched: kept for the other
        self.assertEqual(fn("", ""), 1)  # tied to no ticket
        self.ix.update()
        for engine in self.engines():
            with mock.patch.object(self.ix, "_outside", return_value=["ABC-1005"]):
                self.assertEqual(self.all_results("flaky cart", engine=engine), [])
                self.assertTrue(self.all_results("order", engine=engine))
                self.assertFalse([r for r in self.all_results("order", engine=engine) if r["ticket"] == "ABC-1005"])

    def test_exact_key_first_and_filters(self):
        self.ix.update()
        for engine in self.engines():
            res = self.ix.search("ABC-1005", engine=engine)
            self.assertEqual(res["groups"][0]["results"][0]["ref"], "ABC-1005")
            self.assertEqual(self.ix.search("ABC-1005", types=["pr"], engine=engine)["groups"][0]["type"], "pr")
            got = self.all_results("order", ticket=TICKET.lower(), engine=engine)
            self.assertTrue(got)
            self.assertTrue(all(r["ticket"] == TICKET or r["type"] in ("table", "api", "dblink") for r in got), got)
            self.assertIn("table", {r["type"] for r in got})  # shop.orders lists the ticket among its tickets
            web = self.all_results("bugfix", repo="SHOP-WEB", engine=engine)
            self.assertEqual({r["type"] for r in web}, {"branch", "pr"})
            self.assertEqual(self.all_results("bugfix", repo="shop-api", engine=engine), [])
            y = self.days["yday"]
            dated = self.all_results("order", frm=y, to=y, engine=engine)
            self.assertTrue(dated)
            self.assertTrue(all(r["date"] == y for r in dated), dated)
            self.assertEqual(self.all_results("order", frm="2001-01-01", to="2001-01-31", engine=engine), [])
            for bad in ({"frm": "2026-02-30"}, {"to": "yesterday"}):
                with self.assertRaises(ValueError):
                    self.ix.search("order", engine=engine, **bad)


class TestUpdates(IdxBase):
    def test_incremental_by_content_hash(self):
        first = self.ix.update()
        self.assertTrue(first["rebuilt"])
        self.assertEqual(first["changed"], first["sources"])
        again = self.ix.update()
        self.assertEqual((again["changed"], again["removed"], again["rebuilt"]), (0, 0, False))
        p = os.path.join(self.home, "data", "tickets", "ABC-1002.json")
        with open(p, encoding="utf-8") as f:
            tk = json.load(f)
        tk["tldr"] = "The quokka proxy drops idle connections."
        _w(p, tk)
        t0 = time.perf_counter()
        res = self.ix.update()
        self.assertLess(time.perf_counter() - t0, 1.0)
        self.assertEqual((res["changed"], res["removed"]), (1, 0))
        self.assertEqual(self.top("quokka", self.ix.default_engine())["ref"], "ABC-1002")
        st = os.stat(p)
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))  # touched, same content: no re-index
        self.assertEqual(self.ix.update()["changed"], 0)
        os.remove(os.path.join(self.home, "data", "tickets", "ABC-1003.json"))
        res = self.ix.update()
        self.assertEqual((res["changed"], res["removed"]), (0, 1))
        self.assertFalse([r for r in self.all_results("refund report") if r["ticket"] == "ABC-1003"])

    def test_schema_change_and_damaged_file_rebuild(self):
        self.ix.update()
        saved = self.ix.SCHEMA
        self.addCleanup(setattr, self.ix, "SCHEMA", saved)
        self.assertEqual(self.ix.search("zeppelin")["total"], 1)  # a view open on the file
        self.ix.SCHEMA = saved + 1
        self.assertTrue(self.ix.update()["rebuilt"])
        self.assertEqual(self.ix.search("zeppelin")["total"], 1)  # reopened after the rebuild
        self.assertFalse(self.ix.update()["rebuilt"])
        self.ix.reset()
        with open(self.db(), "wb") as f:
            f.write(b"this is not a database" * 100)
        res = self.ix.update()
        self.assertTrue(res["rebuilt"])
        self.assertGreater(res["units"], 10)
        r = self.ix.rebuild()
        self.assertTrue(r["rebuilt"])
        self.assertEqual(r["units"], res["units"])

    def test_readers_never_write(self):
        st = self.ix.search("zeppelin")
        self.assertEqual(st["total"], 1)
        self.assertFalse(os.path.exists(self.db()), "a search created the index file")
        self.assertEqual(self.ix.stats()["view"], "memory")
        self.ix.update()
        self.assertEqual(self.ix.search("zeppelin")["total"], 1)
        self.assertEqual(self.ix.stats()["view"], "disk")
        before = os.stat(self.db()).st_mtime_ns, os.path.getsize(self.db())
        _w(os.path.join(self.home, "data", "tickets", "ABC-1006.json"), {"id": "ABC-1006", "title": "Wombat import",
                                                                         "last": self.days["day"]})
        self.ix.invalidate()
        self.assertEqual(self.top("wombat", self.ix.default_engine())["ref"], "ABC-1006")  # behind: a copy in memory
        self.assertEqual(self.ix.stats()["view"], "memory")
        self.assertEqual((os.stat(self.db()).st_mtime_ns, os.path.getsize(self.db())), before)
        s = self.ix.stats()
        self.assertEqual(s["file"], ".worklog/cache/search.sqlite")
        self.assertGreater(s["docs"], 10)  # what the view in memory holds
        self.assertIsNotNone(s["built_at"])

    def test_render_updates_the_index_and_fails_open(self):
        from chitragupta import render
        from chitragupta.store import Store
        render.render_all(Store(), {"ticket_prefixes": ["ABC"]}, {}, days=set(), tickets=set())
        self.assertTrue(os.path.isfile(self.db()))
        saved = self.ix.update
        self.addCleanup(setattr, self.ix, "update", saved)

        def boom(full=False):
            raise RuntimeError("index broke")
        self.ix.update = boom
        render.update_search_index()  # logged, not raised
        with open(os.path.join(self.home, ".worklog", "logs", "search.log"), encoding="utf-8") as f:
            self.assertIn("index broke", f.read())


class TestCliSearch(IdxBase):
    def cli(self, *argv):
        from chitragupta import cli
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["search"] + list(argv))
        return rc, buf.getvalue()

    def test_cli_continues_at_offset(self):
        self.assertIn("Continue with --offset 1", self.cli("order", "--limit", "1")[1])
        rc, text = self.cli("order", "--limit", "1", "--offset", "1", "--json")
        self.assertEqual(rc, 0)
        data = json.loads(text)
        self.assertEqual(data["offset"], 1)
        self.assertEqual(data["groups"], self.ix.search("order", limit=1, offset=1)["groups"])
        self.assertEqual(self.cli("order", "--offset", "-1")[0], 2)

    def test_prints_results_with_files(self):
        rc, out = self.cli("create", "order")
        self.assertEqual(rc, 0)
        self.assertIn("## Requests", out)
        self.assertIn("file: " + os.path.join(self.home, "tickets", TICKET, "requests.md"), out)
        self.assertFalse(os.path.exists(self.db()), "a plain search only reads")
        rc, out = self.cli("--rebuild")
        self.assertEqual(rc, 0)
        self.assertIn("Search index rebuilt", out)
        self.assertTrue(os.path.isfile(self.db()))
        rc, out = self.cli("flaky", "--type", "branch,pr", "--repo", "shop-web", "--json")
        self.assertEqual({g["type"] for g in json.loads(out)["groups"]}, {"branch", "pr"})
        self.assertEqual(self.cli("order", "--type", "nope")[0], 2)
        self.assertEqual(self.cli("order", "--from", "2026-13-01")[0], 2)
        self.assertIn("No results", self.cli("xyzzyplugh")[1])


if __name__ == "__main__":
    unittest.main()
