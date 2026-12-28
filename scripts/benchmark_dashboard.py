"""Measure the ticket endpoints over loopback on a disposable synthetic home."""
import argparse
import http.client
import json
import math
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def seed(home, size):
    from tests.support import write_config
    write_config(home, {"git_author_emails": ["developer@acme.test"], "ticket_prefixes": ["ABC"]})
    folder = home / "data" / "tickets"
    folder.mkdir(parents=True)
    for i in range(size):
        key = "ABC-%d" % (1001 + i)
        day = "2026-01-%02d" % (1 + i % 28)
        row = {"id": key, "title": "Order %d" % i, "title_source": "jira", "first": day, "last": day,
               "repos": ["shop-api" if i % 2 else "shop-ui"], "status": "Done" if i % 3 == 0 else "In Progress",
               "timeline": {day: {"minutes": 1 + i % 120}}, "tldr": "Check checkout totals and discounts.",
               "items": {"i1": {"kind": "finding", "detail": "Synthetic order evidence. " * 12}},
               "branches": ["feature/" + key], "release": {"reminders": [{"text": "Check release status"}]}}
        (folder / (key + ".json")).write_text(json.dumps(row), encoding="utf-8")


def measure(port, path, expected, runs):
    times = []
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    try:
        for _ in range(runs + 1):
            start = time.perf_counter()
            conn.request("GET", path, headers={"Accept-Encoding": "identity"})
            response = conn.getresponse()
            body = response.read()
            times.append(1000 * (time.perf_counter() - start))
            if response.status != 200 or len(json.loads(body)["tickets"]) != expected:
                raise RuntimeError("unexpected response from %s: %s" % (path, body[:160]))
    finally:
        conn.close()
    warm = sorted(times[1:])
    return times[0], statistics.median(warm), warm[math.ceil(.95 * runs) - 1], len(body)


def benchmark(size, runs):
    with tempfile.TemporaryDirectory(prefix="cg-benchmark-") as root:
        home = Path(root) / "home"
        os.environ.update(CHITRAGUPTA_HOME=str(home), CHITRAGUPTA_USER_DIR=str(Path(root) / "user"),
                          CHITRAGUPTA_CLAUDE_DIR=str(Path(root) / "claude"), CHITRAGUPTA_NO_TASK="1",
                          CHITRAGUPTA_NO_MAINTENANCE="1", CHITRAGUPTA_DASHBOARD="0")
        seed(home, size)
        from chitragupta.dashboard import server
        srv, thread = server.start_in_thread(0)
        try:
            for name, suffix, expected in (
                    ("quick find", "?view=palette", 5),
                    ("key search", "?view=palette&q=ABC-1999", 1),
                    ("first page", "?view=list&page_size=50", 50),
                    ("filtered", "?view=list&repo=shop-api&phase=done&sort=minutes:desc&page=2", 50),
                    ("full list", "", size)):
                stats = measure(srv.port, "/api/tickets" + suffix, expected, runs)
                print("%7d  %-12s %10.2f %10.2f %10.2f %10d" % (size, name, *stats), flush=True)
        finally:
            srv.shutdown()
            thread.join()
            srv.remove_token()
            srv.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=20, help="warm samples per endpoint")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    sys.path.insert(0, str(ROOT))
    for name in list(os.environ):
        if name.startswith(("CHITRAGUPTA_", "WORKLOG_")):
            del os.environ[name]
    print("tickets  request        first ms     p50 ms     p95 ms      bytes")
    for count in (1000, 10000):
        benchmark(count, args.runs)
