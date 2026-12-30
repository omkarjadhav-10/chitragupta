"""Companion redesign backend: stable action IDs, selection-scoped next actions, the labelled suggestion, the paged
Updates read, the browser guard and the one navigation action (companion_open_workspace).

Synthetic data only (ABC-…, acme.test), frozen clocks, isolated data homes. The dashboard lifecycle and the browser
launcher are always stubbed; a read, render or poll never reaches either.
"""
import json
import unittest
from unittest import mock

from tests.support import Isolated
from tests.test_companion_views import ViewBase
from chitragupta import common, companion_mcp, companionnav as nav, companionviews as views, dashboard, profile, \
    workflowstore
from chitragupta.safety import Blocked, browser


def items(n, ticket="ABC-1001", kind="alert"):
    return [{"id": "%s:%s:k%03d:r" % (kind, ticket, i), "generation": "%016x" % i, "kind": kind, "ticket": ticket,
             "label": "Review branch alert", "text": "Synthetic alert %d" % i, "source": "branch tracking"}
            for i in range(n)]


class NextAction(ViewBase):
    def test_explicit_ticket_without_workflow_gets_its_own_setup_action_not_another_ticket(self):
        self.planned("ABC-1001")                       # a saved workflow ranks first in the planner
        snap = self.read("snapshot", ticket="ABC-1002")  # explicitly select the other ticket, which has none
        na = snap["next_action"]
        self.assertEqual(na["id"], "setup_task")
        self.assertEqual(na["ticket"], "ABC-1002")
        self.assertEqual(na["destination"], "setup_ticket")
        self.assertIsNone(snap["suggestion"], "a selection is never mixed with a suggestion")

    def test_absent_selection_with_legacy_activity_is_a_labelled_suggestion_not_a_selection(self):
        self.put("ABC-1001", commits={"c1": {"sha": "a1b2c3d", "subject": "Fix totals"}})
        snap = self.read("snapshot")
        self.assertEqual(snap["context"]["state"], "absent")
        self.assertEqual(snap["suggestion"]["ticket"], "ABC-1001")
        self.assertTrue(snap["suggestion"]["legacy"])
        self.assertIsNone(snap["suggestion"]["workflow"])
        self.assertEqual(snap["next_action"]["id"], "use_suggestion")
        self.assertEqual(snap["next_action"]["ticket"], "ABC-1001")
        self.assertEqual(snap["next_action"]["label"], "Use ABC-1001", "it only selects the task; nothing is resumed")

    def test_selected_workflow_stage_actions_route_by_id(self):
        rec = self.create("ABC-1001")
        snap = self.read("snapshot", workflow=rec["id"])
        self.assertEqual((snap["next_action"]["id"], snap["next_action"]["destination"]), ("create_plan", "plan"))
        self.assertEqual(snap["workflow_context"]["stage_label"], "Requirements saved; no plan yet")
        rec = self.planned("ABC-1002")
        snap = self.read("snapshot", workflow=rec["id"])
        self.assertEqual((snap["next_action"]["id"], snap["next_action"]["destination"]), ("review_plan", "review"))
        self.assertEqual(snap["next_action"]["ticket"], "ABC-1002")
        rec = self.approve(rec)
        snap = self.read("snapshot", workflow=rec["id"])
        self.assertEqual(snap["next_action"]["id"], "copy_handoff")

    def test_ambiguous_attempts_ask_for_an_explicit_choice(self):
        self.create("ABC-1001")
        self.create("ABC-1001", repo=self.repo_b)
        snap = self.read("snapshot", ticket="ABC-1001")
        self.assertEqual(snap["context"]["state"], "ambiguous")
        self.assertEqual(snap["next_action"]["id"], "choose_attempt")
        self.assertEqual(len(snap["context"]["candidates"]), 2)

    def test_plan_review_filter_combines_existing_groups(self):
        self.planned("ABC-1001")
        out = self.read("planner", group="plan_review")
        self.assertEqual([c["ticket"] for c in out["items"]], ["ABC-1001"])
        with self.assertRaises(ValueError):
            self.read("planner", group="review")


class Updates(ViewBase):
    def setUp(self):
        super().setUp()
        self.raw = items(46) + items(4, "ABC-1002", "release")
        patch = mock.patch.object(views, "_attention_items", lambda cfg, rows, idx: (list(self.raw), 0))
        patch.start()
        self.addCleanup(patch.stop)

    def test_fifty_active_alerts_page_ten_at_a_time_unique_and_complete(self):
        stack, calls = self.side_effect_free()
        seen, cursor, pages = [], None, 0
        with stack:
            while True:
                out = self.read("attention", **({"cursor": cursor} if cursor else {}))
                self.assertEqual((out["active_total"], out["total"]), (50, 50))
                self.assertLessEqual(len(out["items"]), 10)
                seen += [i["id"] for i in out["items"]]
                pages += 1
                cursor = out["cursor"]
                if not out["more"]:
                    break
        self.assertEqual(calls, [])
        self.assertEqual(pages, 5)
        self.assertEqual(len(seen), 50)
        self.assertEqual(len(set(seen)), 50)
        self.assertEqual(seen[:4], sorted(i["id"] for i in self.raw if i["kind"] == "release"), "required first")

    def test_ticket_filter_has_its_own_total_and_the_badge_stays_global(self):
        out = self.read("attention", ticket="ABC-1002")
        self.assertEqual((out["total"], out["active_total"]), (4, 50))
        self.assertTrue(all(i["ticket"] == "ABC-1002" for i in out["items"]))

    def test_quiet_items_stay_inspectable_and_a_cursor_is_bound_to_its_filter_and_content(self):
        from chitragupta import companionattention as att
        first = self.read("attention")
        it = first["items"][0]
        att.action({"action": "attention_ack", "item": it["id"], "generation": it["generation"]})
        quiet = self.read("attention", status="quiet")
        self.assertEqual(quiet["quiet_total"], 1)
        self.assertEqual(quiet["items"][0]["presentation"]["state"], "acknowledged")
        self.assertEqual(quiet["required_quiet"], 1)
        with self.assertRaisesRegex(ValueError, "cursor"):   # first page's cursor: the content changed
            self.read("attention", cursor=first["cursor"])
        page = self.read("attention")
        with self.assertRaisesRegex(ValueError, "cursor"):   # another filter's cursor
            self.read("attention", ticket="ABC-1001", cursor=page["cursor"])
        with self.assertRaises(ValueError):
            self.read("attention", status="all")
        with self.assertRaises(ValueError):
            self.read("snapshot", status="active")

    def test_dashboard_adapter_and_bridge_serve_the_same_page(self):
        from chitragupta.dashboard import companion_api
        dash = companion_api.read("attention", key="ABC-1002", status="active")
        reply = companion_mcp.Server().handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "companion_read", "arguments": {"operation": "attention", "ticket": "ABC-1002"}}})
        self.assertEqual([i["id"] for i in dash["items"]],
                         [i["id"] for i in reply["result"]["structuredContent"]["items"]])


class TaskAttention(ViewBase):
    """A task's attention item names its exact attempt, and the Updates read links it to the ticket's Plan & verify tab
    at that attempt, task view and section (what Today's rows open). Branch and release items carry no task."""

    def test_task_items_carry_their_attempt_and_a_plan_tab_link(self):
        from chitragupta.dashboard import api
        rec = {"id": "w_" + "a" * 24, "binding": {"location": "C:/work/shop-api", "ticket": "ABC-1001"},
               "overlays": {"execution_status_unknown": {"reason": "Handoff outcome unknown", "at": "2026-01-01T09:00:00"}},
               "jobs": {"j1": {"status": "outcome_unknown"}}}
        with mock.patch.object(api, "_ticket_records", return_value={}):
            found, left = views._attention_items({}, [], {"ABC-1001": [rec]})
        by = {i["kind"]: i for i in found}
        self.assertEqual(by["workflow"]["task"], {"workflow": rec["id"], "repository": "shop-api", "view": "handoff",
                                                  "section": "outcome"})
        self.assertEqual((by["job"]["task"]["view"], by["job"]["task"]["section"]), ("plan", "job"))
        self.assertEqual(views.task_link("ABC-1001", by["workflow"]["task"]),
                         "#/tickets/ABC-1001?tab=plan&w=%s&view=handoff&section=outcome" % rec["id"])
        raw = list(found) + items(1)
        with mock.patch.object(views, "_attention_items", lambda cfg, rows, idx: (list(raw), 0)):
            out = self.read("attention")
        links = {i["kind"]: i["links"] for i in out["items"]}
        self.assertEqual(links["workflow"]["task"], views.task_link("ABC-1001", by["workflow"]["task"]))
        self.assertIsNone(links["alert"]["task"], "a branch alert names no task")


class BrowserGuard(unittest.TestCase):
    def test_only_the_loopback_dashboard_at_its_port_is_accepted(self):
        ok = ("http://127.0.0.1:7419/", "http://127.0.0.1:7419/#/companion?w=w_" + "a" * 64 + "&view=plan",
              "http://127.0.0.1:7419/#/tickets/ABC-1001?tab=branches")
        for url in ok:
            self.assertEqual(browser.reason(url, 7419), "", url)
        bad = ("https://127.0.0.1:7419/", "http://localhost:7419/", "http://127.0.0.1:7420/",
               "http://127.0.0.1:7419/api/shutdown", "http://127.0.0.1:7419@evil.test/",
               "file:///C:/Windows", "http://127.0.0.1:7419/#/x y", "http://127.0.0.1:7419/#/a\"b", "javascript:1",
               None, "http://127.0.0.1:7419/#/" + "a" * 700)
        for url in bad:
            self.assertNotEqual(browser.reason(url, 7419), "", url)

    def test_a_refused_address_is_blocked_before_the_launcher(self):
        launched = []
        with mock.patch.object(browser, "LAUNCHER", launched.append), \
                mock.patch.object(browser, "block", side_effect=Blocked("browser", "no", "", "", "")):
            with self.assertRaises(Blocked):
                browser.open_dashboard("http://evil.test/", 7419)
        self.assertEqual(launched, [])


class Navigation(ViewBase):
    def setUp(self):
        super().setUp()
        self.launched = []
        self.ensured = []
        self.status = "running"
        launcher = mock.patch.object(browser, "LAUNCHER", lambda url: self.launched.append(url) or True)
        ensure = mock.patch.object(dashboard, "ensure", self.fake_ensure)
        port = mock.patch.object(dashboard, "port", lambda cfg=None: 7419)
        for p in (launcher, ensure, port):
            p.start()
            self.addCleanup(p.stop)
        nav._RECENT.clear()

    def fake_ensure(self, cfg=None, timeout=0.15, wait=0.0, replace=True):
        self.ensured.append(replace)
        return {"status": self.status, "port": 7419, "url": "http://127.0.0.1:7419/"}

    def go(self, **args):
        return nav.open_workspace(args)

    def test_each_destination_opens_its_exact_route(self):
        rec = self.planned("ABC-1001")
        wid = rec["id"]
        cases = {
            ("profile", ()): "#/profile?section=identity",
            ("setup", ()): "#/setup",
            ("health", ()): "#/health",
            ("setup_ticket", (("ticket", "ABC-1002"),)): "#/companion?ticket=ABC-1002",
            ("new_attempt", (("ticket", "ABC-1001"),)): "#/companion?ticket=ABC-1001&new_attempt=1",
            ("task", (("workflow", wid), ("section", "recovery"))): "#/companion?w=%s&view=resume&section=recovery" % wid,
            ("plan", (("workflow", wid), ("section", "manual"))): "#/companion?w=%s&view=plan&section=manual" % wid,
            ("review", (("workflow", wid),)): "#/companion?w=%s&view=review" % wid,
            ("evidence", (("workflow", wid),)): "#/companion?w=%s&view=verify" % wid,
            ("handoff", (("workflow", wid),)): "#/companion?w=%s&view=handoff" % wid,
            ("updates", (("ticket", "ABC-1001"),)): "#/companion?view=updates&filter_ticket=ABC-1001",
            ("delivery", (("ticket", "ABC-1001"),)): "#/tickets/ABC-1001?tab=branches",
            ("trace", (("ticket", "ABC-1001"), ("requirement", "ac1"))): "#/graph?ticket=ABC-1001&req=ac1",
            ("database", ()): "#/db",
        }
        for (dest, extra), want in cases.items():
            nav._RECENT.clear()
            out = self.go(destination=dest, **dict(extra))
            self.assertEqual(out["state"], "requested", dest)
            self.assertEqual(out["address"], "http://127.0.0.1:7419/" + want, dest)
            self.assertEqual(self.launched[-1], out["address"])
        self.assertTrue(all(r is False for r in self.ensured), "a running older dashboard is never replaced")
        self.assertEqual(workflowstore.load(wid)["revision"], rec["revision"], "navigation changes no workflow")

    def test_profile_and_setup_need_no_confirmed_identity_everything_else_does(self):
        cfg = {k: v for k, v in self.cfg.items() if k != "git_author_emails"}
        cfg["profile"] = {}
        from tests.support import write_config
        write_config(common.home(), cfg)
        self.assertEqual(self.go(destination="profile")["state"], "requested")
        self.assertEqual(self.go(destination="setup")["state"], "requested")
        with self.assertRaisesRegex(PermissionError, "identity"):
            self.go(destination="setup_ticket", ticket="ABC-1001")

    def test_arbitrary_urls_paths_commands_and_bad_combinations_are_refused(self):
        rec = self.planned("ABC-1001")
        refused = [{}, {"destination": "url", "url": "http://evil.test"}, {"destination": "profile", "url": "x"},
                   {"destination": "profile", "workflow": rec["id"]}, {"destination": "plan"},
                   {"destination": "plan", "workflow": "w_../../etc"}, {"destination": "setup_ticket", "ticket": "abc"},
                   {"destination": "plan", "workflow": rec["id"], "section": "../../x"},
                   {"destination": "trace", "ticket": "ABC-1001", "requirement": "javascript:1"},
                   {"destination": "database", "flow": "f_00000000", "investigation": "i_00000000"},
                   {"destination": "setup", "command": "/cg:dashboard"}, {"destination": "health", "path": "C:/x"},
                   {"destination": "plan", "workflow": rec["id"], "ticket": "ABC-1002"}, ["profile"], "profile"]
        for args in refused:
            with self.assertRaises((ValueError, PermissionError), msg=repr(args)):
                nav.open_workspace(args)
        self.assertEqual(self.launched, [])

    def test_unauthorized_task_ticket_alert_and_profile_change_are_refused(self):
        with self.assertRaises(PermissionError):
            self.go(destination="plan", workflow="w_" + "0" * 64)
        with self.assertRaises(PermissionError):
            self.go(destination="setup_ticket", ticket="ZZZ-9")
        with self.assertRaises(PermissionError):
            self.go(destination="updates", alert="alert:ABC-1001:k:r")
        with self.assertRaisesRegex(PermissionError, "profile changed"):
            self.go(destination="setup", profile_generation="pg_old")
        current = profile.signature(common.load_config())
        self.assertEqual(self.go(destination="setup", profile_generation=current)["state"], "requested")
        self.assertEqual(len(self.launched), 1)

    def test_unavailable_dashboard_is_explained_with_no_address_and_no_launch(self):
        for status in ("older", "other", "disabled", "failed"):
            self.status = status
            out = self.go(destination="setup")
            self.assertEqual(out["state"], "unavailable", status)
            self.assertIsNone(out["address"])
            self.assertNotIn(common.home(), json.dumps(out), "no private path")
        self.assertEqual(self.launched, [])

    def test_a_port_holder_that_never_answers_is_reported_as_unresponsive_not_as_another_app(self):
        self.status = "other"
        with mock.patch.object(dashboard, "ensure", lambda cfg=None, timeout=0.15, wait=0.0, replace=True:
                               {"status": "other", "detail": "TimeoutError: timed out", "port": 7419}):
            out = self.go(destination="setup")
        self.assertEqual(out["state"], "unavailable")
        self.assertIn("not answering", out["reason"])
        self.assertNotIn("Another app", out["reason"])
        with mock.patch.object(dashboard, "ensure", lambda cfg=None, timeout=0.15, wait=0.0, replace=True:
                               {"status": "other", "detail": "another app answers on this port", "port": 7419}):
            self.assertIn("Another app", self.go(destination="setup")["reason"])
        self.assertEqual(self.launched, [])

    def test_duplicate_presses_coalesce_and_a_launcher_failure_is_reported(self):
        a = self.go(destination="setup")
        b = self.go(destination="setup")
        self.assertEqual(len(self.launched), 1)
        self.assertTrue(b["coalesced"])
        nav._RECENT.clear()
        with mock.patch.object(browser, "LAUNCHER", lambda url: False):
            out = self.go(destination="health")
        self.assertEqual(out["state"], "launch_failed")
        self.assertEqual(out["address"], "http://127.0.0.1:7419/#/health", "the address stays copyable")
        self.assertFalse(a.get("coalesced"))

    def test_reads_never_launch_or_start_anything(self):
        rec = self.planned("ABC-1001")
        for op, args in (("snapshot", {}), ("planner", {}), ("detail", {"workflow": rec["id"]}), ("attention", {})):
            views.read(dict(args, operation=op))
        self.assertEqual((self.launched, self.ensured), ([], []))

    def test_bridge_tool_is_an_action_with_a_closed_schema(self):
        server = companion_mcp.Server()
        tools = {t["name"]: t for t in server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
        nav_tool = tools["companion_open_workspace"]
        self.assertFalse(nav_tool["annotations"]["readOnlyHint"])
        self.assertFalse(nav_tool["annotations"]["idempotentHint"])
        self.assertFalse(nav_tool["inputSchema"]["additionalProperties"])
        self.assertTrue(tools["companion_read"]["annotations"]["readOnlyHint"])
        reply = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "companion_open_workspace", "arguments": {"destination": "health"}}})
        self.assertEqual(reply["result"]["structuredContent"]["state"], "requested")
        bad = server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "companion_open_workspace", "arguments": {"destination": "health", "url": "http://evil.test"}}})
        self.assertTrue(bad["result"]["isError"])
        self.assertEqual(len(self.launched), 1)


class DashboardLifecycle(Isolated, unittest.TestCase):
    def test_replace_false_leaves_stale_same_version_build(self):
        self.isolate()
        stale = {"state": "ours", "health": {"version": dashboard.VERSION, "pid": 42, "home": self.home,
                                             "build_id": "previous"}}
        with mock.patch.object(dashboard, "probe", return_value=stale), \
                mock.patch.object(dashboard, "stop") as stop, mock.patch.object(dashboard, "spawn") as spawn:
            self.assertEqual(dashboard.ensure({}, replace=False)["status"], "older")
            stop.assert_not_called()
            spawn.assert_not_called()

    def test_replace_false_leaves_an_older_dashboard_running(self):
        self.isolate()
        older = {"state": "ours", "port": 7419, "health": {"app": "chitragupta", "version": "0.0.1", "pid": 4242,
                                                           "home": common.home()}}
        with mock.patch.object(dashboard, "enabled", lambda cfg: True), \
                mock.patch.object(dashboard, "probe", lambda p, t=0.15: older), \
                mock.patch.object(dashboard, "stop", side_effect=AssertionError("stopped an older dashboard")), \
                mock.patch.object(dashboard, "spawn", side_effect=AssertionError("spawned")):
            out = dashboard.ensure({}, replace=False)
        self.assertEqual(out["status"], "older")


class CompactRun(unittest.TestCase):
    def test_failing_combination_shows_the_failing_run_and_never_an_unexplained_pass(self):
        from chitragupta import graphviews

        def view(statuses):
            nodes = {"rev": {"id": "rev", "type": "revision", "attrs": {}}}
            edges = []
            for i, st in enumerate(statuses):
                nodes["run%d" % i] = {"id": "run%d" % i, "type": "test_run", "attrs": {"status": st, "head": "a1b2c3d4"}}
                edges.append({"id": "e%d" % i, "type": "SUPPORTED_BY", "src": "rev", "dst": "run%d" % i})
            return {"nodes": nodes, "by_id": {}}, {"rev": edges}

        def req(state):
            dims = {d: {"state": graphviews._BEST[d], "reason": ""} for d in graphviews.DIMENSIONS}
            dims["verification"] = {"state": state, "reason": "an applicable mapped check failed"}
            return {"rows": [], "revision": {"id": "rev"}, "combined": dims}
        v, out = view(["passed", "failed"])
        compact = graphviews._compact(req("Failed"), v, out, False)
        self.assertTrue(compact["run"].startswith("failed"))
        self.assertEqual(compact["gap"], "an applicable mapped check failed")
        self.assertIsNone(graphviews._compact(req(graphviews._BEST["verification"]), v, out, False)["gap"])
        v, out = view(["passed"])
        self.assertTrue(graphviews._compact(req("Failed"), v, out, False)["run"].startswith("Other recorded result"))
        self.assertTrue(graphviews._compact(req(graphviews._BEST["verification"]), v, out, False)["run"]
                        .startswith("passed"))


class RevisedRequirements(ViewBase):
    """Browser Plan → Requirements → Save revised requirements (the existing `requirements` action)."""

    def test_new_criteria_never_reuse_an_earlier_id_and_lineage_carries_forward(self):
        from chitragupta import companionexecution as execution
        rec = self.create("ABC-1001", n=2)
        first = rec["baselines"][rec["baseline"]]
        rows = [dict(c) for c in first["criteria"]] + [{"text": "Show the refund total"}]
        rec = execution.requirements(rec["id"], rec["revision"], rows, "partial", "Added the refund rule")
        b2 = rec["baselines"][rec["baseline"]]
        self.assertEqual([c["id"] for c in b2["criteria"]], ["ac1", "ac2", "ac3"])
        self.assertEqual(b2["lineage"]["previous"], first["id"])
        rec = execution.requirements(rec["id"], rec["revision"], [dict(b2["criteria"][0])], "partial", "Narrowed")
        rec = execution.requirements(rec["id"], rec["revision"],
                                     [dict(c) for c in rec["baselines"][rec["baseline"]]["criteria"]]
                                     + [{"id": "ac2", "text": "A different new rule"}], "partial", "New rule")
        ids = [c["id"] for c in rec["baselines"][rec["baseline"]]["criteria"]]
        self.assertEqual(ids[0], "ac1")
        self.assertNotIn(ids[1], ("ac2", "ac3"), "a new criterion never takes an ID an earlier baseline used")
        self.assertEqual(len(rec["baselines"]), 4, "every earlier baseline is kept")

    def test_planning_and_malformed_input_are_refused(self):
        from chitragupta import companionexecution as execution
        rec = self.create("ABC-1001")
        with self.assertRaises(ValueError):
            execution.requirements(rec["id"], rec["revision"], ["not a criterion"], "partial", "why")
        with self.assertRaises(ValueError):
            execution.requirements(rec["id"], rec["revision"], [{"text": "x"}], "partial", "  ")


if __name__ == "__main__":
    unittest.main()
