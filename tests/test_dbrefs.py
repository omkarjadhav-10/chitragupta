"""Column identity must survive ticket projection, sampling, service recall and drill-down."""
import json
import unittest

from chitragupta import common, dbflow, dbrefs, mcpserver, relevance, store
from chitragupta.dashboard import answers, api, dbmap
from tests.test_dashboard import Base, TICKET, _w


def flow(table):
    return dict(table=table, component="OrderService.load", operation="select")


def link(left, right, **extra):
    return {"from": left, "to": right, "kind": "join", **extra}


class References(unittest.TestCase):
    def test_hiding_an_owner_does_not_redirect_a_short_reference(self):
        tables = {t: dict(name=t, tickets=[TICKET], relevance="noise" if t.startswith("old.") else "core")
                  for t in ("shop.orders", "old.orders", "shop.people")}
        cat = dict(tables=tables, db_relations={"ok": link("shop.orders.owner", "people.id"),
                                               "unknown": link("orders.owner", "people.id")})
        visible = relevance.catalog_view(cat, lambda t: dict(tables=tables))
        self.assertEqual(list(visible["db_relations"]), ["ok"])

    def test_ticket_short_columns_and_ambiguity(self):
        raw = link("[orders].[buyer_id]", '"shop"."people"."id"')
        tk = dict(data_flow={"x": flow("shop.orders"), "y": flow("shop.people")}, table_relations={"r": raw})
        self.assertEqual(dbflow.relations(tk), [link("shop.orders.buyer_id", "shop.people.id")])
        self.assertEqual(raw["from"], "[orders].[buyer_id]")
        tk["data_flow"]["z"] = flow("archive.orders")
        self.assertEqual(dbflow.relations(tk), [])

    def test_verify_does_not_match_other_schemas_literals_or_unsent_queries(self):
        e = flow("shop.orders")
        tk = dict(data_flow={"x": e, "y": flow("archive.orders")}, queries={
            "1": dict(tables=["archive.orders"], text="SELECT * FROM archive.orders"),
            "2": dict(tables=[], text="SELECT 'shop.orders'"),
            "3": dict(tables=["shop.orders"], sent=False),
            "4": dict(tables=["orders"]), "5": dict(tables=["shop.orders"], review=True),
            "6": dict(tables=["[shop].[orders]"], sent=True)})
        self.assertEqual(dbflow.verify_links(tk, e), [tk["queries"]["6"]])

    def test_flat_join_only(self):
        sql = """SELECT 'join fake.x' FROM [shop].[orders] AS o
                 LEFT JOIN shop.people p ON p.id = o.buyer_id AND o.tenant = p.tenant
                 JOIN shop.regions r ON p.region = r.id /* JOIN foo */ WHERE r.id = 7"""
        self.assertEqual(dbrefs.sql_joins(dict(sent=True, text=sql)), [
            link("shop.people.id", "shop.orders.buyer_id"), link("shop.orders.tenant", "shop.people.tenant"),
            link("shop.people.region", "shop.regions.id")])
        self.assertEqual(dbrefs.sql_joins(dict(sent=False, text=sql)), [])
        for bad in ("SELECT * FROM a x JOIN b x ON x.id=x.id", "SELECT * FROM a JOIN b ON a.id=b.id OR a.id=b.other",
                    "SELECT * FROM a JOIN (SELECT * FROM c) b ON a.id=b.id", sql + "; SELECT 1"):
            self.assertEqual(dbrefs.sql_joins(dict(sent=True, text=bad)), [])


class Maps(Base):
    def test_write_without_column_metadata_keeps_its_component(self):
        st = store.Store()
        entry = dict(flow("shop.orders"), operation="delete")
        dbflow._catalog(st, TICKET, dict(data_flow={"x": entry}))
        writes = st.catalog()["db_writers"]["shop.orders"]["writes"]
        self.assertIn(dict(component=entry["component"], column="", change="delete", tickets=[TICKET]), writes.values())

    def test_sent_join_without_table_metadata_respects_hidden_tables(self):
        path = common.hp("data", "tickets", TICKET + ".json")
        tk = dict(data_flow={"x": flow("shop.orders")}, queries={"q": dict(sent=True,
                  text="SELECT * FROM shop.orders o JOIN shop.people p ON o.owner=p.id")})
        _w(path, tk)
        self.assertIn("shop.people.id", json.dumps(answers.answer("order service", {})))
        tk["tables"] = {"shop.people": {"name": "shop.people", "review": True}}
        _w(path, tk)
        api._cache.clear()
        self.assertNotIn("shop.people", json.dumps(answers.answer("order service", {})))

    def setUp(self):
        super().setUp()
        self.tables = ["shop.orders", "shop.people", "archive.orders", "shop.orders_old"]
        self.cat = {"tables": {n: {"name": n} for n in self.tables}, "db_relations": {
            "buyer": link("shop.orders.buyer_id", "shop.people.id", tickets=[TICKET]),
            "seller": link("shop.orders.seller_id", "shop.people.id"),
            "wrong": link("archive.orders.old_id", "shop.people.id"),
            "bare": link("orders.buyer_id", "people.id"),
            "prefix": link("shop.orders_old.ref_id", "shop.people.id")}}
        self.links = [link("shop.people.id", "shop.orders.buyer_id", sampled=10, matched=9),
                      link("shop.orders.seller_id", "shop.people.id", sampled=10, matched=1)]
        self.write()

    def write(self):
        _w(common.hp("data", "catalog.json"), self.cat)
        _w(common.hp("data", "db-schema", "_linkmap.json"), {"result": {"links": self.links}})
        api._cache.clear()

    def test_parallel_joins_keep_distinct_samples(self):
        data = dbmap.table("shop.orders")
        self.assertEqual(len(data["links"]), 2)
        by_count = {r["matched"]: r for r in data["links"]}
        self.assertEqual(by_count[9]["tickets"], [TICKET])
        self.assertEqual(by_count[1]["tickets"], [])
        self.assertEqual(len(dbmap.graph()["graph"]["edges"]), 4)
        kb = {r["from"]: r for r in api.knowledge()["relations"]}
        self.assertTrue(kb["shop.orders.buyer_id"]["sample_matched"])
        self.assertFalse(kb["orders.buyer_id"]["sample_matched"])
        self.assertFalse(kb["shop.orders.seller_id"]["sample_matched"])

    def test_mcp_uses_exact_owner(self):
        result = mcpserver.tool_get_db_table({"name": "shop.orders"}, {})
        self.assertIn("shop.orders.buyer_id", result)
        self.assertNotIn("archive.orders", result)
        self.assertNotIn("orders_old", result)

    def test_ask_distinguishes_join_evidence_from_service_access(self):
        tk = dict(data_flow={"x": flow("shop.orders")},
                  tables={"shop.people": {"name": "shop.people"}},
                  table_relations={"j": link("orders.buyer_id", "shop.people.id", evidence="load.py:19")},
                  queries={"q1": dict(sent=True, tables=["shop.orders", "shop.people"],
                                      text="SELECT * FROM shop.orders o JOIN shop.people p ON o.seller_id=p.id WHERE p.id=42")})
        _w(common.hp("data", "tickets", TICKET + ".json"), tk)
        a = answers.answer("How does order service work and which tables are related?", {})
        sections = {s["name"]: s["rows"] for s in a["sections"]}
        self.assertEqual([r["table"] for r in sections["Database access"]], ["shop.orders"])
        rel = sections["Table relationships"]
        self.assertEqual({r["text"] for r in rel}, {"shop.orders.buyer_id → shop.people.id",
                                                    "shop.orders.seller_id → shop.people.id"})
        self.assertNotIn("WHERE", json.dumps(a))
        self.assertIn("load.py:19", json.dumps(rel))
        self.assertIn("shop.orders.seller_id", mcpserver.tool_search({"q": "order service", "type": "knowledge"}, {}))
