"""Context accounting on synthetic homes only. No session history or work tree scan."""
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tests import support, test_dashboard
from chitragupta import common, contextbudget as budget, mcpserver, modelbudget
from chitragupta.dashboard import api, context

TOOL = "mcp__plugin_cg_chitragupta__"
KEY = "ABC-1001"


def post(op, text, **args):
    budget.post_tool({}, {"tool_name": TOOL + op, "tool_input": args, "tool_response": text})


class Retrieval(support.Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        support.write_config(self.home, {"ticket_prefixes": ["ABC"]})
        self.repo = tempfile.mkdtemp(prefix="shop-")
        self.addCleanup(support.rmtree, self.repo)
        head = Path(self.repo, ".git", "HEAD")
        head.parent.mkdir()
        head.write_text("ref: refs/heads/feature/ABC-1001-fix\n", encoding="utf-8")
        self.readme = common.hp("tickets", KEY, "README.md")
        common.write_text(self.readme, "body" * 500)

    def hook(self, event, env=None, **fields):
        data = dict(cwd=self.repo, session_id="private-session", tool_name=TOOL + "get_ticket",
                    tool_input={"key": KEY}, tool_response="# ABC-1001 — private-title")
        data.update(fields)
        result = support.run_hook(event, data, env or self.child_env())
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        return json.loads(result.stdout)["hookSpecificOutput"] if result.stdout else None

    def test_actual_hook_outputs_only_and_no_new_content(self):
        common.write_text(common.wl("cache", "context", KEY + ".md"), "private-title नमस्कार")
        cursor = api.changes(max_age=0)
        hint = self.hook("session-start")["additionalContext"]
        self.assertIn("private-title", hint)
        self.assertIsNone(self.hook("post-tool"))
        report = context.report(common.load_config())
        self.assertNotEqual(api.changes(max_age=0), cursor)
        self.assertEqual([s["operation"] for s in report["recent"]], ["get_ticket", "session_start"])
        self.assertEqual(report["recent"][1]["tokens"], (len(hint.encode()) + 3) // 4)
        r = report["retrieval"]
        self.assertEqual((r["compared"], r["full"], r["saved"]), (2, 1000, 1000 - r["tokens"]))
        files = list(Path(budget.folder()).glob("*.jsonl"))
        saved = json.dumps(report) + "".join(support.rd(f) for f in files)
        for text in ("private-title", "private-session", KEY, self.home, self.repo, "body"):
            self.assertNotIn(text, saved)

    def test_pause_internal_time_only_and_ignored_repos(self):
        self.hook("post-tool", env=self.child_env(CHITRAGUPTA_INTERNAL="1"))
        self.hook("post-tool", cwd=self.home)
        Path(common.wl("PAUSED")).touch()
        self.hook("post-tool")
        Path(common.wl("PAUSED")).unlink()
        Path(self.repo, ".worklog-ignore").touch()
        self.hook("post-tool")
        self.assertFalse(os.path.exists(budget.folder()))

    def test_foreign_tools_unsupported_responses_and_errors_are_ignored(self):
        self.hook("post-tool", tool_name="mcp__other__get_ticket")
        self.hook("post-tool", mcp_server={"source": "user"})
        for bad in (None, {}, [123], {"isError": True, "content": "oops"}, "No page 8: this answer has 1 page(s)."):
            post("get_ticket", bad, key=KEY)
        post("unknown", "body")
        self.assertEqual(context.report({})["recent"], [])

    def test_mcp_and_cli_search_deduplicate_files_and_do_not_follow_arbitrary_paths(self):
        text = "# Search\n  %s\n  %s" % (self.readme, self.readme)
        post("search", [{"type": "text", "text": text}])
        post("search", "source · " + self.readme, type="knowledge")
        budget.post_tool({}, {"tool_name": "Bash", "tool_input": {
            "command": '"%s" cli search order' % os.path.join(support.ROOT, "bin", "cg-hook")},
            "tool_response": {"stdout": "  file: " + self.readme}})
        post("search", "  " + common.hp("tickets", "..", "README.md"))
        post("search", text + "\n  " + common.hp("tickets", "ABC-2", "README.md"))
        report = context.report({})
        self.assertEqual((report["retrieval"]["calls"], report["retrieval"]["full"]), (5, 1500))
        self.assertEqual([s["full"] for s in report["recent"]], [None, None, 500, 500, 500])
        self.assertEqual(report["recent"][2]["operation"], "cli_search")

    def test_missing_and_paginated_baselines_are_unknown_and_extra_tokens_reduce_savings(self):
        post("get_day", "# 2026-01-01 — 1h tracked")
        post("get_ticket", "# ABC-1001 — title\n… more: page=2 (of 3)", key=KEY)
        post("get_ticket", "# ABC-1001 — title", key=KEY, page=2)
        post("get_ticket", "# ABC-1001 — title", key=KEY, section="queries")
        before = context.report({})["retrieval"]
        self.assertEqual((before["calls"], before["compared"], before["saved"]), (4, 0, None))
        common.write_text(self.readme, "short")
        budget.hint({}, "session_start", "summary " * 15, [KEY])
        r = context.report({})["retrieval"]
        self.assertEqual((r["calls"], r["full"], r["matched"], r["saved"]), (5, 2, 30, -28))
        self.assertEqual(r["tokens"], before["tokens"] + 30)
        self.assertEqual([row["operation"] for row in r["operations"]][0], "session_start")

    def test_search_offsets_do_not_claim_the_same_full_file_on_each_page(self):
        text = "# Search\n  " + self.readme
        post("search", text + "\n\nMore matches with offset=1.")
        post("search", text, offset=1)
        cmd = '"%s" cli search order' % os.path.join(support.ROOT, "bin", "cg-hook")
        for suffix, notice in (("", "\nContinue with --offset 1."), (" --offset=1", ""), (" --offset 1", "")):
            budget.post_tool({}, {"tool_name": "Bash", "tool_input": {"command": cmd + suffix},
                                  "tool_response": {"stdout": "# Search" + notice + "\n  file: " + self.readme}})
        r = context.report({})["retrieval"]
        self.assertEqual((r["calls"], r["compared"], r["saved"]), (5, 0, None))
        self.assertGreater(r["tokens"], 0)

    def test_cache_failure_does_not_break_capture(self):
        common.write_text(budget.folder(), "not a directory")
        common.write_text(common.wl("cache", "context", KEY + ".md"), "still returned")
        self.assertIn("still returned", self.hook("session-start")["additionalContext"])
        self.hook("post-tool")
        self.assertTrue(list(Path(common.wl("raw")).glob("*/private-session.jsonl")))
        self.assertTrue(context.report({})["partial"])


class Report(test_dashboard.Base):
    def test_existing_ledger_visible_before_the_first_sample(self):
        health = {}
        modelbudget.record(health, self.days["day"], "brief", 70, 10, 0)
        common.write_json(common.wl("health.json"), health)
        with mock.patch.object(context, "_Day", side_effect=AssertionError("no samples yet")):
            result = context.report({}, 30)
        self.assertFalse(result["partial"])
        self.assertEqual(result["models"]["tokens"], 80)
        self.assertIsNone(result["retrieval"]["saved"])

    def test_real_mcp_result_counted_from_post_tool_only(self):
        common.write_text(common.hp("tickets", KEY, "README.md"), "body" * 1000)
        before = test_dashboard.snapshot(self.home)
        reply = mcpserver.call_tool("get_ticket", {"key": KEY})
        self.assertFalse(reply["isError"])
        self.assertEqual(test_dashboard.snapshot(self.home), before)
        post("get_ticket", reply, key=KEY)
        result = context.report({})["retrieval"]
        self.assertEqual(result["tokens"], (len(reply["content"][0]["text"].encode()) + 3) // 4)
        self.assertEqual(result["saved"], 1000 - result["tokens"])

    def test_model_totals_never_add_samples_or_mcp_snapshots(self):
        cfg = common.load_config()
        health = common.read_json(common.wl("health.json"))
        today = self.days["day"]
        with mock.patch.object(modelbudget, "_PENDING", []), mock.patch.object(modelbudget, "_LAST", {}):
            modelbudget.note("extract", *modelbudget.usage_tokens({"usage": {
                "input_tokens": 100, "cache_read_input_tokens": 30, "cache_creation_input_tokens": 5,
                "output_tokens": 12}}), 0.02, cfg)
            modelbudget.drain(health)
            modelbudget.drain(health)
        modelbudget.record(health, today, "mcp", 30, 5, 0.1)
        modelbudget.record(health, self.days["yday"], "extract", 60, 20, 0.2)
        health["model_usage"]["1999-01-01"] = {"calls": 1, "in": 888}
        common.write_json(common.wl("health.json"), health)
        prior = test_dashboard.snapshot(self.home)
        result = context.report(cfg, 1)
        self.assertEqual(result["models"]["tokens"], 182)
        self.assertEqual(result["recent"][0]["tokens"], 147)
        week = context.report(cfg, 7)["models"]
        self.assertEqual((week["calls"], week["input"], week["output"], week["tokens"]), (3, 225, 37, 262))
        self.assertEqual(week["operations"][0], dict(operation="extract", calls=2, input=195, output=32, tokens=227))
        self.assertEqual(test_dashboard.snapshot(self.home), prior)
        self.assertFalse(self.forbidden)

    def test_boundaries_and_pruning_follow_workday(self):
        cfg = {"day_starts_at": "04:00"}
        for start in ("2026-10-01", "2026-10-02", "2026-10-25", "2026-10-31", "2026-11-01"):
            common.append_line(budget.path(start), json.dumps([support.local_iso(start, 11, 30), "get_day", 5, 8]))
        with mock.patch.object(common, "now", return_value=dt.datetime(2026, 11, 1, 3, 55).astimezone()):
            self.assertEqual(context.report(cfg, 1)["to"], "2026-10-31")
            self.assertEqual([context.report(cfg, days)["retrieval"]["calls"] for days in (1, 7, 30)], [1, 2, 3])
        budget.prune("2026-10-31")
        self.assertFalse(os.path.exists(budget.path("2026-10-01")))
        self.assertTrue(os.path.exists(budget.path("2026-10-02")))

    def test_job_labels_require_ledger_agreement_and_never_expose_dynamic_names(self):
        day = self.days["day"]
        h = {}
        for tokens in (5, 10):
            modelbudget.record(h, day, "mcp", tokens, 1, 0)
        common.write_json(common.wl("health.json"), h)
        budget.model_sample(day, "mcp", 5, 1, "jira-card-ABC-1001")
        self.assertEqual(context.report({})["models"]["operations"][0]["operation"], "mcp")
        budget.model_sample(day, "mcp", 10, 1, "database-trace-ABC-1001")
        report = context.report({})
        self.assertEqual([r["operation"] for r in report["models"]["operations"]], ["database-trace", "jira-card"])
        self.assertEqual(report["models"]["tokens"], 17)
        budget.model_sample(day, "mcp", 5, 2, "jira-card-ABC-1002")
        self.assertEqual(context.report({})["models"]["operations"][0]["operation"], "mcp")
        self.assertNotIn("ABC-", support.rd(budget.path(day)))

    def test_append_reads_only_new_samples_and_replacement_starts_over(self):
        path = budget.path(self.days["day"])
        line = json.dumps([common.now_iso(), "search", 10, 99]) + "\n"
        common.write_text(path, line * 100)
        self.assertEqual(context.report({})["retrieval"]["tokens"], 1000)
        common.append_line(path, line)
        with mock.patch.object(context, "_sample", wraps=context._sample) as sample:
            self.assertEqual(context.report({})["retrieval"]["tokens"], 1010)
            self.assertEqual(sample.call_count, 1)
        common.write_text(path, line * 2)
        self.assertEqual(context.report({})["retrieval"]["tokens"], 20)
        with mock.patch.object(context, "MAX_DAY_BYTES", len(line) * 2):
            common.write_text(path, line * 5)
            result = context.report({})
            self.assertEqual(result["retrieval"]["calls"], 2)
            self.assertTrue(result["partial"])

    def test_cache_hit_when_path_and_handle_metadata_differ(self):
        path = budget.path(self.days["day"])
        line = json.dumps([common.now_iso(), "get_day", 10, 30])
        common.append_line(path, line)
        day = context._Day(path)
        actual_fstat = os.fstat

        def handle_stat(fd):
            st = actual_fstat(fd)
            return mock.Mock(st_dev=st.st_dev, st_ino=st.st_ino + 1, st_size=st.st_size,
                             st_mtime_ns=st.st_mtime_ns, st_ctime_ns=st.st_ctime_ns + 1)

        with mock.patch.object(os, "fstat", side_effect=handle_stat):
            first = day.read()
            with mock.patch("builtins.open", side_effect=AssertionError("cache miss")):
                self.assertIs(day.read(), first)
            common.append_line(path, line)
            with mock.patch.object(context, "_sample", wraps=context._sample) as sample:
                self.assertEqual(day.read()[0]["get_day"]["calls"], 2)
                self.assertEqual(sample.call_count, 1)

    def test_in_flight_append_waits_for_a_complete_record(self):
        path = budget.path(self.days["day"])
        line = json.dumps([common.now_iso(), "get_day", 10, 30])
        common.append_line(path, line)
        self.assertEqual(context.report({})["retrieval"]["calls"], 1)
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(line[:17])
            stream.flush()
            reading = context.report({})
            self.assertFalse(reading["partial"])
            self.assertEqual(reading["retrieval"]["calls"], 1)
            stream.write(line[17:] + "\n")
        complete = context.report({})
        self.assertFalse(complete["partial"])
        self.assertEqual(complete["retrieval"]["calls"], 2)
        self.assertEqual(complete["retrieval"]["saved"], 40)

    def test_cached_read_damaged_data_and_bounded_recent_operations(self):
        for i in range(25):
            budget.hint({}, "debug", "more" * (i + 1), [])
        path = budget.path(self.days["day"])
        common.append_line(path, '["not a timestamp","untrusted",22,-4]')
        common.append_line(path, '{broken')
        common.append_line(path, json.dumps([common.now_iso(), "private-name", 12, 10]))
        before = context.report({})
        self.assertTrue(before["partial"])
        self.assertNotIn("private", json.dumps(before))
        self.assertEqual(len(before["recent"]), 20)
        self.assertEqual(before["recent"][0]["tokens"], 25)
        self.assertEqual(before["retrieval"]["calls"], 25)
        with mock.patch("builtins.open", side_effect=AssertionError("reopened unchanged file")):
            self.assertEqual(context.report({}), before)
        budget.hint({}, "debug", "one more call", [])
        self.assertEqual(context.report({})["retrieval"]["calls"], 26)
