"""Repeatable offline time-path benchmark. Run from the repository root."""
import datetime as dt
import gc
import os
from pathlib import Path
import statistics
import sys
import platform
import time
import tracemalloc
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests import support
from tests.test_home_assignments import ActiveTickets, issue
from tests.test_worklog_attribution import Base, D, A, B, at
from chitragupta import agent, common, store, timesheet as T
from chitragupta.dashboard import api


def rss():
    if os.name == "nt":
        import ctypes as c
        class Counters(c.Structure):
            _fields_ = [("cb", c.c_ulong), ("faults", c.c_ulong), ("peak", c.c_size_t),
                        ("rest", c.c_size_t * 7)]
        p = Counters()
        if c.windll.psapi.GetProcessMemoryInfo(c.c_void_p(-1), c.byref(p), c.sizeof(p)):
            return p.peak
    else:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)


def probe(label, fn, n=3):
    samples = []
    for _ in range(n):
        start = time.perf_counter_ns()
        fn()
        samples.append((time.perf_counter_ns() - start) / 1e6)
    gc.collect()
    tracemalloc.start()
    fn()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    print(label, "median_ms", round(statistics.median(samples), 3), "peak_bytes", peak, flush=True)


def inventory(root):
    return {str(p.relative_to(root)): (p.stat().st_size, p.stat().st_mtime_ns)
            for p in Path(root).rglob("*") if p.is_file()}


def changes(root, before):
    after = inventory(root)
    print("bytes", sum(x[0] for x in after.values()), "cache", sum(x[0] for k, x in after.items()
          if "cache" in k), "growth", sum(x[0] for x in after.values()) - sum(x[0] for x in before.values()),
          "new/rewritten", sum(before.get(k) != x for k, x in after.items()))


def main():
    print(platform.system(), platform.machine(), platform.python_version())
    case = Base()
    case.setUp()
    try:
        start = at(D, 9, 0)
        for count in (1000, 10000, 100000):
            events = [{"ts": start + dt.timedelta(milliseconds=i * 330),
                       "event": "user-prompt" if i % 320 < 16 else "tool",
                       "_t": "ABC-%d" % (1000 + (i // 320 * 16 + i % 16) % 300),
                       "session_id": i % 16} for i in range(count)]
            probe(str(count), lambda: T.union_minutes(T.active_intervals(events)))
        del events
        case.turn("s", 10, 0, 60, A)
        a = agent.Agent()
        a.recompute_minutes(D)
        a.store.save()
        common.write_json(common.hp("data", "calendar.json"), {"time": {D: [
            {"ticket": B, "start": "10:45", "minutes": 30, "text": "Review"}]}})
        for i in range(1, 365):
            d = (start.date() - dt.timedelta(days=i)).isoformat()
            common.write_json(store.day_path(d), {"tickets": {"ABC-%d" % (1000 + i % 300): {"minutes": 120}}})
        before = inventory(case.home)
        reads = []

        def audit(event, args):
            if event == "open" and str(args[0]).startswith(case.home) and not args[2] & (os.O_WRONLY | os.O_CREAT):
                reads.append(str(args[0]))
        sys.addaudithook(audit)
        for label, fn in [("day", lambda: api.day(D, preview=False)),
                          ("week", lambda: api.timesheet(only=api._period(D, "week"))),
                          ("month", lambda: api.timesheet("month", only=D[:7])),
                          ("calendar", lambda: api.calendar(D, D))]:
            reads.clear()
            probe(label, fn, 5)
            print("home file opens", len(reads), "unique", len(set(reads)))
        print("overlap", api.calendar(D, D)["days"][0]["minutes"])
        changes(case.home, before)

        def hook():
            r = support.run_hook("SessionStart", {}, case.child_env(CHITRAGUPTA_INTERNAL="1"))
            assert r.returncode == 0, r.stderr
        probe("hook internal", hook)
        if hasattr(api, "time_breakdown"):
            reads.clear()
            probe("breakdown", lambda: api.time_breakdown(D))
            print("breakdown opens", len(reads), "unique", len(set(reads)))
            changes(case.home, before)

        def recalculate():
            current = agent.Agent()
            current.recompute_minutes(D)
            current.store.save()

        case.turn("new", 11, 30, 10, B)
        before = inventory(case.home)
        reads.clear()
        recalculate()
        print("one new turn", "opens", len(reads), "unique", len(set(reads)), "daily files",
              len({p for p in reads if Path(p).parent.parent.name == "days" and p.endswith(".json")}))
        changes(case.home, before)
        before = inventory(case.home)
        # Change the clock between runs so an unnecessary updated_at cannot hide.
        now = common.now() + dt.timedelta(minutes=1)
        with mock.patch.object(common, "now", return_value=now):
            probe("repeat rollup", recalculate)
        changes(case.home, before)
    finally:
        case.tearDown()
    case = ActiveTickets()
    case.setUp()
    try:
        case.page["issues"] = [issue("ABC-%d" % (1001 + i)) for i in range(50)]
        before = inventory(case.home)
        probe("Jira page", lambda: case.refresh(hours=4))
        changes(case.home, before)
        before = inventory(case.home)
        probe("unchanged assignment tick", lambda: case.tick(minutes=1))
        changes(case.home, before)
        print("mock calls", case.job.call_count)
        assert case.job.call_count == 4  # three measured searches and one traced search
        from chitragupta import assignment_sync
        if hasattr(assignment_sync, "request_refresh"):
            before = inventory(case.home)
            now = common.now() + dt.timedelta(minutes=6)
            for _ in range(10):
                status, reply = assignment_sync.request_refresh(common.load_config(), now)
                assert status == 200 and reply["state"] == "queued"
            assert case.job.call_count == 4
            print("10 manual clicks", "mock calls total", case.job.call_count)
            changes(case.home, before)
        with mock.patch.object(agent.gitsync, "ensure_repo"), mock.patch.object(agent.gitsync, "commit", return_value=False), \
                mock.patch.object(agent.Agent, "safety_net"), mock.patch.object(agent.Agent, "_new_work"), \
                mock.patch.object(agent.Agent, "_worklog"), mock.patch.object(agent.Agent, "message_first", return_value=True):
            support.write_config(case.home, {"push_enabled": False, "ticket_prefixes": ["ABC"]})

            def idle():
                a = agent.Agent()
                a.tick()
                agent.save_state(a)
            idle()
            before = inventory(case.home)
            probe("idle tick (isolated)", idle)
            changes(case.home, before)
        print("process peak RSS bytes", rss())
    finally:
        case.doCleanups()


if __name__ == "__main__":
    main()
