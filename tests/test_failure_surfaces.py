"""Background failures reach a surface: a failed tick step, an MCP job error, a Slack send warning and the last MCP skip
show on /cg:doctor, the Health page and the health warnings that get_alerts and SessionStart read."""
import types
import unittest
from unittest import mock

from tests import support
from chitragupta import agent, doctor
from chitragupta.dashboard import api


class FailureSurfaces(support.Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        self.addCleanup(self.restore)

    def fake(self):
        a = types.SimpleNamespace(health={}, steps={})
        a._timed = lambda name, fn, *x, **k: fn(*x, **k)
        a._guarded = lambda *x, **k: agent.Agent._guarded(a, *x, **k)
        return a

    def test_a_failed_step_is_kept_until_it_next_succeeds(self):
        a = self.fake()

        def boom():
            raise ValueError("broken record")
        self.assertIsNone(a._guarded("dbingest", "db ingest", boom))
        e = a.health["step_errors"]["dbingest"]
        self.assertEqual((e["label"], e["error"]), ("db ingest", "ValueError: broken record"))
        row = doctor.errors_row(a.health)
        self.assertFalse(row["ok"] if isinstance(row, dict) else row[1])
        self.assertIn("db ingest step: ValueError: broken record", str(row))
        self.assertEqual(a._guarded("dbingest", "db ingest", lambda: 3), 3)
        self.assertEqual(a.health["step_errors"], {})

    def test_graph_sync_errors_count_as_a_step_failure(self):
        with mock.patch("chitragupta.graphstore.tick", return_value={"errors": ["ABC-1001"]}):
            with self.assertRaisesRegex(RuntimeError, "ABC-1001"):
                agent._graph_tick({}, set())
        with mock.patch("chitragupta.graphstore.tick", return_value={"errors": []}):
            self.assertEqual(agent._graph_tick({}, set()), {"errors": []})

    def test_doctor_names_job_errors_and_a_failing_send(self):
        h = {"mcp": {"job_errors": {"schema-cards": {"error": "server down", "at": "2026-12-01T10:00:00+00:00"}}},
             "send_warning": "2026-12-01: Slack send failed 3 times"}
        text = str(doctor.errors_row(h))
        self.assertIn("schema-cards job: server down", text)
        self.assertIn("Slack send failed 3 times", text)

    def test_last_skip_is_the_newest_reason_as_text(self):
        m = {"skip": {"jira": "2026-12-01T09:00:00+00:00", "database": "2026-12-01T11:00:00+00:00"},
             "last_skip_reason": {"jira": "budget", "database": "server offline"}}
        self.assertEqual(api._last_skip(m), "database: server offline")
        self.assertEqual(api._last_skip({"last_skip_reason": "older text"}), "older text")
        self.assertEqual(api._last_skip({}), "")


if __name__ == "__main__":
    unittest.main()
