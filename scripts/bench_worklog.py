"""Benchmark the Jira worklog draft path on a busy synthetic 14-day home (stdlib only, synthetic data only).

    python scripts/bench_worklog.py [--repo PATH] [--runs 5] [--days 14] [--seed 7] [--json out.json]

--repo: the checkout whose `chitragupta` package is measured (default: this one), so the same script measures the code
before a change (e.g. `git archive main | tar -x -C <dir>`) and after it on the same dataset.

Everything runs in a temporary data home (CHITRAGUPTA_HOME): never a real one. The clock is frozen at the last day's
19:30. Jira, the Git hosts and the model are never called: their entry points are replaced by counters that fail the
run if anything is called. Operations, each over the whole day range:

  cold      no saved drafts and no condensed-line cache: build every day's draft (jirapost.ensure, rebuild)
  warm      drafts saved: show them again (jirapost.ensure)
  unchanged the same inputs: rebuild every draft (/cg:worklog draft)
  change    one turn added to one ticket on the last day: show the drafts again (the change must appear)

Reported per operation: median and p95 wall time over --runs, and for one run the files read (common.read_json and
open() of data-home files), PR-ledger reads, Agent constructions and the Jira / Git-host / model calls (always 0).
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
import sys
import tempfile
import time

BASE_DAY = "2026-11-02"  # a Monday; the range runs over consecutive calendar days
PREFIX = "ABC"
ME = "jira-me"
GH_ME = {"provider": "github", "instance": "github.com", "id": "101", "login": "me-dev"}
REPOS = ["shop-api", "shop-web", "shop-jobs"]
COMPLETED = 100  # completed tickets with measured PR preparation on the last day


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


def config():
    return {"ticket_prefixes": [PREFIX], "day_starts_at": "07:00",
            "capture_scope": {"include_paths": [], "exclude_paths": []},
            "mcp": {"daily_call_budget": 10, "jira": {"enabled": True, "worklog_post": True}},
            "profile": {"accounts": [{"provider": "jira", "instance": "acme.test", "id": ME}, GH_ME],
                        "jira_projects": [PREFIX]},
            "jira_worklog": {"attribution": {"dev_statuses": ["In Development"],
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


def make_home(home, days, seed):
    """Write the synthetic dataset into `home` (a data home). Deterministic for (days, seed) on one machine."""
    from chitragupta import common, profile
    from chitragupta.store import Store
    rnd = random.Random(seed)
    cfg = config()
    _write(os.path.join(home, ".worklog", "config.json"), json.dumps(cfg))
    cfg = common.load_config()
    dl = _days(days)
    last = dl[-1]
    root = "C:/work/"
    for day in dl:
        for s in range(6):
            sid = "%s-s%d" % (day, s)
            rows = []
            repo = root + REPOS[s % len(REPOS)] + ("-wt2" if s == 5 else "")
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
              "Prepare the PR for %s." % key, root + "shop-api")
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
    common.write_json(common.hp("data", "jira", "_worklog", "tickets.json"),
                      {"v": 1, "read_at": _iso(last, 19, 0), "binding": ME, "complete": True, "error": None,
                       "issues": out})
    sig = profile.signature(cfg)
    for n, name in enumerate(REPOS):
        items = {}
        for k in range(150):
            num = 1000 * (n + 1) + k
            key = "%s-%d" % (PREFIX, 2000 + k) if (name == "shop-api" and k < COMPLETED) else "%s-%d" % (PREFIX, 5000 + k)
            created = _iso(last, 18, 0) if (name == "shop-api" and k < COMPLETED) else _iso("2026-10-01", 12, 0)
            items[str(num)] = {"state": "open", "title": "%s change %d" % (key, k), "url": "", "created_at": created,
                               "branch": "feature/%s-prep" % key, "target": "main",
                               "by": ["github", "github.com", "101"]}
        common.write_json(common.hp("data", "activity", "%s-0000aaaa.json" % name), {
            "v": 1, "repo": {"id": "github:github.com/acme/" + name, "path": root + name, "name": name, "key": name,
                             "provider": "github", "instance": "github.com"},
            "profile_sig": sig, "window_start": "2026-10-01", "commits": {"status": "ok", "items": {}},
            "prs": {"status": "ok", "fetched_at": _iso(last, 19, 0), "account": "github:github.com:101",
                    "items": items}})
    st = Store()
    for tk in ("ABC-1001", "ABC-1003"):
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


def dataset_signature(days=2, seed=7):
    """sha256 of the generated dataset's files (paths and contents) in a throwaway home; the same (days, seed) gives
    the same signature."""
    home, user = tempfile.mkdtemp(prefix="cg-bench-"), tempfile.mkdtemp(prefix="cg-bench-user-")
    saved = {k: v for k, v in os.environ.items() if k.startswith(("CHITRAGUPTA_", "WORKLOG_"))}
    try:
        _isolate(home, user)
        make_home(home, days, seed)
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


class Counters:
    """Replace the outbound entry points with counters (any call fails the run) and count reads."""

    def __init__(self, home):
        import builtins
        from chitragupta import agent, common, extract, mcpjobs
        from chitragupta.safety import commands
        self.home = os.path.normcase(os.path.abspath(home))
        self.n = {}
        self.saved = [(mcpjobs, "run", mcpjobs.run), (extract, "call_claude", extract.call_claude),
                      (commands, "run", commands.run), (common, "read_json", common.read_json),
                      (builtins, "open", builtins.open), (agent.Agent, "__init__", agent.Agent.__init__)]
        me = self

        def outbound(name):
            def f(*a, **k):
                me.bump(name)
                raise RuntimeError("benchmark: %s must not be called" % name)
            return f
        mcpjobs.run, extract.call_claude, commands.run = outbound("jira/mcp"), outbound("model"), outbound("git-host")
        real_rj, real_open, real_init = common.read_json, builtins.open, agent.Agent.__init__

        def read_json(path, default=None):
            me.bump("read_json")
            if "activity" in str(path).replace("\\", "/").split("/"):
                me.bump("ledger reads")
            return real_rj(path, default)

        def opened(file, mode="r", *a, **k):
            if isinstance(file, str) and "r" in mode and os.path.normcase(os.path.abspath(file)).startswith(me.home):
                me.bump("files opened")
            return real_open(file, mode, *a, **k)

        def init(s, *a, **k):
            me.bump("agents")
            return real_init(s, *a, **k)
        common.read_json, builtins.open, agent.Agent.__init__ = read_json, opened, init

    def bump(self, k):
        self.n[k] = self.n.get(k, 0) + 1

    def take(self):
        n, self.n = self.n, {}
        return n

    def close(self):
        for obj, name, val in self.saved:
            setattr(obj, name, val)


def _pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, int(round(p / 100.0 * len(xs) + 0.5)) - 1))]


def run(repo, runs, days, seed):
    sys.path.insert(0, os.path.abspath(repo))
    home, user = tempfile.mkdtemp(prefix="cg-bench-"), tempfile.mkdtemp(prefix="cg-bench-user-")
    _isolate(home, user)
    try:
        from chitragupta import common, jirapost
        dl = make_home(home, days, seed)
        frozen = _at(dl[-1], 19, 30)
        common.now = lambda: frozen
        cfg = common.load_config()
        drafts = common.hp("data", "jira", "worklog-drafts")
        cache = common.wl("cache", "condense")
        last = dl[-1]

        def drafts_of(rebuild=False):  # what `/cg:worklog --from --to` runs (a per-day loop before ensure_range)
            if hasattr(jirapost, "ensure_range"):
                return jirapost.ensure_range(dl, cfg, rebuild=rebuild)
            return [jirapost.ensure(d, cfg, rebuild=rebuild) for d in dl]

        def cold():
            shutil.rmtree(drafts, ignore_errors=True)
            shutil.rmtree(cache, ignore_errors=True)
            return drafts_of(rebuild=True)

        def warm():
            return drafts_of()

        def unchanged():
            return drafts_of(rebuild=True)

        state = {"k": 0}

        def change():
            state["k"] += 1
            rows = []
            _turn(rows, "change-%d" % state["k"], _at(last, 18, 0), 20, "feature/ABC-1001-work",
                  "Work on ABC-1001: one more check.", "C:/work/shop-api")
            _write(common.wl("raw", last, "change.jsonl"), "".join(json.dumps(r) + "\n" for r in rows))
            out = drafts_of()
            return out, {e["issue_key"]: e["minutes"] for e in out[-1]["entries"]}

        def undo_change():  # back to the unchanged state before the next run (not timed)
            os.remove(common.wl("raw", last, "change.jsonl"))
            jirapost.ensure(last, cfg)

        cold()  # import and first-touch costs stay out of the measurements
        c = Counters(home)
        res = {}
        try:
            base = before = None
            for name, fn, after in (("cold", cold, None), ("warm", warm, None), ("unchanged", unchanged, None),
                                    ("change", change, undo_change)):
                times, counts = [], None
                for _ in range(runs):
                    c.take()
                    t0 = time.perf_counter()
                    out = fn()
                    times.append(time.perf_counter() - t0)
                    counts = counts or c.take()
                    if after:
                        after()
                if name == "cold":
                    base = {d["day"]: d["hash"] for d in out}
                    before = {e["issue_key"]: e["minutes"] for e in out[-1]["entries"]}
                if name == "change":
                    out, mins = out
                    counts["change visible"] = int(mins.get("ABC-1001", 0) > before.get("ABC-1001", 0))
                if name == "unchanged":
                    counts["same as cold"] = int({d["day"]: d["hash"] for d in out} == base)
                for k in ("jira/mcp", "model", "git-host"):
                    counts.setdefault(k, 0)
                res[name] = {"median_s": round(statistics.median(times), 4), "p95_s": round(_pct(times, 95), 4),
                             "runs": runs, "counts": counts}
        finally:
            c.close()
        size = {"days": len(dl), "raw events": sum(sum(1 for _ in open(os.path.join(dp, fn), encoding="utf-8"))
                                                    for dp, _, fs in os.walk(common.wl("raw")) for fn in fs),
                "tickets in the Jira read": len(common.read_json(common.hp("data", "jira", "_worklog",
                                                                           "tickets.json"))["issues"]),
                "PR ledgers": len(REPOS), "PRs": 150 * len(REPOS), "completed-ticket intervals": COMPLETED}
        return {"repo": os.path.abspath(repo), "os": platform.platform(), "python": platform.python_version(),
                "seed": seed, "dataset": size, "results": res}
    finally:
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(user, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    out = run(a.repo, a.runs, a.days, a.seed)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1)
    print("%s | Python %s | %s" % (out["os"], out["python"], out["repo"]))
    print("dataset: " + ", ".join("%s %s" % (v, k) for k, v in out["dataset"].items()))
    print("%-10s %9s %9s  %s" % ("operation", "median s", "p95 s", "counts (one run)"))
    for k, r in out["results"].items():
        print("%-10s %9.3f %9.3f  %s" % (k, r["median_s"], r["p95_s"],
                                        ", ".join("%s %s" % (n, v) for n, v in sorted(r["counts"].items()))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
