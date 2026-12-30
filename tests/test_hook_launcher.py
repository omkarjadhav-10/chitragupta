"""Run the actual plugin hook and skill commands with synthetic Claude Code inputs."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests import support
from chitragupta import setup
from chitragupta.safety import mcp

ROOT = Path(support.ROOT)
LAUNCH = '"${CLAUDE_PLUGIN_ROOT}/bin/cg-hook"'


class HookLauncher(support.Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        support.write_config(self.home, {"ticket_prefixes": ["ABC"]})
        self.env = self.child_env(CLAUDE_PLUGIN_ROOT=ROOT.as_posix())
        self.hooks = json.loads((ROOT / "hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]
        self.shell = "/bin/sh"
        if os.name == "nt":
            self.shell = str(Path(os.environ["ProgramFiles"]) / "Git/bin/bash.exe")
            if not os.path.isfile(self.shell):
                self.skipTest("Git Bash required")

    def invoke(self, command, payload, **env):
        return subprocess.run([self.shell, "-c", command], input=json.dumps(payload).encode(),
                              capture_output=True, env={**self.env, **env}, timeout=15)

    def command(self, event):
        return self.hooks[event][0]["hooks"][0]["command"]

    def test_every_registered_handler_uses_the_launcher(self):
        for event, groups in self.hooks.items():
            for group in groups:
                for hook in group["hooks"]:
                    with self.subTest(event=event):
                        self.assertEqual(hook["shell"], "bash")
                        self.assertNotIn("args", hook)
                        self.assertTrue(hook["command"].startswith(LAUNCH + " hook "))
                        self.assertEqual(bool(hook.get("async")),
                                         event in ("UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop", "SessionEnd"))

    def test_expansion_and_guard_through_the_installed_commands(self):
        skill = (ROOT / "skills/today/SKILL.md").read_text(encoding="utf-8")
        guard = re.search(r"command: '([^']+)'", skill).group(1)
        prompt = {"session_id": "s1", "prompt_id": "p1", "command_name": "cg:today", "prompt": "/cg:today"}
        expansion = self.invoke(self.command("UserPromptExpansion"), prompt)
        self.assertEqual((expansion.returncode, expansion.stdout), (0, b""), expansion.stderr)

        def check(command, code, pid="p1"):
            result = self.invoke(guard, dict(prompt, prompt_id=pid, tool_name="Bash", tool_input={"command": command}))
            self.assertEqual(result.returncode, code, (command, result.stderr))
            if code == 2:
                self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

        launcher = '"%s"' % (ROOT / "bin/cg-hook").as_posix()
        check(launcher + " cli today", 0)
        check(launcher + " cli today; git push", 2)
        check(launcher + " cli worklog post 2026-11-02 0123456789ab", 2)
        check("cg-hook cli today", 2)
        check("git push", 2)
        check("git push", 0, "p2")
        self.assertEqual(mcp.helper_args(launcher + ' cli log "two words"'), ["cli", "log", "two words"])

    def test_registered_prompt_hook_captures_and_redacts(self):
        with tempfile.TemporaryDirectory(prefix="cg repo ") as repo:
            git = Path(repo) / ".git"
            git.mkdir()
            (git / "HEAD").write_text("ref: refs/heads/feature/ABC-1001-order\n", encoding="utf-8")
            p = self.invoke(self.command("UserPromptSubmit"),
                            {"session_id": "s1", "cwd": repo, "user_prompt": "check password=hidden-example"})
            self.assertEqual((p.returncode, p.stdout), (0, b""), p.stderr)
            lines = list(Path(self.home).glob(".worklog/raw/*/s1.jsonl"))
            self.assertEqual(len(lines), 1, p.stderr)
            text = lines[0].read_text(encoding="utf-8")
            self.assertEqual(json.loads(text)["ticket"], "ABC-1001")
            self.assertNotIn("hidden-example", text)

    @unittest.skipIf(os.name == "nt", "POSIX interpreter discovery")
    def test_spaces_missing_python_and_python_fallback(self):
        root = Path(self.user_dir) / "plugin with spaces"
        (root / "bin").mkdir(parents=True)
        (root / "hooks").mkdir()
        shutil.copy2(ROOT / "bin/cg-hook", root / "bin/cg-hook")
        (root / "hooks/run.py").write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
        env = {"CLAUDE_PLUGIN_ROOT": str(root), "PATH": str(root / "bin")}
        for args in ("hook session-start", "safety session", "cli today"):
            result = self.invoke(LAUNCH + " " + args, {}, **env)
            self.assertEqual(result.returncode, 127 if args == "cli today" else 0)
            if args != "cli today":
                self.assertEqual((result.stdout, result.stderr), (b"", b""))
        (root / "bin/python").symlink_to(sys.executable)
        result = self.invoke(LAUNCH + ' cli log "two words"', {}, **env)
        self.assertEqual(json.loads(result.stdout), ["cli", "log", "two words"])
        self.assertIsNone(mcp.helper_args('"%s/bin/cg-hook" cli today' % root))

    @unittest.skipIf(os.name == "nt", "POSIX setup")
    def test_setup_does_not_require_windows_py(self):
        with mock.patch.object(setup, "_version_of", return_value=(True, "ok")), \
                mock.patch.object(setup, "_claude_exe", return_value=None), \
                mock.patch("chitragupta.scheduler.method_label", return_value="local"):
            checks = {r["name"]: r for r in setup.environment({})}
        self.assertTrue(checks["hook launcher"]["ok"])
        self.assertNotIn("py -3", checks)
        self.assertNotIn("py -3", setup.render_template('py -3 "{{LAUNCHER}}" cli today'))

    @unittest.skipIf(os.name == "nt", "POSIX Claude Code executable")
    def test_setup_saves_claude_from_path_for_background_runs(self):
        exe = Path(self.user_dir) / "custom bin" / "claude"
        exe.parent.mkdir()
        exe.touch(mode=0o755)
        with mock.patch.dict(os.environ, HOME=self.user_dir, PATH=os.path.relpath(exe.parent)):
            self.assertIsNone(setup._claude_exe({}))
        with mock.patch.dict(os.environ, HOME=self.user_dir, PATH=str(exe.parent)):
            self.assertEqual(setup._claude_exe({}), [str(exe)])
            cfg = setup.merged_config({}, self.home)
        self.assertEqual(cfg["paths"]["claude"], str(exe))
        with mock.patch.dict(os.environ, HOME=self.user_dir, PATH=""):
            self.assertEqual(setup._claude_exe(cfg), [str(exe)])

    @unittest.skipIf(os.name == "nt", "POSIX Claude Code executable")
    def test_setup_detects_native_claude_and_respects_a_configured_path(self):
        native = Path(self.user_dir) / ".local" / "bin" / "claude"
        native.parent.mkdir(parents=True)
        version = Path(self.user_dir) / "2.1.295"
        version.touch(mode=0o644)
        native.symlink_to(version)
        custom = Path(self.user_dir) / "other" / "claude"
        custom.parent.mkdir()
        custom.touch(mode=0o755)
        with mock.patch.dict(os.environ, HOME=self.user_dir, PATH=""):
            self.assertIsNone(setup._claude_exe({}))
            version.chmod(0o755)
            self.assertEqual(setup._claude_exe({}), [str(native)])
            cfg = {"paths": {"claude": str(custom)}}
            self.assertEqual(setup._claude_exe(cfg), [str(custom)])
