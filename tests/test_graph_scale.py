"""Evidence Graph at scale (design section 21; DoD 14), synthetic data only.

Fixture A: 200 tickets, 800 requirements, 5,000 commits over 6 repositories, 2,000 test runs, 400 pull requests and
40 workflows, written straight as canonical records. Fixture B: one large ticket (120 requirements, 1,500 commits,
the 50-test cap and a pull request at the CI caps, three workflows, a full 200-entry journal).

Asserted are guards only: every response <= 64 KiB and <= 50 items a page, a no-change sync writes nothing, reads
start no process and open no connection. The timings are measured, not asserted; CG_SCALE_REPORT=1 prints them, with
the JSON values decoded and texts redacted by one read of each view (the same on every machine).
Targets to compare against (design section 21): p95 read < 50 ms, no-change tick step < 100 ms, one-ticket
sync < 200 ms."""
import json
import hashlib
import os
import platform
import socket
import sys
import time
import tracemalloc
import unittest
from contextlib import ExitStack
from unittest import mock

from chitragupta import common, extract, gitcmd, graphmodel as gm, graphstore as gs, graphviews as gv, hosts, store, testruns
from chitragupta import graphexplorer as explorer
from tests import graphfixture as fx
from tests.support import write_config

REPORT = os.environ.get("CG_SCALE_REPORT") == "1"
TICKETS, CRITERIA, COMMITS, REPOS, RUNS, PRS, WORKFLOWS = 200, 4, 5000, 6, 2000, 400, 40
CALLS = 200
NAMES = ["shop-%d" % i for i in range(1, REPOS + 1)]
BIG, BIG_CRITERIA, BIG_COMMITS, BIG_WORKFLOWS = "ABC-2001", 120, 1500, 3


def key(i):
    return "ABC-%d" % (1001 + i)


def ms(seconds):
    return seconds * 1000.0


def pcts(times):
    times = sorted(times)
    return times[len(times) // 2], times[min(len(times) - 1, int(len(times) * 0.95))]


def report(line):
    if REPORT:
        print("  " + line, file=sys.stderr)


def file_hashes(home):
    """Bounded diagnostic for byte-identical homes, including the SQLite index.

    Keeping full database bytes in a unittest equality failure can expand a
    modest changed index into gigabytes of failure text.
    """
    out = {}
    for directory, _, files in os.walk(home):
        for name in files:
            path = os.path.join(directory, name)
            with open(path, "rb") as stream:
                digest = hashlib.sha256()
                for chunk in iter(lambda: stream.read(65536), b""):
                    digest.update(chunk)
                out[path] = digest.digest()
    return out


def commit(n, key_, repo, ref):
    c = fx.commit_rec(n, "%s change %d" % (key_, n), repo=repo, files=["src/orders/m%d.py" % n], ref=ref)
    c["ticket"] = key_
    return c


def test_row(tid, status):
    return {"id": tid, "at": "2026-11-08T10:00:00+00:00", "day": "2026-11-08", "session": "sess-1",
            "command": "python -m unittest tests.test_shop", "status": status}


class ScaleBase(fx.Workflows):
    """A temp home large enough to measure; frozen clock and the process tripwire come from the Companion base."""

    def setUp(self):
        super().setUp()
        self.addCleanup(gs.reset)
        self.repo_c = os.path.realpath(os.path.join(common.home(), "third"))
        os.makedirs(self.repo_c)
        keys = [key(i) for i in range(TICKETS)] + [BIG]
        self.cfg = dict(self.cfg, profile=dict(self.cfg["profile"], repos=[self.repo, self.repo_b, self.repo_c],
                                               include_tickets={k: "Task " + k for k in keys}),
                        watched_repos=[self.repo, self.repo_b, self.repo_c])
        write_config(common.home(), self.cfg)
        for name in NAMES:
            common.write_json(common.hp("data", "git", gitcmd.repo_key(name), "repo.json"),
                              fx.repo_json(os.path.join(common.home(), "clones", name), remote_path="acme/" + name))
        self.cfg = common.load_config()

    def texts(self, k, n):
        """Short wording: the card extractor reads the description up to 3,000 characters (120 must fit)."""
        return [("Rule %d holds" if n > 20 else "%s rule %%d holds" % k) % j for j in range(1, n + 1)]

    def guarded(self, out, rows="rows"):
        """Every response stays within the envelope cap and one page."""
        self.assertLessEqual(len(json.dumps(out).encode()), gv.cv.MAX_BYTES)
        self.assertLessEqual(len(out.get(rows) or []), gv.PAGE_SIZE)

    def no_side_effects(self):
        """Reads start no process (the base's tripwire) and open no connection or model call."""
        calls = []

        def trip(name):
            def fail(*a, **k):
                calls.append(name)
                raise AssertionError("read performed " + name)
            return fail
        stack = ExitStack()
        stack.enter_context(mock.patch.object(extract, "call_claude", trip("model call")))
        stack.enter_context(mock.patch.object(socket.socket, "connect", trip("network connection")))
        stack.enter_context(mock.patch.object(socket, "create_connection", trip("network connection")))
        self.addCleanup(lambda: self.assertEqual(calls, []))
        return stack

    def views(self, keys, requirement):
        """p50 / p95 (ms) over CALLS reads of each view, rotating through `keys`; every response guarded."""
        out = {}
        with self.no_side_effects():
            for view, rows in (("summary", "rows"), ("trace", "items"), ("changes", "items")):
                times = []
                for n in range(CALLS):
                    args = {"view": view, "ticket": keys[n % len(keys)]}
                    if view == "trace":
                        args["requirement"] = requirement(n)
                    t0 = time.perf_counter()
                    env = gv.read(args)
                    times.append(ms(time.perf_counter() - t0))
                    self.guarded(env, rows)
                    if view == "summary":
                        self.assertEqual(env["graph"]["state"], "ok")
                out[view] = pcts(times)
        return out

    def work(self, **args):
        """What one read decodes and redacts, whatever the machine is doing."""
        n = {"decoded": 0, "redacted": 0}

        def counting(name, real):
            def call(*a, **k):
                n[name] += 1
                return real(*a, **k)
            return call
        with mock.patch.object(json, "loads", counting("decoded", json.loads)), \
                mock.patch.object(gv.cv, "redact", counting("redacted", gv.cv.redact)):
            gv.read(args)
        return "%(decoded)d JSON values decoded, %(redacted)d texts redacted" % n

    def machine(self):
        report("machine: %s; %s; %d CPUs; Python %s" % (platform.platform(), platform.processor() or "processor unknown",
                                                       os.cpu_count() or 0, platform.python_version()))


class FixtureA(ScaleBase):
    def write(self):
        commits_per, runs_per, prs_per = COMMITS // TICKETS, RUNS // TICKETS, PRS // TICKETS
        n = 0
        for i in range(TICKETS):
            k = key(i)
            fx.write_card(common.home(), k, self.texts(k, CRITERIA))
            ref = "feature/%s-work" % k
            commits = []
            for _ in range(commits_per):
                n += 1
                commits.append(commit(n, k, NAMES[n % REPOS], ref))
            repos = {}
            for p in range(prs_per):
                name = NAMES[(i + p) % REPOS]
                pr = fx.pull_request(1 + i * prs_per + p, state="merged" if p else "open", head=commits[p]["sha"],
                                     source=ref)
                repos.setdefault(name, {"repo": name, "prs": [], "rows": [], "branches": []})["prs"].append(pr)
            tests = {"t%d" % r: test_row("t%d" % r, "failed" if r % 7 == 0 else "passed") for r in range(runs_per)}
            common.write_json(store.ticket_path(k), fx.ticket_record(k, commits=commits, repos=repos, tests=tests))
        for i in range(WORKFLOWS):   # real workflow records, as the Companion keeps them
            k = key(i)
            self.workflow(self.texts(k, CRITERIA), key=k, repo=self.repo, approve=True)

    def test_fixture_a_200_tickets(self):
        self.write()
        self.machine()
        t0 = time.perf_counter()
        rebuilt = gs.rebuild(self.cfg)
        full = time.perf_counter() - t0
        self.assertEqual((rebuilt["skipped"], rebuilt["errors"]), (None, []))
        self.assertEqual(len(rebuilt["built"]) + len(rebuilt["unchanged"]), TICKETS)
        con = gs.open_write()
        try:
            counts = dict(con.execute("SELECT type, COUNT(*) FROM nodes GROUP BY type").fetchall())
        finally:
            con.close()
        self.assertEqual(counts.get("requirement"), TICKETS * CRITERIA)
        self.assertGreaterEqual(counts.get("commit", 0), COMMITS)
        self.assertGreaterEqual(counts.get("pull_request", 0), PRS)
        self.assertGreaterEqual(counts.get("test_run", 0), RUNS)

        before = file_hashes(common.home())   # a complete no-change scan writes nothing
        t0 = time.perf_counter()
        quiet = gs.sync(self.cfg, budget_s=30.0)
        idle = time.perf_counter() - t0
        self.assertEqual((quiet["built"], quiet["errors"], quiet["deleted"], quiet["more"]), ([], [], [], False))
        self.assertEqual(file_hashes(common.home()), before)

        k = key(TICKETS - 1)
        tk = store.load(k) if hasattr(store, "load") else common.read_json(store.ticket_path(k), {})
        extra = commit(COMMITS + 1, k, NAMES[0], "feature/%s-work" % k)
        tk["commits"][extra["sha"]] = extra
        common.write_json(store.ticket_path(k), tk)
        t0 = time.perf_counter()
        one = gs.sync(self.cfg, keys=[k])
        single = time.perf_counter() - t0
        self.assertEqual(one["built"], [k])

        keys = [key(i) for i in range(TICKETS)]
        from chitragupta.dashboard import api
        with self.no_side_effects(), mock.patch.object(gs, "load_history", side_effect=AssertionError), \
                mock.patch.object(api, "scope_index", wraps=api.scope_index) as scopes, \
                mock.patch.object(explorer, "_batch", wraps=explorer._batch) as batches:
            t0 = time.perf_counter()
            queue = explorer.read({"view": "overview"})
            report("fixture A: first queue page %.1f ms" % ms(time.perf_counter() - t0))
            self.guarded(queue, "items")
            self.assertEqual((queue["total"], queue["unavailable"], batches.call_count), (TICKETS, 0, 2))
            self.assertLessEqual(scopes.call_count, 2)
            self.assertTrue(queue["next_cursor"])
            page = explorer.read({"view": "overview", "cursor": queue["next_cursor"]})
            self.guarded(page, "items")
            self.assertFalse({i["ticket"] for i in queue["items"]} & {i["ticket"] for i in page["items"]})
        timings = self.views(keys, lambda n: "R%d" % (1 + n % CRITERIA))
        report("fixture A: %s nodes by type %s" % (sum(counts.values()), json.dumps(counts, sort_keys=True)))
        report("fixture A: full rebuild %.0f ms (%d tickets); no-change sync %.1f ms; one-ticket sync %.1f ms"
               % (ms(full), TICKETS, ms(idle), ms(single)))
        for view, (p50, p95) in timings.items():
            report("fixture A: %-7s p50 %.1f ms, p95 %.1f ms over %d calls" % (view, p50, p95, CALLS))
        report("fixture A: index %.1f MiB" % (os.path.getsize(gs.db_path()) / 1048576.0))


class FixtureB(ScaleBase):
    """One large ticket. Its timed reads run without the CI block (as first measured, so the numbers compare);
    `test_summary_with_ci_runs_answers` covers the summary at the CI caps."""

    def write(self, ci=True):
        fx.write_card(common.home(), BIG, self.texts(BIG, BIG_CRITERIA))
        ref = "feature/%s-work" % BIG
        commits = [commit(n, BIG, NAMES[n % REPOS], ref) for n in range(1, BIG_COMMITS + 1)]
        tests = {"t%d" % r: test_row("t%d" % r, "passed") for r in range(testruns.KEEP)}   # the 50-test cap
        pr = fx.pull_request(9001, head=commits[0]["sha"], source=ref)
        repo = {"repo": NAMES[0], "prs": [pr], "rows": [], "branches": []}
        if ci:
            per_head = hosts.CI_PAGE * hosts.CI_PAGES   # the CI caps: three heads of 300 check runs each
            for h in range(hosts.CI_HEADS):
                pr["head"] = commits[h]["sha"]
                runs = [fx.check_run(100000 * (h + 1) + r, name="check %d" % r) for r in range(per_head)]
                hosts.ci_record(pr, {"path": "acme/" + NAMES[0]},
                                {"runs": runs, "coverage": "complete", "reason": "", "total": len(runs)},
                                "2026-01-05T10:%02d:00+00:00" % h)
            repo["ci"] = {"9001": pr.pop("ci")}
        common.write_json(store.ticket_path(BIG), fx.ticket_record(BIG, commits=commits, repos={NAMES[0]: repo}, tests=tests))
        for place in (self.repo, self.repo_b, self.repo_c)[:BIG_WORKFLOWS]:
            self.workflow(self.texts(BIG, BIG_CRITERIA)[:20], key=BIG, repo=place, approve=True)

    def journal(self):
        """Fill the history to its 200-entry cap, as 199 later runs would have (one new commit each)."""
        path = gs.history_path(BIG)
        data = gs.load_history(BIG)[1]
        head = data["journal"][-1]
        for seq in range(head["seq"] + 1, gs.MAX_JOURNAL + 1):
            data["journal"].append({"seq": seq, "prev": seq - 1, "at": head["at"], "content": head["content"],
                                    "profile_generation": head["profile_generation"],
                                    "delta": {"requirements": {}, "source": None, "more": 0, "status": [],
                                              "evidence": {"added": [["gm_%024x" % seq, "commit", "", ""]],
                                                           "removed": [], "changed": []}}})
        data["head"] = dict(data["head"], seq=gs.MAX_JOURNAL)
        data["next_seq"] = gs.MAX_JOURNAL + 1
        common.write_json(path, data)
        return len(data["journal"])

    def build(self):
        tracemalloc.start()
        t0 = time.perf_counter()
        built = gs.sync(self.cfg, keys=[BIG])
        took = time.perf_counter() - t0
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        self.assertEqual((built["built"], built["errors"]), ([BIG], []), built)
        while gs.sync(self.cfg)["more"]:   # the base's two small tickets: catch up before measuring "no change"
            pass
        con = gs.open_write()
        try:
            counts = dict(con.execute("SELECT type, COUNT(*) FROM nodes WHERE ticket = ? GROUP BY type", (BIG,)).fetchall())
        finally:
            con.close()
        self.assertEqual(counts.get("requirement"), BIG_CRITERIA)
        self.assertGreaterEqual(counts.get("commit", 0), BIG_COMMITS)
        return took, peak, counts

    def test_fixture_b_build_at_the_caps(self):
        self.write(ci=True)
        self.machine()
        took, peak, counts = self.build()
        self.assertGreaterEqual(counts.get("test_run", 0), testruns.KEEP + hosts.CI_HEADS * hosts.CI_PAGE * hosts.CI_PAGES)
        entries = self.journal()
        self.assertEqual(entries, gs.MAX_JOURNAL)
        before = file_hashes(common.home())   # a no-change sync writes nothing
        t0 = time.perf_counter()
        quiet = gs.sync(self.cfg)
        idle = time.perf_counter() - t0
        self.assertEqual((quiet["built"], quiet["errors"]), ([], []))
        self.assertEqual(file_hashes(common.home()), before)
        report("fixture B (with CI caps): %s nodes by type %s" % (sum(counts.values()), json.dumps(counts, sort_keys=True)))
        report("fixture B (with CI caps): build %.0f ms, peak memory %.1f MiB (tracemalloc); no-change sync %.1f ms"
               % (ms(took), peak / 1048576.0, ms(idle)))
        report("fixture B (with CI caps): index %.2f MiB; history file %.1f KiB (%d journal entries)"
               % (os.path.getsize(gs.db_path()) / 1048576.0, os.path.getsize(gs.history_path(BIG)) / 1024.0, entries))

    def test_fixture_b_reads_without_ci(self):
        self.write(ci=False)
        took, peak, counts = self.build()
        entries = self.journal()
        pages = 0   # every page of every view stays within the guards
        with self.no_side_effects():
            for view, rows, extra in (("summary", "rows", {}), ("changes", "items", {"since": 0}),
                                      ("trace", "items", {"requirement": "R1"})):
                out = gv.read(dict({"view": view, "ticket": BIG}, **extra))
                while True:
                    pages += 1
                    self.guarded(out, rows)
                    if not out.get("next_cursor"):
                        break
                    out = gv.read(dict({"view": view, "ticket": BIG, "cursor": out["next_cursor"]}, **extra))
        timings = self.views([BIG], lambda n: "R%d" % (1 + n % BIG_CRITERIA))
        report("fixture B (no CI): %s nodes; build %.0f ms, peak memory %.1f MiB; %d journal entries; %d pages within bounds"
               % (sum(counts.values()), ms(took), peak / 1048576.0, entries, pages))
        for view, (p50, p95) in timings.items():
            report("fixture B (no CI): %-7s p50 %.1f ms, p95 %.1f ms over %d calls; %s" % (
                view, p50, p95, CALLS, self.work(view=view, ticket=BIG, **({"requirement": "R1"} if view == "trace" else {}))))

    def test_fixture_b_high_fanout_trace(self):
        """One requirement linked to every commit of the large ticket."""
        self.write(ci=False)
        self.build()
        con = gs.open_write()
        try:
            nodes, edges, statuses, source = gs.ticket_rows(con, BIG)
            revision = next(n["attrs"]["revision"] for n in nodes if n["type"] == "requirement"
                            and n["attrs"]["ordinal"] == 1)
            edges = [{k: v for k, v in e.items() if k != "generation"} for e in edges]
            edges += [gm.edge("IMPLEMENTED_BY", revision, n["id"], BIG, "declared", scope="fan-out")
                      for n in nodes if n["type"] == "commit"]
            gs.publish(con, BIG, {"nodes": nodes, "edges": edges, "statuses": statuses}, gs.load_history(BIG)[1],
                       source["sig"], source["profile_generation"], common.now_iso(), coverage=source["coverage"])
        finally:
            con.close()
        with self.no_side_effects():
            times, args = [], {"view": "trace", "ticket": BIG, "requirement": "R1"}
            for _ in range(CALLS):
                t0 = time.perf_counter()
                out = gv.read(args)
                times.append(ms(time.perf_counter() - t0))
                self.guarded(out, "items")
        self.assertGreaterEqual(out["totals"]["commits"], BIG_COMMITS)
        with self.no_side_effects():
            request = dict(args, view="subgraph")
            graph = explorer.read(request)
            self.guarded(graph, "items")
            self.assertLessEqual(graph["total"], 500)
            self.assertIn(revision, graph["pending"])
            direct = explorer.read(dict(request, node=revision))
            self.guarded(direct, "items")
            self.assertGreaterEqual(direct["total"], BIG_COMMITS)
            following = explorer.read(dict(request, node=revision, cursor=direct["next_cursor"]))
            self.assertEqual(following["offset"], len(direct["items"]))
            self.assertFalse({i["edge"]["id"] for i in direct["items"]} &
                             {i["edge"]["id"] for i in following["items"]})
        p50, p95 = pcts(times)
        report("fixture B (no CI): trace of a requirement linked to %d commits p50 %.1f ms, p95 %.1f ms over %d calls; %s"
               % (out["totals"]["commits"], p50, p95, CALLS, self.work(**args)))

    def test_summary_with_ci_runs_answers(self):
        self.write(ci=True)
        self.build()
        self.guarded(gv.read({"view": "summary", "ticket": BIG}))


if __name__ == "__main__":
    unittest.main()
