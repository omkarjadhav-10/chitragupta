"""Measure indexed error lookups on disposable synthetic ticket histories."""
import argparse
import json
import math
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time


def benchmark(size, runs):
    with tempfile.TemporaryDirectory(prefix="cg-debug-") as root:
        home = Path(root) / "home"
        os.environ.update(CHITRAGUPTA_HOME=str(home), CHITRAGUPTA_USER_DIR=str(Path(root) / "user"),
                          CHITRAGUPTA_CLAUDE_DIR=str(Path(root) / "claude"), CHITRAGUPTA_NO_TASK="1")
        from tests import support
        from chitragupta import bugmatch, common, debugging, searchidx

        support.write_config(home, {"ticket_prefixes": ["ABC"]})
        cfg = common.load_config()
        folder = home / "data" / "tickets"
        folder.mkdir(parents=True)
        for i in range(size):
            key = "ABC-%d" % (1001 + i)
            # An older, specific failure amidst a large bucket of the same common exception.
            text = "IntegrityError: order retry violates order_reference" if not i else "IntegrityError: catalog import conflict"
            items = {"e": {"kind": "error", "title": text}, "c": {"kind": "root_cause", "title": "Repeated insert"},
                     "f": {"kind": "fix", "title": "Reuse existing record", "state": "applied"}}
            row = {"id": key, "last": "2026-01-%02d" % (1 + i % 28), "items": items, "jira": {"status": "QA passed"}}
            (folder / (key + ".json")).write_text(json.dumps(row), encoding="utf-8")
        build = searchidx.update()
        if build["failed"]:
            raise RuntimeError("index build failed")
        for name, message, expected in (("distinct", "IntegrityError: order_reference on order retry", 1),
                                        ("common", "IntegrityError: catalog import conflict", 3),
                                        ("miss", "TimeoutError: pricing queue stalled", 0)):
            times = []
            for _ in range(runs + 1):
                start = time.perf_counter()
                rows = debugging.lookup(bugmatch.diagnostic(message), cfg)
                times.append((time.perf_counter() - start) * 1000)
                if len(rows) != expected or (name == "distinct" and rows[0][1]["key"] != "ABC-1001"):
                    raise RuntimeError("unexpected %s result" % name)
            warm = sorted(times[1:])
            print("%7d  %-9s %9d %9.2f %9.2f %9.2f" %
                  (size, name, build["ms"], times[0], statistics.median(warm), warm[math.ceil(.95 * runs) - 1]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=100)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    for variable in list(os.environ):
        if variable.startswith(("CHITRAGUPTA_", "WORKLOG_")):
            del os.environ[variable]
    print("tickets  lookup     build ms  first ms    p50 ms    p95 ms")
    for count in (1000, 10000):
        benchmark(count, args.runs)
