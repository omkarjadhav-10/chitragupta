"""Cross-assistant hooks run through the real launcher on isolated synthetic homes."""
import io
import json
import os
from pathlib import Path
import subprocess
from unittest import mock

from tests import support
from tests.test_attribution import AttrCase
from chitragupta import (agent, apicalls, assistants, common, contextbudget, extract, hook, hookrecall,
                         mcpserver, render, replay, sessionevents, store)
from chitragupta.safety import hook as guard

KEY = "ABC-1001"
OTHER = "ABC-1002"


class AssistantHooks(AttrCase):
    def setUp(self):
        super().setUp()
        self.cwd = self.repo("shop", "feature/ABC-1001-order")
        self.base = {"session_id": "same", "cwd": self.cwd}

    def call(self, adapter, name=None, *, raw=None, env=None, **data):
        payload = dict(self.base, hook_event_name=name)
        payload.update(data)
        result = support.run_hook(adapter, payload, env or self.child_env(), raw_input=raw)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        return [json.loads(line) for line in result.stdout.splitlines()]

    def rows(self):
        return [json.loads(line) for p in sorted(Path(common.wl("raw")).rglob("*.jsonl"))
                for line in p.read_text(encoding="utf-8").splitlines()]

    def wire(self, event, **payload):
        return dict(self.base, version=1, assistant="editor", event=event, payload=payload)

    def cache(self, key=KEY, text="Original finding", visible=True):
        tk = store.new_ticket(key)
        if visible:
            tk["branches"] = ["feature/" + key]
        common.write_json(store.ticket_path(key), tk)
        common.write_text(common.wl("cache", "context", key + ".md"), text)

    def test_codex_turn_reaches_the_tick_and_the_other_assistants(self):
        self.call("codex", "SessionStart", source="startup", model="model-a", transcript_path="no-read")
        self.call("codex", "UserPromptSubmit", prompt="Work on ABC-1002. Check rounding.")
        self.call("codex", "PostToolUse", tool_name="Bash", tool_input={"command": "pytest orders"},
                  tool_response={"stdout": "private diagnostic\n=== 4 passed in 0.1s ===", "exit_code": 0})
        self.call("codex", "Stop", last_assistant_message="Verified order rounding.")
        self.call("codex", "SessionEnd", reason="other")
        day, sid, path = sessionevents.raw_files()[0]
        rows = self.rows()
        self.assertEqual([r["event"] for r in rows], ["session-start", "user-prompt", "post-tool", "stop", "session-end"])
        self.assertTrue(all(r["session_id"] == sid and r["source"] == "hook" and
                            r["agent_type"] == "assistant:codex" and r["transcript_path"] is None for r in rows))
        self.assertNotIn("private diagnostic", support.rd(path))
        self.assertIn("CODEX: Verified order rounding.", extract._line(rows[-2]))
        worker = agent.Agent()
        self.assertEqual(worker.ingest(), {day})
        self.assertEqual(worker.ingest(), set())
        self.assertTrue(worker.state["sessions"][sid]["ended"])
        self.assertEqual([r["_t"] for r in worker.day_events(day)], [KEY] + [OTHER] * 4)
        ticket = worker.store.ticket(OTHER)
        test, = ticket["tests"].values()
        self.assertEqual((test["status"], test["counts"]["passed"]), ("passed", 4))
        self.assertEqual(test["ref"], "raw/%s/%s.jsonl:3" % (day, sid))
        # Exercise real storage, cached rendering and read-only MCP without a model.
        worker.store.save()
        common.write_text(common.wl("cache", "context", OTHER + ".md"), render.render_context(worker.store, OTHER))
        other = self.repo("web", "fix/ABC-1002-rounding")
        for provider in ("gemini", "session-start"):
            reply, = self.call(provider, "SessionStart", cwd=other)
            self.assertIn(OTHER, reply["hookSpecificOutput"]["additionalContext"])
        result = mcpserver.call_tool("get_ticket", {"key": OTHER})
        self.assertFalse(result["isError"], result)
        self.assertIn(OTHER, result["content"][0]["text"])

    def test_recall_uses_native_shapes_and_does_not_repeat_branch_on_prompt(self):
        self.cache()
        self.cache(OTHER, "Check the order total")
        for provider, prompt_name in (("codex", "UserPromptSubmit"), ("gemini", "BeforeAgent")):
            start, = self.call(provider, "SessionStart")
            hint = start["hookSpecificOutput"]
            self.assertNotIn("sessionTitle", hint)
            self.assertIn("Original finding", hint["additionalContext"])
            self.assertEqual(self.call(provider, prompt_name, prompt="Review ABC-1001"), [{}])
            switch, = self.call(provider, prompt_name, prompt="Work on ABC-1002")
            self.assertIn("Check the order total", switch["hookSpecificOutput"]["additionalContext"])
            if provider == "codex":
                self.assertEqual(hint["hookEventName"], "SessionStart")
                self.assertEqual(switch["hookSpecificOutput"]["hookEventName"], prompt_name)
            self.assertEqual(self.call(provider, prompt_name, prompt="/cg:ticket ABC-1002"), [{}])
        samples = [json.loads(line)[1] for path in Path(contextbudget.folder()).glob("*.jsonl")
                   for line in support.rd(path).splitlines()]
        self.assertEqual(samples, ["session_start", "ticket_recall"] * 2)

    def test_isolation_even_with_identical_session_ids_and_guard_fields(self):
        self.cache()
        self.call("cg-expand", command_name="cg:today", prompt_id="p")
        mark = support.rd(guard.mark_path("same"))
        self.call("codex", "Stop", last_assistant_message="Codex answer", prompt_id="p")
        self.call("gemini", "AfterAgent", prompt_response="Gemini answer", prompt="ignored second copy")
        self.call("event", **self.wire("stop", message="Editor answer"))
        self.assertEqual(support.rd(guard.mark_path("same")), mark)
        out, = self.call("session-start", session_title=None, transcript_path="original")
        self.assertIn("sessionTitle", out["hookSpecificOutput"])
        self.call("stop", last_assistant_message="Claude answer", prompt_id="p")
        self.assertFalse(os.path.exists(guard.mark_path("same")))
        sessions = {r["session_id"] for r in self.rows()}
        self.assertEqual({common.session_assistant(s) for s in sessions}, {"codex", "gemini", "claude", "editor"})
        self.assertEqual(len({s[:8] for s in sessions}), 4)
        self.assertNotIn("ignored second copy", str(self.rows()))
        first, last = [r for r in self.rows() if r["session_id"] == "same"]
        self.assertEqual(first["transcript_path"], "original")
        self.assertIsNone(first["agent_type"])
        self.assertIn("CLAUDE: Claude answer", extract._line(last))

    def test_gemini_and_codex_file_tools_do_not_keep_bodies_or_failed_edits(self):
        private = Path(self.cwd, "private")
        private.mkdir()
        (private / ".worklog-ignore").touch()
        patch = ("*** Begin Patch\n*** Update File: order.py\n@@\n+private body\n"
                 "*** Add File: new.py\n+more\n*** Update File: private/ignore.py\n*** End Patch")
        self.call("codex", "PostToolUse", tool_name="apply_patch", tool_input={"command": patch},
                  tool_response="Success. Updated the following files.")
        self.call("codex", "PostToolUse", tool_name="apply_patch", tool_input={"command": patch},
                  tool_response={"error": "failure"})
        self.call("codex", "PostToolUse", tool_name="apply_patch", tool_input={"command": patch})
        self.call("gemini", "AfterTool", tool_name="write_file", tool_input={"file_path": "../outside.md"})
        self.call("gemini", "AfterTool", tool_name="write_file", tool_input={"file_path": "report.md",
                                                                            "content": "private body"})
        self.call("gemini", "AfterTool", tool_name="replace", tool_input={"file_path": "fail.py"},
                  tool_response={"error": {"message": "private diagnostic"}})
        self.call("gemini", "AfterTool", tool_name="run_shell_command", tool_input={"command": "npm test"},
                  tool_response={"llmContent": "Tests: 2 failed, 4 passed, 6 total"})
        rows = self.rows()
        self.assertCountEqual([(r["payload"]["tool"], os.path.basename(r["payload"]["input"].get("file_path", "")))
                               for r in rows], [("Edit", "order.py"), ("Write", "new.py"), ("Write", "report.md"), ("Bash", "")])
        self.assertNotIn("private body", str(rows))
        self.assertEqual(next(r["payload"]["outcome"]["test"]["status"] for r in rows
                              if r["payload"]["tool"] == "Bash"), "failed")

    def test_stream_recovers_after_invalid_input_and_redacts_untrusted_fields(self):
        self.cache()
        start = self.wire("session-start")
        prompt = dict(self.wire("user-prompt", prompt="Fix ABC-1002 " + "buyer@acme.test"),
                      ticket="ABC-9999", branch="bogus", ts="forged", source="transcript",
                      agent_type="bogus", transcript_path="foreign", session_id="../../untrusted:id")
        bad = [dict(start, version=v) for v in (0, 2, True, "1", None)]
        bad += [dict(start, assistant=a) for a in ("claude", "claude-code", "../escape", "", "x" * 33)]
        bad += [dict(start, cwd="relative"), dict(start, session_id=None), dict(start, event="cg-expand"),
                dict(start, event="pre-tool"), self.wire("user-prompt", prompt=["private"]), {"event": "stop"}]
        lines = [b"not json", b"\xff", b"[" * 2000 + b"]" * 2000, b"x" * (assistants.MAX_BYTES * 2)]
        lines += [json.dumps(d).encode() for d in bad + [start, prompt, self.wire("stop", message="done")]]
        replies = self.call("event", raw=b"\n".join(lines))
        self.assertEqual(len(replies), len(lines))
        self.assertIn("Original finding", replies[-3]["context"])
        self.assertTrue(all(not row for row in replies[:-3] + replies[-2:]))
        rows = self.rows()
        self.assertEqual(len(rows), 3)
        row, = [r for r in rows if r["event"] == "user-prompt"]
        self.assertEqual((row["ticket"], row["branch"], row["source"]), (OTHER, "feature/ABC-1001-order", "hook"))
        for secret in ("buyer@acme.test", "foreign", "untrusted", "bogus", "forged"):
            self.assertNotIn(secret, str(row))

    def test_patch_fanout_is_bounded_and_gemini_mcp_results_are_discarded(self):
        patch = "*** Begin Patch\n" + "".join("*** Add File: chitragupta/part%d.py\n+body\n" % i for i in range(80)) + "*** End Patch"
        self.call("codex", "PostToolUse", tool_name="apply_patch", tool_input={"command": patch},
                  tool_response="Success. Updated the following files.")
        self.call("gemini", "AfterTool", tool_name="mcp_shop_search", tool_input={"query": "buyer@acme.test"},
                  tool_response={"llmContent": "private diagnostic"})
        rows = self.rows()
        self.assertEqual(len(rows), assistants.MAX_FILES + 1)
        item, = [r for r in rows if r["agent_type"] == "assistant:gemini"]
        self.assertEqual(item["payload"]["tool"], "mcp__shop_search")
        self.assertNotIn("buyer@acme.test", str(item))
        self.assertNotIn("private diagnostic", str(item))

    def test_scope_and_time_only_apply_before_any_hint(self):
        self.cache()
        start = self.wire("session-start")
        for k in support.INTERNAL_VARS:
            self.assertEqual(self.call("event", env=self.child_env(**{k: "1"}), **start), [])
        paused = Path(common.wl("PAUSED"))
        paused.touch()
        self.assertEqual(self.call("codex", "SessionStart"), [{}])
        paused.unlink()
        ignore = Path(self.cwd, ".worklog-ignore")
        ignore.touch()
        self.assertEqual(self.call("gemini", "BeforeAgent", prompt="Review ABC-1001"), [{}])
        ignore.unlink()
        support.write_config(self.home, {"ticket_prefixes": ["ABC"], "capture_scope": {"exclude_paths": [self.cwd]}})
        self.assertEqual(self.call("event", **start), [{}])
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.call("codex", "UserPromptSubmit", cwd=self.home, prompt="ABC-1001 private"), [{}])
        row, = self.rows()
        self.assertEqual((row["source"], row["ticket"]), ("time-only", KEY))
        self.assertFalse(set(row) & {"payload", "agent_type", "cwd", "transcript_path"})
        self.assertNotIn("private", str(row))
        self.assertFalse(os.path.exists(contextbudget.folder()))
        self.call("gemini", "AfterTool", cwd=self.home, tool_name="write_file",
                  tool_input={"file_path": "private.md"})
        row = self.rows()[-1]
        self.assertEqual((row["event"], row["source"]), ("post-tool", "time-only"))
        self.assertNotIn("private", str(row))

    def test_short_and_expanded_data_home_paths_are_time_only(self):
        # Windows runners use an 8.3 temp path. Exercise the same distinction on other hosts.
        short, expanded = self.home, os.path.realpath(self.home)
        if common.norm_path(short) == common.norm_path(expanded):
            short = os.path.join(self.work, "DATAHO~1")
            try:
                os.symlink(expanded, short, target_is_directory=True)
            except OSError:
                self.skipTest("no short path or directory symlink support")
        env = self.child_env(CHITRAGUPTA_HOME=short)
        self.cache()
        for cwd in (short, expanded):
            self.assertEqual(self.call("codex", "UserPromptSubmit", env=env, cwd=cwd, prompt="ABC-1001 private"), [{}])
        rows = self.rows()
        self.assertEqual([(r["source"], r["ticket"]) for r in rows], [("time-only", KEY)] * 2)
        self.assertNotIn("private", str(rows))
        self.assertFalse(os.path.exists(contextbudget.folder()))

        # An edit from outside the data home must not queue a file inside it.
        self.call("gemini", "AfterTool", env=env, cwd=os.path.dirname(expanded), tool_name="write_file",
                  tool_input={"file_path": os.path.join(expanded, ".worklog", "private.md")})
        self.assertEqual(self.rows(), rows)

        # Resolving the data home must never override an exclusion on the destination.
        support.write_config(self.home, {"capture_scope": {"exclude_paths": [expanded]}})
        self.call("gemini", "BeforeAgent", env=env, cwd=short, prompt="private")
        self.assertEqual(self.rows(), rows)

    def test_open_stream_rechecks_pause_capture_scope_and_masking(self):
        raw = json.dumps(self.wire("user-prompt", prompt="Review ABC-1001 sampleword")).encode()

        def frames(*_):
            yield raw
            paused = Path(common.wl("PAUSED"))
            paused.touch()
            yield raw
            paused.unlink()
            support.write_config(self.home, {"capture_scope": {"exclude_paths": [self.cwd]}})
            yield raw
            support.write_config(self.home, {"ticket_prefixes": ["ABC"], "extra_sensitive_patterns": ["sampleword"]})
            yield raw

        with mock.patch.object(assistants, "_frames", frames), mock.patch("sys.stdin"), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            assistants.run("event", hook._record)
        self.assertEqual(out.getvalue().splitlines(), ["{}"] * 4)
        first, last = self.rows()
        self.assertIn("sampleword", first["payload"]["prompt"])
        self.assertNotIn("sampleword", last["payload"]["prompt"])

    def test_no_config_damaged_config_and_oversize_inputs_fail_open(self):
        self.call("codex", raw=b" " * assistants.MAX_BYTES + json.dumps(dict(self.base, hook_event_name="SessionStart")).encode())
        config = Path(common.wl("config.json"))
        config.write_text("{", encoding="utf-8")
        self.call("codex", "SessionStart")
        config.unlink()
        self.assertEqual(self.call("gemini", "SessionStart"), [])
        self.assertEqual(self.rows(), [])

    def test_cache_visibility_and_size_are_checked_without_a_catalog_scan(self):
        self.cache(visible=False)
        self.assertEqual(self.call("codex", "SessionStart"), [{}])
        self.cache(text="x" * 50000)
        with mock.patch.object(store.Store, "all_ticket_ids", side_effect=AssertionError("scan")):
            text = assistants.capture(self.wire("session-start"), common.load_config(), hook._record)
        self.assertLess(len(text), 4200)
        self.assertEqual(text.count("x"), 4000)
        Path(store.ticket_path(KEY)).write_bytes(b" " * (hookrecall.MAX_RECORD + 1))
        self.assertEqual(self.call("codex", "SessionStart"), [{}])

    def test_shell_command_does_not_import_request_body_files(self):
        body = Path(self.cwd, "body.txt")
        body.write_text("private body", encoding="utf-8")
        self.call("codex", "PostToolUse", tool_name="Bash", tool_input={"command":
                  "curl https://api.acme.test/orders --data @body.txt"}, tool_response="private reply")
        row, = self.rows()
        self.assertNotIn("private body", str(row))
        self.assertNotIn("private reply", str(row))
        with mock.patch.object(apicalls, "_read_file", side_effect=AssertionError("read")):
            request, = replay.calls_from_event(row, KEY)
        self.assertEqual(request["source"], "codex_session")
        self.assertNotIn("private body", str(request))

    def test_foreign_extraction_never_annotates_a_claude_request(self):
        self.call("codex", "SessionStart")
        sid = self.rows()[0]["session_id"]
        records = agent.Agent().store
        item = {"url": "https://api.acme.test/orders", "source": "claude_session", "role": "lookup"}
        for source in ("transcript", "claude_session"):
            request = replay.new_call(session=source, source=source, url=item["url"])
            replay.add_call(records, KEY, request)
        replay.annotate_from_extraction(records, KEY, [item], {"session": sid})
        calls = records.ticket(KEY)["api_calls"].values()
        self.assertCountEqual([(r["source"], r["role"]) for r in calls],
                              [("transcript", ""), ("claude_session", ""), ("codex_session", "lookup")])

    def test_stream_reader_bounds_every_read_and_preserves_the_next_line(self):
        class Bounded(io.BytesIO):
            def read(self, size=-1):
                assert 0 < size <= assistants.MAX_BYTES + 1
                return super().read(size)

            def readline(self, size=-1):
                assert 0 < size <= assistants.MAX_BYTES + 1
                return super().readline(size)

        stream = Bounded(b"x" * (4 * assistants.MAX_BYTES) + b"\n{}\n")
        self.assertEqual(list(assistants._frames(stream, "event")), [b"", b"{}\n"])
        self.assertEqual(list(assistants._frames(Bounded(b"{}"), "codex")), [b"{}"])

    def test_installed_launcher_accepts_native_json_in_a_work_repo(self):
        launcher = support.install_launcher(self.user_dir)
        data = dict(self.base, hook_event_name="UserPromptSubmit", prompt="Fix ABC-1001")
        result = subprocess.run([support.PY, "-I", launcher, "hook", "codex"], cwd=self.cwd, env=self.child_env(),
                                input=json.dumps(data, indent=2).encode(), capture_output=True, timeout=30)
        self.assertEqual((result.returncode, result.stderr, json.loads(result.stdout)), (0, b"", {}))
        self.assertEqual(self.rows()[0]["ticket"], KEY)
