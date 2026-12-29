"""Evidence Graph requirement-source diagnostics: why a ticket has no requirements (source reason), its gaps, the cached
Jira card jobs' state and the one next action, plus ticket-level evidence when no requirement is read. Reads only;
synthetic data (ABC-1001, acme.test); every external call stubbed; Claude Code's config only read."""
import json
import os
import socket
from contextlib import ExitStack
from unittest import mock

from chitragupta import common, extract, graphbuild as gb, graphstore as gs, graphviews as gv, mcpjobs, profile, store
from tests import graphfixture as fx
from tests.support import rdb, write_config
from tests.test_companion_state import HEAD1
from tests.test_graph_requirements import Base as SnapshotBase, EXPORT, FILTER, KEY, TICKET
from tests.test_graph_store import everything
from tests.test_jira_server_resolve import FAKE_TOKEN, ISSUE, REMOTE, mcp_atlassian, stream

A = "ABC-1001"
TWO = {"key": A, "fields": {"summary": "Refund rounding", "status": {"name": "In Progress"},
                            "description": "Acceptance criteria:\n- Refunds round half up\n- Totals match"}}


# ---------------------------------------------------------------- the stored reason

class Reasons(SnapshotBase):
    def reason(self, rec, fields=()):
        req, _ = gb.requirement_snapshot({}, rec, (rec or {}).get("card"), fields, "x", TICKET, 1)
        return req["source"]["state"], req["source"]["reason"]

    def test_each_condition_has_its_own_reason(self):
        failed_no_card = {"key": KEY, "fetched_at": fx.FETCHED, "card": None, "raw": None, "error": "no access",
                          "fields": ""}
        cases = {
            "not_cached": (None, "inaccessible"),
            "not_found": (fx.card(KEY, [], found=False), "inaccessible"),
            "read_failed": (failed_no_card, "inaccessible"),
            "empty": (fx.card(KEY, []), "current"),
            "truncated": (fx.card(KEY, [FILTER], truncated=True), "partial"),
            "read": (fx.card(KEY, [FILTER, EXPORT]), "current"),
        }
        for reason, (rec, state) in cases.items():
            with self.subTest(reason=reason):
                self.assertEqual(self.reason(rec), (state, reason))
        # a failed read that kept earlier card content: partial, still a failed read
        self.assertEqual(self.reason(fx.card(KEY, [FILTER], error="tool call failed")), ("partial", "read_failed"))
        # a configured criteria field the card read didn't collect: another gap
        self.assertEqual(self.reason(fx.card(KEY, [FILTER]), fields=("customfield_10001",)), ("partial", "partial"))
        self.assertIn(self.reason(fx.card(KEY, []))[1], gb.REASONS)

    def test_older_records_without_a_reason_read_one(self):
        old = {"state": "inaccessible", "completeness": "unavailable", "fetched_at": None, "error": None,
               "gaps": ["Jira card not cached: requirements unavailable"], "comments_proposed": 0}
        self.assertEqual(gb.source_reason(old), "not_cached")
        self.assertEqual(gb.source_reason(dict(old, gaps=[], error="x")), "read_failed")
        self.assertEqual(gb.source_reason(dict(old, gaps=["The last Jira read failed; ..."])), "not_found")
        self.assertEqual(gb.source_reason({"state": "current", "completeness": "unavailable", "gaps": []}), "empty")
        self.assertEqual(gb.source_reason({"state": "current", "completeness": "complete", "gaps": []}), "read")
        self.assertEqual(gb.source_reason({"state": "partial", "gaps": ["Description cut at 3000 characters"]}),
                         "truncated")
        self.assertEqual(gb.source_reason(dict(old, reason="empty")), "empty")   # a stored reason wins
        self.assertIsNone(gb.source_reason({}))


# ---------------------------------------------------------------- the summary of a ticket without requirements

class Home(fx.Workflows):
    """ABC-1001 with one commit and one passing local test run, no Jira card; ABC-1001 active today."""

    def setUp(self):
        super().setUp()
        self.addCleanup(gs.reset)
        mcpjobs.claude_json = self._real_mcp[1]   # the real reader, on the temp Claude Code folder
        from chitragupta import plugin
        self.cj_path = plugin.claude_json_path()
        os.makedirs(os.path.dirname(self.cj_path), exist_ok=True)
        self.jira(enabled=True, server="mcp-atlassian")   # the obsolete default binding of an older install
        self.claude({"jira": mcp_atlassian()})
        tk = self.tk(A)
        tk["commits"] = {c["sha"]: c for c in [fx.commit_rec(1, "ABC-1001 Add the order filter", repo="scratch",
                                                              files=["src/orders/list.py"])]}
        tk["tests"]["t1"] = {"id": "t1", "at": self.stamp(), "day": "2026-11-08", "session": "sess-1",
                             "command": "python -m unittest tests.test_shop", "status": "passed",
                             "context": {"repo_id": "github:github.com/acme/scratch", "location": self.repo,
                                         "head": HEAD1, "worktree": "clean", "config": "cfg-1", "environment": "local"}}
        common.write_json(store.ticket_path(A), tk)
        self.active()

    def jira(self, **jira):
        cfg = json.loads(json.dumps(self.cfg))
        cfg["ticket_prefixes"] = ["ABC"]
        cfg["mcp"] = {"jira": jira}
        write_config(common.home(), cfg)
        return common.load_config()

    def claude(self, servers=None, projects=None):
        with open(self.cj_path, "w", encoding="utf-8") as f:
            json.dump({"mcpServers": servers or {}, "projects": projects or {}}, f, indent=2)
        return rdb(self.cj_path)

    def active(self, day="2026-11-08"):
        common.write_json(store.day_path(day), {"tickets": {A: {}}})

    def health(self, **mcp):
        common.write_json(common.wl("health.json"), {"mcp": mcp})

    def sync(self):
        return gs.sync(common.load_config())

    def read(self, **args):
        return gv.read(dict({"view": "summary", "ticket": A}, **args))

    def kind(self, out):
        return out["source_diagnostic"]["actions"][0]["kind"]


class NoCard(Home):
    def test_obsolete_binding_end_to_end(self):
        """The regression: an obsolete mcp-atlassian binding and an existing compatible `jira` server; no card, then
        a card fetched through the resolved server, then the rebuild."""
        before = rdb(self.cj_path)
        self.health(skip={"jira": self.stamp()}, last_skip_reason={"jira": "server mcp-atlassian is not configured"})
        self.sync()
        out = self.read()
        snap, diag = out["snapshot"], out["source_diagnostic"]
        self.assertEqual((snap["state"], snap["reason"], out["requirements"]["total"]), ("inaccessible", "not_cached", 0))
        self.assertEqual(out["source_coverage"]["requirements"]["reason"], "not_cached")
        self.assertIn("Jira card not cached: requirements unavailable", diag["gaps"])
        self.assertEqual((diag["jira"]["status"], diag["jira"]["server"], diag["jira"]["how"]), ("resolved", "jira", "auto"))
        self.assertEqual(self.kind(out), "queued")
        self.assertIn("agent jira-card ABC-1001", out["next_action"])
        self.assertNotIn("rename", json.dumps(out).lower())
        # the old name's skip is a dated observation, not a current back-off
        self.assertFalse(diag["jira"]["backoff"]["applies"])
        self.assertTrue(any("mcp-atlassian is not configured" in o["text"] for o in diag["observations"]))
        ev = out["evidence"]
        self.assertEqual((ev["totals"]["commits"]["total"], ev["totals"]["test_runs"]["total"]), (1, 1))
        self.assertGreaterEqual(ev["totals"]["code_changes"]["total"], 1)
        self.assertIn("not associated with any requirement", ev["note"])
        text = gv.render_text(out)
        for want in ("reason not_cached", "Gap: Jira card not cached", "Jira server: resolved jira (user scope)",
                     "Evidence on this ticket", "- commit: ABC-1001 Add the order filter", "Earlier (",
                     "Next: the card is queued"):
            self.assertIn(want, text)
        self.assertNotIn("Jira back-off", text)
        self.assertNotIn(FAKE_TOKEN, text + json.dumps(out))

        # the card job through the resolved server (claude process stubbed at the command guard)
        from chitragupta.safety import commands
        calls = []

        def fake_run(argv, purpose, cwd=None, input_text=None, timeout=120, env_extra=None, cfg=None):
            conf = common.read_json(argv[argv.index("--mcp-config") + 1])
            calls.append(list(conf["mcpServers"]))
            return 0, stream(list(conf["mcpServers"])[0], TWO), ""
        with mock.patch.object(mcpjobs, "run", self._real_mcp[0]), \
                mock.patch.object(mcpjobs, "claude_exe", lambda cfg: ["claude"]), \
                mock.patch.object(commands, "run", fake_run):
            rec = mcpjobs.jira_card(A, common.load_config(), {})
        self.assertEqual((calls, rec["card"]["found"]), ([["jira"]], True))
        behind = self.read()
        self.assertEqual(behind["graph"]["state"], "behind")
        self.assertEqual(self.kind(behind), "sync")   # the card is cached now: sync, not "refresh the missing card"
        self.assertNotIn("agent jira-card", behind["next_action"])

        self.sync()
        out = self.read()
        self.assertEqual(out["requirements"], {"total": 2, "current": 0, "unconfirmed": 2, "removed": 0, "excluded": 0})
        self.assertEqual((out["snapshot"]["state"], out["snapshot"]["reason"], out["graph"]["state"]),
                         ("current", "read", "ok"))
        diag = out["source_diagnostic"]
        self.assertEqual((diag["jira"], diag["observations"], diag["actions"], out["evidence"]), (None, [], [], None))
        text = gv.render_text(out)
        self.assertNotIn("Earlier (", text)
        self.assertNotIn("not configured", text)
        self.assertEqual(rdb(self.cj_path), before)   # Claude Code's config: byte for byte

    def test_cached_card_states_reach_text_and_structure(self):
        cases = {"empty": ({"criteria": []}, "add_criteria"),
                 "not_found": ({"criteria": [], "found": False}, "check_key"),
                 "read_failed": ({"criteria": [], "error": "tool call failed"}, None),
                 "truncated": ({"criteria": [], "truncated": True}, "review_gaps")}
        for reason, (kw, kind) in cases.items():
            with self.subTest(reason=reason):
                rec = fx.card(A, kw.pop("criteria"), **kw)
                if reason == "read_failed":
                    rec["card"] = None   # nothing usable was read
                common.write_json(common.hp("data", "jira", A + ".json"), rec)
                self.sync()
                out = self.read()
                self.assertEqual(out["snapshot"]["reason"], reason)
                self.assertEqual(out["source_diagnostic"]["reason"], reason)
                self.assertIn("reason %s" % reason, gv.render_text(out))
                self.assertEqual(out["requirements"]["total"], 0)
                self.assertIsNotNone(out["evidence"])   # evidence kept with zero requirements
                if kind:
                    self.assertEqual(self.kind(out), kind)
                if reason == "read_failed":
                    self.assertEqual(out["snapshot"]["state"], "inaccessible")
                    self.assertIn("Source error: tool call failed", gv.render_text(out))
                    self.assertEqual(self.kind(out), "queued")   # queued for a retry, with the manual refresh

    def test_empty_is_not_inaccessible(self):
        common.write_json(common.hp("data", "jira", A + ".json"), fx.card(A, []))
        self.sync()
        out = self.read()
        self.assertEqual((out["snapshot"]["state"], out["snapshot"]["reason"]), ("current", "empty"))
        self.assertIn("no recognizable acceptance criteria", out["next_action"])

    def test_inventory_applies_the_profile_and_privacy(self):
        self.sync()
        real = profile.Policy.repo_in_scope
        gone = common.norm_path(self.repo)
        with mock.patch.object(profile.Policy, "repo_in_scope",
                               lambda pol, path: real(pol, path) and common.norm_path(path) != gone):
            out = self.read()
        ev = out["evidence"]
        self.assertEqual(ev["totals"]["test_runs"]["total"], 0)   # its location left the profile: not counted
        self.assertEqual(ev["recent"]["test_runs"], [])
        self.assertNotIn("tests.test_shop", json.dumps(out))
        private = self.read(privacy=True)
        self.assertNotIn("Add the order filter", json.dumps(private) + gv.render_text(private))
        self.assertNotIn("src/orders/list.py", json.dumps(private["evidence"]))
        self.assertEqual(private["evidence"]["totals"]["commits"]["total"], 1)

    def test_behind_and_source_state_are_independent(self):
        self.sync()
        self.put(A, title="changed")
        out = self.read()
        self.assertEqual((out["graph"]["state"], out["snapshot"]["reason"]), ("behind", "not_cached"))
        kinds = [a["kind"] for a in out["source_diagnostic"]["actions"]]
        self.assertEqual(kinds, ["queued", "sync"])
        text = gv.render_text(out)
        self.assertIn("graph behind", text)
        self.assertIn("Also: the graph is behind its inputs", text)
        # a healthy source with a behind index: requirements and their action stay as they were
        common.write_json(common.hp("data", "jira", A + ".json"), fx.card(A, [FILTER]))
        self.sync()
        self.put(A, title="changed again")
        out = self.read()
        self.assertEqual((out["graph"]["state"], out["snapshot"]["reason"]), ("behind", "read"))
        self.assertEqual(out["source_diagnostic"]["actions"], [])
        self.assertIsNone(out["source_diagnostic"]["jira"])


class SummaryLabels(Home):
    """What the summary says must match what it shows: a card cached after the last build, a commit recorded under two
    SHAs, and the part of a recorded command that runs the tests."""

    def test_card_cached_after_the_build_is_labelled_as_the_last_build(self):
        self.sync()
        out = self.read()
        self.assertFalse(out["source_diagnostic"]["as_of_build"])
        self.assertIn("Source: no Jira card is cached for this ticket yet", gv.render_text(out))
        common.write_json(common.hp("data", "jira", A + ".json"), fx.card(A, [FILTER]))   # cached, graph not rebuilt
        out = self.read()
        diag = out["source_diagnostic"]
        self.assertEqual((diag["reason"], diag["as_of_build"]), ("not_cached", True))
        self.assertEqual(diag["reason_text"], "no Jira card was cached when the graph was last built")
        text = gv.render_text(out)
        self.assertIn("Source (last build): no Jira card was cached when the graph was last built", text)
        self.assertIn("Card now: cached, read %s; the graph hasn't read it yet" % fx.FETCHED, text)
        self.assertIn("Gap (last build): Jira card not cached", text)
        self.assertNotIn("Source: no Jira card is cached", text)   # never "not cached" next to a cached card
        self.sync()
        out = self.read()
        self.assertFalse(out["source_diagnostic"]["as_of_build"])
        self.assertNotIn("(last build)", gv.render_text(out))

    @staticmethod
    def node(nid, kind, label, at, lifecycle="current", **attrs):
        return {"id": nid, "type": kind, "label": label, "lifecycle": lifecycle, "attrs": attrs, "source_ref": "",
                "observed_at": at, "repo_id": "", "location": "", "workflow": ""}

    def test_a_commit_recorded_by_full_sha_and_prefix_counts_once(self):
        full = "a66b691363155a104159f3aa3b8320bd59baa114"
        other = "1354c4f46eac6364f3463633acf091db244447b4"
        nodes = [self.node("c1", "commit", "ABC-1001 Fill the copy", "2026-11-08T10:00:00+00:00", sha=full,
                           sha_basis="full", short=full[:9], ref="feature/ABC-1001"),
                 self.node("c2", "commit", "ABC-1001 Fill the copy", "2026-11-08T10:00:00+00:00", sha=full[:9],
                           sha_basis="prefix", short=full[:9]),
                 self.node("c3", "commit", "ABC-1001 Guard the copy", "2026-11-08T09:00:00+00:00", sha=other[:9],
                           sha_basis="prefix", short=other[:9]),
                 self.node("c4", "commit", "ABC-1001 Guard the copy", "2026-11-08T09:00:00+00:00", sha=other,
                           sha_basis="full", short=other[:9], ref="feature/ABC-1001"),
                 self.node("c5", "commit", "ABC-1001 Unmatched", "2026-11-08T08:00:00+00:00", sha="0123456789",
                           sha_basis="prefix", short="012345678")]
        for node in nodes:
            node["repo_id"] = "repo:shop"
        ev = gv._inventory({"nodes": {n["id"]: n for n in nodes}}, False)
        self.assertEqual(ev["totals"]["commits"], {"total": 3, "current": 3})
        self.assertEqual([i["id"] for i in ev["recent"]["commits"]], ["c1", "c4", "c5"])   # the full-SHA node kept
        lines = gv._evidence_lines(ev)
        self.assertEqual(sum("Fill the copy" in line for line in lines), 1)

    def test_identical_sha_in_another_repository_is_a_separate_commit(self):
        sha = "a" * 40
        nodes = [self.node("c1", "commit", "First repo", "2026-11-08", sha=sha, sha_basis="full"),
                 self.node("c2", "commit", "Second repo", "2026-11-08", sha=sha, sha_basis="full"),
                 self.node("c3", "commit", "Weak prefix", "2026-11-08", sha=sha[:9], sha_basis="prefix")]
        nodes[0]["repo_id"] = "repo:first"
        nodes[1]["repo_id"] = "repo:second"
        nodes[2]["repo_id"] = "repo:first"
        kept = gv._distinct_commits(nodes)
        self.assertEqual({n["id"] for n in kept}, {"c1", "c2"})

    def test_test_runs_show_the_runner_part_and_drop_commands_without_one(self):
        cut = "unknown: cd /src/shop && git log --oneline -2 && git status --short && L=\"/tmp/x\" …[truncated]"
        nodes = [
            self.node("t1", "test_run", 'unknown: cd /src/shop && git log -2 && mvn -B -pl shop test "-Dtest=C*" '
                      '> "$TMPDIR/t.log" 2>&1; echo $?', "2026-11-08T10:03:00+00:00", status="unknown",
                      counts={"total": 62, "failed": 0, "errors": 0, "skipped": 0}),
            self.node("t2", "test_run", cut, "2026-11-08T10:02:00+00:00", status="unknown", counts={"total": 5}),
            self.node("t3", "test_run", "unknown: mvn -pl shop test-compile > /tmp/tc.log 2>&1",
                      "2026-11-08T10:01:00+00:00", status="unknown"),
            self.node("t4", "test_run", "passed: mvn -B -pl shop test \"-Dtest=CancelTest\" \"-Dsurefire.fail …[truncated]",
                      "2026-11-08T10:00:00+00:00", status="passed")]
        ev = gv._inventory({"nodes": {n["id"]: n for n in nodes}}, False)
        self.assertEqual(ev["totals"]["test_runs"], {"total": 3, "current": 3, "not_tests": 1})   # t3 builds only
        labels = {i["id"]: i["label"] for i in ev["recent"]["test_runs"]}
        self.assertEqual(labels["t1"], 'unknown: mvn -B -pl shop test "-Dtest=C*"')
        self.assertIn("runner is past the part of the command that was recorded", labels["t2"])
        self.assertNotIn("git log", json.dumps(ev))
        self.assertNotIn("t3", labels)
        text = "\n".join(gv._evidence_lines(ev))
        self.assertIn("[62 run, 0 failed, 0 errors, 0 skipped]", text)
        self.assertIn("Not counted as test runs: 1 recorded command that runs no test runner", text)
        # privacy: still no command text
        private = gv._inventory({"nodes": {n["id"]: n for n in nodes}}, True)
        self.assertNotIn("mvn", json.dumps(private))
        # the cut runner: marked as cut
        ev4 = gv._inventory({"nodes": {"t4": nodes[3]}}, False)
        self.assertTrue(ev4["recent"]["test_runs"][0]["label"].endswith(" …"))


class NextAction(Home):
    def test_ambiguous_and_scope_select_an_existing_server(self):
        self.jira(enabled=True)
        before = self.claude({"jira-a": mcp_atlassian("https://a.acme.test"),
                              "jira-b": mcp_atlassian("https://b.acme.test")})
        self.sync()
        out = self.read()
        self.assertEqual((self.kind(out), out["source_diagnostic"]["jira"]["status"]), ("select_server", "ambiguous"))
        self.assertIn("setup use-jira <server>", out["next_action"])
        self.assertIn("jira-a, jira-b", out["next_action"])
        self.assertIn("Jira server: ambiguous:", gv.render_text(out))
        self.assertNotIn("rename", out["next_action"].replace("renamed or changed", ""))
        self.assertEqual(rdb(self.cj_path), before)
        p = os.path.join(self.user_dir, "repo-a")
        os.makedirs(p)
        self.claude({}, {p.replace("\\", "/"): {"mcpServers": {"jira": mcp_atlassian()}}})
        out = self.read()
        self.assertEqual((self.kind(out), out["source_diagnostic"]["jira"]["status"]), ("select_server", "scope"))
        self.assertIn("--project", out["next_action"])

    def test_missing_unsupported_disabled_and_cards_off(self):
        self.claude({"other": {"command": "x"}})
        self.sync()
        self.assertEqual(self.kind(self.read()), "server_missing")
        self.claude({"atl": REMOTE})
        self.assertEqual(self.kind(self.read()), "server_unsupported")
        self.claude({"jira": mcp_atlassian()})
        self.jira(enabled=False)
        self.sync()
        out = self.read()
        self.assertEqual(self.kind(out), "jobs_off")
        self.assertIn("mcp.jira.enabled", out["next_action"])
        self.jira(enabled=True, cards=False)
        self.sync()
        self.assertEqual(self.kind(self.read()), "cards_off")

    def test_backoff_for_this_source_and_an_old_one(self):
        from chitragupta import jiraserver
        self.jira(enabled=True)
        self.sync()
        source = jiraserver.resolve(common.load_config())["source"]
        self.health(skip={"jira": self.stamp()}, last_skip_reason={"jira": "server jira unreachable"},
                    skip_source={"jira": source})
        out = self.read()
        self.assertEqual(self.kind(out), "backoff")
        self.assertIn("backing off until", out["next_action"])
        self.assertIn("Jira back-off: backing off until", gv.render_text(out))
        self.health(skip={"jira": self.stamp()}, last_skip_reason={"jira": "Jira MCP ambiguous: two servers"},
                    skip_source={"jira": "unresolved|0123456789abcdef"})
        out = self.read()
        self.assertEqual(self.kind(out), "queued")
        self.assertFalse(out["source_diagnostic"]["jira"]["backoff"]["applies"])
        obs = out["source_diagnostic"]["observations"]
        self.assertEqual(obs[0]["at"], self.stamp())   # dated
        self.assertIn("no longer applies", obs[0]["text"])
        self.assertNotIn("Jira back-off", gv.render_text(out))

    def test_budget_and_the_recent_activity_window(self):
        self.jira(enabled=True)
        self.sync()
        today = common.workday(common.now(), common.load_config())
        self.health(calls={today: 10})
        out = self.read()
        self.assertEqual(self.kind(out), "budget")
        self.assertIn("budget is used up (0 left, 6 kept for the worklog)", out["next_action"])
        self.health()
        os.remove(store.day_path("2026-11-08"))
        out = self.read()
        self.assertEqual(self.kind(out), "outside_queue")
        self.assertIn("last 7 work days", out["next_action"])
        self.assertIn("agent jira-card ABC-1001", out["next_action"])
        self.active("2026-11-02")   # six days back: still inside the window
        self.assertEqual(self.kind(self.read()), "queued")

    def test_a_current_job_error_and_a_superseded_one(self):
        self.jira(enabled=True)
        self.sync()
        self.health(job_errors={"jira-card-ABC-1001": {"error": "server jira unreachable", "at": self.stamp()}})
        out = self.read()
        self.assertEqual(self.kind(out), "retry")
        self.assertIn("Last card job error", gv.render_text(out))
        self.health(job_errors={"jira-card-ABC-1001": {"error": "server jira unreachable", "at": self.stamp(hours=-2)}},
                    jobs={"jira-card-ABC-1001": {"at": self.stamp(hours=-1), "rc": 0, "calls": 1}})
        out = self.read()
        self.assertEqual(self.kind(out), "queued")
        self.assertTrue(any("a later run replaced it" in o["text"] for o in out["source_diagnostic"]["observations"]))


class ReadsStayPure(Home):
    def test_summary_trace_changes_write_nothing_and_call_nothing(self):
        from chitragupta.safety import commands, net, paths
        self.health(skip={"jira": self.stamp()}, last_skip_reason={"jira": "server mcp-atlassian is not configured"},
                    job_errors={"jira-card-ABC-1001": {"error": "server jira unreachable", "at": self.stamp()}})
        calls = []

        def trip(name):
            def fail(*a, **k):
                calls.append(name)
                raise AssertionError("read performed " + name)
            return fail

        def reads(views):
            self.sync()
            self.put(A, title="moved on")   # behind as well: the stat pass is a read too
            gs.reset()
            home_before, user_before = everything(common.home()), everything(self.user_dir)
            with ExitStack() as stack:
                for mod, names in ((paths, ("write_text", "write_bytes", "append_text", "open_write", "replace",
                                            "delete", "makedirs", "create_exclusive", "mkstemp", "touch", "copy",
                                            "rmtree")),
                                   (commands, ("run", "spawn")), (net, ("github_status", "local_get")),
                                   (common, ("write_json",)), (extract, ("call_claude",)), (mcpjobs, ("run",))):
                    for name in names:
                        stack.enter_context(mock.patch.object(mod, name, trip("%s.%s" % (mod.__name__, name))))
                stack.enter_context(mock.patch.object(socket.socket, "connect", trip("network connection")))
                stack.enter_context(mock.patch.object(socket, "create_connection", trip("network connection")))
                for privacy in (False, True):
                    for args in views:
                        gv.render_text(self.read(privacy=privacy, **args))
                out = self.read()
            self.assertEqual(calls, [])
            gs.reset()
            self.assertEqual(everything(common.home()), home_before)
            self.assertEqual(everything(self.user_dir), user_before)
            return out

        out = reads([{}, {"view": "changes"}, {"view": "changes", "since": 0}])
        self.assertEqual((out["snapshot"]["reason"], out["graph"]["state"]), ("not_cached", "behind"))
        self.assertIsNotNone(out["source_diagnostic"]["jira"])   # the Jira part was read inside the trip
        common.write_json(common.hp("data", "jira", A + ".json"), fx.card(A, [FILTER]))
        out = reads([{}, {"view": "trace", "requirement": "R1"}, {"view": "changes"}])
        self.assertEqual(out["snapshot"]["reason"], "read")


if __name__ == "__main__":
    import unittest
    unittest.main()
