"""Personal questions must preserve the provenance of every service and database claim."""
import json
from unittest import mock

from chitragupta import common, endpoint_traces, mcpserver, store
from chitragupta.dashboard import answers
from tests.test_dashboard import Base, _w, snapshot
from tests.test_endpoint_traces import TRACE, ACCESS


class KnowledgeAnswers(Base):
    def setUp(self):
        super().setUp()
        self.cfg = {"profile": {"display_name": "Dev Example", "focus": "documents",
                                "include_tickets": {"ABC-1010": "current work"}}}
        self.question = "How does document services work and what DB tables are involved in it?"
        self.record = store.new_ticket("ABC-1010")
        self.record.update(title="Document lookup", title_source="jira", repos=["C:/src/document-service"],
                           jira={"parent": "ABC-1012"}, last="2025-01-01",
                           tables={"shop.audit": {"name": "shop.audit"}},
                           queries={"q": {"tables": ["shop.files"], "sent": True, "text": "private SQL"}},
                           items={"x": {"kind": "how_it_works", "title": "DocumentService loads stored files"}})
        st = store.Store()
        endpoint_traces.merge(st, "ABC-1010", [dict(TRACE, handler="DocumentService.load", path="/documents",
                                                   accesses=[dict(ACCESS, table="shop.files", operation="select")])], {})
        self.record["endpoint_traces"] = st.ticket("ABC-1010")["endpoint_traces"]
        self.save(self.record)
        self.save(dict(id="ABC-1011", status="Done", last="2024-01-01",
                       data_flow={"a": dict(component="DocumentService.save", table="shop.files", operation="insert",
                                           confidence="likely", evidence=["save.py:23"]),
                                  "b": dict(scenario="Document delivery", component="MailJob", table="shop.mail",
                                            operation="select")}))
        for key in ("ABC-1012", "ABC-1013"):
            self.save(dict(id=key, title_source="jira", title="Document restricted"))

    def save(self, tk):
        _w(common.hp("data", "tickets", tk["id"] + ".json"), tk)

    def test_scope_and_access(self):
        before = snapshot(self.home)
        a = answers.answer(self.question, self.cfg, check_files=True)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual((a["name"], a["matched"], a["current"]), ("Dev Example", 2, 1))
        self.assertEqual({s["basis"] for s in a["sources"]}, {"current", "history"})
        self.assertNotIn("restricted", json.dumps(a))
        self.assertNotIn("private SQL", json.dumps(a))
        sections = {s["name"]: s["rows"] for s in a["sections"]}
        self.assertIn("loads stored files", sections["How it works"][0]["text"])
        trace, flow = sections["Database access"]
        self.assertEqual((trace["tickets"], trace["operation"], trace["query"]), (["ABC-1010"], "select", True))
        self.assertIn("src/repo.py:20", trace["cite"])
        self.assertIn("Saved revision", trace["check"])
        self.assertEqual((flow["operation"], flow["check"], flow["query"]), ("insert", "Recorded as likely", False))
        self.assertEqual({r["table"] for r in sections["Other tables on these tickets"]}, {"shop.audit", "shop.mail"})
        self.assertNotIn("shop.mail", a["message"])
        self.assertEqual(answers.answer("", self.cfg)["current"], 1)
        self.assertEqual(answers.answer("", {})["current"], 0)

    def test_no_hidden_or_unsubstantiated_answers(self):
        self.record["items"].update(old=dict(kind="fix", title="Document outdated", status="superseded"),
                                    guess=dict(kind="finding", title="Document guess", status="hypothesis"))
        self.record["tables"]["shop.files"] = dict(name="shop.files", review={"why": "check"})
        self.record["data_flow"] = {"x": dict(component="DocumentService", table="shop.files", operation="update")}
        self.save(self.record)
        a = answers.answer("ABC-1010", self.cfg)
        for absent in ("shop.files", "outdated", "guess"):
            self.assertNotIn(absent, json.dumps(a))
        self.assertIn("No matching route", a["message"])
        for q in ("what tables are used?", "which tables does phantom service use?"):
            self.assertEqual(answers.answer(q, self.cfg)["sections"], [])

    def test_corroboration_requires_qualified_name_and_sent_query(self):
        self.record["queries"] = {"a": dict(tables=["archive.files"], sent=True),
                                  "b": dict(tables=["shop.files"], sent=False),
                                  "c": dict(tables=["shop.files"], sent=True, relevance="noise")}
        self.save(self.record)
        result = answers.answer(self.question, self.cfg)
        self.assertFalse(any(r["query"] for s in result["sections"] for r in s["rows"]))

    def test_mcp_uses_saved_records(self):
        with mock.patch.object(endpoint_traces, "worktree_checker", side_effect=AssertionError):
            text = mcpserver.tool_search(dict(q=self.question, type="knowledge"), self.cfg)
        for expected in ("ABC-1010", "ABC-1011", "DocumentService", "shop.files", "save.py:23", "Saved evidence"):
            self.assertIn(expected, text)
        with self.assertRaises(mcpserver.ToolError):
            mcpserver.tool_search(dict(q=self.question, type="knowledge", repo="shop"), self.cfg)

    def test_sent_sql_alone_is_context_only(self):
        self.save(dict(id="ABC-1020", queries={
            "q": dict(purpose="Inspect settlement", tables=["shop.receipt"], sent=True, text="private query"),
            "unused": dict(purpose="Inspect settlement", tables=["shop.guess"], sent=False)}))
        result = answers.answer("settlement", self.cfg)
        self.assertEqual(result["matched"], 1)
        self.assertEqual([s["name"] for s in result["sections"]], ["Other tables on these tickets"])
        self.assertEqual(result["sections"][0]["rows"][0]["table"], "shop.receipt")
        self.assertNotIn("shop.guess", json.dumps(result))
        self.assertNotIn("private query", json.dumps(result))

    def test_identical_traces_share_citations_without_merging_revisions(self):
        st = store.Store()
        for key, rev in (("ABC-1021", "a"), ("ABC-1022", "a"), ("ABC-1023", "b")):
            endpoint_traces.merge(st, key, [dict(TRACE, revision=rev * 40)], {})
            self.save(st.ticket(key))
        result = answers.answer("Orders.update", self.cfg)
        rows = next(s["rows"] for s in result["sections"] if s["name"] == "Database access")
        self.assertEqual([r["count"] for r in rows], [2, 1])
        self.assertCountEqual(rows[0]["tickets"], ["ABC-1021", "ABC-1022"])

    def test_one_long_flow_does_not_crowd_out_other_tickets(self):
        self.save(dict(id="ABC-1030", last="2026-03-01", data_flow={
            str(i): dict(component="DocumentService", table="shop.t%d" % i, operation="select") for i in range(25)}))
        result = answers.answer(self.question, self.cfg)
        access = next(s for s in result["sections"] if s["name"] == "Database access")
        self.assertEqual((len(access["rows"]), access["total"]), (12, 27))
        self.assertEqual({t for r in access["rows"] for t in r["tickets"]}, {"ABC-1010", "ABC-1011", "ABC-1030"})
