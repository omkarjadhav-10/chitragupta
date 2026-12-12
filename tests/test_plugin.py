"""Plugin glue: set-up gating in the hooks, the maintenance spawn, the weekly MCP reminder."""
import contextlib
import datetime as dt
import io
import json
import os
import tempfile
import time
import unittest
from unittest import mock

from tests.support import Isolated, rmtree, run_hook, write_config
from tests.support import wr as _wr

MSG = "Chitragupta isn't set up yet — run /cg:setup to finish."


def wr(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    _wr(p, text)


def files_under(root):
    return [os.path.join(dp, f) for dp, _, fs in os.walk(root) for f in fs]


class PluginCase(Isolated, unittest.TestCase):
    configured = True

    def setUp(self):
        self.isolate()
        if self.configured:
            write_config(self.home, {"ticket_prefixes": ["ABC"]})
        os.environ["CHITRAGUPTA_DASHBOARD"] = "0"
        from chitragupta import plugin
        self.plugin = plugin

    def tearDown(self):
        self.restore()

    def env(self, **extra):
        base = dict(CHITRAGUPTA_NO_MAINTENANCE="1", CHITRAGUPTA_DASHBOARD="0", CHITRAGUPTA_CLAUDE_DIR=self.claude_dir)
        base.update(extra)
        return self.child_env(**base)

    def repo(self, branch="feature/ABC-7-x"):
        d = tempfile.mkdtemp(prefix="cg-repo-")
        os.makedirs(os.path.join(d, ".git"))
        wr(os.path.join(d, ".git", "HEAD"), "ref: refs/heads/%s\n" % branch)
        self.addCleanup(rmtree, d)
        return d


class NotSetUpTests(PluginCase):
    configured = False

    def test_session_start_prints_one_line_and_nothing_else_runs(self):
        p = run_hook("session-start", {"session_id": "s1", "cwd": self.repo()}, self.env())
        self.assertEqual(p.returncode, 0)
        out = json.loads(p.stdout.decode())
        self.assertEqual(out, {"systemMessage": MSG,
                               "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": MSG}})
        self.assertEqual(files_under(self.home), [])

    def test_other_events_write_nothing(self):
        repo = self.repo()
        for ev, extra in (("user-prompt", {"user_prompt": "x"}), ("post-tool", {"tool_name": "Bash"}),
                          ("stop", {"last_assistant_message": "y"}), ("session-end", {})):
            p = run_hook(ev, dict({"session_id": "s1", "cwd": repo}, **extra), self.env())
            self.assertEqual((p.returncode, p.stdout), (0, b""), ev)
        p = run_hook("stop", None, self.env(), raw_input=b"not json{")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(files_under(self.home), [])

    def test_is_set_up_needs_a_chosen_home_and_its_config(self):
        self.assertFalse(self.plugin.is_set_up())  # CHITRAGUPTA_HOME set, no config
        write_config(self.home, {})
        self.assertTrue(self.plugin.is_set_up())
        del os.environ["CHITRAGUPTA_HOME"]  # no env, no pointer: the default home is never "set up"
        self.assertFalse(self.plugin.is_set_up())
        wr(os.path.join(self.user_dir, "home"), self.home + "\n")
        self.assertTrue(self.plugin.is_set_up())


class SetUpHookTests(PluginCase):
    def test_session_start_output_unchanged_when_set_up(self):
        p = run_hook("session-start", {"session_id": "s1", "cwd": self.repo()}, self.env())
        out = json.loads(p.stdout.decode())["hookSpecificOutput"]
        self.assertEqual(out["sessionTitle"].split(" ")[0], "ABC-7")
        self.assertNotIn("systemMessage", json.loads(p.stdout.decode()))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".worklog", "cache", "maintenance.stamp")))

    def test_reminder_reaches_the_context(self):
        wr(os.path.join(self.home, ".worklog", "cache", "mcp-status.json"),
           json.dumps({"slack": {"status": "missing"}, "jira": {"status": "connected"}}))
        p = run_hook("session-start", {"session_id": "s1", "cwd": self.repo()}, self.env())
        ctx = json.loads(p.stdout.decode())["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Slack isn't connected", ctx)
        p = run_hook("session-start", {"session_id": "s2", "cwd": self.repo()}, self.env())
        self.assertNotIn("additionalContext", json.loads(p.stdout.decode())["hookSpecificOutput"])


class ReminderTests(PluginCase):
    def cache(self, slack, jira):
        wr(os.path.join(self.home, ".worklog", "cache", "mcp-status.json"),
           json.dumps({"slack": {"status": slack}, "jira": {"status": jira}}))

    def test_weekly(self):
        self.assertEqual(self.plugin.mcp_reminder(), "")  # no cache: never probes, says nothing
        self.cache("missing", "signed out")
        line = self.plugin.mcp_reminder()
        self.assertIn("Slack and Jira aren't connected", line)
        self.assertNotIn("\n", line)
        self.assertEqual(self.plugin.mcp_reminder(), "")
        later = self.plugin.common.now() + dt.timedelta(days=8)
        self.assertIn("Slack and Jira", self.plugin.mcp_reminder(now=later))

    def test_quiet_when_connected(self):
        self.cache("connected", "connected")
        self.assertEqual(self.plugin.mcp_reminder(), "")

    def test_switched_off_in_config(self):
        self.cache("missing", "missing")
        from chitragupta import setup
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(setup.main(["reminders", "off"]), 0)
        self.assertEqual(self.plugin.mcp_reminder(), "")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(setup.main(["reminders", "on"]), 0)
        self.assertIn("Slack and Jira", self.plugin.mcp_reminder())


class MaintenanceTests(PluginCase):
    def test_spawn_is_detached_windowless_and_throttled(self):
        calls = []
        self.assertTrue(self.plugin.spawn_maintenance(popen=lambda argv, **kw: calls.append((argv, kw))))
        argv, kw = calls[0]
        self.assertEqual(argv[-2:], ["plugin", "maintain"])
        self.assertTrue(argv[1].endswith("run.py"))
        self.assertEqual(kw["cwd"], self.home)
        self.assertEqual(kw["env"]["CHITRAGUPTA_INTERNAL"], "1")
        if os.name == "nt":
            self.assertEqual(kw["creationflags"] & 0x08000008, 0x08000008)  # CREATE_NO_WINDOW | DETACHED_PROCESS
        self.assertFalse(self.plugin.spawn_maintenance(popen=lambda argv, **kw: calls.append(argv)))  # stamp is fresh
        self.assertEqual(len(calls), 1)
        os.environ["CHITRAGUPTA_NO_MAINTENANCE"] = "1"
        os.remove(os.path.join(self.home, ".worklog", "cache", "maintenance.stamp"))
        self.assertFalse(self.plugin.spawn_maintenance(popen=lambda argv, **kw: calls.append(argv)))

    def test_maintain_refreshes_runtime_and_mcp_cache(self):
        cache = os.path.join(self.home, ".worklog", "cache", "mcp-status.json")
        wr(cache, "{}")
        old = time.time() - 2 * 86400
        os.utime(cache, (old, old))
        refreshed = []

        def refresh():
            refreshed.append(1)
            wr(cache, "{}")  # what setup.mcp_status does
        done = self.plugin.maintain(mcp_refresh=refresh)
        self.assertTrue(any(d.startswith("runtime") for d in done), done)
        self.assertIn("dashboard", " ".join(done))  # ensure() called, autostart off in tests
        self.assertTrue(self.plugin.runtime_current())
        self.assertEqual(refreshed, [1])
        self.assertFalse(os.path.exists(os.path.join(self.user_dir, "maintenance.lock")))
        again = self.plugin.maintain(mcp_refresh=refresh)  # runtime current, cache fresh
        self.assertFalse([d for d in again if d.startswith(("runtime", "mcp"))], again)
        self.assertEqual(refreshed, [1])

    def test_hook_only_schedules_and_fails_open(self):
        from chitragupta import dashboard, runtime, runtimebuild
        from chitragupta.safety import commands
        runtime.install()
        with mock.patch.object(runtimebuild, "scan", side_effect=AssertionError("sync scan")) as scan, \
                mock.patch.object(runtime, "publication_lock", side_effect=AssertionError("sync lock")) as lock, \
                mock.patch.object(dashboard, "probe", side_effect=AssertionError("sync probe")) as probe, \
                mock.patch.object(commands, "spawn") as spawn:
            self.assertTrue(self.plugin.after_session_start())
            self.assertFalse(self.plugin.after_session_start())
            stamp = os.path.getmtime(self.plugin._stamp())
            self.assertFalse(self.plugin.maintenance_due(stamp + 599))
            self.assertTrue(self.plugin.maintenance_due(stamp + 600))
            os.remove(runtime.launcher_path())
            self.assertFalse(self.plugin.maintenance_due(stamp + 119))
            self.assertTrue(self.plugin.maintenance_due(stamp + 120))
            os.remove(self.plugin._stamp())
            spawn.side_effect = RuntimeError("simulated")
            self.assertFalse(self.plugin.after_session_start())
            self.assertEqual(spawn.call_count, 2)
            scan.assert_not_called()
            lock.assert_not_called()
            probe.assert_not_called()

    def test_dashboard_start_failure_retries_without_recopy(self):
        from chitragupta import dashboard, runtime
        os.environ["CHITRAGUPTA_DASHBOARD"] = "1"
        with mock.patch.object(dashboard, "probe", return_value={"state": "down"}), \
                mock.patch.object(dashboard, "spawn", return_value=None):
            done = self.plugin.maintain()
        self.assertIn("dashboard failed", " ".join(done))
        st = runtime.status()
        self.assertTrue(st["verified"])
        healthy = {"state": "ours", "health": {"pid": 45, "version": st["current"], "home": self.home,
                                              "build_id": st["build_id"]}}
        with mock.patch.object(runtime.paths, "copytree", side_effect=AssertionError("recopy")) as cp, \
                mock.patch.object(dashboard, "probe", return_value={"state": "down"}), \
                mock.patch.object(dashboard, "spawn", return_value=45), \
                mock.patch.object(dashboard, "_wait_state", return_value=healthy) as wait:
            self.assertIn("dashboard started", self.plugin.maintain())
            cp.assert_not_called()
            self.assertEqual(wait.call_args.args[2], 6.0)

    def test_rejected_build_skips_restart_and_preserves_mcp(self):
        from chitragupta import dashboard, runtime
        cache = self.plugin.mcp_status_cache()
        wr(cache, "{}")
        os.utime(cache, (1, 1))
        refresh = mock.Mock()
        with mock.patch.object(runtime.paths, "copytree", side_effect=OSError("private path")), \
                mock.patch.object(dashboard, "ensure") as ensure:
            report = " ".join(self.plugin.maintain(mcp_refresh=refresh))
        self.assertIn("runtime failed", report)
        self.assertNotIn("private path", report)
        refresh.assert_called_once()
        ensure.assert_not_called()

    def test_slow_worker_cannot_be_preempted_by_its_age(self):
        from chitragupta import runtime
        original = runtime.install

        def slow(*a, **kw):
            os.utime(self.plugin._lock_path(), (1, 1))
            self.assertEqual(self.plugin.maintain(), ["another maintenance run is active"])
            return original(*a, **kw)

        with mock.patch.object(runtime, "install", side_effect=slow):
            self.assertIn("installed", " ".join(self.plugin.maintain()))

    def test_losing_worker_leaves_winner_lock_and_files(self):
        from chitragupta import runtime
        original = runtime.paths.copytree

        def takeover(*args, **kwargs):
            original(*args, **kwargs)
            wr(self.plugin._lock_path(), "winner")

        with mock.patch.object(runtime.paths, "copytree", side_effect=takeover):
            self.assertIn("lock lost", " ".join(self.plugin.maintain()))
        self.assertEqual(self.plugin.common.read_text(self.plugin._lock_path()), "winner")
        self.assertFalse(os.path.exists(runtime.launcher_path()))
        self.assertEqual(runtime.status()["state"], "interrupted")
        os.remove(self.plugin._lock_path())
        self.plugin.maintain()
        self.assertTrue(runtime.status()["verified"])
        self.assertFalse([n for n in os.listdir(runtime.runtime_dir()) if n.startswith("stage-")])

    def test_business_files_and_settings_survive_refresh_and_failure(self):
        from pathlib import Path
        from chitragupta import runtime
        runtime.install()
        for path in ("data/tickets/ABC-1001.json", "data/timesheets/2026-01-01.json", "daily/notes.md",
                     ".worklog/state.json", "inbox.md"):
            wr(os.path.join(self.home, path), "user authored")
        wr(self.plugin.common.home_pointer(), self.home)
        wr(self.plugin.skill_path(), "my installed skill")
        wr(os.path.join(self.claude_dir, "settings.json"), "{}")
        wr(os.path.join(self.user_dir, "custom.txt"), "mine")

        def snapshot():
            return {p: (p.read_bytes(), p.stat().st_mtime_ns) for root in (self.home, self.user_dir)
                    for p in Path(root).rglob("*") if p.is_file() and p.relative_to(root).parts[0] != "runtime"
                    and p.relative_to(root).parts[:2] not in ((".worklog", "logs"), (".worklog", "locks"))}

        before = snapshot()
        os.remove(os.path.join(runtime.runtime_dir(), runtime.current_version(), "chitragupta", "agent.py"))
        with mock.patch.object(runtime.paths, "copytree", side_effect=OSError):
            self.assertIn("runtime failed", " ".join(self.plugin.maintain()))
        self.assertEqual(snapshot(), before)
        self.assertIn("installed", " ".join(self.plugin.maintain()))
        self.assertEqual(snapshot(), before)

    def test_lock_keeps_one_run(self):
        os.makedirs(self.user_dir, exist_ok=True)
        wr(os.path.join(self.user_dir, "maintenance.lock"), "1 now\n")
        self.assertEqual(self.plugin.maintain(), ["another maintenance run is active"])


class PathTests(PluginCase):
    def test_claude_dir_precedence(self):
        self.assertEqual(self.plugin.claude_dir(), os.path.abspath(self.claude_dir))
        self.assertEqual(self.plugin.claude_json_path(), os.path.join(os.path.abspath(self.claude_dir), ".claude.json"))
        del os.environ["CHITRAGUPTA_CLAUDE_DIR"]
        saved = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = self.user_dir
        try:
            self.assertEqual(self.plugin.skill_path(),
                             os.path.join(os.path.abspath(self.user_dir), "skills", "chitragupta", "SKILL.md"))
        finally:
            if saved is None:
                del os.environ["CLAUDE_CONFIG_DIR"]
            else:
                os.environ["CLAUDE_CONFIG_DIR"] = saved


if __name__ == "__main__":
    unittest.main()
