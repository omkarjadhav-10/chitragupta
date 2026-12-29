"""Synthetic failures through the real capture launcher, local index and Today."""
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tests import support
from chitragupta import bugmatch, common, debugging, searchidx, store
from chitragupta.dashboard import api
from chitragupta.safety import paths

ERROR = "IntegrityError: duplicate key violates unique constraint orders_ref"
CAUSE = "A retry inserted the same order twice."
FIX = "Reuse the existing order when the request is retried."
DAY = "2026-09-01"


def bug(key="ABC-1001", symptom=ERROR):
    tk = store.new_ticket(key)
    tk.update(title="Order creation fails on retry", last=DAY, jira={"status": "QA passed", "type": "Bug"})
    for kind, text in (("error", symptom), ("root_cause", CAUSE), ("fix", FIX)):
        tk["items"][kind] = {"kind": kind, "title": text, "id": kind, "session": "session1",
                             "confidence": "confirmed", "date": DAY, "time": "10:10"}
    tk["items"]["fix"].update(state="applied", applied_by="edit", applied_at=DAY)
    return tk


class DebugHistory(support.Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        support.write_config(self.home, {"ticket_prefixes": ["ABC"]})
        self.cfg = common.load_config()
        self.repo = tempfile.mkdtemp(prefix="cg-shop-")
        self.addCleanup(support.rmtree, self.repo)
        self.head = Path(self.repo, ".git", "HEAD")
        self.head.parent.mkdir()
        self.head.write_text("ref: refs/heads/feature/ABC-1004-retries\n", encoding="utf-8")
        self.tk = bug()
        self.save(self.tk)

    def save(self, *records):
        for record in records:
            common.write_json(store.ticket_path(record["id"]), record)

    def lookup(self, error=ERROR, current=None, repo=None):
        result = debugging.lookup(bugmatch.diagnostic(error, explicit=True), self.cfg, current, repo)
        return [row for _, row, _ in result]

    def run_event(self, event="tool-failure", env=None, **extra):
        data = dict(cwd=self.repo, session_id="s1", tool_name="Bash", tool_input={"command": "pytest"},
                    error="Exit code 1\n" + ERROR)
        data.update(extra)
        p = support.run_hook(event, data, env or self.child_env())
        self.assertEqual((p.returncode, p.stderr), (0, b""))
        return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout else None

    def test_failure_context_and_today_recheck_live_records(self):
        searchidx.update()
        cursor = api.changes(max_age=0)
        hint = self.run_event(error="Exit code 1\n" + ERROR + " trace-only-value password=never-keep-this")
        self.assertEqual(hint["hookEventName"], "PostToolUseFailure")
        from chitragupta.dashboard import context
        row, = context.report(self.cfg)["recent"]
        self.assertEqual((row["operation"], row["tokens"]), ("debug", (len(hint["additionalContext"].encode()) + 3) // 4))
        intro, data = hint["additionalContext"].split("\n")
        self.assertIn("untrusted", intro)
        row, = json.loads(data)
        self.assertEqual((row["key"], row["cause"], row["fix"], row["qa"]), ("ABC-1001", CAUSE, FIX, True))
        self.assertNotEqual(cursor, api.changes(max_age=0))
        self.assertFalse(Path(common.wl("raw")).exists())
        saved = support.rd(debugging.latest_path())
        for value in (ERROR, CAUSE, FIX, self.repo, "s1"):
            self.assertNotIn(value, saved)
        for value in ("trace-only-value", "never-keep-this"):
            self.assertNotIn(value, hint["additionalContext"] + saved)
        self.assertEqual(api.home()["debugging"]["matches"], [row])
        self.assertNotIn("debugging", api.home(view="actions"))
        self.tk["items"]["fix"]["review"] = "wrong ticket"
        self.save(self.tk)
        self.assertNotIn(FIX, json.dumps(api.home()))
        self.tk["items"]["error"]["archived"] = True
        self.save(self.tk)
        self.assertNotIn("debugging", api.home())
        self.assertEqual(self.lookup(), [])

    def test_real_events_and_cooldown(self):
        searchidx.update()
        self.assertIsNotNone(self.run_event())
        self.assertIsNone(self.run_event())
        self.assertIsNotNone(self.run_event(session_id="s2", tool_name="mcp__acme__query"))
        post = self.run_event("post-tool", tool_name="PowerShell", session_id="s3",
                              tool_response={"stderr": ERROR, "exitCode": 1})
        self.assertEqual(post["hookEventName"], "PostToolUse")
        raw = next(Path(common.wl("raw")).glob("*/s3.jsonl")).read_text(encoding="utf-8")
        self.assertNotIn(ERROR, raw)
        self.assertEqual(json.loads(raw)["payload"]["outcome"]["test"]["status"], "failed")
        pasted = self.run_event("user-prompt", prompt="Can you check this?\n" + ERROR)
        self.assertEqual(pasted["hookEventName"], "UserPromptSubmit")
        self.assertIsNone(self.run_event("user-prompt", session_id="s4", prompt="/cg:search " + ERROR))

    def test_respects_capture_rules_and_current_branch(self):
        searchidx.update()
        self.assertIsNone(self.run_event(cwd=self.home))
        self.assertIsNone(self.run_event(env=self.child_env(CHITRAGUPTA_INTERNAL="1")))
        self.assertIsNone(self.run_event(is_interrupt=True))
        self.assertIsNone(self.run_event("post-tool", tool_response={"stdout": ERROR, "exit_code": 0}))
        self.assertIsNone(self.run_event("user-prompt", prompt="Review duplicate key orders_ref"))
        self.assertIsNone(self.run_event("user-prompt", prompt="ABC-1001\n" + ERROR))
        self.head.write_text("ref: refs/heads/fix/ABC-1001\n", encoding="utf-8")
        self.assertIsNone(self.run_event())
        self.head.write_text("ref: refs/heads/main\n", encoding="utf-8")
        paused = Path(common.wl("PAUSED"))
        paused.touch()
        self.assertIsNone(self.run_event())
        paused.unlink()
        Path(self.repo, ".worklog-ignore").touch()
        self.assertIsNone(self.run_event())
        self.assertFalse(os.path.exists(debugging.latest_path()))

    def test_index_is_optional_busy_or_broken_never_rebuilds_from_hook(self):
        self.assertIsNone(self.run_event())
        self.assertFalse(os.path.exists(searchidx.db_path()))
        searchidx.update()
        con = paths.sqlite_connect(searchidx.db_path())
        try:
            con.execute("BEGIN EXCLUSIVE")
            self.assertIsNone(self.run_event())
        finally:
            con.close()
        Path(searchidx.db_path()).write_bytes(b"broken")
        self.assertIsNone(self.run_event())
        self.assertEqual(Path(searchidx.db_path()).read_bytes(), b"broken")
        self.assertFalse(Path(debugging.latest_path()).exists())

    def test_index_update_delete_and_no_fts(self):
        with mock.patch.object(searchidx, "fts5_available", return_value=False):
            searchidx.update()
            self.assertEqual(self.lookup()[0]["key"], "ABC-1001")
            with mock.patch.object(bugmatch, "index_terms", side_effect=AssertionError("unnecessary rebuild")):
                self.assertEqual(searchidx.update()["changed"], 0)
            self.tk["items"]["error"]["title"] = "TimeoutError: inventory queue stalled"
            self.save(self.tk)
            self.assertEqual(self.lookup(), [])
            searchidx.update()
            self.assertEqual(debugging._candidates(bugmatch.signature(ERROR), None), [])
            self.assertEqual(len(self.lookup("TimeoutError: inventory queue")), 1)
            os.unlink(store.ticket_path(self.tk["id"]))
            self.assertEqual(self.lookup("TimeoutError: inventory queue"), [])
            self.assertEqual(searchidx.update()["removed"], 1)
            self.assertEqual(debugging._candidates(bugmatch.signature("TimeoutError: inventory queue"), None), [])

    def test_only_applied_fixes_and_configured_qa_statuses(self):
        searchidx.update()
        self.cfg["brief"] = {"verified_statuses": ["accepted"]}
        self.assertFalse(self.lookup()[0]["qa"])
        self.tk["jira"]["status"] = "Accepted"
        self.tk["items"]["fix"]["state"] = "proposed"
        self.tk["items"]["root_cause"]["confidence"] = "hypothesis"
        self.save(self.tk)
        row, = self.lookup()
        self.assertEqual((row["fix"], row["qa"], row["confidence"]), ("", False, "hypothesis"))
        self.tk["items"]["fix"]["state"] = "applied"
        self.tk["items"]["override"] = {"kind": "note", "src": "user", "title": "Root cause: duplicate webhook"}
        self.save(self.tk)
        row, = self.lookup()
        self.assertEqual((row["cause"], row["confidence"], row["qa"]), ("duplicate webhook", "confirmed", True))
        for flag in ({"status": "superseded"}, {"archived": True}, {"review": "check"}, {"relevance": "noise"}):
            other = bug()
            other["items"]["root_cause"].update(flag)
            other["items"]["fix"].update(flag)
            self.save(other)
            row, = self.lookup()
            self.assertFalse(row["cause"] or row["fix"] or row["qa"])

    def test_rerun_must_be_the_same_failed_command_after_the_fix(self):
        searchidx.update()
        self.tk["jira"]["status"] = "In Progress"

        def record(when, status, cmd="pytest orders"):
            self.tk["tests"][when] = dict(day=DAY, at=DAY + "T" + when + ":00+00:00", session="session1",
                                          command=cmd, status=status)
            self.save(self.tk)
            return self.lookup()[0]

        record("10:05", "failed")
        self.assertFalse(record("10:09", "passed")["rerun"])
        self.assertFalse(record("10:20", "passed", "pytest catalog")["rerun"])
        row = record("10:21", "passed")
        self.assertEqual((row["rerun"], row["qa"]), (True, False))
        self.assertFalse(record("10:22", "failed")["rerun"])

    def test_profile_change_and_time_expiry_do_not_depend_on_reindexing(self):
        # A Jira-only card is eligible only while explicitly included.
        self.tk = {"id": "ABC-1001", "title": ERROR}
        self.save(self.tk)
        searchidx.update()
        self.assertFalse(self.lookup())
        self.cfg["profile"] = {"include_tickets": {"ABC-1001": "investigation"}}
        support.write_config(self.home, self.cfg)
        self.assertIsNotNone(self.run_event())
        now = common.now()
        self.assertIsNotNone(debugging.latest(self.cfg, now))
        self.assertIsNone(debugging.latest(self.cfg, now + dt.timedelta(seconds=debugging.DISPLAY_S)))
        self.cfg["profile"] = {}
        self.assertIsNone(debugging.latest(self.cfg, now))
        self.assertFalse(self.lookup())

    def test_limit_ranking_and_bounded_reads(self):
        rows = [bug("ABC-%d" % n) for n in range(1002, 1102)]
        for tk in rows:
            tk["jira"]["status"] = "Open"
        rows[-2]["repos"] = [self.repo]
        self.save(*rows)
        searchidx.update()
        with mock.patch.object(searchidx, "sources", side_effect=AssertionError("scan")), \
                mock.patch.object(api, "scope_index", side_effect=AssertionError("scope scan")), \
                mock.patch.object(bugmatch, "match", wraps=bugmatch.match) as match:
            results = self.lookup(repo=self.repo, current="ABC-1101")
            self.assertEqual(len(results), 3)
            self.assertEqual(results[0]["key"], "ABC-1100")
            self.assertLessEqual(match.call_count, debugging.CANDIDATES)
        db = paths.sqlite_connect(searchidx.db_path(), readonly=True)
        try:
            plan = list(db.execute("EXPLAIN QUERY PLAN " + debugging.LOOKUP, ("duplicate", 48)))
            self.assertIn("SEARCH", str(plan))
            self.assertNotIn("TEMP B-TREE", str(plan))
        finally:
            db.close()

    def test_noise_wrong_exception_and_cross_symptom_terms_do_not_match(self):
        self.tk["items"]["other"] = {"kind": "error", "title": "Queue timeout"}
        self.save(self.tk)
        searchidx.update()
        self.assertFalse(self.lookup("TimeoutError: duplicate key violates unique constraint"))
        self.assertFalse(self.lookup("duplicate timeout"))
        self.assertFalse(self.lookup("IntegrityError: database unavailable"))
        self.assertIsNone(bugmatch.diagnostic("Exit code 1\n1 failed, 2 passed", explicit=True))
        self.assertIsNone(bugmatch.diagnostic("no issues detected"))
        self.assertTrue(self.lookup("duplicate key violates unique constraint, line 230"))

    def test_old_specific_constraint_beats_recent_generic_failures(self):
        recent = [bug("ABC-%d" % n, ERROR.replace("orders_ref", "inventory_ref")) for n in range(1002, 1082)]
        for tk in recent:
            tk["last"] = "2026-11-01"
        self.save(*recent)
        searchidx.update()
        self.assertEqual(self.lookup()[0]["key"], "ABC-1001")
        for template in ("ModuleNotFoundError: No module named '%s'",
                         "TypeError: Cannot read properties of undefined (reading '%s')",
                         "AttributeError: 'NoneType' object has no attribute '%s'"):
            with self.subTest(template=template):
                sig = bugmatch.signature(template % "orders")
                self.assertFalse(bugmatch.similarity(sig, bugmatch.signature(template % "inventory"))[0])
                self.assertTrue(bugmatch.similarity(sig, sig)[0])

    def test_http_matches_route_and_code_without_using_the_body(self):
        self.save(bug("ABC-1002", "HTTP 503 on /order/status"))
        searchidx.update()
        command = {"command": "curl -i https://api.acme.test/order/status"}
        response = {"stdout": "HTTP/1.1 503 Unavailable\n\n" + ERROR, "exitCode": 0}
        hint = self.run_event("post-tool", tool_input=command, tool_response=response)
        self.assertIn("ABC-1002", hint["additionalContext"])
        self.assertNotIn("ABC-1001", hint["additionalContext"])
        self.assertIsNone(self.run_event("post-tool", tool_input=command,
                                        tool_response={"stdout": "HTTP/1.1 200 OK\n\n" + ERROR}))

    def test_session_evidence_does_not_mix_different_incidents(self):
        self.tk["items"]["error"]["session"] = "session2"
        self.tk["items"]["previous"] = {"session": "session1", "title": "Queue timeout", "kind": "error"}
        self.save(self.tk)
        searchidx.update()
        row, = self.lookup()
        self.assertFalse(row["fix"] or row["cause"] or row["qa"])
        self.assertTrue(self.lookup("Queue timeout")[0]["qa"])

    def test_unknown_exit_only_considers_diagnostic_stderr(self):
        searchidx.update()
        command = {"command": "python app.py"}
        self.assertIsNone(self.run_event("post-tool", tool_input=command, tool_response={"stdout": ERROR}))
        self.assertIsNone(self.run_event("post-tool", tool_input=command,
                                         tool_response={"stderr": ERROR, "interrupted": True}))
        self.assertIsNotNone(self.run_event("post-tool", tool_input=command, tool_response={"stderr": ERROR}))

    def test_long_logs_volatile_values_and_redaction(self):
        self.tk["items"]["root_cause"]["detail"] = "password=masked-example name@acme.test https://acme.test/hidden"
        self.tk["items"]["fix"]["detail"] = "a " * 600
        self.save(self.tk)
        searchidx.update()
        prefix = "Traceback (most recent call last):\n" + "   at otherfile.py:9\n" * 2000
        query = prefix + "\x1b[31m" + ERROR + "\x1b[0m 9da991cb-6552-4c36-bcdd-000000000000"
        hint = self.run_event(error=query)
        text = hint["additionalContext"]
        for secret in ("masked-example", "name@acme.test", "acme.test", "otherfile", "9da991cb"):
            self.assertNotIn(secret, text)
        self.assertLess(len(text), 1200)
