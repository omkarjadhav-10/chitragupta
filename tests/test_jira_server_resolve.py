"""The Jira jobs use the Jira MCP server the user already has in Claude Code, found by its definition (the
mcp-atlassian package), not by a fixed name: one resolver (chitragupta/jiraserver.py) for the jobs, the allowlist,
setup, doctor and the dashboard. Claude Code's config is only read; synthetic data, no model / MCP / network call."""
import contextlib
import io
import json
import os
import types
import unittest

from tests.support import Isolated, rdb, write_config

FAKE_TOKEN = "tok-SYNTHETIC-0123456789"  # a fake credential: must never appear in a file Chitragupta writes
FAKE_HEADER = "Basic c3ludGhldGljOmZha2U="


def mcp_atlassian(url="https://jira.acme.test", pkg="mcp-atlassian", **extra):
    env = {"JIRA_URL": url, "JIRA_USERNAME": "dev@acme.test", "JIRA_API_TOKEN": FAKE_TOKEN,
           "CONFLUENCE_URL": "https://wiki.acme.test"}
    d = {"type": "stdio", "command": "uvx", "args": [pkg], "env": env}
    d.update(extra)
    return d


REMOTE = {"type": "sse", "url": "https://mcp.atlassian.com/v1/sse"}


def stream(server, issue):
    """A stream-json transcript of one jira_get_issue call on `server`."""
    ev = [{"type": "system", "subtype": "init", "tools": [], "mcp_servers": [{"name": server, "status": "connected"}]},
          {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t0",
                                                         "name": "mcp__%s__jira_get_issue" % server,
                                                         "input": {"issue_key": issue["key"]}}]}},
          {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t0",
                                                    "content": json.dumps(issue)}]}},
          {"type": "result", "subtype": "success", "usage": {"input_tokens": 10, "output_tokens": 2},
           "total_cost_usd": 0.001, "result": json.dumps({"found": True, "title": issue["fields"]["summary"],
                                                          "status": "In Progress", "summary": "A synthetic card."})}]
    return "\n".join(json.dumps(e) for e in ev)


ISSUE = {"key": "ABC-1001", "fields": {"summary": "Refund rounding", "status": {"name": "In Progress"},
                                       "description": "Acceptance criteria:\n- Refunds round half up\n- Totals match"}}


class Base(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        from chitragupta import mcpjobs, plugin
        mcpjobs.claude_json = self._real_mcp[1]  # the real reader, on the temp Claude Code folder (restored after)
        self.cj_path = plugin.claude_json_path()
        os.makedirs(os.path.dirname(self.cj_path), exist_ok=True)
        self.config()

    def config(self, **jira):
        j = {"enabled": True}
        j.update(jira)
        write_config(self.home, {"ticket_prefixes": ["ABC"], "mcp": {"jira": j}})
        from chitragupta import common
        return common.load_config()

    def claude(self, servers=None, projects=None):
        data = {"mcpServers": servers or {}, "projects": projects or {}}
        with open(self.cj_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return rdb(self.cj_path)

    def resolve(self, cfg=None, **kw):
        from chitragupta import common, jiraserver
        return jiraserver.resolve(cfg or common.load_config(), **kw)

    def project(self, name="repo-a"):
        p = os.path.join(self.user_dir, name)
        os.makedirs(p, exist_ok=True)
        return p

    def files_written(self):
        for root in (self.home, os.path.join(self.user_dir, "runtime"), os.path.join(self.user_dir, "logs")):
            for dp, _, fns in os.walk(root):
                for fn in fns:
                    yield os.path.join(dp, fn)


class Classification(Base):
    def test_compatible_by_definition(self):
        from chitragupta import jiraserver as J
        ok = [{"command": "uvx", "args": ["mcp-atlassian"]},
              {"command": "uvx", "args": ["mcp-atlassian@0.11.9"]},
              {"command": "uvx", "args": ["--from", "mcp-atlassian==0.11.9", "mcp-atlassian"]},
              {"command": "pipx", "args": ["run", "mcp-atlassian"]},
              {"command": "python", "args": ["-m", "mcp_atlassian"]},
              {"command": "C:\\tools\\mcp-atlassian.exe"},
              {"command": "/home/dev/.local/bin/mcp-atlassian", "args": ["--read-only"]},
              {"command": "docker", "args": ["run", "-i", "--rm", "ghcr.io/sooperset/mcp-atlassian:latest"]}]
        for d in ok:
            self.assertEqual(J.kind_of(d), J.COMPATIBLE, d)
        self.assertEqual(J.kind_of(REMOTE), J.REMOTE)
        self.assertEqual(J.kind_of({"type": "http", "url": "https://acme.atlassian.net/mcp"}), J.REMOTE)
        for d in ({"command": "npx", "args": ["some-jira-mcp"]}, {"command": "uvx", "args": ["mcp-atlassian-fork"]},
                  {"type": "http", "url": "https://jira.acme.test/mcp"}, {"command": "uvx"}):
            self.assertEqual(J.kind_of(d), J.UNKNOWN, d)
        self.assertEqual(J.instance_of(mcp_atlassian()), "jira.acme.test")


class Resolution(Base):
    def test_default_binding_finds_the_existing_jira_server(self):
        self.claude({"jira": mcp_atlassian(), "other": {"command": "x"}})
        res = self.resolve()
        self.assertEqual((res["status"], res["server"], res["scope"], res["how"]), ("resolved", "jira", "user", "auto"))
        self.assertIn("mcp-atlassian", res["reason"])
        self.assertNotIn(FAKE_TOKEN, json.dumps(res))  # never a credential in the result

    def test_obsolete_explicit_binding_also_resolves(self):
        cfg = self.config(server="mcp-atlassian")
        self.claude({"jira": mcp_atlassian()})
        res = self.resolve(cfg)
        self.assertEqual((res["status"], res["server"], res["how"]), ("resolved", "jira", "auto"))

    def test_arbitrary_name_with_the_package(self):
        self.claude({"team-tracker": mcp_atlassian(pkg="mcp-atlassian@0.11.9")})
        res = self.resolve()
        self.assertEqual((res["status"], res["server"]), ("resolved", "team-tracker"))
        from chitragupta import common, mcpjobs
        self.assertEqual(mcpjobs.server_name(common.load_config(), "jira"), "team-tracker")

    def test_valid_explicit_selection_is_respected(self):
        cfg = self.config(server="jira-b")
        self.claude({"jira-a": mcp_atlassian("https://a.acme.test"), "jira-b": mcp_atlassian("https://b.acme.test")})
        res = self.resolve(cfg)
        self.assertEqual((res["status"], res["server"], res["how"]), ("resolved", "jira-b", "explicit"))
        # an explicit name that exists is kept even when it isn't recognisable (the user knows their server)
        cfg = self.config(server="custom")
        self.claude({"custom": {"type": "stdio", "command": "my-wrapper"}, "jira-a": mcp_atlassian()})
        self.assertEqual(self.resolve(cfg)["server"], "custom")

    def test_several_candidates_are_ambiguous_until_chosen(self):
        self.claude({"jira-a": mcp_atlassian("https://a.acme.test"), "jira-b": mcp_atlassian("https://b.acme.test")})
        res = self.resolve()
        self.assertEqual((res["status"], res["server"]), ("ambiguous", None))
        self.assertIn("setup use-jira", res["reason"])
        self.assertIn("2 Jira instances", res["reason"])
        from chitragupta import common, mcpjobs, setup
        mcpjobs.run = self._real_mcp[0]
        calls = []
        self._fake_claude(calls)
        with self.assertRaises(mcpjobs.JobError) as e:
            mcpjobs.jira_card("ABC-1001", common.load_config(), {})
        self.assertTrue(e.exception.skip)
        self.assertIn("ambiguous", str(e.exception))
        self.assertEqual(calls, [])  # no model call, no server started
        before = rdb(self.cj_path)
        out = setup.use_jira("jira-b")
        self.assertTrue(out["ok"], out)
        self.assertEqual(rdb(self.cj_path), before)  # Claude Code's config untouched
        cfg = common.load_config()
        self.assertEqual(cfg["mcp"]["jira"]["server"], "jira-b")
        self.assertNotIn("project", cfg["mcp"]["jira"])
        res = self.resolve(cfg)
        self.assertEqual((res["status"], res["server"], res["how"]), ("resolved", "jira-b", "explicit"))
        self.assertFalse(setup.use_jira("nope")["ok"])

    def test_missing_and_incompatible(self):
        self.claude({"other": {"command": "x"}})
        self.assertEqual(self.resolve()["status"], "missing")
        self.claude({"atl": REMOTE})
        res = self.resolve()
        self.assertEqual(res["status"], "incompatible")
        self.assertIn("official Atlassian remote MCP (atl)", res["reason"])
        self.claude({})
        self.assertEqual(self.resolve(connectors=["claude.ai Atlassian"])["status"], "incompatible")
        self.claude({"atl": REMOTE})
        from chitragupta import setup
        out = setup.use_jira("atl")
        self.assertFalse(out["ok"])
        self.assertIn("official Atlassian remote MCP", out["detail"])

    def test_remote_under_the_default_name_is_not_used(self):
        self.claude({"mcp-atlassian": REMOTE, "jira": mcp_atlassian()})
        res = self.resolve()
        self.assertEqual((res["status"], res["server"], res["how"]), ("resolved", "jira", "auto"))


class Scope(Base):
    def test_project_only_server_is_not_user_global(self):
        p = self.project()
        self.claude({}, {p.replace("\\", "/"): {"mcpServers": {"jira": mcp_atlassian()}}})
        self.assertEqual(self.resolve()["status"], "missing")  # jobs: nothing applies
        res = self.resolve(full=True)
        self.assertEqual(res["status"], "scope")
        self.assertIn("--project", res["reason"])
        from chitragupta import setup
        out = setup.use_jira("jira")
        self.assertFalse(out["ok"])
        self.assertIn("--project", out["detail"])
        out = setup.use_jira("jira", project=p)
        self.assertTrue(out["ok"], out)
        res = self.resolve()
        self.assertEqual((res["status"], res["server"], res["scope"]), ("resolved", "jira", "local"))
        self.assertEqual(os.path.normcase(res["project"]), os.path.normcase(os.path.abspath(p)))

    def test_precedence_local_then_project_then_user(self):
        p = self.project()
        key = p.replace("\\", "/")
        with open(os.path.join(p, ".mcp.json"), "w", encoding="utf-8") as f:
            json.dump({"mcpServers": {"jira": mcp_atlassian("https://project.acme.test")}}, f)
        cfg = self.config(server="jira", project=p)
        user = {"jira": mcp_atlassian("https://user.acme.test")}
        self.claude(user, {key: {"enableAllProjectMcpServers": True,
                                 "mcpServers": {"jira": mcp_atlassian("https://local.acme.test")}}})
        self.assertEqual(self.resolve(cfg)["instance"], "local.acme.test")
        self.claude(user, {key: {"enableAllProjectMcpServers": True}})
        res = self.resolve(cfg)
        self.assertEqual((res["scope"], res["instance"]), ("project", "project.acme.test"))
        self.claude(user, {key: {}})  # the .mcp.json server isn't approved in Claude Code
        res = self.resolve(cfg)
        self.assertEqual((res["scope"], res["instance"]), ("user", "user.acme.test"))
        self.claude(user, {key: {"enabledMcpjsonServers": ["jira"]}})
        self.assertEqual(self.resolve(cfg)["scope"], "project")
        self.claude(user, {key: {"enabledMcpjsonServers": ["jira"], "disabledMcpjsonServers": ["jira"]}})
        self.assertEqual(self.resolve(cfg)["scope"], "user")


class Jobs(Base):
    def setUp(self):
        super().setUp()
        from chitragupta import mcpjobs
        mcpjobs.run = self._real_mcp[0]
        self.calls = []
        self._fake_claude(self.calls)

    def card(self, cfg=None, health=None):
        from chitragupta import common, mcpjobs
        return mcpjobs.jira_card("ABC-1001", cfg or common.load_config(), health if health is not None else {})

    def test_card_through_the_resolved_server_end_to_end(self):
        from chitragupta import common, mcpjobs
        from chitragupta.safety import mcp
        self.config(server="mcp-atlassian")  # the obsolete binding an older install has
        before = self.claude({"jira": mcp_atlassian()})
        health = {}
        rec = self.card(health=health)
        self.assertEqual(len(self.calls), 1)
        call = self.calls[0]
        self.assertIsNone(call["reason"])  # the command guard accepts the internal call
        conf = common.read_json(call["argv"][call["argv"].index("--mcp-config") + 1])
        self.assertEqual(list(conf["mcpServers"]), ["jira"])  # filed under the server's actual name
        env = conf["mcpServers"]["jira"]["env"]
        self.assertEqual((env["READ_ONLY_MODE"], env["ENABLED_TOOLS"]), ("true", "jira_get_issue"))
        self.assertEqual(env["JIRA_API_TOKEN"], "${CHITRAGUPTA_RT_JIRA_JIRA_API_TOKEN}")
        self.assertNotIn("CONFLUENCE_URL", env)
        self.assertEqual(call["env"]["CHITRAGUPTA_RT_JIRA_JIRA_API_TOKEN"], FAKE_TOKEN)  # only the process env has it
        allowed = call["argv"][call["argv"].index("--allowedTools") + 1]
        self.assertIn("mcp__jira__jira_get_issue", allowed)
        allow = common.read_json(common.wl("mcp", "allow.json"))
        self.assertEqual(allow["servers"]["jira"]["read"], mcpjobs.JIRA_ALLOW_DEFAULT["read"])
        # the card is cached
        saved = common.read_json(common.hp("data", "jira", "ABC-1001.json"))
        self.assertTrue(saved["card"]["found"])
        self.assertEqual(saved["raw"]["key"], "ABC-1001")
        self.assertEqual(rec["card"]["title"], "Refund rounding")
        self.assertEqual(health["mcp"]["jobs"]["jira-card-ABC-1001"]["server"], "jira")
        self.assertTrue(health["mcp"]["jobs"]["jira-card-ABC-1001"]["source"].startswith("jira|user|"))
        # Claude Code's config is unchanged and no credential reached any file Chitragupta wrote
        self.assertEqual(rdb(self.cj_path), before)
        for p in self.files_written():
            self.assertNotIn(FAKE_TOKEN.encode(), rdb(p), p)
        # the read-only guard: resolved reads pass, writes on the same server stay blocked
        cfg = common.load_config()
        self.assertIsNone(mcp.reason("mcp", "mcp__jira__jira_get_issue", {"issue_key": "ABC-1001"}, cfg))
        self.assertTrue(mcp.reason("mcp", "mcp__jira__jira_transition_issue", {"issue_key": "ABC-1001"}, cfg))
        self.assertTrue(mcp.reason("mcp", "mcp__jira__jira_update_issue", {}, cfg))
        self.assertTrue(mcp.reason("mcp", "mcp__team-tracker__jira_get_issue", {}, cfg))  # not on the allowlist

    def test_header_credentials_become_runtime_references(self):
        from chitragupta import common, mcpjobs
        self.config(server="jira-http")
        self.claude({"jira-http": {"type": "http", "url": "https://jira.acme.test/mcp",
                                   "headers": {"Authorization": FAKE_HEADER}}})
        path, refs = mcpjobs.job_config("jira-http", ["jira_get_issue"], "jira-card-ABC-1001", common.load_config())
        srv = common.read_json(path)["mcpServers"]["jira-http"]
        self.assertTrue(srv["headers"]["Authorization"].startswith("${CHITRAGUPTA_RT_"))
        self.assertNotIn(FAKE_HEADER.encode(), rdb(path))
        self.assertEqual(len(refs), 1)

    def test_docker_definition_passes_the_narrowing_into_the_container(self):
        from chitragupta import common, mcpjobs
        self.claude({"jira-docker": {"command": "docker", "args": ["run", "-i", "--rm", "-e", "JIRA_URL", "-e",
                                                                   "JIRA_API_TOKEN", "ghcr.io/sooperset/mcp-atlassian"],
                                     "env": {"JIRA_URL": "https://jira.acme.test", "JIRA_API_TOKEN": FAKE_TOKEN}}})
        path, _ = mcpjobs.job_config("jira-docker", ["jira_get_issue"], "jira-card-ABC-1001", common.load_config())
        args = common.read_json(path)["mcpServers"]["jira-docker"]["args"]
        img = args.index("ghcr.io/sooperset/mcp-atlassian")
        self.assertIn("READ_ONLY_MODE", args[:img])
        self.assertIn("ENABLED_TOOLS", args[:img])
        self.assertNotIn(FAKE_TOKEN.encode(), rdb(path))

    def test_renamed_and_changed_definitions_are_read_fresh(self):
        from chitragupta import common, mcpjobs
        cfg = self.config(server="jira")
        self.claude({"jira": mcp_atlassian("https://old.acme.test")})
        self.card()
        self.claude({"jira-new": mcp_atlassian("https://new.acme.test")})  # renamed in Claude Code
        res = self.resolve(cfg)
        self.assertEqual((res["status"], res["server"], res["how"]), ("resolved", "jira-new", "auto"))
        self.card()
        conf = common.read_json(self.calls[-1]["argv"][self.calls[-1]["argv"].index("--mcp-config") + 1])
        self.assertEqual(list(conf["mcpServers"]), ["jira-new"])
        self.assertEqual(conf["mcpServers"]["jira-new"]["env"]["JIRA_URL"], "https://new.acme.test")
        self.assertIn("jira-new", common.read_json(common.wl("mcp", "allow.json"))["servers"])  # filed at once
        old_source = res["source"]
        self.claude({"jira-new": mcp_atlassian("https://moved.acme.test")})  # same name, changed definition
        self.assertNotEqual(self.resolve(cfg)["source"], old_source)
        path, _ = mcpjobs.job_config("jira-new", ["jira_get_issue"], "x", cfg)
        self.assertEqual(common.read_json(path)["mcpServers"]["jira-new"]["env"]["JIRA_URL"], "https://moved.acme.test")


class Backoff(Base):
    def jobs(self, health):
        from chitragupta import common, kbjobs
        return kbjobs.KBJobs(types.SimpleNamespace(cfg=common.load_config(), health=health, state={}))

    def test_skip_for_an_old_source_does_not_block_a_new_one(self):
        from chitragupta import mcpjobs
        self.claude({"jira-a": mcp_atlassian("https://a.acme.test"), "jira-b": mcp_atlassian("https://b.acme.test")})
        health = {"mcp": {}}
        j = self.jobs(health)
        j._skipped("jira", mcpjobs.JobError("Jira MCP ambiguous", skip=True))
        self.assertTrue(health["mcp"]["skip_source"]["jira"].startswith("unresolved|"))
        self.assertTrue(j._offline("jira"))  # same source: still backing off
        self.claude({"jira-b": mcp_atlassian("https://b.acme.test")})  # now one server resolves
        self.assertFalse(j._offline("jira"))
        j._skipped("jira", mcpjobs.JobError("server jira-b unreachable", skip=True))
        self.assertTrue(j._offline("jira"))
        self.claude({"jira-b": mcp_atlassian("https://c.acme.test")})  # its definition changed
        self.assertFalse(j._offline("jira"))
        self.assertEqual(health["mcp"]["last_skip_reason"]["jira"], "server jira-b unreachable")  # kept, readable

    def test_legacy_skip_without_a_source(self):
        from chitragupta import common
        self.claude({"jira": mcp_atlassian()})
        health = {"mcp": {"skip": {"jira": common.now_iso()},
                          "last_skip_reason": {"jira": "server mcp-atlassian is not configured"}}}
        self.assertFalse(self.jobs(health)._offline("jira"))  # it was about the old name, not `jira`
        self.config(server="jira")
        self.assertTrue(self.jobs(health)._offline("jira"))  # the same server's skip still holds

    def test_offline_record_of_another_definition(self):
        from chitragupta import mcpjobs
        self.claude({"jira": mcp_atlassian()})
        health = {"mcp": {}}
        j = self.jobs(health)
        mcpjobs.server_down(health, "jira", "unreachable", "timeout", source=self.resolve()["source"])
        self.assertTrue(j._down("jira"))
        self.claude({"jira": mcp_atlassian("https://new.acme.test")})
        self.assertFalse(j._down("jira"))
        mcpjobs.server_ok(health, "jira", j.cfg)
        self.assertNotIn("jira", health["mcp"].get("server_source") or {})


class Surfaces(Base):
    def test_setup_status_and_doctor(self):
        from chitragupta import doctor, setup
        self.claude({"jira": mcp_atlassian(), "sqldb": {"type": "http", "url": "https://db.acme.test/mcp"}})
        st = setup.mcp_status(None, listing={"jira": "connected"})
        row = st["jira"]
        self.assertEqual((row["status"], row["server"]), ("connected", "jira"))
        self.assertEqual(row["resolution"]["how"], "auto")
        self.assertNotIn("jira", st["database"]["candidates"])
        self.assertNotIn(FAKE_TOKEN, json.dumps(st))
        self.claude({"jira-a": mcp_atlassian("https://a.acme.test"), "jira-b": mcp_atlassian("https://b.acme.test")})
        st = setup.mcp_status(None, listing={})
        self.assertEqual(st["jira"]["status"], "ambiguous")
        self.assertEqual(sorted(st["jira"]["choices"]), ["setup use-jira jira-a", "setup use-jira jira-b"])
        rows = {r["name"]: r for r in doctor.mcp_rows(st, {"mcp": {"jira": {"enabled": True}}}, {})}
        self.assertFalse(rows["Jira"]["ok"])
        self.assertIn("use-jira", rows["Jira"]["detail"])
        st["jira"]["enabled"] = False
        self.assertTrue(doctor.mcp_rows(st, {}, {})[1]["ok"])  # jobs off: not a failure

    def test_cli_use_jira_and_diagnostic(self):
        from chitragupta import common, jiraserver, setup
        self.claude({"jira-a": mcp_atlassian("https://a.acme.test"), "jira-b": mcp_atlassian("https://b.acme.test")})
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(setup.main(["use-jira"]), 2)
            self.assertEqual(setup.main(["use-jira", "jira-a", "--json"]), 0)
        d = jiraserver.diagnostic(common.load_config(), {"mcp": {"job_errors": {"jira-card-ABC-1001": {
            "error": "x", "at": common.now_iso()}}}}, key="ABC-1001")
        self.assertEqual((d["source"]["status"], d["source"]["server"]), ("resolved", "jira-a"))
        self.assertEqual(d["job_error"]["error"], "x")
        self.assertIsNone(d["backoff"])

    def test_dashboard_health_names_the_resolved_server(self):
        from chitragupta import common
        from chitragupta.dashboard import api
        self.claude({"jira": mcp_atlassian()})
        cfg = common.load_config()
        got = api._mcp({}, cfg, common.workday(common.now(), cfg))
        row = next(r for r in got["configured"] if r["role"] == "jira")
        self.assertEqual((row["server"], row["resolution"]["status"]), ("jira", "resolved"))


def _fake_claude(self, calls):
    """Replace only the claude process at the command guard; record argv, guard verdict and the env it got."""
    from chitragupta import mcpjobs
    from chitragupta.safety import commands
    real_exe, real_run = mcpjobs.claude_exe, commands.run
    self.addCleanup(setattr, mcpjobs, "claude_exe", real_exe)
    self.addCleanup(setattr, commands, "run", real_run)
    mcpjobs.claude_exe = lambda cfg: ["claude"]

    def fake_run(argv, purpose, cwd=None, input_text=None, timeout=120, env_extra=None, cfg=None):
        with open(argv[argv.index("--mcp-config") + 1], encoding="utf-8") as f:
            conf = json.load(f)
        server = list(conf["mcpServers"])[0]
        calls.append({"argv": list(argv), "env": dict(env_extra or {}),
                      "reason": commands.reason(argv, purpose, cwd=cwd, cfg=cfg)})
        return 0, stream(server, ISSUE), ""
    commands.run = fake_run


Base._fake_claude = _fake_claude


if __name__ == "__main__":
    unittest.main()
