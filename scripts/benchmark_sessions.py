"""Offline, reproducible pipeline probes. Run the same script on both working copies."""
import argparse
import datetime as dt
import json
import math
import os
from pathlib import Path
import statistics
import sys
import time
import tracemalloc
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_attribution import AttrCase, at, D
from tests.support import run_hook
from chitragupta import agent, common, extract, mcpserver, pbc, render, searchidx
from chitragupta.dashboard import api

COUNTS = [0, 0]


def audit(event, args):
    if event == "open":
        COUNTS[bool(args[2] & (os.O_WRONLY | os.O_RDWR))] += 1


def run(label, fn, n=1):
    timings = []
    start = time.process_time()
    reads, writes = COUNTS
    for _ in range(n):
        t = time.perf_counter()
        value = fn()
        timings.append((time.perf_counter() - t) * 1000)
    print(label, "median/p95_ms", round(statistics.median(timings), 3),
          round(sorted(timings)[math.ceil(n * .95) - 1], 3), "cpu_s", round(time.process_time() - start, 3),
          "read/write_opens", COUNTS[0] - reads, COUNTS[1] - writes, flush=True)
    return value


def row(sid, i, k=1001):
    r = {"session_id": sid, "source": "hook", "ts": (at(10, 0) + dt.timedelta(seconds=i)).isoformat(),
         "branch": "main", "event": "post-tool", "payload": {"tool": "Read", "input": {"file_path": "shop.py"}}}
    if i % 50 == 0:
        r.update(event="user-prompt", payload={"prompt": "Check ABC-%d" % k})
    return r


def seed(n, count, tickets):
    for j in range(n):
        sid = "sample%d" % j
        path = agent.raw_path(agent.raw_key(D, sid))
        common.write_text(path, "".join(json.dumps(row(sid, i, 1001 + (2*j + i//50) % tickets)) + "\n"
                                       for i in range(count)))
    return sid, path


def scale(n, count, tickets):
    a = agent.Agent()
    sid, path = seed(n, count, tickets)
    run("cold ingest", a.ingest)
    a.checkpoint()
    run("idle ingest", a.ingest, 3)
    run("time", lambda: a.recompute_minutes(D))
    f = a.state["sessions"][sid]["files"][agent.raw_key(D, sid)]
    common.append_line(path, json.dumps(row(sid, count + 1)))
    orig = json.loads
    parsed = [0]

    def loads(*args, **kw):
        obj = orig(*args, **kw)
        if isinstance(obj, dict) and "event" in obj:
            parsed[0] += 1
        return obj

    def delta():
        return a._read_turns(path, f["read"])[0]

    with mock.patch.object(json, "loads", loads):
        tracemalloc.start()
        assert len(delta()) == 1
        print("parsed", parsed[0], "peak_bytes", tracemalloc.get_traced_memory()[1])
        tracemalloc.stop()
    run("delta", delta, 10)
    run("append ingest", a.ingest)
    root = Path(common.home())
    files = [p for p in root.rglob("*") if p.is_file()]
    print("home/sqlite_bytes", sum(p.stat().st_size for p in files),
          sum(p.stat().st_size for p in files if ".sqlite" in p.name))
    if n == 1:
        events = a.day_events(D)
        chunks = extract.build_digests(events, {"day": D, "session": sid}, ["ABC-1001"], {})
        print("input_chars/chunks", sum(map(len, chunks)), len(chunks))


def snapshot(case, evidence=False):
    a = agent.Agent()
    sid, path = seed(1, 100, 2)
    result = {"items": [{"ticket": "ABC-1001", "kind": "finding", "title": "Check checkout",
                         "detail": "Observed", "line": 1, "time": "10:00"}]}
    if evidence:
        from tests.test_upgrade01 import DbFlowTests
        import copy
        result.update(copy.deepcopy(DbFlowTests.FLOW))
        for records in result.values():
            for item in records:
                item["ticket"] = "ABC-1001"
        query = result["queries"][0]["text"]
        result.update(files=[{"ticket": "ABC-1001", "path": "shop.py", "line": 2, "changed": True}],
                      apis=[{"ticket": "ABC-1001", "method": "GET", "path": "/orders", "line": 4}])
        rows = [row(sid, i, 1001 + i//50) for i in range(100)]
        rows[1]["payload"] = {"tool": "Edit", "input": {"file_path": "shop.py"}}
        rows[2]["payload"] = {"tool": "mcp__db__run_query", "input": {"arguments": json.dumps({"sql": query})}}
        rows[3]["payload"] = {"tool": "Bash", "input": {"command": "curl https://acme.test/orders"},
                              "outcome": {"http": {"statuses": [200]}}}
        rows[4]["payload"] = {"tool": "Write", "input": {"file_path": str(Path(case.work, "notes.md"))}}
        common.write_text(path, "".join(json.dumps(r) + "\n" for r in rows))
    a.ingest()
    with mock.patch.object(extract, "call_claude", return_value=(result, 0.0)):
        assert a.extract_session(sid, a.state["sessions"][sid])
    a.checkpoint()
    render.render_all(a.store, a.cfg, a.health, everything=True)
    key = "ABC-1001"
    out = {"raw": Path(path).read_text(), "day": a.store.day(D), "ticket": a.store.ticket(key),
           "day_md": render.render_day(a.store, D, a.cfg, {}), "ticket_md": render.render_ticket(a.store, key),
           "context": render.render_context(a.store, key), "dashboard": api.day(D, a.cfg, preview=False),
           "worklog": api.worklog_preview(D, a.cfg), "time": api.time_breakdown(D, a.cfg),
           "mcp": mcpserver.tool_get_day({"date": D}, a.cfg), "release": api.releases(D[:7], a.cfg),
           "progress": api.progress("day", D, cfg=a.cfg), "pbc": pbc.report(a.cfg, start=D, end=D),
           "search": searchidx.search("checkout")}
    if evidence:
        out.update(ticket_view=api.ticket(key, include_sections=api.TICKET_LAZY_SECTIONS),
                   ticket_summary=api.ticket_summary(key, a.store.ticket(key)),
                   artifact_queue=list(a.state.get("artifact_queue", {}).values()),
                   mcp_ticket=mcpserver.tool_get_ticket({"key": key}, a.cfg),
                   mcp_timesheet=mcpserver.tool_get_timesheet({"period": "day", "from": D, "to": D}, a.cfg),
                   branch=mcpserver.tool_get_branch_status({"key": key}, a.cfg))
        assert out["ticket"]["queries"] and out["ticket"]["files"] and out["ticket"]["api_calls"]
        assert out["artifact_queue"]
    out["raw"] = out["raw"].replace(json.dumps(case.work)[1:-1], "<work>")
    for k, v in sorted(out.items()):
        text = json.dumps(v, sort_keys=True, default=str)
        for folder, label in ((common.home(), "<home>"), (case.work, "<work>")):
            text = text.replace(json.dumps(folder)[1:-1], label)
        print(k, text)


def compare_hooks(case, original):
    """Alternate two trusted local checkouts on the same synthetic home and machine."""
    from tests import support
    paths = {"before": Path(original).resolve() / "hooks" / "run.py", "after": Path(support.RUN_PY)}
    assert all(p.is_file() for p in paths.values())
    repo = case.repo("shop", "main")
    env = case.child_env()
    for event in ("session-start", "user-prompt"):
        samples = {key: [] for key in paths}
        for i in range(20):
            for label in list(paths)[::1 if i % 2 else -1]:
                item = {"cwd": repo, "session_id": label, "prompt": "Check ABC-1001"}
                with mock.patch.object(support, "RUN_PY", str(paths[label])):
                    begin = time.perf_counter()
                    result = support.run_hook(event, item, env)
                    samples[label].append((time.perf_counter() - begin) * 1000)
                    assert result.returncode == 0
        for label, values in samples.items():
            print(event, label, "median/p95_ms", round(statistics.median(values), 3),
                  round(sorted(values)[18], 3), flush=True)


def small(case):
    repo = case.repo("shop", "main")
    a = agent.Agent()
    for kind in ("session-start", "user-prompt"):
        def launch():
            result = run_hook(kind, {"cwd": repo, "session_id": "demo", "prompt": "Check ABC-1001"}, case.child_env())
            assert result.returncode == 0
        run(kind, launch, 10)
    a.state["transcripts_baselined"] = True
    path = Path(case.claude_dir, "projects", "proj", "demo.jsonl")
    path.parent.mkdir(parents=True)
    path.write_text("".join(json.dumps({"uuid": str(i), "type": "user", "cwd": repo, "timestamp": common.now_iso(),
                                       "message": {"content": "missing %s" % i}}) + "\n" for i in range(100)))
    os.utime(path, (time.time() - 600,) * 2)
    run("reconciliation", lambda: a.safety_net(False))
    a.safety_net(False)
    a.ingest()
    rows = a.day_events(common.workday(common.now(), a.cfg))
    recovered = [r["payload"]["prompt"] for r in rows if r.get("source") == "transcript"]
    print("recovered/100, duplicates", len(set(recovered)), len(recovered)-len(set(recovered)))
    a.checkpoint()
    run("search rebuild", searchidx.rebuild)
    run("dashboard", lambda: api.today(a.cfg, preview=False), 10)
    run("search", lambda: searchidx.search("checkout"), 10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", action="store_true")
    parser.add_argument("--evidence", action="store_true", help="Include DB flow, HTTP, edit and artifact inputs")
    parser.add_argument("--stress", action="store_true")
    parser.add_argument("--compare-hooks", metavar="BASELINE", help="Run hooks from a trusted local baseline too")
    args = parser.parse_args()
    args.snapshot = args.snapshot or args.evidence
    sys.addaudithook(audit)
    sizes = [(1, 10000, 1), (10, 100, 20), (100, 100, 200), (1000, 100, 1000)]
    if args.stress:
        sizes.append((1000, 1000, 1000))
    for size in ([None] if args.snapshot or args.compare_hooks else [None] + sizes):
        case = AttrCase()
        case.setUp()
        try:
            if args.compare_hooks:
                compare_hooks(case, args.compare_hooks)
            elif args.snapshot:
                with mock.patch.object(common, "now", return_value=at(15, 0)):
                    snapshot(case, args.evidence)
            elif size is None:
                small(case)
            else:
                print(size, flush=True)
                scale(*size)
        finally:
            searchidx.reset()
            case.doCleanups()
