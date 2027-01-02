"""Synthetic hook/transcript races and replay invariants, with no external calls."""
import datetime as dt
import json
import os
from pathlib import Path
import random
import time
from unittest import mock

from tests.test_attribution import AttrCase
from chitragupta import agent, common, extract, hook, kbnorm, sqlsent


class Pipeline(AttrCase):
    def setUp(self):
        super().setUp()
        self.root = self.repo("shop-api", "main")
        self.path = Path(self.claude_dir, "projects", "project", "s1.jsonl")
        self.path.parent.mkdir(parents=True)
        self.a = agent.Agent()
        self.a.state["transcripts_baselined"] = True
        self.at = common.now().replace(hour=12, minute=0, second=0, microsecond=0)
        self.day = common.workday(self.at, self.a.cfg)
        self.raw = Path(agent.raw_path(agent.raw_key(self.day, "s1")))

    def msg(self, n, text, role="user", **fields):
        return dict({"type": role, "cwd": self.root, "sessionId": "s1", "uuid": "event-%d" % n,
                     "timestamp": (self.at + dt.timedelta(seconds=n)).isoformat(),
                     "message": {"content": text}}, **fields)

    def write(self, *items):
        with self.path.open("ab") as f:
            for item in items:
                f.write(item if isinstance(item, bytes) else (json.dumps(item) + "\n").encode())
        os.utime(self.path, (time.time() - 600,) * 2)

    def raw_row(self, n, text, **extra):
        r = dict(session_id="s1", source="hook", cwd=self.root, repo_root=self.root, event="user-prompt",
                 payload={"prompt": text}, ts=self.msg(n, text)["timestamp"])
        common.append_line(str(self.raw), json.dumps(dict(r, **extra)))

    def rows(self):
        self.a.safety_net(False)
        return self.a.day_events(self.day)

    def tool(self, n, name="Edit", **args):
        return self.msg(n, [{"type": "tool_use", "id": "call-%d" % n, "name": name,
                             "input": args or {"file_path": "shop.py"}}], "assistant")

    def result(self, n, **flags):
        return self.msg(n+1, [dict({"type": "tool_result", "tool_use_id": "call-%d" % n,
                                    "content": "private output", "is_error": False}, **flags)])

    def test_start_only_and_missing_middle(self):
        self.raw_row(0, "", event="session-start")
        self.raw_row(2, "check ABC-1001")
        self.write(self.msg(1, "first"), self.msg(2, "check ABC-1001"),
                   self.msg(3, [{"type": "text", "text": "done"}], "assistant"))
        self.assertCountEqual([e["event"] for e in self.rows()], ["session-start", "user-prompt", "user-prompt", "stop"])
        self.assertEqual(len(self.rows()), 4)

    def test_one_hook_cannot_swallow_repeated_prompts(self):
        self.raw_row(1, "same")
        self.write(*(self.msg(n, "same") for n in range(1, 5)))
        self.assertEqual(len(self.rows()), 4)
        self.raw_row(3, "same", event_id="native-3")
        self.assertEqual(len(self.rows()), 4)

    def test_delayed_result_survives_restart_without_body(self):
        self.write(self.tool(1))
        self.assertEqual(kbnorm.edited_files(self.rows()), [])
        self.a.checkpoint()
        self.assertNotIn("shop.py", Path(common.wl("state.json")).read_text())
        self.a = agent.Agent()
        self.write(self.result(1))
        self.assertEqual(kbnorm.edited_files(self.rows()), ["shop.py"])
        self.assertNotIn("private output", self.raw.read_text())

    def test_failed_denied_and_cancelled_tools_are_not_proof(self):
        self.write(self.msg(0, "ABC-1001"), self.tool(1), self.result(1, is_error=True),
                   self.tool(3, "Write"), self.result(3, cancelled=True),
                   self.tool(5, "mcp__database__query", sql="select * from shop.orders"), self.result(5, is_error=True),
                   self.tool(7, "Bash", command="psql -c 'select 1'"), self.result(7, exit_code=1))
        rows = self.rows()
        self.assertEqual(kbnorm.edited_files(rows), [])
        self.assertEqual(sqlsent.sent_statements(rows), [])
        self.assertNotIn("private output", self.raw.read_text())

    def test_failed_hook_cannot_support_edits_or_sql(self):
        for name, args in (("Edit", {"file_path": "shop.py"}), ("mcp__database__query", {"sql": "select 1"})):
            ev = hook._record("post-tool", {"cwd": self.root, "session_id": "s1", "tool_name": name,
                              "tool_input": args, "tool_response": {"success": False}}, self.a.cfg, common)
            self.assertFalse(kbnorm.edited_files([ev] if ev else []))
            self.assertFalse(sqlsent.sent_statements([ev] if ev else []))

    def test_replacement_partial_line_bad_json_and_crash_replay(self):
        end = (json.dumps(self.msg(2, "second")) + "\n").encode()
        self.write(self.msg(1, "first"), b"{bad\n", end[:-2])
        self.assertEqual(len(self.rows()), 1)
        self.write(end[-2:])
        self.assertEqual(len(self.rows()), 2)
        self.path.write_bytes(b"")
        self.write(self.msg(3, "third"))
        self.assertEqual(len(self.rows()), 3)
        self.a.state["transcripts"] = {}
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(len(self.raw.read_text().splitlines()), 3)

    def test_out_of_order_and_duplicate_delivery(self):
        rng = random.Random(2027)
        ids = list(range(1, 31))
        rng.shuffle(ids)
        for i in ids[::2] * 2:
            self.raw_row(i, "check ABC-1001", prompt_id="p%d" % i)
        self.write(*(self.msg(i, "check ABC-1001", promptId="p%d" % i) for i in ids))
        self.assertCountEqual([r["prompt_id"] for r in self.rows()], ["p%d" % i for i in ids])
        self.assertEqual(len(self.rows()), len(ids))

    def test_partial_append_failure_is_retryable(self):
        self.write(self.msg(1, "first"), self.msg(2, "second"))
        real = common.append_line

        def append(path, text):
            if "second" in text:
                raise OSError("disk full")
            return real(path, text)
        with mock.patch.object(common, "append_line", append):
            self.a.safety_net(False)
        self.a.checkpoint()
        self.a = agent.Agent(force=True)
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(len(self.raw.read_text().splitlines()), 2)

    def test_no_enrichment_of_excluded_content(self):
        private = self.repo("private", "main")
        Path(private, ".worklog-ignore").touch()
        self.write(self.msg(1, [{"type": "text", "text": "excluded " * 20}], "assistant", cwd=private))
        self.raw_row(0, "ABC-1001")
        self.raw_row(2, "continue")
        self.assertFalse(extract.enrich_events(str(self.path), self.rows()))

    def test_features_fail_without_losing_read_cursor(self):
        self.raw_row(1, "ABC-1001")
        with mock.patch.object(self.a.features, "_on_event", side_effect=OSError("full")):
            self.a.ingest()
        self.a.checkpoint()
        self.a = agent.Agent(force=True)
        with mock.patch.object(self.a.features, "_on_event") as event:
            self.a.ingest()
            event.assert_called_once()

    def test_short_finished_session(self):
        self.raw_row(1, "Investigate why checkout fails on ABC-1001")
        self.raw_row(2, "", event="stop", payload={"message": "Found the missing order check."})
        self.raw_row(3, "", event="session-end", payload={})
        self.a.ingest()
        self.assertTrue(self.a.extraction_due(self.a.state["sessions"]["s1"], self.at + dt.timedelta(minutes=5)))

    def large(self):
        self.raw.parent.mkdir(parents=True, exist_ok=True)
        with self.raw.open("w", encoding="utf-8") as f:
            for i in range(1200):
                r = dict(event="post-tool", session_id="s1", tool_use_id="tool%d" % i, cwd=self.root, repo_root=self.root,
                         source="hook", ts=self.msg(i, "")["timestamp"], payload={"tool": "Read", "input": {"file_path": "a.py"}})
                if i in (0, 600):
                    r.update(event="user-prompt", payload={"prompt": "ABC-%d" % (1001 + i//600)})
                f.write(json.dumps(r) + "\n")
        self.a.ingest()
        self.a.checkpoint()
        self.a = agent.Agent()
        return self.raw.stat().st_size

    def test_incremental_matches_replay_without_parsing_prefix(self):
        start = self.large()
        self.raw_row(1201, "continue", prompt_id="p1")
        original = json.loads
        parsed = []

        def count(*args, **kwargs):
            row = original(*args, **kwargs)
            if isinstance(row, dict) and row.get("event"):
                parsed.append(row.get("event"))
            return row
        with mock.patch.object(json, "loads", count):
            delta = self.a._read_turns(str(self.raw), start)[0]
        self.assertEqual(parsed, ["user-prompt"])
        self.assertEqual(delta, self.a._read_turns(str(self.raw), 0)[0][-1:])
        self.assertEqual(delta[0]["_t"], "ABC-1002")
        self.assertEqual(delta[0]["_ln"], 1201)

    def test_checkpoint_invalidation_and_duplicate_id(self):
        start = self.large()
        self.raw_row(1202, "", event="post-tool", tool_use_id="tool700", payload={"tool": "Read", "input": {}})
        self.assertEqual(self.a._read_turns(str(self.raw), start)[0], [])
        self.raw_row(1203, "continue")
        self.card("ABC-1002", "Epic")
        self.assertEqual(self.a._read_turns(str(self.raw), start)[0], self.a._read_turns(str(self.raw), 0)[0][-1:])
        Path(self.root, ".worklog-ignore").touch()
        self.assertFalse(agent.Agent()._read_turns(str(self.raw), start)[0])

    def test_failed_extraction_read_never_completes_a_day(self):
        self.raw_row(1, "ABC-1001")
        self.a.ingest()
        s = self.a.state["sessions"]["s1"]
        with mock.patch.object(self.a, "_read_turns", return_value=([], 0)):
            self.assertFalse(self.a.extract_session("s1", s))
        self.assertEqual(next(iter(s["files"].values()))["extracted"], 0)
        self.assertGreater(s["pending_chars"], 0)

    def test_late_hook_after_ingest_is_not_second_work(self):
        self.write(self.msg(1, "ABC-1001", promptId="q1"))
        self.rows()
        self.a.ingest()
        self.a.checkpoint()
        self.raw_row(2, "ABC-1001", prompt_id="q1")
        with mock.patch.object(self.a.features, "_on_event") as feature:
            self.a.ingest()
            feature.assert_not_called()
        self.assertEqual(len(self.rows()), 1)

    def test_identical_reads_compress_only_inside_one_turn(self):
        self.large()
        evs = self.a.day_events(self.day)
        text = "\n".join(extract.build_digests(evs, {}, [], {}))
        self.assertEqual(text.count("TOOL Read"), 2)
        self.assertIn("L1200", text)
        self.assertEqual(text.count("PROMPT:"), 2)


    def test_successful_sql_and_edit_but_no_echo_or_permission_denial(self):
        self.write(self.msg(0, "ABC-1001"), self.tool(1, "MultiEdit"), self.result(1),
                   self.tool(3, "Write", file_path="denied.py"), self.result(3, content="Permission denied"),
                   self.tool(5, "mcp__database__query", sql="select id from shop.orders"), self.result(5),
                   self.tool(7, "Bash", command="echo 'select 2 from shop.orders'"), self.result(7),
                   self.tool(9, "Edit", file_path="unknown.py"), self.result(9, is_error=None))
        rows = self.rows()
        self.assertEqual(kbnorm.edited_files(rows), ["shop.py"])
        self.assertEqual(len(sqlsent.sent_statements(rows)), 1)
        self.assertEqual(self.a.health["reconciliation"]["unknown"], 1)
        self.assertNotIn("private output", self.raw.read_text())

    def test_test_http_and_pr_result_minimization(self):
        self.write(self.msg(0, "ABC-1001"), self.tool(1, "Bash", command="pytest"),
                   self.result(1, is_error=True, content="1 failed in 0.1s\nprivate output"),
                   self.tool(3, "Bash", command="pytest"), self.result(3, content="2 passed in 0.1s\nprivate output"),
                   self.tool(5, "Bash", command="curl https://acme.test/orders"),
                   self.result(5, content="HTTP/1.1 403 Forbidden\nprivate output"),
                   self.tool(7, "Bash", command="gh pr create"), self.result(7, is_error=True),
                   self.tool(9, "Bash", command="gh pr create"),
                   self.result(9, content="https://github.com/acme/shop-api/pull/12\nprivate output"))
        tools = [e for e in self.rows() if e["event"] == "post-tool"]
        self.assertEqual([e["tool_use_id"] for e in tools], ["call-1", "call-3", "call-5", "call-9"])
        outcomes = [e["payload"]["outcome"] for e in tools]
        self.assertEqual([r["test"]["status"] for r in outcomes[:2]], ["failed", "passed"])
        self.assertEqual(outcomes[2]["http"]["statuses"], [403])
        self.assertEqual(outcomes[3]["pr_urls"], ["https://github.com/acme/shop-api/pull/12"])
        self.assertNotIn("private output", self.raw.read_text())

    def test_pause_between_ticks_preserves_earlier_work(self):
        from chitragupta import cli
        self.write(self.msg(1, "before"), self.msg(4, "private"), self.msg(8, "after"))
        with mock.patch.object(common, "now", side_effect=lambda: self.at + dt.timedelta(seconds=3)):
            cli.cmd_pause(None)
        with mock.patch.object(common, "now", side_effect=lambda: self.at + dt.timedelta(seconds=6)):
            cli.cmd_resume(None)
        self.assertEqual([e["payload"]["prompt"] for e in self.rows()], ["before", "after"])

    def test_ignore_survives_rotation_and_internal_rows(self):
        marker = Path(self.root, ".worklog-ignore")
        marker.touch()
        self.write(self.msg(1, "private"))
        self.assertFalse(self.rows())
        marker.unlink()
        self.path.write_bytes(b"")
        self.write(self.msg(0, "private"), self.msg(2, "internal", isInternal=True),
                   self.msg(3, "wrong session", sessionId="fork"), self.msg(4, "public"))
        self.assertEqual([e["payload"]["prompt"] for e in self.rows()], ["public"])

    def test_duplicate_of_matched_hook_across_pages(self):
        self.raw_row(1, "check ABC-1001")
        self.write(self.msg(1, "check ABC-1001"))
        self.assertEqual(len(self.rows()), 1)
        self.a.checkpoint()
        self.a = agent.Agent()
        self.write(self.msg(1, "check ABC-1001"), self.msg(2, "check ABC-1001"))
        self.assertEqual(len(self.rows()), 2)

    def test_damaged_cache_replays_raw(self):
        from chitragupta import turncache
        start = self.large()
        self.raw_row(1201, "continue")
        Path(turncache.database()).write_bytes(b"not a database")
        self.assertEqual(self.a._read_turns(str(self.raw), start)[0], self.a.day_events(self.day)[-1:])
        self.assertTrue(self.a.health["projection_miss"])

    def test_projected_times_and_randomized_attribution_match_clean_replay(self):
        from chitragupta import turncache
        start = self.large()
        randomizer = random.Random(113)
        for n in range(1201, 1230):
            if randomizer.randrange(3):
                self.raw_row(n, randomizer.choice(("check ABC-1003", "continue", "/cg:today", "ABC-1001")))
            else:
                self.raw_row(n, "", event="stop", payload={"message": "Answer"})
        delta, _ = self.a._read_turns(str(self.raw), start)
        actual = self.a.day_events(self.day)
        self.assertEqual(delta, actual[-29:])
        self.a.ingest()
        projection = turncache.rollup(self.a, self.day)
        self.assertTrue(projection)
        self.assertLess(len(projection), 50)
        self.assertEqual(self.a.captured_spans(self.day, actual), self.a.captured_spans(self.day, projection))
        self.raw_row(900, "ABC-1002")
        self.assertIsNone(turncache.rollup(self.a, self.day))
        self.assertEqual(self.a._read_turns(str(self.raw), start)[0], self.a.day_events(self.day)[-30:])

    def test_model_outage_then_retry_rejects_fabricated_reference(self):
        self.raw_row(1, "Check checkout ABC-1001")
        self.raw_row(2, "", event="stop", payload={"message": "Checked the order"})
        self.a.ingest()
        s = self.a.state["sessions"]["s1"]
        with mock.patch.object(extract, "call_claude", side_effect=extract.ExtractError("offline")):
            self.assertFalse(self.a.extract_session("s1", s))
        self.a.checkpoint()
        self.assertEqual(next(iter(s["files"].values()))["extracted"], 0)
        self.a = agent.Agent()
        s = self.a.state["sessions"]["s1"]
        result = {"items": [{"ticket": "ABC-1001", "kind": "fix", "title": "Change validation",
                              "detail": "Proposed", "time": "12:00", "line": 999}]}
        with mock.patch.object(extract, "call_claude", return_value=(result, 0)):
            self.assertTrue(self.a.extract_session("s1", s))
        rec = next(iter(self.a.store.ticket("ABC-1001")["items"].values()))
        self.assertEqual(rec["state"], "proposed")
        self.assertNotIn(":999", rec.get("ref", ""))

    def test_distinct_http_operations_and_no_reading_body_files(self):
        from chitragupta import apicalls, replay
        for n in (1, 3):
            self.write(self.tool(n, "Bash", command="curl https://acme.test/orders"),
                       self.result(n, content="HTTP/1.1 200 OK"))
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        rows[1]["ts"] = rows[0]["ts"]
        with mock.patch.object(apicalls, "parse_command", wraps=apicalls.parse_command) as parse:
            calls = [replay.calls_from_event(e, "ABC-1001")[0] for e in rows]
            self.assertFalse(parse.call_args.kwargs["read_files"])
        self.assertNotEqual(calls[0]["id"], calls[1]["id"])
        self.assertEqual(replay.calls_from_event(dict(rows[0], execution="failed"), "ABC-1001"), [])

    def test_health_counts_only(self):
        from chitragupta.dashboard import api
        self.write(self.msg(1, "private words"), b"malformed\n", self.result(9))
        self.rows()
        self.a.ingest()
        self.a.update_health()
        self.a.health["processing"].update(raw_text="private words", retrying="not a count")
        self.a.checkpoint()
        status = api.status(self.a.cfg)["processing"]
        self.assertEqual((status["recovered"], status["damaged"], status["unresolved"]), (1, 1, 1))
        self.assertNotIn("raw_text", status)
        self.assertNotIn("retrying", status)

    def test_damaged_agent_state_is_preserved(self):
        state = Path(common.wl("state.json"))
        state.write_bytes(b'{"sessions":')
        with self.assertRaises(common.Unreadable):
            agent.Agent()
        self.assertEqual(state.read_bytes(), b'{"sessions":')

    def test_checkpoint_write_failure_cannot_advance_raw_cursor(self):
        self.raw_row(1, "ABC-1001")
        self.a.ingest()
        with mock.patch.object(self.a.store, "save", side_effect=OSError("disk full")):
            self.a.checkpoint()
        restarted = agent.Agent()
        self.assertNotIn("s1", restarted.state.get("sessions", {}))
        restarted.ingest()
        self.assertEqual(len(restarted.day_events(self.day)), 1)

    def test_new_install_baseline_and_first_append(self):
        self.a.state.pop("transcripts_baselined")
        self.write(self.msg(0, "excluded"))
        with mock.patch.object(common, "now", return_value=self.at):
            self.assertEqual(self.rows(), [])
            self.write(self.msg(2, "after install"))
            self.assertEqual([e["payload"]["prompt"] for e in self.rows()], ["after install"])

    def test_bounded_pages_do_not_split_tool_proof_or_duplicate_reads(self):
        from chitragupta import reconcile
        self.write(self.tool(1, "Read"), self.result(1), self.tool(3, "Read"), self.result(3))
        with mock.patch.object(reconcile, "MAX_RECORDS", 1):
            for expected in (0, 1, 1, 2, 2):
                self.assertEqual(len(self.rows()), expected)
                self.a.checkpoint()
                self.a = agent.Agent()
        self.assertEqual([r["tool_use_id"] for r in self.rows()], ["call-1", "call-3"])

    def test_one_unreadable_file_preserves_the_saved_day_until_retry(self):
        self.raw_row(1, "ABC-1001")
        self.raw_row(301, "", event="stop", payload={"message": "Checked"})
        self.a.ingest()
        self.a.checkpoint()
        original = self.a.store.day(self.day)["tickets"]["ABC-1001"]["minutes"]
        self.assertGreater(original, 0)
        other = dict(session_id="s2", source="hook", cwd=self.root, event="user-prompt",
                     payload={"prompt": "ABC-1002"}, ts=self.msg(900, "")["timestamp"])
        common.append_line(str(self.raw.with_name("s2.jsonl")), json.dumps(other))
        real_open = open

        def unavailable(path, *args, **kwargs):
            if path == str(self.raw):
                raise PermissionError("file busy")
            return real_open(path, *args, **kwargs)
        with mock.patch("builtins.open", side_effect=unavailable):
            self.a.ingest()
        self.assertIn(self.day, self.a.state["minutes_pending"])
        self.assertEqual(self.a.store.day(self.day)["tickets"]["ABC-1001"]["minutes"], original)
        self.a.checkpoint()
        again = agent.Agent()
        again.ingest()
        self.assertNotIn("minutes_pending", again.state)
        self.assertEqual(again.store.day(self.day)["tickets"]["ABC-1001"]["minutes"], original)
        self.assertGreater(again.store.day(self.day)["tickets"]["ABC-1002"]["minutes"], 0)

    def test_query_argument_does_not_prove_execution(self):
        self.write(self.tool(1, "mcp__db__create_write_request", sql="update shop.orders set qty=1"),
                   self.result(1), self.tool(3, "mcp__search__find", query="select id from shop.orders"),
                   self.result(3), self.tool(5, "mcp__acme__ask_db", sql="select id from shop.orders"),
                   self.result(5))
        rows = self.rows()
        self.assertFalse(sqlsent.sent_statements(rows))
        cfg = {"mcp": {"database": {"server": "acme", "tools": {"query": "ask_db"}}}}
        self.assertEqual(len(sqlsent.sent_statements(rows, cfg)), 1)

    def bare(self, n, content, details=None):
        """A tool result as Claude Code often writes a successful one: no `is_error`."""
        r = self.result(n, content=content)
        del r["message"]["content"][0]["is_error"]
        return dict(r, toolUseResult=details) if details is not None else r

    def test_success_without_an_error_flag_is_recovered(self):
        rows_text = [{"type": "text", "text": "[{\"id\": 1}]"}]
        self.write(self.msg(0, "ABC-1001"),
                   self.tool(1), self.bare(1, "The file has been updated", {"filePath": "shop.py", "structuredPatch": []}),
                   self.tool(3, "Write", file_path="new.py"),
                   self.bare(3, "File created", {"type": "create", "filePath": "new.py", "content": "x"}),
                   self.tool(5, "mcp__database__query", sql="select id from shop.orders"),
                   self.bare(5, rows_text, rows_text),
                   self.tool(7, "Bash", command="psql -c 'select name from shop.items'"),
                   self.bare(7, "1 row", {"stdout": "1 row", "stderr": "", "interrupted": False}))
        rows = self.rows()
        self.assertEqual(kbnorm.edited_files(rows), ["shop.py", "new.py"])
        self.assertEqual(len(sqlsent.sent_statements(rows)), 2)
        self.assertNotIn("unknown", self.a.health["reconciliation"])

    def test_failure_without_an_error_flag_is_not_success(self):
        failed = [{"type": "text", "text": "MCP error -32000: relation does not exist"}]
        self.write(self.msg(0, "ABC-1001"),
                   self.tool(1), self.bare(1, "<tool_use_error>String not found</tool_use_error>", "Error: String not found"),
                   self.tool(3, "mcp__database__query", sql="select id from shop.orders"), self.bare(3, failed, failed),
                   self.tool(5, "Bash", command="psql -c 'select 1 from shop.items'"),
                   self.bare(5, "", {"stdout": "", "stderr": "", "interrupted": True}))
        self.assertEqual([e["event"] for e in self.rows()], ["user-prompt"])

    def test_inconclusive_call_is_kept_without_being_proof(self):
        self.write(self.msg(0, "ABC-1001"), self.tool(1), self.bare(1, "private output"))
        rows = self.rows()
        self.assertEqual([e.get("execution") for e in rows], [None, "unknown"])
        self.assertEqual(kbnorm.edited_files(rows), [])
        self.assertIn("no proof of success", "\n".join(extract.build_digests(rows, {}, [], {})))
        self.assertNotIn("private output", self.raw.read_text())
        self.a.ingest()
        # The hook that confirms the same call arrives late, with its native ID or without one.
        self.raw_row(1, "", event="post-tool", tool_use_id="call-1", execution="successful",
                     payload={"tool": "Edit", "input": {"file_path": "shop.py"}})
        with mock.patch.object(self.a.features, "_on_event") as feature:
            self.a.ingest()
            feature.assert_called_once()
        rows = self.a.day_events(self.day)
        self.assertEqual(len(rows), 2)
        self.assertEqual(kbnorm.edited_files(rows), ["shop.py"])

    def test_unidentified_hook_still_proves_an_inconclusive_call(self):
        self.write(self.msg(0, "ABC-1001"), self.tool(1), self.bare(1, "private output"))
        self.rows()
        self.raw_row(1, "", event="post-tool", payload={"tool": "Edit", "input": {"file_path": "shop.py"}})
        rows = self.a.day_events(self.day)
        self.assertEqual(len(rows), 2)
        self.assertEqual(kbnorm.edited_files(rows), ["shop.py"])

    def poison(self, error):
        real = self.a.features._on_event

        def on_event(day, sid, session, ev):
            if (ev.get("payload") or {}).get("prompt") == "poison":
                raise error
            return real(day, sid, session, ev)
        return mock.patch.object(self.a.features, "_on_event", on_event)

    def test_one_bad_event_does_not_hold_back_its_session(self):
        self.a.force = True
        for n, text in enumerate(("ABC-1001 one", "poison", "ABC-1002 three")):
            self.raw_row(n, text)
        with self.poison(ValueError("bad")):
            for _ in range(2):
                self.a.ingest()
                self.assertEqual(next(iter(self.a.state["sessions"]["s1"]["files"].values()))["read"], 0)
            self.a.ingest()
        f = next(iter(self.a.state["sessions"]["s1"]["files"].values()))
        self.assertEqual((f["read"], f["left_out"]), (self.raw.stat().st_size, 1))
        self.assertNotIn("ingest_failure", f)
        self.assertEqual(len(self.a.day_events(self.day)), 3)  # its raw line and its time stay
        with mock.patch.object(common, "now", return_value=self.at):
            self.a.update_health()
        self.assertEqual(self.a.health["processing"]["skipped"], 1)

    def test_disk_errors_get_more_tries_than_a_bad_event(self):
        self.a.force = True
        self.raw_row(0, "poison")
        with self.poison(OSError("disk full")):
            for _ in range(agent.EVENT_IO_TRIES - 1):
                self.a.ingest()
                self.assertEqual(next(iter(self.a.state["sessions"]["s1"]["files"].values()))["read"], 0)
            self.a.ingest()
        self.assertEqual(next(iter(self.a.state["sessions"]["s1"]["files"].values()))["left_out"], 1)

    def test_sql_clients_behind_other_commands(self):
        q = "select id from shop.orders"

        def sent(cmd):
            e = {"event": "post-tool", "source": "hook", "payload": {"tool": "Bash", "input": {"command": cmd}}}
            return sqlsent.find(q, sqlsent.sent_statements([e])) is not None
        for cmd in ("psql -c '%s'", "cd api && psql -c '%s'", "PGPASSWORD=x psql -c '%s'", "sudo -u pg psql -c '%s'",
                    "docker exec -it -e A=b db psql -c '%s'", "docker compose exec db psql -c '%s'",
                    "kubectl exec -n shop pod-1 -- psql -c '%s'", "mysql --user=app -e '%s'", "timeout 30 psql -c '%s'", "env A=b psql -c '%s'",
                    "docker exec db sh -c \"psql -c '%s'\"", "rows=$(psql -c '%s')", "echo '%s' | psql shop",
                    "psql shop <<'EOF'\nset x=1;\n%s;\nEOF", "psql 2>&1 -c '%s'", "# don't stop\npsql -c '%s'",
                    "$env:PGPASSWORD='x'; & 'C:\\Program Files\\pg\\bin\\psql.exe' -c '%s'", "(cd api; psql -c '%s')",
                    "psql \\\n  -c '%s'", "for d in a b; do psql $d -c '%s'; done"):
            self.assertTrue(sent(cmd % q), cmd)
        for cmd in ("echo '%s'", "echo \"psql -c '%s'\"", "grep '%s' psql.log", "git commit -m \"psql; %s\"",
                    "echo '%s' && psql -c 'select 1 from shop.items'", "cat <<EOF > q.sql\npsql -c '%s'\nEOF",
                    "psql -c 'select 1 from shop.items' # %s", "docker logs psql '%s'"):
            self.assertFalse(sent(cmd % q), cmd)

    def test_failed_mcp_text_from_a_hook_is_not_a_sent_query(self):
        parts = [{"type": "text", "text": "Error: relation does not exist"}]
        for response in (parts, {"content": parts}):
            self.assertIsNone(hook._record("post-tool", {
                "cwd": self.root, "session_id": "s1", "tool_name": "mcp__database__query",
                "tool_input": {"sql": "select id from shop.orders"}, "tool_response": response}, self.a.cfg, common))

    def test_damaged_pause_marker_cannot_block_resume_or_recovery(self):
        from chitragupta import cli
        marker = Path(common.wl("capture-resumed"))
        later = self.at + dt.timedelta(seconds=5)
        for paused, run in ((True, lambda: cli.cmd_resume(None)), (False, lambda: self.a.safety_net(False))):
            common.write_text(str(marker), "garbage\n")
            if paused:
                common.write_text(common.wl("PAUSED"), self.at.isoformat())
            with mock.patch.object(common, "now", return_value=later):
                run()
            self.assertFalse(Path(common.wl("PAUSED")).exists())
        self.write(self.msg(1, "unknown privacy"), self.msg(9, "after"))
        self.assertEqual([e["payload"]["prompt"] for e in self.rows()], ["after"])
