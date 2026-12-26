"""Benchmark the Jira worklog draft path on a busy synthetic 14-day home (stdlib only, synthetic data only).

    python scripts/bench_worklog.py [--repo PATH] [--runs 5] [--days 14] [--seed 7] [--policy both] [--json out.json]
    python scripts/bench_worklog.py --against PATH [--rounds 3] [--runs 20]

--repo: the checkout whose `chitragupta` package is measured (default: this one), so the same script measures the code
before a change (e.g. `git archive main | tar -x -C <dir>`) and after it on the same dataset. --against measures PATH
and --repo in turn, each in its own process, and fails when their drafts differ: a faster answer that is another answer
is no result.

Everything runs in a temporary data home (CHITRAGUPTA_HOME): never a real one. The clock is frozen at the last day's
19:30. Jira, the Git hosts and the model are never called: their entry points are replaced and fail the run.

Two corpora (--policy) from the same raw events, tickets and number of PRs, with the version-2 Jira record a background
read writes. Every session has a worktree of its own, as Git allows one branch in one folder at a time.
  completed_only          the rule of existing profiles: development time needs no PR
  authored_same_workday   the strict rule. You opened a PR for each of your two development tickets every work day, except
                          one ticket on one day, whose time is held: the drafts are about as full as the other corpus's

Operations, each over the whole day range:
  cold         nothing saved and nothing in memory: no drafts, no caches, no memos (jirapost.ensure, rebuild)
  warm         drafts saved: show them again (jirapost.ensure)
  unchanged    the same inputs: rebuild every draft (/cg:worklog draft)
  change       one turn added to one ticket on the last day: show the drafts again (the change must appear)
  pick         an `active:` pick added on the first day: show the drafts again (it reaches the days that carry it)
  launch       warm, as the first call of a new process, which is what /cg:worklog is. Importing is reported apart
  launch cold  cold, as the first call of a new process

Reported per operation: median and p95 wall time and the mean CPU time over --runs, and from separate, untimed passes the
work done (files opened in the data home, missing ones included, and their size, JSON decodes, PR-ledger parses, folder listings, path
normalizations, days read and built, resolver runs, Agents, and the Jira / Git-host / model calls, always 0) and the peak
of the memory Python allocated. The p95 is the nearest rank: with 20 runs the largest but one.

Checked in every run: the drafts hold the expected minutes per ticket, held time and descriptions, every operation gives
the drafts of a cold build, and a changed input shows.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

BASE_DAY = "2026-11-02"  # a Monday; the range runs over consecutive calendar days
PREFIX = "ABC"
ME = "jira-me"
GH_ME = {"provider": "github", "instance": "github.com", "id": "101", "login": "me-dev"}
REPOS = ["shop-api", "shop-web", "shop-jobs"]
COMPLETED = 100  # completed tickets with measured PR preparation on the last day
PRS = 150  # PRs per repository
LOOSE, STRICT = "completed_only", "authored_same_workday"
DEV = ("ABC-1001", "ABC-1003")  # your two tickets In Development
NO_PR = ("ABC-1003", 4)  # strict corpus: the ticket without a PR of yours on this day of the range (from 0)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What the drafts hold for --days 14 --seed 7 (totals()), taken from the code before any speed work. A change of the rules
# changes them; a change for speed must not.
EXPECTED = {
    (14, 7, LOOSE): {"minutes": {"ABC-1001": 2858, "ABC-1003": 3626}, "completed": [100, 275], "described": 28,
                     "held": {"pending/choose": 22, "pending/named": 6}},
    (14, 7, STRICT): {"minutes": {"ABC-1001": 2845, "ABC-1003": 3380}, "completed": [100, 275], "described": 27,
                      "held": {"held/pr_missing": 258, "pending/choose": 22, "pending/named": 6}}}


def _isolate(home, user):
    for k in [k for k in os.environ if k.startswith(("CHITRAGUPTA_", "WORKLOG_"))]:
        del os.environ[k]
    os.environ.update(CHITRAGUPTA_HOME=home, CHITRAGUPTA_USER_DIR=user, CHITRAGUPTA_NO_TASK="1",
                      CHITRAGUPTA_CLAUDE_DIR=os.path.join(user, "claude"), CHITRAGUPTA_NO_MAINTENANCE="1",
                      CHITRAGUPTA_DASHBOARD="0", CHITRAGUPTA_STARTUP_DIR=os.path.join(user, "startup"))


def _days(n):
    d0 = dt.date.fromisoformat(BASE_DAY)
    return [(d0 + dt.timedelta(days=k)).isoformat() for k in range(n)]


def _at(day, hh, mm):
    return dt.datetime.combine(dt.date.fromisoformat(day), dt.time(hh, mm)).astimezone()


def _iso(day, hh, mm):
    return _at(day, hh, mm).isoformat(timespec="seconds")


def config(policy=LOOSE):
    return {"ticket_prefixes": [PREFIX], "day_starts_at": "07:00",
            "capture_scope": {"include_paths": [], "exclude_paths": []},
            "mcp": {"daily_call_budget": 10, "jira": {"enabled": True, "worklog_post": True}},
            "profile": {"accounts": [{"provider": "jira", "instance": "acme.test", "id": ME}, GH_ME],
                        "jira_projects": [PREFIX]},
            "jira_worklog": {"attribution": {"pr_policy": policy, "dev_statuses": ["In Development"],
                                             "completed_statuses": ["Development Completed"]}}}


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _turn(rows, sid, t0, minutes, branch, prompt, repo, step=1):
    rows.append({"ts": t0.isoformat(), "event": "user-prompt", "session_id": sid, "branch": branch,
                 "repo_root": repo, "cwd": repo, "payload": {"prompt": prompt}})
    for i in range(1, max(1, minutes // step)):
        cmd = "pytest -q tests/test_orders.py" if i % 7 == 0 else "sed -n 1,80p src/orders/service.py"
        rows.append({"ts": (t0 + dt.timedelta(minutes=step * i)).isoformat(), "event": "post-tool",
                     "session_id": sid, "branch": branch, "repo_root": repo, "cwd": repo,
                     "payload": {"tool": "Bash", "input": {"command": cmd}}})


PROMPTS = [  # (prompt, ticket the branch is for)
    ("Continue the order form validation.", "ABC-1001"),
    ("Check ABC-1002 to confirm how the validation works for ABC-1001.", "ABC-1002"),
    ("Switch my work to ABC-1003.", "ABC-1003"),
    ("Compare ABC-1003 with ABC-1001.", "ABC-1003"),
    ("Keep going with the retry change.", "ABC-1003"),
    ("Look at how the release branch handles this.", None),
    ("Work on ABC-1001: the missing check.", "ABC-1001"),
]


def _record(cfg, rec):
    """The Jira record one complete background read leaves: version 2, or `rec` itself for a checkout from before it."""
    try:
        from chitragupta import jiraevidence  # noqa: F401
    except ImportError:
        return rec
    if ROOT not in sys.path:
        sys.path.append(ROOT)
    from tests.test_worklog_attribution import jira_record
    return jira_record(cfg, rec)


def make_home(home, days, seed, policy=LOOSE):
    """Write the synthetic dataset into `home` (a data home). Deterministic for (days, seed, policy) on one machine."""
    from chitragupta import common
    now, common.now = common.now, lambda: _at(_days(days)[-1], 19, 30)  # the records carry the time they were saved
    try:
        return _make_home(home, days, seed, policy)
    finally:
        common.now = now


def _make_home(home, days, seed, policy):
    from chitragupta import common, profile
    from chitragupta.store import Store
    rnd = random.Random(seed)
    cfg = config(policy)
    _write(os.path.join(home, ".worklog", "config.json"), json.dumps(cfg))
    cfg = common.load_config()
    dl = _days(days)
    last = dl[-1]
    root = "C:/work/"
    for day in dl:
        for s in range(6):
            sid = "%s-s%d" % (day, s)
            rows = []
            repo = root + REPOS[s % len(REPOS)] + ("-wt2" if s >= len(REPOS) else "")  # a worktree per session
            t = _at(day, 9 + s, rnd.choice([0, 10, 20]))
            for k in range(6):
                prompt, tk = PROMPTS[(s + k + rnd.randrange(3)) % len(PROMPTS)]
                branch = ("feature/%s-work" % tk) if tk else rnd.choice(["main", "release/2026.11"])
                mins = rnd.choice([15, 20, 30, 40])
                _turn(rows, sid, t, mins, branch, prompt, repo)
                t += dt.timedelta(minutes=mins + rnd.choice([0, 5, 25]))
            _write(common.wl("raw", day, sid + ".jsonl"), "".join(json.dumps(r) + "\n" for r in rows))
    rows = []
    for k in range(COMPLETED):
        key = "%s-%d" % (PREFIX, 2000 + k)
        _turn(rows, "prep", _at(last, 9, 0) + dt.timedelta(minutes=5 * k), 5, "feature/%s-prep" % key,
              "Prepare the PR for %s." % key, root + "shop-api-prep")
    _write(common.wl("raw", last, "prep.jsonl"), "".join(json.dumps(r) + "\n" for r in rows))
    issues = {"ABC-1001": ("In Development", True), "ABC-1003": ("In Development", True),
              "ABC-1002": ("In Development", False)}
    out = {}
    for k, (st, mine) in issues.items():
        out[k] = {"status": st, "status_id": "", "assignee_me": mine, "history": True, "assignee_history": [],
                  "status_history": [{"at": _iso(dl[0], 8, 0), "from": "To Do", "to": st}]}
    for k in range(COMPLETED):
        out["%s-%d" % (PREFIX, 2000 + k)] = {
            "status": "Development Completed", "status_id": "", "assignee_me": True, "history": True,
            "assignee_history": [], "status_history": [
                {"at": _iso(dl[0], 8, 0), "from": "In Development", "to": "Development Completed"}]}
    common.write_json(common.hp("data", "jira", "_worklog", "tickets.json"), _record(cfg, {
        "v": 1, "read_at": _iso(last, 19, 0), "binding": ME, "complete": True, "error": None, "issues": out}))
    sig = profile.signature(cfg)
    daily = [(tk, day) for i, day in enumerate(dl) for tk in DEV if (tk, i) != NO_PR]  # the day's PR of each ticket
    for n, name in enumerate(REPOS):
        items = {}
        for k in range(PRS):
            num = 1000 * (n + 1) + k
            key, created = "%s-%d" % (PREFIX, 5000 + k), _iso("2026-10-01", 12, 0)
            if name == "shop-api" and k < COMPLETED:
                key, created = "%s-%d" % (PREFIX, 2000 + k), _iso(last, 18, 0)
            elif name == "shop-api" and k - COMPLETED < len(daily):
                key, day = daily[k - COMPLETED]
                created = _iso(day, 17, 0)
            items[str(num)] = {"state": "open", "title": "%s change %d" % (key, k), "url": "", "created_at": created,
                               "branch": "feature/%s-prep" % key, "target": "main", "number": num,
                               "by": ["github", "github.com", "101"]}
        common.write_json(common.hp("data", "activity", "%s-0000aaaa.json" % name), {
            "v": 1, "repo": {"id": "github:github.com/acme/" + name, "path": root + name, "name": name, "key": name,
                             "provider": "github", "instance": "github.com"},
            "profile_sig": sig, "window_start": "2026-10-01", "commits": {"status": "ok", "items": {}},
            "prs": {"status": "ok", "fetched_at": _iso(last, 19, 0), "account": "github:github.com:101",
                    "items": items}})
    st = Store()
    for tk in DEV:
        sha = hashlib.sha1(tk.encode()).hexdigest()
        st.ticket(tk).setdefault("commits", {})[sha] = {"sha": sha, "short": sha[:7], "repo_name": "shop-api",
                                                         "date": _iso(dl[0], 9, 30), "ref": "feature/%s-work" % tk,
                                                         "subject": "Work on the change", "ticket": tk}
        st.touch_ticket(tk)
    for day in dl:
        dd = st.day(day)
        dd["worklog_lines"] = {
            "ABC-1001": [{"from": _iso(day, 9, 0), "to": _iso(day, 12, 0), "line": "Updated the order form validation."}],
            "ABC-1003": [{"from": _iso(day, 12, 0), "to": _iso(day, 17, 0), "line": "Traced where the retry stopped."}]}
        st.touch_day(day)
    st.save()
    return dl


def dataset_signature(days=2, seed=7, policy=LOOSE):
    """sha256 of the generated dataset's files (paths and contents) in a throwaway home; the same (days, seed, policy)
    gives the same signature."""
    home, user = tempfile.mkdtemp(prefix="cg-bench-"), tempfile.mkdtemp(prefix="cg-bench-user-")
    saved = {k: v for k, v in os.environ.items() if k.startswith(("CHITRAGUPTA_", "WORKLOG_"))}
    try:
        _isolate(home, user)
        make_home(home, days, seed, policy)
        h = hashlib.sha256()
        for d, _, files in sorted(os.walk(home)):
            for fn in sorted(files):
                p = os.path.join(d, fn)
                rel = os.path.relpath(p, home).replace("\\", "/")
                if rel.startswith((".worklog/logs", ".worklog/state")):
                    continue
                h.update(rel.encode())
                with open(p, "rb") as f:
                    h.update(f.read())
        return h.hexdigest()
    finally:
        for k in [k for k in os.environ if k.startswith(("CHITRAGUPTA_", "WORKLOG_"))]:
            del os.environ[k]
        os.environ.update(saved)
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(user, ignore_errors=True)


# --------------------------------------------------------------------------- what the drafts hold

def totals(drafts):
    """{"minutes": {ticket: minutes}, "completed": [tickets, minutes], "held": {state/code: minutes}, "described": the
    entries with a comment} over the range."""
    out = {"minutes": {}, "completed": [0, 0], "held": {}, "described": 0}
    for d in drafts:
        for e in d["entries"]:
            out["described"] += bool(e["comment"])
            if e["issue_key"] in DEV:
                out["minutes"][e["issue_key"]] = out["minutes"].get(e["issue_key"], 0) + e["minutes"]
            else:
                out["completed"][0] += 1
                out["completed"][1] += e["minutes"]
        for h in d.get("held") or []:
            k = "%s/%s" % (h["state"], h.get("code") or "")
            out["held"][k] = out["held"].get(k, 0) + h["minutes"]
    return out


def answer(drafts):
    """A digest of everything a review shows: every entry with its start, comment and hash, the time kept out and why,
    the notes and the draft hashes."""
    keep = ("day", "hash", "entries", "held", "rules", "blocked", "jira_notes", "posted_notes", "kept_edits", "dropped",
            "lines_held_back", "source", "basis")
    return hashlib.sha256(json.dumps([{k: d.get(k) for k in keep} for d in drafts], sort_keys=True,
                                     default=str).encode("utf-8")).hexdigest()[:16]


def check(drafts, days, seed, policy):
    """The drafts are worth timing: work on both development tickets and every completed one, descriptions, and exactly
    what EXPECTED says for the standard dataset."""
    got = totals(drafts)
    want = EXPECTED.get((days, seed, policy))
    if want and got != want:
        raise SystemExit("benchmark: the drafts are not the expected ones\n  got  %s\n  want %s" % (got, want))
    if sorted(got["minutes"]) != sorted(DEV) or min(got["minutes"].values()) < 30 * days or \
            got["completed"][0] != COMPLETED or got["described"] < days:
        raise SystemExit("benchmark: the drafts are too empty to be measured: %s" % got)
    return got


# --------------------------------------------------------------------------- counting

class Outbound:
    """Replace the outbound entry points: any call fails the run."""

    def __init__(self):
        from chitragupta import extract, mcpjobs
        from chitragupta.safety import commands
        self.n = {}
        self.saved = [(o, k, getattr(o, k)) for o, k in ((mcpjobs, "run"), (extract, "call_claude"), (commands, "run"))]
        for (obj, name, _), label in zip(self.saved, ("jira/mcp", "model", "git-host")):
            self.n[label] = 0
            setattr(obj, name, self.stop(label))

    def stop(self, label):
        def f(*a, **k):
            self.n[label] += 1
            raise RuntimeError("benchmark: %s must not be called" % label)
        return f

    def close(self):
        for obj, name, val in self.saved:
            setattr(obj, name, val)


class Counters:
    """Count the work of one operation. Used in passes of their own: they cost time."""

    def __init__(self, home):
        import builtins
        import io
        from chitragupta import agent, common, jiraworklog, worklogattr
        self.home, self.n, self.saved = os.path.normcase(os.path.abspath(home)), {}, []
        me = self
        for obj, name, label in ((common, "norm_path", "norm_path"), (agent.Agent, "__init__", "agents"),
                                 (agent.Agent, "day_events", "days read"),
                                 (jiraworklog.JiraWorklog, "_intervals", "days built"),
                                 (worklogattr.Resolver, "resolve", "resolver runs"),
                                 (common, "read_json", "read_json")):
            self.count(obj, name, label)
        self.count(os, "listdir", "listings", lambda *a: a and me.inside(a[0]))
        self.count(os, "scandir", "listings", lambda *a: a and me.inside(a[0]))
        real_open, real_loads, real_os = builtins.open, json.loads, os.open

        def opened(file, mode="r", *a, **k):
            mine = "r" in mode and me.inside(file)
            if mine:  # a file that isn't there counts too: looking costs the same call
                me.bump("files opened")
            f = real_open(file, mode, *a, **k)
            if mine:
                me.bump("bytes read", os.fstat(f.fileno()).st_size)
            return f

        def os_opened(path, flags, *a, **k):
            if not flags & (os.O_WRONLY | os.O_RDWR) and me.inside(path):
                me.bump("files opened")
            return real_os(path, flags, *a, **k)

        def loads(*a, **k):
            got = real_loads(*a, **k)
            me.bump("json decodes")
            if isinstance(got, dict) and "prs" in got and "profile_sig" in got:
                me.bump("ledger parses")
            return got
        for obj, name, new in ((builtins, "open", opened), (io, "open", opened), (os, "open", os_opened),
                               (json, "loads", loads)):
            self.saved.append((obj, name, getattr(obj, name)))
            setattr(obj, name, new)

    def inside(self, path):
        return isinstance(path, str) and os.path.normcase(os.path.abspath(path)).startswith(self.home)

    def count(self, obj, name, label, when=None):
        real = getattr(obj, name)

        def f(*a, **k):
            if when is None or when(*a):
                self.bump(label)
            return real(*a, **k)
        self.saved.append((obj, name, real))
        setattr(obj, name, f)

    def bump(self, k, n=1):
        self.n[k] = self.n.get(k, 0) + n

    def close(self):
        for obj, name, val in reversed(self.saved):
            setattr(obj, name, val)


def _pct(xs, p):
    """The nearest-rank percentile: the smallest value with at least p % of the values at or below it."""
    xs = sorted(xs)
    return xs[max(0, -(-p * len(xs) // 100) - 1)]


def _peak_rss():
    """This process's peak memory in MB so far, or None."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class Counts(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                    (n, ctypes.c_size_t) for n in ("peak", "now", "a", "b", "c", "d", "pagefile", "peak_pagefile")]
            c = Counts(cb=ctypes.sizeof(Counts))
            k = ctypes.WinDLL("kernel32")
            k.GetCurrentProcess.restype = wintypes.HANDLE
            k.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
            return round(c.peak / 1e6, 1) if k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb) else None
        import resource
        m = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(m / (1e6 if sys.platform == "darwin" else 1e3), 1)
    except (ImportError, OSError, AttributeError):
        return None


# --------------------------------------------------------------------------- the operations

class Bench:
    """The measured operations on one home; its files say what is saved, `dl` which days."""

    def __init__(self, days):
        from chitragupta import common, jirapost
        self.common, self.post, self.dl = common, jirapost, _days(days)
        self.last = self.dl[-1]
        frozen = _at(self.last, 19, 30)
        common.now = lambda: frozen
        self.k = 0

    def drafts(self, rebuild=False):  # what `/cg:worklog --from --to` runs (a per-day loop before ensure_range)
        cfg = self.common.load_config()
        if hasattr(self.post, "ensure_range"):
            return self.post.ensure_range(self.dl, cfg, rebuild=rebuild)
        return [self.post.ensure(d, cfg, rebuild=rebuild) for d in self.dl]

    def forget(self):
        """Nothing saved and nothing in memory, whichever caches the measured code has."""
        shutil.rmtree(self.common.hp("data", "jira", "worklog-drafts"), ignore_errors=True)
        shutil.rmtree(self.common.wl("cache"), ignore_errors=True)
        getattr(self.common, "_NORM", {}).clear()
        try:
            from chitragupta import worklogcache
        except ImportError:
            return
        worklogcache.clear()

    def cold(self):
        return self.drafts(rebuild=True)

    def warm(self):
        return self.drafts()

    unchanged = cold

    def add_turn(self):
        self.k += 1
        rows = []
        _turn(rows, "change-%d" % self.k, _at(self.last, 18, 0), 20, "feature/ABC-1001-work",
              "Work on ABC-1001: one more check.", "C:/work/shop-web-change")
        _write(self.common.wl("raw", self.last, "change.jsonl"), "".join(json.dumps(r) + "\n" for r in rows))

    def add_pick(self):
        self.common.write_json(self.common.hp("data", "calendar.json"), {"active": {self.dl[0]: [
            {"start": "09:00", "ticket": "ABC-1003", "ctx": "C:/work/shop-api"}]}})

    def undo(self):
        for p in (self.common.wl("raw", self.last, "change.jsonl"), self.common.hp("data", "calendar.json")):
            if os.path.exists(p):
                os.remove(p)
        self.warm()  # the saved drafts are the unchanged ones again


def _minutes(d, key="ABC-1001"):
    return sum(e["minutes"] for e in d["entries"] if e["issue_key"] == key)


def _same(name, got, want):
    if got != want:
        raise SystemExit("benchmark: %s gives other drafts than a cold build" % name)


def _launch(repo, home, user, days, cold):
    """The first call of a new process -> {"wall", "cpu", "import", "answer"}."""
    p = subprocess.run([sys.executable, os.path.abspath(__file__), "--repo", repo, "--days", str(days), "--one",
                        "cold" if cold else "warm", home, user], capture_output=True, text=True, timeout=300)
    if p.returncode:
        raise SystemExit("benchmark: a new process failed: %s" % p.stderr[-2000:])
    return json.loads(p.stdout.strip().splitlines()[-1])


def one(repo, days, how, home, user):
    sys.path.insert(0, os.path.abspath(repo))
    _isolate(home, user)
    t0 = time.perf_counter()
    b = Bench(days)
    if how == "cold":
        b.forget()
    out, t1, c1 = Outbound(), time.perf_counter(), time.process_time()
    drafts = getattr(b, how)()
    wall, cpu = time.perf_counter() - t1, time.process_time() - c1
    out.close()
    print(json.dumps({"wall": wall, "cpu": cpu, "import": t1 - t0, "answer": answer(drafts), "rss": _peak_rss()}))


def _row(times, cpus, counts=None, **more):
    return dict({"median_s": round(statistics.median(times), 4), "p95_s": round(_pct(times, 95), 4),
                 "cpu_s": round(statistics.mean(cpus), 4), "runs": len(times), "times_s": [round(t, 4) for t in times],
                 "counts": counts or {}}, **more)


def run(repo, runs, days, seed, policy=LOOSE, launches=5):
    """One corpus measured in this process. -> {"totals", "answer", "results": {operation: numbers}, ...}."""
    import tracemalloc
    home, user = tempfile.mkdtemp(prefix="cg-bench-"), tempfile.mkdtemp(prefix="cg-bench-user-")
    _isolate(home, user)
    try:
        from chitragupta import common
        make_home(home, days, seed, policy)
        b = Bench(days)
        b.forget()
        base = b.cold()  # import and first-touch costs stay out of the measurements
        got, want = check(base, days, seed, policy), answer(base)
        ops = {"cold": (b.forget, b.cold, None), "warm": (None, b.warm, None), "unchanged": (None, b.unchanged, None),
               "change": (b.add_turn, b.warm, b.undo), "pick": (b.add_pick, b.warm, b.undo)}
        changed, res = {}, {}

        def verify(name, out):
            if name in ("change", "pick"):
                changed.setdefault(name, answer(out))
                _same("a repeated " + name, answer(out), changed[name])
                if name == "change" and not (_minutes(out[-1]) > _minutes(base[-1]) and
                                             [d["hash"] for d in out[:-1]] == [d["hash"] for d in base[:-1]]):
                    raise SystemExit("benchmark: the added turn doesn't show in the last day's draft alone")
                if name == "pick" and changed[name] == want:
                    raise SystemExit("benchmark: the added pick doesn't show")
            else:
                _same(name, answer(out), want)
        guard = Outbound()
        try:
            for name, (before, fn, after) in ops.items():
                def once(wrap=lambda f: f()):
                    if before:
                        before()
                    out = wrap(fn)
                    verify(name, out)
                    if after:
                        after()
                times, cpus = [], []

                def timed(f):
                    c0, t0 = time.process_time(), time.perf_counter()
                    out = f()
                    times.append(time.perf_counter() - t0)
                    cpus.append(time.process_time() - c0)
                    return out
                for _ in range(runs):
                    once(timed)
                counts = {}

                def counted(f):
                    c = Counters(home)
                    try:
                        return f()
                    finally:
                        c.close()
                        counts.update(c.n)
                once(counted)
                peak = []

                def traced(f):
                    tracemalloc.start()
                    try:
                        return f()
                    finally:
                        peak.append(tracemalloc.get_traced_memory()[1])
                        tracemalloc.stop()
                once(traced)
                counts.update(guard.n)
                counts.setdefault("ledger parses", 0)
                res[name] = _row(times, cpus, counts, peak_mb=round(peak[0] / 1e6, 1))
        finally:
            guard.close()
        for name in ("launch", "launch cold") if launches else ():
            got_ = [_launch(repo, home, user, days, name != "launch") for _ in range(launches)]
            for g in got_:
                _same(name, g["answer"], want)
            res[name] = _row([g["wall"] for g in got_], [g["cpu"] for g in got_], None,
                             import_s=round(statistics.median(g["import"] for g in got_), 4),
                             peak_rss_mb=got_[0]["rss"])
        size = {"days": days, "raw events": sum(sum(1 for _ in open(os.path.join(dp, fn), encoding="utf-8"))
                                                for dp, _, fs in os.walk(common.wl("raw")) for fn in fs),
                "tickets in the Jira read": len(common.read_json(common.hp("data", "jira", "_worklog",
                                                                           "tickets.json"))["issues"]),
                "PR ledgers": len(REPOS), "PRs": PRS * len(REPOS), "completed-ticket intervals": COMPLETED}
        return {"policy": policy, "dataset": size, "totals": got, "answer": want, "changed": changed, "results": res,
                "peak_rss_mb": _peak_rss()}
    finally:
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(user, ignore_errors=True)


def show(c):
    print("%s: %s" % (c["policy"], ", ".join("%s %s" % (v, k) for k, v in c["dataset"].items())))
    t = c["totals"]
    print("  drafts %s: %s, %d completed tickets %d min, held %s, %d described" % (
        c["answer"], ", ".join("%s %d min" % kv for kv in sorted(t["minutes"].items())), t["completed"][0],
        t["completed"][1], t["held"] or "none", t["described"]))
    print("  %-12s %9s %9s %9s  %s" % ("operation", "median s", "p95 s", "cpu s", "counts (one run)"))
    for k, r in c["results"].items():
        more = ["%s %s" % (v, n) for n, v in sorted(r["counts"].items())]
        more += ["%s MB peak" % r["peak_mb"]] if "peak_mb" in r else []
        more += ["import %.3f s" % r["import_s"], "%s MB peak process" % r["peak_rss_mb"]] if "import_s" in r else []
        print("  %-12s %9.3f %9.3f %9.3f  %s" % (k, r["median_s"], r["p95_s"], r["cpu_s"], ", ".join(more)))


def compare(a, args):
    """`--against`: that checkout and this one in turn, `--rounds` times, in processes of their own."""
    names, got = {"before": a.against, "after": a.repo}, {"before": [], "after": []}
    folder = tempfile.mkdtemp(prefix="cg-bench-out-")
    try:
        for r in range(a.rounds):
            for side in ("before", "after") if r % 2 == 0 else ("after", "before"):
                p = os.path.join(folder, "%s%d.json" % (side, r))
                subprocess.run([sys.executable, os.path.abspath(__file__), "--repo", names[side], "--json", p] + args,
                               check=True, stdout=subprocess.DEVNULL)
                with open(p, encoding="utf-8") as f:
                    got[side].append(json.load(f))
                print("round %d: %s measured" % (r + 1, side), file=sys.stderr)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    for i, c in enumerate(got["after"][0]["corpora"]):
        runs = {side: [g["corpora"][i] for g in gs] for side, gs in got.items()}
        first = runs["before"][0]
        for g in runs["before"] + runs["after"]:
            if (g["answer"], g["changed"], g["totals"]) != (first["answer"], first["changed"], first["totals"]):
                raise SystemExit("benchmark: the two checkouts give different drafts (%s)" % c["policy"])
        print("%s: the same drafts (%s), also after each change" % (c["policy"], first["answer"]))
        print("  %-12s %-7s %9s %9s %9s %13s %8s" % ("operation", "", "median s", "p95 s", "cpu s", "files opened",
                                                     "peak MB"))
        for op in c["results"]:
            for side in ("before", "after"):
                rs = [g["results"][op] for g in runs[side]]
                times = [t for r in rs for t in r["times_s"]]
                print("  %-12s %-7s %9.3f %9.3f %9.3f %13s %8s" % (
                    op, side, statistics.median(times), _pct(times, 95), statistics.mean(r["cpu_s"] for r in rs),
                    rs[0]["counts"].get("files opened", ""), rs[0].get("peak_mb", rs[0].get("peak_rss_mb"))))
    return got


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", default=ROOT)
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--policy", choices=(LOOSE, STRICT, "both"), default="both")
    ap.add_argument("--launches", type=int, default=5, help="new processes per launch operation (0: none)")
    ap.add_argument("--json")
    ap.add_argument("--against", metavar="PATH", help="measure this checkout in turn with --repo and compare")
    ap.add_argument("--rounds", type=int, default=3, help="with --against")
    ap.add_argument("--one", nargs=3, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.one:
        one(a.repo, a.days, *a.one)
        return 0
    if a.against:
        out = compare(a, ["--runs", str(a.runs), "--days", str(a.days), "--seed", str(a.seed), "--policy", a.policy,
                          "--launches", str(a.launches)])
    else:
        sys.path.insert(0, os.path.abspath(a.repo))
        out = {"repo": os.path.abspath(a.repo), "os": platform.platform(), "python": platform.python_version(),
               "seed": a.seed, "corpora": []}
        print("%s | Python %s | %s" % (out["os"], out["python"], out["repo"]))
        for policy in (LOOSE, STRICT) if a.policy == "both" else (a.policy,):
            out["corpora"].append(run(a.repo, a.runs, a.days, a.seed, policy, a.launches))
            show(out["corpora"][-1])
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
