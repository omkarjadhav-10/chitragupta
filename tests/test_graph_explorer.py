"""End-to-end reads of the synthetic published index, with scope and parity checks."""
import json
import os
import unittest
from unittest import mock

from chitragupta import common, graphexplorer as ex, graphmodel, graphviews as gv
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


class RecordedEvidence(ViewBase):
    """`investigate`: every record on a ticket, here one whose Jira card has no acceptance criteria."""
    KEY = "ABC-1002"

    def setUp(self):
        super().setUp()
        from chitragupta import gitcmd
        common.write_json(common.hp("data", "git", gitcmd.repo_key("shop"), "repo.json"),
                          fx.repo_json(os.path.join(common.home(), "clones", "shop")))
        fx.write_card(common.home(), self.KEY, [])

    def record(self, commits=(), files=(), tests=None, prs=(), shared=()):
        self.put(self.KEY, commits={c["sha"]: c for c in commits}, files={f["path"]: f for f in files}, tests=tests or {},
                 git={"repos": {"shop": {"repo": "shop", "prs": list(prs), "rows": [], "branches": []}}},
                 release={"repos": {"shop": {"shared": list(shared)}}})
        self.sync()

    def find(self, **args):
        params = dict(ticket=self.KEY, view="investigate", **args)
        out = ex.read(params)
        with mock.patch.dict(os.environ, {gv.READS_ENV: "full"}):
            self.assertEqual(out, ex.read(params))
        self.assertLessEqual(ex.cv._size(out), ex.cv.MAX_BYTES)
        return out

    def run_of(self, tid, command, status="passed", at="2026-01-05T12:00:00+00:00", **more):
        return dict({"id": tid, "at": at, "day": "2026-01-05", "session": "sess-1", "command": command, "status": status}, **more)

    def test_newest_first_across_offsets_and_undated_last(self):
        self.record(commits=[fx.commit_rec(1, "Half past eleven, UTC", date="2026-01-06T23:30:00+00:00"),
                             fx.commit_rec(2, "Two in the morning, UTC", date="2026-01-06T20:00:00-06:00"),
                             fx.commit_rec(3, "Two days before", date="2026-01-04T09:00:00Z"),
                             fx.commit_rec(4, "No date", date="0001-01-01T00:00:00Z")])
        self.assertEqual([i["label"] for i in self.find(kind="commit")["items"]],
                         ["Two in the morning, UTC", "Half past eleven, UTC", "Two days before", "No date"])

    def test_the_list_counts_what_the_summary_counts(self):
        self.record(commits=[fx.commit_rec(1, "Add the filter"), fx.commit_rec(2, "Cover the filter")],
                    files=[fx.file_rec("src/orders/list.py")],
                    tests={"t1": self.run_of("t1", "python -m unittest tests.test_shop"),
                           "t2": self.run_of("t2", "mvn -pl shop test-compile", status="unknown")})
        summary = self.read(ticket=self.KEY)["evidence"]["totals"]
        every = self.find()
        self.assertEqual(summary["test_runs"]["not_tests"], 1)
        self.assertEqual(every["not_tests"], 1)
        for name, kind in gv.INVENTORY:
            self.assertTrue(summary[name]["total"], name)
            self.assertEqual(every["totals"][kind], summary[name]["total"], name)
            one = self.find(kind=kind)
            self.assertEqual((one["total"], len(one["items"])), (summary[name]["total"],) * 2, name)
            self.assertEqual(one["totals"], every["totals"])   # every tab's count comes with any tab
        self.assertEqual(every["total"], sum(every["totals"].values()))

    def test_one_item_per_commit_and_only_commands_that_run_tests(self):
        sha = "a66b691363155a104159f3aa3b8320bd59baa114"

        def node(nid, kind, label, at, repo="azure:host.test/acme/Shop/shop-api", **attrs):
            return {"id": nid, "type": kind, "label": label, "lifecycle": "current", "observed_at": at, "attrs": attrs,
                    "repo_id": repo, "location": "", "workflow": "", "source_ref": ""}
        nodes = {n["id"]: n for n in (
            node("c1", "commit", "Fill the copy", "2026-01-05T09:00:00Z", sha=sha, sha_basis="full", short=sha[:9]),
            node("c2", "commit", "Fill the copy", "2026-01-05T09:00:00Z", sha=sha[:9], sha_basis="prefix", short=sha[:9]),
            node("t1", "test_run", "unknown: cd /src/shop && mvn -B -pl shop test > t.log 2>&1", "2026-01-06T09:00:00Z",
                 status="unknown", counts={"total": 62, "failed": 0, "errors": 0}),
            node("t2", "test_run", "unknown: mvn -pl shop test-compile", "2026-01-06T10:00:00Z", status="unknown"),
            node("t3", "test_run", "unit tests (attempt 1)", "2026-01-06T11:00:00Z", status="failed", source="ci"))}
        reader = ex.graphquery.Whole({"nodes": nodes, "edges": []}, None)
        extra, items, total = ex.investigate(reader, {}, {}, {}, 0, False)
        self.assertEqual([i["id"] for i in items], ["t3", "t1", "c1"])   # a CI check is named, not a command
        self.assertEqual((total, extra["not_tests"], extra["totals"]["commit"], extra["totals"]["test_run"]), (3, 1, 1, 2))
        held = gv._inventory({"nodes": nodes}, False)["totals"]
        self.assertEqual((held["commits"]["total"], held["test_runs"]["total"], held["test_runs"]["not_tests"]), (1, 2, 1))
        run = items[1]
        self.assertEqual((run["label"], run["counts"], run["attrs"]["status"], run["repository"]),
                         ("unknown: mvn -B -pl shop test", "62 run, 0 failed, 0 errors", "unknown", "shop-api"))
        nodes["t1"]["repo_id"] = "path:c:/clones/private/shop"   # a local folder is not a repository name
        self.assertEqual(ex.investigate(reader, {"kind": "test_run"}, {}, {}, 0, False)[1][1]["repository"], "")

    def test_shared_pull_requests_are_counted_and_listed_apart(self):
        self.record(prs=[fx.pull_request(7)],
                    shared=[{"number": 90, "title": "January release", "state": "merged", "source": "release/2026.01",
                             "target": "main", "carries": 2, "of": 3, "role": "main", "created_at": "2026-01-09T09:00:00+00:00"}])
        every = self.find(kind="pull_request")
        self.assertEqual((every["totals"]["pull_request"], every["totals"]["shared"], every["total"]), (1, 1, 2))
        numbers = lambda out: [i["attrs"]["number"] for i in out["items"] if i["type"] == "pull_request"]
        self.assertEqual(numbers(self.find(kind="pull_request", scope="own")), [7])
        self.assertEqual(numbers(self.find(scope="own")), [7])
        shared = self.find(scope="shared")
        self.assertEqual((numbers(shared), shared["total"]), ([90], 1))
        a = shared["items"][0]["attrs"]
        self.assertEqual((a["target"], a["source"], a["carries"], a["of"], a["state"]),
                         ("main", "release/2026.01", 2, 3, "merged"))
        for bad in ({"scope": "mine"}, {"kind": "branch"}):
            with self.assertRaises(ValueError):
                self.find(**bad)
        with self.assertRaises(ValueError):
            ex.read({"ticket": self.KEY, "view": "gaps", "scope": "own"})

    def test_search_and_pages(self):
        self.record(commits=[fx.commit_rec(n, "Step %03d" % n, date="2026-01-05T%02d:%02d:00+00:00" % (n // 60, n % 60))
                             for n in range(1, 121)], files=[fx.file_rec("src/orders/list.py")], prs=[fx.pull_request(7)])
        rows, cursor, held = [], None, None
        while True:
            page = self.find(kind="commit", query="STEP", **({"cursor": cursor} if cursor else {}))
            self.assertEqual((page["offset"], page["total"]), (len(rows), 120))
            rows += page["items"]
            cursor = page["next_cursor"]
            if not cursor:
                break
            held = cursor
        self.assertEqual([i["label"] for i in rows], ["Step %03d" % n for n in range(120, 0, -1)])
        for other in ({"kind": "commit"}, {"kind": "commit", "query": "step 1"},
                      {"kind": "commit", "query": "STEP", "scope": "own"}, {"query": "STEP"}):
            with self.assertRaises(ValueError):   # a cursor belongs to the filters it was made for
                self.find(cursor=held, **other)
        self.assertEqual([i["label"] for i in self.find(query=rows[3]["attrs"]["short"])["items"]], ["Step 117"])
        self.assertEqual([i["type"] for i in self.find(query="orders/LIST.py")["items"]], ["code_change"])
        self.assertEqual([i["type"] for i in self.find(query="#7")["items"]], ["pull_request"])
        none = self.find(query="nothing like this")
        self.assertEqual((none["items"], none["total"], none["totals"]["commit"]), ([], 0, 120))
        with self.assertRaises(ValueError):
            self.find(query="x" * 121)

    def test_privacy_shows_and_finds_no_hidden_text(self):
        self.record(commits=[fx.commit_rec(1, "Secret subject")], files=[fx.file_rec("src/orders/list.py")],
                    tests={"t1": self.run_of("t1", "python -m unittest tests.test_orders")},
                    prs=[dict(fx.pull_request(7), title="Secret title")])
        private = self.find(privacy=True)
        self.assertEqual(private["totals"], self.find()["totals"])
        for hidden in ("Secret", "src/orders", "test_orders", "feature/", "acme", "main"):
            self.assertNotIn(hidden, json.dumps(private["items"]))
        self.assertLessEqual({k for i in private["items"] for k in i["attrs"]}, set(ex._SAFE_ATTRS))
        for query in ("secret", "orders", "feature/"):   # a search can't confirm what is hidden
            self.assertTrue(self.find(query=query)["total"], query)
            self.assertEqual(self.find(query=query, privacy=True)["total"], 0, query)
        self.assertEqual(self.find(query="#7", privacy=True)["total"], 1)

    def test_a_location_outside_the_profile_is_not_counted(self):
        self.record(commits=[fx.commit_rec(1, "Add the filter")],
                    files=[fx.file_rec("src/a.py", repo_root=self.repo)])
        self.assertEqual(self.find()["totals"]["code_change"], 1)
        with self.without(self.repo):
            out = self.find()
            self.assertEqual(out["totals"]["code_change"], 0)
            self.assertNotIn("src/a.py", json.dumps(out))


if __name__ == "__main__":
    unittest.main()
