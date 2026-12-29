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

    def test_service_paths_preserve_owners_steps_and_history(self):
        def flow(step, actor, table, **extra):
            return dict(step=step, component=actor, table=table, operation="select", scenario="Upload",
                        trigger="POST /files?private=value", **extra)
        self.record["data_flow"] = {
            "later": flow(2, "DocumentServiceImpl.upload", "shop.versions", repo="acme-document-service",
                          via="VersionRepo.lookup"),
            "start": flow(1, "DocumentServiceImpl.upload", "shop.files", repo="acme-document-service"),
            "other": flow(3, "OrderServiceImpl.updateDocuments", "shop.orders"),
            "old": flow(4, "DocumentService.upload", "shop.old", phase="before")}
        self.record["items"]["before"] = dict(kind="how_it_works", phase="before", title="DocumentService used stale files")
        self.save(self.record)
        a = answers.answer("acme-document-service", self.cfg)
        self.assertEqual(a["guide"], answers.answer(self.question, self.cfg)["guide"])
        guide = a["guide"]
        self.assertNotIn("shop.orders", json.dumps(guide))
        self.assertNotIn("shop.old", json.dumps(guide))
        self.assertNotIn("private=value", json.dumps(a))
        self.assertEqual(guide["name"], "Document Service")
        trace = next(f for f in guide["flows"] if f["revision"])
        self.assertEqual(trace["steps"][0]["via"], ["src/handlers.py:10", "src/repo.py:20-23"])
        upload = next(f for f in guide["flows"] if f["activity"] == "Upload")
        self.assertEqual([s["number"] for s in upload["steps"]], [1, 2])
        self.assertEqual(upload["steps"][1]["via"], ["VersionRepo.lookup"])
        sections = {s["name"]: s["rows"] for s in a["sections"]}
        self.assertIn("stale files", json.dumps(sections["History and fixes"]))
        self.assertNotIn("stale files", json.dumps(sections["How it works"]))

    def test_only_exact_personal_sql_corroborates_a_pair(self):
        def relation(a, b, note):
            return {"from": a, "to": b, "evidence": note, "kind": "join"}
        self.record["table_relations"] = {
            "a": relation("shop.files.owner", "shop.people.id", "owner.py:7"),
            "b": relation("shop.people.id", "shop.files.owner", "file.py:11"),
            "c": relation("shop.files.editor", "shop.people.id", "file.py:15"),
            "d": relation("shop.files.bad", "shop.people.id", "Lookup tests whether the IDs coincide (hypothesis)"),
            "e": relation("shop.audit.ref", "shop.people.id", "unrelated")}
        self.save(self.record)
        def query(col, schema="shop", **kw):
            return dict(text=f"SELECT * FROM {schema}.files f JOIN shop.people p ON p.id=f.{col}", **kw)
        self.save(dict(id="ABC-1025", queries={"sent": query("owner", sent=True, date="2026-01-02"),
                                               "draft": query("editor", sent=False),
                                               "other": query("editor", "archive", sent=True),
                                               "noise": query("editor", sent=True, review=True)}))
        # Recording new work normally promotes a context ticket into personal history.
        scope = answers.api.scope_index(self.cfg)
        self.assertEqual(scope["ABC-1012"]["basis"], "context")
        self.save(dict(id="ABC-1012", title="Context", queries={"hidden": query("editor", sent=True)}))
        with mock.patch.object(answers.api, "scope_index", return_value=scope):
            a = answers.answer(self.question, self.cfg)
        sections = {s["name"]: s["rows"] for s in a["sections"]}
        self.assertEqual(len(sections["Table relationships"]), 2)
        verified, note = sections["Table relationships"]
        self.assertIn("files.owner", verified["text"])
        self.assertEqual(verified["proofs"][0]["ticket"], "ABC-1025")
        self.assertEqual(verified["proofs"][0]["kind"], "SQL join")
        self.assertEqual(len(verified["proofs"]), 3)
        self.assertEqual(note["kind"], "Ticket relation")
        self.assertIn("files.bad", sections["Needs review"][0]["text"])
        self.assertNotIn("shop.people", json.dumps(a["guide"]))
        self.assertNotIn("SELECT *", json.dumps(a))

    def test_service_owner_is_not_a_method_or_unrelated_table(self):
        self.save(dict(id="ABC-1026", data_flow={"a": dict(component="OrderService.updateDocuments",
                       operation="delete", table="shop.documents")}))
        self.assertNotIn("ABC-1026", json.dumps(answers.answer(self.question, self.cfg)))
        self.assertFalse(answers.answer("missing-document-service", self.cfg)["matched"])

    def test_scenarios_keep_their_ticket_and_do_not_merge_different_activities(self):
        def step(activity):
            return dict(scenario=activity, component="DocumentService.run", table="shop.files", operation="select")
        for key in ("ABC-1027", "ABC-1028"):
            self.save(dict(id=key, data_flow={name: step(name) for name in ("Preview", "Sync", "Download")}))
        answer = answers.answer("document service", self.cfg)
        paths = [p for p in answer["guide"]["flows"] if p["ticket"] in ("ABC-1027", "ABC-1028")]
        self.assertEqual(len(paths), 6)
        self.assertEqual({p["activity"] for p in paths}, {"Preview", "Synchronization", "Download"})
        self.assertTrue(all(len(p["steps"]) == 1 for p in paths))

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
