"""End-to-end reads of the synthetic published index, with scope and parity checks."""
import json
import os
from unittest import mock

from chitragupta import graphexplorer as ex, graphmodel, graphviews as gv
from tests import graphfixture as fx
from tests.test_graph_views import A, FILTER, ViewBase


class Explorer(ViewBase):
    def project(self, view, **args):
        params = dict(ticket=A, view=view, **args)
        result = ex.read(params)
        with mock.patch.dict(os.environ, {gv.READS_ENV: "full"}):
            self.assertEqual(result, ex.read(params))
        self.assertLessEqual(ex.cv._size(result), ex.cv.MAX_BYTES)
        return result

    def test_failure_scope_and_missing_steps(self):
        second = self.second(failed=True)
        self.sync()
        first = self.read()["next_issue"]
        self.assertEqual((first["kind"], first["workflow"]), ("failure", second["id"]))
        self.assertEqual(self.project("gaps")["items"][0], first)
        with self.without(self.repo_b):
            self.assertNotIn(second["id"], json.dumps(self.project("gaps")))
            self.assertNotEqual(self.read()["next_issue"]["kind"], "failure")
        for dim in ("plan_coverage", "implementation"):
            self.assertIn("partial", graphmodel.next_action([{"id": "ac1", "statuses": {dim: {"state": "Partial"}}}], [])
                          if dim == "plan_coverage" else graphmodel.issues({"statuses": {dim: {"state": "Partial"}}})[0]["kind"])

    def test_mapped_plan_still_needs_evaluation(self):
        row = {"id": "ac1", "statuses": {dim: {"state": states[-1]} for dim, states in graphmodel.ORDER.items()}}
        row["statuses"]["plan_coverage"] = graphmodel.plan_coverage(True, True, None, True)
        self.assertEqual(graphmodel.next_action([row], []), "evaluate mapped plan coverage: ac1")
        self.sync()
        self.assertIn("unevaluated", {i["kind"] for i in self.project("gaps")["items"]})
        self.assertEqual(self.read()["next_issue"]["kind"], "implementation")

    def test_basis_filters_do_not_invent_unlinked_evidence(self):
        self.map(self.rec, evidence="commit:" + fx.sha(1), criteria=["ac1"])
        self.sync()
        full = self.read(view="trace", requirement="ac1")
        linked = {i["node"]["id"] for i in full["items"] if i["edge"]}
        filtered = self.read(view="trace", requirement="ac1", basis="observed")
        self.assertGreater(filtered["filtered_count"], 0)
        self.assertFalse(linked & {i["node"]["id"] for i in filtered["items"] if not i["edge"]})

    def test_search_and_bookmark_outside_first_page(self):
        from chitragupta import common
        fx.write_card(common.home(), A, [FILTER] + ["Rule %d applies" % i for i in range(2, 121)])
        self.sync()
        row = self.project("find", query="Rule 120")["items"][0]
        self.assertNotIn(row["id"], {r["id"] for r in self.read()["rows"]})
        self.assertEqual(self.project("explain", requirement="R120")["row"], row)
        self.assertFalse(self.project("find", query="Rule 120", privacy=True)["items"])
        with self.assertRaises(ValueError):
            self.project("find", query="abc", cursor=self.project("find")["next_cursor"])

    def test_explanation_scoped_to_visible_workflows(self):
        other = self.second(failed=True)
        self.sync()
        why = self.project("explain", requirement="R1")
        self.assertTrue(any(i["workflow"] == other["id"] for i in why["items"]))
        with self.without(self.repo_b):
            self.assertNotIn(other["id"], json.dumps(self.project("explain", requirement="R1")))
        with self.assertRaises(ValueError):
            self.project("explain", requirement="R1", node="bad")

    def test_paths_keep_every_endpoint(self):
        other = self.second(failed=True)
        self.sync()
        graph = self.project("subgraph", requirement="R1")
        self.assertGreater(len(graph["items"]), 1)
        self.assertEqual(len({i["edge"]["id"] for i in graph["items"]}), graph["total"])
        for item in graph["items"]:
            self.assertEqual(item["edge"]["src"], item["source"]["id"])
            self.assertEqual(item["edge"]["dst"], item["target"]["id"])
        self.assertTrue(any(i["review"] for i in graph["items"]))
        steps = {i["target"]["repository"] for i in graph["items"] if i["target"]["type"] == "plan_step"}
        self.assertEqual(len(steps), 2)
        private = self.project("subgraph", requirement="R1", privacy=True)
        self.assertFalse(any(i["target"]["repository"] for i in private["items"]))
        with self.without(self.repo_b):
            self.assertNotIn(other["id"], json.dumps(self.project("subgraph", requirement="R1")))

    def test_diamond_and_cycle_keep_all_parents(self):
        from chitragupta.graphquery import Whole
        nodes = {i: {"id": i, "type": "commit", "lifecycle": "current"} for i in "abcd"}
        edges = [dict(id=s+t, src=s, dst=t, type="EQUIVALENT_TO", lifecycle="current", basis="observed")
                 for s, t in ("ab", "ac", "bd", "cd", "da")]
        reader = Whole({"nodes": nodes, "edges": edges[::-1]}, set(nodes))
        links, pending = ex._walk(reader, ["a"], {})
        self.assertEqual([e["id"] for e in links], ["ab", "ac", "bd", "cd", "da"])
        self.assertEqual(pending, [])

    def test_queue_and_review(self):
        other = self.second(failed=True)
        self.sync()
        from chitragupta.dashboard import api
        with mock.patch.object(api, "scope_index", wraps=api.scope_index) as scopes:
            overview = ex.read({"view": "overview"})
            self.assertLessEqual(scopes.call_count, 2)
        self.assertEqual(overview["items"][0]["ticket"], A)
        self.assertEqual(overview["items"][0]["kind"], "failure")
        unlinked = ex.read({"view": "overview", "queue": "implementation"})
        self.assertEqual(unlinked["items"][0]["kind"], "implementation")
        review = self.project("review")
        self.assertEqual(review["eligible"], 2)
        self.assertIn(other["id"], json.dumps(review))
        with self.without(self.repo_b):
            self.assertNotIn(other["id"], json.dumps(self.project("review")))
            self.assertFalse(ex.read({"view": "overview", "queue": "failure"})["items"])

    def test_history_range_and_missing_checkpoint(self):
        self.sync()
        from chitragupta import common, profile
        today = profile.today(self.cfg)
        self.assertTrue(self.project("history", window="range", start=today, end=today)["items"])
        self.assertTrue(self.project("history", window="checkpoint")["reason"])
        self.assertFalse(self.project("history", window="range", start="2000-01-01", end="2000-01-02")["items"])
        with self.assertRaises(ValueError):
            self.project("history", window="invalid")

    def test_impact_and_inventory(self):
        self.map(self.rec, evidence="commit:" + fx.sha(1), criteria=["ac1"])
        self.sync()
        inventory = self.project("investigate", kind="commit")
        commit = next(n for n in inventory["items"] if "filter" in n["label"])
        result = self.project("impact", node=commit["id"])
        self.assertIn("ac1", [r["label"] for r in result["requirements"]])
        self.assertTrue(result["checks"])
        self.assertIsNone(ex._identity({"type": "commit", "attrs": {"sha": "1234"}, "repo_id": "name:shop"}))
        with self.assertRaises(ValueError):
            self.project("impact", node="gx_" + "1" * 24)

    def test_suggestion_rechecked_on_confirmation(self):
        from chitragupta import common, store
        tk = self.tk(A)
        tk["tests"]["t2"]["command"] = "python -m unittest tests.test_AC2"
        common.write_json(store.ticket_path(A), tk)
        self.sync()
        before = self.read()["counts"]
        candidate = self.project("suggestions")["items"][0]
        self.assertEqual(candidate["criterion"], "ac2")
        self.assertEqual(before, self.read()["counts"])
        self.assertFalse(self.project("suggestions", privacy=True)["items"])
        with self.assertRaises(ValueError):
            self.map(self.rec, proposal="outdated")
        old = candidate["proposal"]
        tk["tests"]["t2"]["status"] = "passed"
        common.write_json(store.ticket_path(A), tk)
        with self.assertRaises(ValueError):
            self.map(self.rec, proposal=old)
        self.sync()
        current = self.project("suggestions")["items"][0]
        updated = self.map(self.rec, proposal=current["proposal"])
        self.assertEqual(updated["evidence"][-1]["criteria"], ["ac2"])
        self.assertEqual(updated["evidence"][-1]["coverage"], "partial")
        with self.assertRaises(ValueError):
            self.map(updated, proposal=current["proposal"])
        self.sync()
        self.assertFalse(self.project("suggestions")["items"])

    def test_catalog_requires_visible_object_and_environment(self):
        from types import SimpleNamespace
        from chitragupta import dbaccess, dbflows, dbmodel
        self.sync()
        obj = next(iter(dbmodel.DB_KINDS))
        edge = {"source": "api", "target": "orders", "kind": "reads", "context": {"tickets": [A]}}
        vis = SimpleNamespace(edges={"e": edge}, nodes={"orders": {"kind": obj}, "api": {"kind": "handler"}},
                              inferred_only=set(), tickets=lambda e: [A], ticket_ok=lambda k: True,
                              label=lambda i: i, env_of=lambda i: "qa", conn_of=lambda i: "sample",
                              adj={"orders": ["e"]})
        with mock.patch.object(dbflows, "Visible", return_value=vis):
            self.assertFalse(self.project("catalog")["items"])
            with mock.patch.object(dbaccess, "resolve_connection", return_value=("sample", None)):
                self.assertEqual(self.project("catalog")["items"][0]["object"], "orders")
                self.assertFalse(self.project("catalog", privacy=True)["items"])

    def test_recent_only_after_retained_transition(self):
        self.sync()
        self.assertFalse(ex.read({"view": "overview", "queue": "recent"})["items"])
        self.captured_test(self.rec, "t4")
        self.map(self.rec, evidence="test:t4", criteria=["ac2"], coverage="complete")
        self.sync()
        recent = ex.read({"view": "overview", "queue": "recent"})
        self.assertEqual(recent["items"][0]["ticket"], A)
        self.advance(days=8)
        self.assertFalse(ex.read({"view": "overview", "queue": "recent"})["items"])
    def test_review_pages_label_earlier_release_facts(self):
        from chitragupta import common, store
        tk = self.tk(A)
        tk["release"] = {"uat": {"accepted": {"rev": "current", "state": "yes"},
                                 "history": [{"rev": "old-%d" % n, "kind": "accepted"} for n in range(64)]}}
        common.write_json(store.ticket_path(A), tk)
        self.sync()
        page = self.project("review")
        self.assertTrue(page["next_cursor"])
        rows = page["items"] + self.project("review", cursor=page["next_cursor"])["items"]
        self.assertEqual(len(rows), page["total"])
        self.assertEqual(sum("earlier revision" in i["text"] for i in rows), 64)

    def test_pruned_wording_baseline(self):
        entry = {"profile_generation": "p", "seq": 12, "prev": 11,
                 "delta": {"requirements": {"modified": ["r"]}}}
        rows, reason = ex._interval({"window": "wording"}, [entry], {"generation": "p"}, "r")
        self.assertIsNone(rows)
        self.assertIn("retention", reason)
