"""The release workspace uses only local, synthetic evidence."""
import json
from unittest.mock import Mock, patch

from chitragupta import common, delivery, release, releasework, store
from chitragupta.dashboard import actions, api
from tests import test_dashboard_releases as fixtures
from tests.test_dashboard_v2 import V2Base

KEY = "ABC-1001"


class ReleaseWork(V2Base):
    def setUp(self):
        super().setUp()
        fixtures.add_release_fixtures(self.home, self.days)
        self.cfg = common.load_config()
        self.path = store.ticket_path(KEY)

    def row(self, key=KEY):
        return release.month_overview(cfg=self.cfg, workspace=True, only_key=key)[0]

    def change(self, op, key=KEY, status=200, **fields):
        row = self.row(key)
        response, out = actions.release_work(dict(key=key, op=op, token=row["token"], **fields))
        self.assertEqual(response, status, out)
        return self.row(key)

    def add(self, label="a.sql", **fields):
        return self.change("add", kind="script", targets=["UAT", "Production"], label=label, **fields)

    def test_multiple_scripts_independent_runs_and_due_items(self):
        self.add(due=self.days["day"])
        self.add("b.sql")
        self.change("review")
        r = self.change("log", id="1", env="UAT", note="review 54")
        self.assertEqual((r["work"]["done"], r["work"]["total"]), (1, 4))
        self.assertTrue(r["work"]["reviewed"])
        self.assertEqual(r["work"]["items"][0]["runs"][0]["note"], "review 54")
        self.assertFalse(r["ready"])
        self.assertIn("work:task:1:Production", [m["id"] for m in r["reminders"]])
        self.assertNotIn("work:task:1:UAT", [m["id"] for m in r["reminders"]])
        r = self.change("undo", id="1", env="UAT")
        self.assertEqual(r["work"]["done"], 0)
        self.assertFalse(self.change("remove", id="2")["work"]["reviewed"])

    def test_detect_names_without_sql_and_reopen_on_change(self):
        tk = common.read_json(self.path)
        tk["queries"] = {"q1": {"purpose": "SQL script saved.sql", "text": "private query body"}}
        tk["files"] = {"private/path/migration.sql": {}}
        common.write_json(self.path, tk)
        r = self.row()
        self.assertEqual(r["work"]["suggestions"], ["migration.sql", "saved.sql"])
        self.assertNotIn("private", json.dumps(r["work"]))
        self.add("saved.sql")
        self.change("review")
        self.change("log", id="1", env="Production")
        tk = common.read_json(self.path)
        tk["queries"]["q2"] = {"purpose": "SQL script saved.sql"}
        common.write_json(self.path, tk)
        w = self.row()["work"]
        self.assertFalse(w["reviewed"])
        self.assertEqual(w["done"], 0)
        self.assertTrue(w["items"][0]["runs"][1]["at"])

    def test_artifact_revision_invalidates_only_its_own_runs(self):
        tk = common.read_json(self.path)
        tk["artifacts"] = {"script": {"name": "a.sql", "sha": "old", "source": "private/path/a.sql"}}
        common.write_json(self.path, tk)
        self.assertIn("a.sql", self.row()["work"]["suggestions"])
        self.add()
        self.add("b.sql")
        for i in ("1", "2"):
            self.change("log", id=i, env="UAT")
        tk = common.read_json(self.path)
        tk["artifacts"]["script"]["sha"] = "new"
        common.write_json(self.path, tk)
        w = self.row()["work"]
        self.assertEqual([item["runs"][0]["done"] for item in w["items"]], [False, True])
        self.assertNotIn("private/path", json.dumps(w))

    def test_stale_write_bad_input_and_other_profile_denied(self):
        before = self.row()
        self.add()
        self.assertEqual(actions.release_work(dict(key=KEY, token=before["token"], op="review"))[0], 409)
        for body in ({"op": "log", "id": "1", "env": "QA"}, {"op": "add", "label": "a.sql", "kind": "task",
                      "targets": ["UAT"]}, {"op": "date", "value": "2031-04-01"}, {"op": "accepted"},
                     {"op": "branch", "repo": "service-api", "value": "not-a-known-ref"},
                     {"op": "add", "kind": "script", "targets": ["other"], "label": "x"}):
            self.change(**body, status=422)
        self.assertEqual(actions.release_work({"key": "../tickets"})[0], 422)
        self.assertEqual(actions.release_work({"key": "ABC-9999"})[0], 404)
        tk = common.read_json(self.path)
        tk["release"]["assignee_me"] = False
        tk.pop("ownership", None)
        common.write_json(self.path, tk)
        self.assertIsNone(self.row())
        self.assertEqual(actions.release_work({"key": KEY, "op": "review"})[0], 404)

    def test_start_scope_only_and_choose_version(self):
        key = "ABC-1005"
        self.assertFalse(self.row(key)["tracked"])
        r = self.change("start", key=key)
        self.assertTrue(r["assigned"])
        self.assertEqual(r["planned_date"], self.row()["planned_date"])
        self.assertTrue(r["pending_check"])
        self.assertFalse(r["ready"])
        r = self.change("pick", key="ABC-1002", value="ABC:20002")
        self.assertFalse(r["unresolved"])
        self.assertEqual(r["release"], r["versions"][1]["name"])

    def test_manual_schedule_clears_and_yields_to_jira(self):
        tk = common.read_json(self.path)
        tk["release"].update(releases=[], selected=None)
        common.write_json(self.path, tk)
        r = self.change("date", value="2031-01-04")
        self.assertEqual((r["planned_date"], r["date_source"]), ("2031-01-04", "set by you"))
        self.assertTrue(self.change("date", value="")["unresolved"])
        self.change("date", value="2031-01-04")
        data = store.Store()
        facts = release.jira_facts(KEY, self.cfg)
        facts["versions"] = [{"id": "2", "name": "Wave", "project": "ABC", "release_date": "2031-02-05"}]
        with patch.object(release, "jira_facts", return_value=facts):
            release.resolve(data, KEY, {}, self.cfg)
        self.assertEqual(releasework.selected(data.ticket(KEY)["release"])["planned_date"], "2031-02-05")

    def test_commit_states_freshness_and_later_commit(self):
        rows = [{"id": str(i), "shas": ["abc0000%d" % i], "subject": "Change %d" % i,
                 "cells": {"release": {"s": state}}} for i, state in enumerate(("missing", "reverted", "open", "check"))]
        tk = common.read_json(self.path)
        tk["git"] = {"repos": {"service-ui": {"rows": rows}}}
        common.write_json(self.path, tk)
        # A delivery row doesn't establish who wrote the change.
        self.assertEqual(self.row()["gaps"], 0)
        self.assertEqual(self.row()["personal"], [])
        self.add()
        self.change("review")
        self.change("log", id="1", env="UAT")
        tk = common.read_json(self.path)
        tk["git"]["repos"]["service-ui"]["rows"].append({"id": "new"})
        tk["release"]["computed_at"] = "2000-05-01T00:00:00+00:00"
        common.write_json(self.path, tk)
        r = self.row()
        self.assertTrue(r["stale"])
        self.assertEqual(r["gaps"], 0)
        self.assertFalse(r["work"]["reviewed"])
        self.assertEqual(r["work"]["done"], 0)
        self.assertNotIn("commits", r["repos"][1])

    def test_qa_only_respects_shipping_pin_and_explicit_uat(self):
        repo = Mock(conf={"bases": {"qa": "qa"}}, ref_for=lambda b: "origin/" + b,
                    base_refs=lambda role: ["origin/" + role], remote_name=lambda b: b.split("/", 1)[1])
        pins = {"release": "release/ABC-9000/12th-feb-release", "uat": "uat"}
        targets = delivery.resolve_targets(repo, {"targets": ["qa"]}, [], [], pins)
        self.assertEqual([t["name"] for t in targets], [pins["release"], "qa", "uat"])
        f = common.hp("data", "git", "service-api", "repo.json")
        common.write_json(f, {"_heads": list(pins.values())})
        r = self.change("branch", repo="service-api", value=pins["release"])
        self.assertTrue(r["pending_check"])
        self.assertEqual(r["repos"][0]["branch"], pins["release"])
        self.change("uat_target", repo="service-api", value="uat")
        self.assertEqual(common.read_json(self.path)["release"]["pins"]["service-api"], pins)

    def test_uat_deployment_checklist_acceptance_and_readiness(self):
        tk = common.read_json(self.path)
        rel = tk["release"]
        rel["repos"] = {"service-api": rel["repos"]["service-api"]}
        rel["uat"]["revision"] = {"rev": "sample", "at": common.now_iso()}
        rel["reminders"] = []
        common.write_json(self.path, tk)
        r = self.change("add", label="test.sql", kind="script", targets=["UAT"])
        self.assertIn("work:task:1:UAT", [m["id"] for m in r["reminders"]])
        self.change("accepted", status=422)
        self.change("deployed")
        self.change("accepted", status=422)
        self.change("log", id="1", env="UAT")
        self.assertFalse(self.change("accepted")["ready"])
        self.assertTrue(self.change("review")["ready"])
        self.assertTrue(api.ticket(KEY)["release_plan"]["readiness"]["ready"])
        self.assertFalse(self.change("undo", id="1", env="UAT")["ready"])

    def test_same_name_different_release_and_cross_month_navigation(self):
        sc = common.read_json(release.scope_path())
        sc["issues"]["ABC-1005"]["versions"][0]["id"] = "other"
        common.write_json(release.scope_path(), sc)
        ov = api.releases()
        self.assertEqual(len(ov["groups"]), 2)
        self.assertEqual(ov["locations"][KEY], self.days["day"][:7])
        self.assertEqual(len({g["id"] for g in ov["groups"]}), 2)

    def test_today_surfaces_due_checks_and_assignment_queue_is_read_only(self):
        self.add(due=self.days["day"])
        from chitragupta.dashboard import assignments
        with patch.object(assignments, "view", return_value={"generation": "test", "current": [
                {"key": key, "linked": False, "status": "New"} for key in (KEY, "ABC-1005", "ABC-5555")]}):
            self.assertEqual([x["key"] for x in api.releases()["unplanned"]], ["ABC-5555"])
        self.assertFalse(common.read_json(store.ticket_path("ABC-5555")))
        with patch("chitragupta.progress.next_actions", return_value={"day_off": False, "actions": []}):
            self.assertIn(KEY, api.home()["release_due"]["tickets"])
        with patch("chitragupta.progress.next_actions", return_value={"day_off": True, "actions": []}):
            self.assertNotIn("release_due", api.home())
