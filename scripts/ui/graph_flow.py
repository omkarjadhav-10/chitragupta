"""Opt-in end-to-end test. The server and the one Companion mutation use a new temporary home."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from chitragupta import common, store, workflowstore
from chitragupta.dashboard import server
from tests.test_graph_views import A, ViewBase, fx


class GraphFlow(ViewBase):
    def test_review_and_confirm(self):
        self.second(failed=True)
        tk = self.tk(A)
        tk["tests"]["t2"]["command"] = "python -m unittest tests.test_AC2"
        common.write_json(store.ticket_path(A), tk)
        self.rec = self.map(self.rec, evidence="commit:" + fx.sha(1), criteria=["ac1"])
        self.sync()
        srv, _ = server.start_in_thread(0)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        shots = os.environ.get("CG_GRAPH_SHOTS", "")
        subprocess.run(["node", str(HERE / "graph-flow.js"), "http://127.0.0.1:%d/" % srv.port, shots],
                       cwd=HERE, check=True, timeout=150)
        rec = workflowstore.load(self.rec["id"])
        self.assertEqual(rec["revision"], self.rec["revision"] + 1)
        self.assertEqual(rec["evidence"][-1]["criteria"], ["ac2"])
        self.sync()
        self.assertNotEqual(self.read()["counts"]["verification"].get("Verified within recorded scope"), 2)


if __name__ == "__main__":
    unittest.main()
