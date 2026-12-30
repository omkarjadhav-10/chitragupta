"""Time and size the local engineering insights index against synthetic ticket histories."""
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def benchmark(count):
    with tempfile.TemporaryDirectory(prefix="cg-insights-") as root:
        home = Path(root) / "home"
        os.environ.update(CHITRAGUPTA_HOME=str(home), CHITRAGUPTA_USER_DIR=str(Path(root) / "user"),
                          CHITRAGUPTA_CLAUDE_DIR=str(Path(root) / "claude"), CHITRAGUPTA_NO_TASK="1")
        from tests import support
        from chitragupta import common
        from chitragupta.dashboard import insights

        support.write_config(home, {"ticket_prefixes": ["ABC"]})
        cfg = common.load_config()
        day = common.workday(common.now(), cfg)
        folder = home / "data" / "tickets"
        folder.mkdir(parents=True)
        for i in range(count):
            key = "ABC-%d" % (1001 + i)
            row = {"id": key, "last": day, "repos": ["shop"], "items": {
                "e": {"kind": "error", "title": "TimeoutError on payment retry", "date": day},
                "q": {"kind": "question", "title": "How is the refund total calculated?", "date": day}},
                "files": {"checkout/service.py": {"changed": True, "last": day},
                          "cases/case_%d.py" % i: {"changed": True, "last": day}},
                "queries": {"q": {"sent": True, "text": "select state from shop.orders where id=%d" % i,
                                  "purpose": "Look up order state", "date": day}}}
            (folder / (key + ".json")).write_text(json.dumps(row), encoding="utf-8")

        times = []
        for _ in range(11):
            start = time.perf_counter()
            report = insights.report(cfg)
            times.append((time.perf_counter() - start) * 1000)
            if report["partial"] or any(report[k]["rows"][0]["count"] != count for k in insights._KINDS):
                raise RuntimeError("incorrect result")
        db = insights._index.db
        size = db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
        payload = len(json.dumps(report, separators=(",", ":")).encode())
        print("%7d %10.1f %10.1f %11.2f %12d" %
              (count, times[0], statistics.median(times[1:]), size / 1024**2, payload))


if __name__ == "__main__":
    for variable in list(os.environ):
        if variable.startswith(("CHITRAGUPTA_", "WORKLOG_")):
            del os.environ[variable]
    print("tickets   first ms    warm ms   index MiB   JSON bytes")
    for size in (1000, 10000):
        benchmark(size)
