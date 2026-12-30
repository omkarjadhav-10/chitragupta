"""Synthetic personal release snapshots and a disposable local Git remote."""
import json
from unittest.mock import Mock, patch

from chitragupta import common, mcpjobs, personalrelease as personal, profile, release, store
from chitragupta.dashboard import actions, api
from tests import test_dashboard_releases as fixtures, test_release_tracking as tracking
from tests.test_dashboard_v2 import V2Base


def snapshot(*, demo=False):
    cfg = common.load_config()
    version = common.read_json(store.ticket_path("ABC-1001"))["release"]["releases"][0]
    targets = {"release": "release/ABC-9000/monthly-release", "uat": "uat", "qa": "qa"}
    issues, commits = {}, {}
    for key, title, mine in [("ABC-1001", "One", True), ("ABC-1005", "Two", True),
                             ("ABC-1006", "Order validation", False), ("ABC-1007", "Other work", False)]:
        issues[key] = {"assignee_me": mine, "summary": title, "status": "In review", "versions": [version]}
    for key, sha, state in [("ABC-1001", "abc000001", "missing"), ("ABC-1006", "def000002", "in")]:
        commits[key] = [{"sha": sha, "ids": [sha.ljust(40, "0")], "origin": "service", "repo": "service-ui", "subject": "Align validation messages", "targets": targets,
                         "states": {"release": state, "qa": "in", "uat": "missing"}}]
    if demo:
        commits["ABC-1001"].append(dict(commits["ABC-1001"][0], sha="aaa000003", ids=["a" * 40],
                                        subject="Already delivered", states={"release": "in", "qa": "in", "uat": "same"}))
    at = common.now_iso()
    basis = {k: personal._basis(v, {}) for k, v in issues.items()}
    data = dict(profile=personal.binding(cfg), checked=at, jira_at=at, issues=issues, commits=commits, basis=basis)
    common.write_json(personal.path(), data)
    return data


class Personal(V2Base):
    def setUp(self):
        super().setUp()
        fixtures.add_release_fixtures(self.home, self.days)
        self.cfg = common.load_config()
        self.saved = snapshot()

    def test_one_commit_in_two_gaps_and_contribution_without_ticket_access(self):
        tk = common.read_json(store.ticket_path("ABC-1001"))
        tk["title"] = "private notes"
        common.write_json(store.ticket_path("ABC-1006"), tk)
        board = api.releases()
        rows = {r["key"]: r for r in board["groups"][0]["tickets"]}
        self.assertEqual(set(rows), {"ABC-1001", "ABC-1005", "ABC-1006"})
        item = rows["ABC-1006"]
        self.assertTrue(item["contributor"])
        self.assertFalse(item["assigned"])
        self.assertNotIn("private notes", json.dumps(item))
        self.assertNotIn("token", item)
        self.assertEqual(item["personal"][0]["missing"], ["uat"])
        self.assertEqual(rows["ABC-1001"]["gaps"], 1)
        slot = next(s for s in board["schedule"] if s["id"] == "ABC:20001")
        self.assertEqual((slot["assigned"], slot["commits"], slot["gaps"]), (2, 2, 2))
        self.assertEqual(actions.release_work({"key": "ABC-1006", "op": "review"})[0], 404)
        with patch("chitragupta.progress.next_actions", return_value={"day_off": False, "actions": []}):
            self.assertEqual(api.home()["commit_due"], {"ABC-1001": 1, "ABC-1006": 1})
        with patch("chitragupta.progress.next_actions", return_value={"day_off": True, "actions": []}):
            self.assertNotIn("commit_due", api.home())

    def test_identity_disabled_and_old_data_never_certify_gaps(self):
        for cfg in (dict(self.cfg, git_author_emails=["another@acme.test"]), dict(self.cfg, releases={"enabled": False})):
            self.assertEqual(personal.read(cfg), {})
        self.saved["checked"] = "2001-01-01T00:00:00+00:00"
        common.write_json(personal.path(), self.saved)
        self.assertEqual(personal.alerts(self.cfg, common.now()), {})
        self.assertFalse(api.releases()["groups"][0]["tickets"][0]["ready"])

    def test_delivered_hash_hidden_even_with_same_subject_and_unconfirmed_changes(self):
        commits = self.saved["commits"]["ABC-1001"]
        commits.append(dict(commits[0], sha="def000003", ids=["d" * 40], states={"release": "in", "uat": "same"}))
        commits.append(dict(commits[0], sha="def000004", ids=["e" * 40], states={"release": "check", "uat": "in"}))
        common.write_json(personal.path(), self.saved)
        row = next(r for r in api.releases()["groups"][0]["tickets"] if r["key"] == "ABC-1001")
        self.assertEqual([c["sha"] for c in row["personal"]], ["abc000001"])
        self.assertEqual((row["commit_count"], row["gaps"], row["unverified"]), (3, 1, 1))
        self.assertNotIn("ids", row["personal"][0])
        self.assertNotIn("origin", row["personal"][0])

    def test_reviewed_rewrite_across_tickets_counts_only_the_replacement(self):
        old = self.saved["commits"]["ABC-1001"][0]
        new = self.saved["commits"]["ABC-1006"][0]
        req = {old["ids"][0]: new["ids"]}
        personal.record_reviews(Mock(cfg=self.cfg), req)
        expected = {"ABC-1006": 1}
        self.assertEqual(personal.alerts(self.cfg, common.now()), expected)
        self.assertEqual(api.releases()["personal_sync"]["alerts"], expected)
        self.assertEqual(api.releases()["groups"][0]["tickets"][0]["commit_count"], 0)
        # A later loss of the replacement invalidates the decision.
        new["states"]["release"] = "reverted"
        common.write_json(personal.path(), self.saved)
        self.assertIn("ABC-1001", personal.alerts(self.cfg, common.now()))

    def test_replacement_needs_proof_from_same_repo_and_profile(self):
        old = self.saved["commits"]["ABC-1001"][0]
        new = self.saved["commits"]["ABC-1006"][0]
        new["origin"] = "other"
        common.write_json(personal.path(), self.saved)
        for ids in (new["ids"], ["e" * 40], old["ids"], []):
            with self.assertRaises(ValueError):
                personal.record_reviews(Mock(cfg=self.cfg), {old["ids"][0]: ids})
        self.assertEqual(personal._reviewed(self.cfg), {})

    def test_branch_change_invalidates_the_prior_check(self):
        tk = common.read_json(store.ticket_path("ABC-1001"))
        tk["release_override"] = {"uat": "not_required"}
        common.write_json(store.ticket_path("ABC-1001"), tk)
        self.assertEqual(personal.alerts(self.cfg, common.now()), {"ABC-1006": 1})

    def test_exact_target_only(self):
        a, b = "release/ABC-9000/10th-jan-release", "release/2027.01.10"
        for branch in (a, b):
            self.assertEqual(personal._target([branch, "release/2026.01.10", "release/10th-jan-qa-sync"],
                                              "2027-01-10"), branch)
        self.assertIsNone(personal._target([a, b], "2027-01-10"))

    def test_search_limited_and_rechecked(self):
        def run(job, servers, reads, writes, task, *args, **kwargs):
            jql = json.JSONDecoder().raw_decode(task.split("jql=")[1])[0]
            self.assertIn("assignee in", jql)
            self.assertIn("key in (ABC-1006)", jql)
            self.assertIn("unreleasedVersions()", jql)
            inp = dict(jql=jql, fields=release.scope_fields(self.cfg), limit=50)
            rows = [{"key": k, "fixVersions": [tracking.V_NOV], "status": "Open",
                     "assignee": {"accountId": fixtures.JIRA_ID if k == "ABC-1001" else "other"}}
                    for k in ("ABC-1001", "ABC-1006", "ABC-1007")]
            return {"calls": [{"name": "mcp__test__jira_search", "input": inp, "result": {"issues": rows, "total": total}}]}
        with patch.object(mcpjobs, "run", side_effect=run):
            total = 3
            self.assertEqual(set(personal._search(self.cfg, {}, {"ABC-1006", "unsafe ()"})), {"ABC-1001", "ABC-1006"})
            total = 5
            with self.assertRaises(mcpjobs.JobError):
                personal._search(self.cfg, {}, {"ABC-1006"})

    def test_automatic_jira_budget_and_failure_keep_last_snapshot(self):
        cfg = dict(self.cfg, git_author_emails=["test@acme.test"])
        runner = Mock(cfg=cfg, health={})
        runner.jobs._job.side_effect = lambda role, fn, *args: fn(*args)
        old = dict(self.saved, profile=personal.binding(cfg), checked="2000-01-01T00:00:00+00:00",
                   jira_at="2000-01-01T00:00:00+00:00")
        old_env = common.env
        with (patch.object(common, "load_config", return_value=cfg),
              patch.object(common, "env", side_effect=lambda name, *a: "" if name == "NO_MCP_JOBS" else old_env(name, *a)),
              patch.object(personal, "_repos", return_value=({}, [])),
              patch.object(personal, "_inspect", return_value=self.saved["commits"]),
              patch.object(mcpjobs, "enabled", return_value=True),
              patch.object(mcpjobs, "budget_left", return_value=0) as budget,
              patch.object(release, "catalog", return_value={"fetched_at": common.now_iso()}),
              patch.object(personal, "_search", side_effect=mcpjobs.JobError("partial", skip=True)) as search):
            common.write_json(personal.path(), old)
            deferred = personal.sync(runner)
            self.assertIn("deferred", deferred["warning"])
            search.assert_not_called()
            common.write_json(personal.path(), old)
            budget.return_value = 100
            failed = personal.sync(runner)
            self.assertIn("incomplete", failed["warning"])
            self.assertEqual(failed["jira_at"], old["jira_at"])
            self.assertEqual(failed["issues"], old["issues"])
            runner.jobs._skipped.assert_called_once()
            common.write_json(personal.path(), old)
            search.side_effect = None
            search.return_value = {"ABC-1006": old["issues"]["ABC-1006"]}
            fresh = personal.sync(runner)
            self.assertFalse(fresh["warning"])
            self.assertEqual(list(fresh["issues"]), ["ABC-1006"])
            self.assertNotEqual(fresh["jira_at"], old["jira_at"])

    def test_interval_and_disabled(self):
        for cfg in (self.cfg, dict(self.cfg, releases={"enabled": False})):
            with patch.object(personal, "_repos") as scan:
                self.assertIsNone(personal.sync(Mock(cfg=cfg)))
                scan.assert_not_called()


class PersonalGit(tracking.ReleaseCase):
    def test_only_my_local_commit_counts_with_duplicate_clone_and_two_targets(self):
        cfg = self.cfg()
        self.api.dev("other/ABC-1001", tracking.DEC, ["ABC-1001 another change"], who=tracking.OTHER)
        mine = self.api.dev("feature/ABC-1001", tracking.DEC, ["ABC-1001 my change"], push=False)[0]
        groups, errors = personal._repos(cfg, profile.Policy(cfg), "2026-09-30", lambda: None)
        self.assertEqual(errors, [])
        self.assertEqual(len(groups), 1)
        clones = next(iter(groups.values()))
        self.assertEqual(list(clones[0][1]), [mine])
        clones.append(clones[0])
        issues = {"ABC-1001": release.issue_facts({"fixVersions": [tracking.V_DEC]}, cfg, "ABC-1001")}
        got = personal._inspect(cfg, groups, issues, lambda: None, errors)
        self.assertEqual(errors, [])
        self.assertEqual(len(got["ABC-1001"]), 1)
        row = got["ABC-1001"][0]
        self.assertTrue(row["local"])
        self.assertEqual(row["states"]["release"], "missing")
        self.assertEqual(row["states"]["uat"], "missing")
        cfg["branching"]["fetch"] = {"enabled": False}
        with patch.object(personal.gitro, "fetch") as fetch:
            got = personal._inspect(cfg, groups, issues, lambda: None, errors)
            fetch.assert_not_called()
        self.assertTrue(errors)
        self.assertEqual(got["ABC-1001"][0]["states"]["release"], "unknown")
