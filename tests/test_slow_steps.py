"""The parts of a background run that can take minutes (repositories, ticket and release checks, the activity ledger):
each one stops in time, the next run goes on with what is left, and git is asked once for what many tickets or branches
need. Synthetic repositories, each written by one `git fast-import` (tickets ABC-…, *@acme.test).
"""
import datetime as dt
import json
import os
import subprocess
import tempfile
import time
import unittest
import zlib
from unittest import mock

from tests.support import Isolated, rmtree, write_config

TZ = dt.timezone(dt.timedelta(hours=5, minutes=30))
DAY0 = dt.datetime(2026, 9, 1, 9, 0, tzinfo=TZ)
NOW = DAY0 + dt.timedelta(days=60)
ME, OTHER, SECOND = "test@acme.test", "other@acme.test", "second@acme.test"
ROLES = ("qa", "uat")


class Shop:
    """commit() … write(): a repository whose branches are local and, as after a fetch, on origin too."""

    def __init__(self, path):
        self.path, self.name = path.replace("\\", "/"), os.path.basename(path)
        self.out, self.tips, self.up, self.sha, self.day, self.subject = [], {}, {}, {}, {}, {}

    def commit(self, branch, subject, day, who=OTHER, start=None, merge=None, text=None, date=None):
        """-> the commit's number. A new branch begins at commit `start`. The same `text` is the same patch."""
        n = len(self.up) + 1
        up = [x for x in (self.tips.get(branch) or start, merge) if x]
        when = date or DAY0 + dt.timedelta(days=day, seconds=n)
        body = text or "work %d\n" % n
        w = "%s <%s> %d +0530" % (who.split("@")[0], who, int(when.timestamp()))
        self.out += ["commit refs/heads/%s\nmark :%d\nauthor %s\ncommitter %s\ndata %d\n%s\n" % (
            branch, n, w, w, len(subject.encode()), subject)]
        self.out += ["%s :%d\n" % ("merge" if i else "from", x) for i, x in enumerate(up)]
        self.out += ["M 100644 inline f%s.txt\ndata %d\n%s\n" % (zlib.crc32(body.encode()) if text else n, len(body), body)]
        self.up[n], self.tips[branch], self.day[n], self.subject[n] = up, n, when, subject
        return n

    def write(self):
        git = lambda *a, **k: subprocess.run(["git", "-C", self.path] + list(a), check=True, capture_output=True, **k)  # noqa: E731
        if not os.path.isdir(self.path):
            os.makedirs(self.path)
            git("init", "-q", "-b", "main")
            with open(os.path.join(self.path, ".git", "config"), "a", encoding="utf-8") as f:
                f.write('[remote "origin"]\n\turl = https://github.com/acme-test/%s.git\n' % self.name)
        refs = ["reset refs/remotes/origin/%s\nfrom :%d\n\n" % (b, n) for b, n in self.tips.items()]
        marks = os.path.join(self.path, ".git", "marks")
        git("fast-import", "--quiet", "--force", "--export-marks=" + marks, input="".join(self.out + refs).encode())
        with open(marks, encoding="ascii") as f:
            self.sha = {int(m[1:]): s for m, s in (line.split() for line in f)}
        return self

    def holds(self, head):
        """Every commit of this head, itself included, from what was written: the truth to compare with."""
        got, stack = set(), [head]
        while stack:
            n = stack.pop()
            if n not in got:
                got.add(n)
                stack += self.up[n]
        return got

    def move(self, branch, subject="somebody else's work"):
        """One more commit on a base branch, as a fetch brings it in."""
        self.commit(branch, subject, 55)
        self.write()


class Case(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        self.tmp = tempfile.mkdtemp(prefix="cg-slow-")
        self.addCleanup(rmtree, self.tmp)
        self.calls = []  # the git commands asked for, without their hardening

    def shop(self, name="shop-api"):
        return Shop(os.path.join(self.tmp, name))

    def counted(self, answer=None):
        """Note every git call. `answer(args)` may stand in for git's (rc, stdout, stderr)."""
        from chitragupta import gitro
        real = gitro.run

        def run(cfg, repo, args, **kw):
            self.calls.append([os.path.basename(repo)] + list(args))
            got = answer(list(args)) if answer else None
            return got if got is not None else real(cfg, repo, args, **kw)
        return mock.patch.object(gitro, "run", run)

    def kinds(self, *names):
        return [c for c in self.calls if c[1] in names]


class OneReadForEveryTicket(Case):
    """release.shared_prs: which qa / uat PRs of other branches carry a ticket's commits."""

    def setUp(self):
        super().setUp()
        s = self.s = self.shop()
        for d in range(0, 50, 2):
            s.commit("main", "ABC-9%02d daily work" % d, d)
        for b in ROLES:
            s.commit(b, "base for " + b, 1, start=1)
        self.tickets, self.prs = {}, {}
        for i, day in enumerate((5, 18, 30, 41)):
            key = "ABC-%d" % (1001 + i)
            self.tickets[key] = [s.commit("feature/" + key, "%s part %d" % (key, k), day, who=ME, start=s.tips["main"],
                                          text="%s change %d\n" % (key, k)) for k in range(2)]
        for i, (day, key) in enumerate([(8, None), (12, "ABC-1001"), (22, None), (26, "ABC-1002"), (44, "ABC-1003"), (46, None)]):
            self.pr("int/%d" % i, "qa", day, key)

    def pr(self, branch, into, day, key=None):
        """A PR of somebody else from a branch cut from its target, with a ticket's branch merged into it."""
        s = self.s
        s.commit(branch, "start of " + branch, day, start=s.tips[into])
        if key:
            s.commit(branch, "bring in " + key, day, merge=s.tips["feature/" + key])
        head = s.commit(branch, "end of " + branch, day)
        return self.merge(branch, into, day + 1, head)

    def merge(self, branch, into, day, head):
        n = len(self.prs) + 1
        merge = self.s.commit(into, "Merged PR %d" % n, day, merge=head)
        self.prs[n] = {"number": n, "title": branch, "source": branch, "target": into, "state": "merged", "head": head,
                       "merge_commit": merge, "merged_at": self.s.day[merge].isoformat()}
        return n

    def repo(self, prs=None):
        from chitragupta import gittrack
        cfg = {"watched_repos": [self.s.path], "ticket_prefixes": ["ABC"]}
        data = gittrack.RepoData("synthetic")
        for n, p in (prs or self.prs).items():
            data.prs[str(n)] = dict(p, head=self.s.sha.get(p["head"], p["head"]))
        for key, own in self.tickets.items():
            data.branches["feature/" + key] = {"ticket": key, "own": [{"date": self.s.day[n].isoformat()} for n in own]}
        return gittrack.Repo(cfg, self.s.path, data, NOW)

    def x(self, r, key):
        """The ticket's delivery entry of this repository, as delivery.compute writes its rows."""
        pids = r.patch_ids([self.s.sha[n] for n in self.tickets[key]])
        return {"branches": [{"branch": "feature/" + key}],
                "rows": [{"id": pids[self.s.sha[n]][:12], "shas": [self.s.sha[n][:9]], "subject": self.s.subject[n],
                          "date": self.s.day[n].isoformat()} for n in self.tickets[key]]}

    def ask(self, r, keys=None, caches=None):
        """{ticket: {PR: commits it carries}}"""
        from chitragupta import release
        xs = {key: self.x(r, key) for key in keys or self.tickets}
        self.calls[:] = []
        return {key: {p["number"]: p["carries"] for p in release.shared_prs(x, r, ROLES, (caches or {}).get(key, {}))}
                for key, x in xs.items()}

    def truth(self, copies=()):
        """The same from the graph. `copies`: {commit: the ticket commit it is a copy of}."""
        copies, out = dict(copies), {}
        for key, own in self.tickets.items():
            out[key] = {}
            for n, p in self.prs.items():
                got = {copies.get(c, c) for c in self.s.holds(p["head"])} & set(own)
                if got:
                    out[key][n] = len(got)
        return out

    def test_one_read_answers_every_ticket_and_pr(self):
        self.s.write()
        r = self.repo()
        with self.counted():
            got = self.ask(r)
        self.assertEqual(got, self.truth())
        self.assertEqual([got[k] for k in self.tickets], [{n: 2 for n in (2, 3, 4, 5, 6)}, {n: 2 for n in (4, 5, 6)}, {5: 2, 6: 2}, {}])
        self.assertEqual(len(self.calls), 2)  # which heads are here, then their commits: it was one per ticket and PR

    def test_the_next_run_asks_nothing(self):
        self.s.write()
        r, caches = self.repo(), {key: {} for key in self.tickets}
        first = self.ask(r, caches=caches)
        with self.counted():
            self.assertEqual(self.ask(self.repo(), caches=caches), first)
        self.assertEqual(self.calls, [])
        self.assertEqual([len([k for k in c if k != "_used"]) for c in caches.values()], [6, 4, 2, 2])  # PRs since each ticket began

    def test_a_copy_counts_by_its_patch_never_by_its_subject_alone(self):
        s, own = self.s, self.tickets["ABC-1002"]
        pick = s.commit("pick/uat", s.subject[own[0]], 33, start=s.tips["uat"], text="ABC-1002 change 0\n")
        s.commit("pick/uat", s.subject[own[1]], 33, text="ABC-1002 something else\n")
        self.merge("pick/uat", "uat", 34, s.tips["pick/uat"])
        s.write()
        self.assertEqual(self.ask(self.repo()), self.truth({pick: own[0]}))
        self.assertEqual(self.ask(self.repo(), ["ABC-1002"])["ABC-1002"][7], 1)

    def test_an_older_ticket_is_found_whoever_asked_first(self):
        self.s.write()
        r = self.repo()
        with self.counted():
            got = self.ask(r, ["ABC-1004", "ABC-1003", "ABC-1002", "ABC-1001"])
        self.assertEqual(got, self.truth())
        self.assertEqual(len(self.calls), 3)  # the second ticket began earlier: once more, and then for all of them

    def test_a_ticket_with_more_than_a_thousand_commits_after_it(self):
        """The old read stopped after 1,000 commits, and "not carried" was kept."""
        for i in range(1100):
            self.s.commit("main", "daily work %d" % i, 50)
        self.s.commit("int/late", "main into int/late", 51, start=self.s.tips["qa"], merge=self.s.tips["main"])
        n = self.merge("int/late", "qa", 52, self.s.tips["int/late"])
        self.s.write()
        self.assertEqual(self.ask(self.repo())["ABC-1001"][n], 2)

    def test_a_wrong_clock_hides_nothing(self):
        s = self.s
        s.commit("int/clock", "from a computer with a wrong clock", 47, start=s.tips["qa"], date=DAY0 - dt.timedelta(days=900))
        s.commit("int/clock", "another way there", 47, merge=s.commit("side", "side", 47, start=s.tips["qa"]))
        n = self.merge("int/clock", "qa", 48, s.tips["int/clock"])
        s.write()
        got = self.ask(self.repo())
        self.assertEqual(got, self.truth())
        self.assertEqual(got["ABC-1001"][n], 2)

    def test_a_head_that_is_not_fetched_yet_is_asked_about_again(self):
        """The Git host lists a PR before its commits are here. "It carries nothing" was kept for good."""
        later = self.shop("later")
        for x in ("out", "tips", "up", "day", "subject"):
            setattr(later, x, type(getattr(self.s, x))(getattr(self.s, x)))
        self.s.write()
        here, self.s = self.s, later
        n = self.pr("int/new", "qa", 50, "ABC-1004")
        later.write()
        self.assertEqual(later.sha[1], here.sha[1])
        new, caches = later.sha[self.prs[n]["head"]], {"ABC-1004": {}}
        listed = {**self.prs, n: dict(self.prs[n], head=new)}
        self.s = here
        with self.counted():
            self.assertEqual(self.ask(self.repo(listed), ["ABC-1004"], caches), {"ABC-1004": {}})
        self.assertEqual(len([k for k in caches["ABC-1004"] if new[:12] in k]), 0)
        self.s = later  # fetched
        self.assertEqual(self.ask(self.repo(), ["ABC-1004"], caches), {"ABC-1004": {n: 2}})

    def test_a_failed_read_is_no_answer_and_is_not_tried_for_every_ticket(self):
        from chitragupta import release
        self.s.write()
        r, caches = self.repo(), {key: {} for key in self.tickets}
        xs = {key: self.x(r, key) for key in self.tickets}
        for ok in (0, 1):  # the first call fails, then the second
            r.shared.clear()
            self.calls[:] = []
            with self.subTest(ok), self.counted(lambda a: None if len(self.calls) <= ok else (124, "", "timeout after 90s")):
                for key, x in xs.items():
                    with self.assertRaises(OSError):
                        release.shared_prs(x, r, ROLES, caches[key])
            self.assertEqual(len(self.calls), ok + 1)
            self.assertEqual([{k: v for k, v in c.items() if k != "_used"} for c in caches.values()], [{}] * 4)


class Shops(Case):
    """A few repositories, each with qa, main and branches of yours for ABC-1001 to ABC-1004."""
    NAMES = ["shop-a", "shop-b", "shop-c"]
    BRANCHES = 4

    def setUp(self):
        super().setUp()
        self.shops = {n: self.build(n) for n in self.NAMES}
        self.state, self.read = {}, []
        os.makedirs(os.path.join(self.home, "data", "tickets"), exist_ok=True)
        for i in range(4):
            with open(os.path.join(self.home, "data", "tickets", "ABC-%d.json" % (1001 + i)), "w", encoding="utf-8") as f:
                json.dump({"id": "ABC-%d" % (1001 + i), "last": NOW.date().isoformat()}, f)
        self.config = {"watched_repos": [self.shops[n].path for n in self.NAMES], "git_author_emails": [ME], "github_remote": "",
                       "push_enabled": False, "ticket_prefixes": ["ABC"], "git": {"allow_fetch": False},
                       "branching": {"repos": {n: {"strategy": "qa-only", "pr_source": "git"} for n in self.NAMES}}}
        write_config(self.home, self.config)

    def build(self, name):
        s = self.shop(name)
        s.commit("main", "start", 0)
        s.commit("qa", "base for qa", 1, start=1)
        for i in range(self.BRANCHES):
            b = "feature/ABC-%d-%s" % (1001 + i % 4, "abcdefghijklmnop"[i])
            s.commit(b, "ABC-%d first" % (1001 + i % 4), 10 + i, who=ME, start=s.tips["qa"])
            s.commit(b, "ABC-%d second" % (1001 + i % 4), 11 + i, who=SECOND)
        return s.write()

    def tracker(self, late=None, cfg=None, state=None, **kw):
        from chitragupta import gittrack
        from chitragupta.store import Store
        tr = gittrack.Tracker(cfg or self.config, self.state if state is None else state, Store(), now=NOW, late=late, **kw)
        real = tr.refresh_repo

        def refresh_repo(path, **k):
            self.read.append(os.path.basename(path))
            return real(path, **k)
        tr.refresh_repo = refresh_repo
        return tr

    def refresh(self, late=None, repos=None, **kw):
        self.read[:] = []
        tr = self.tracker(late, **kw)
        return tr.refresh(repos)

    FACTS = ("tip", "remote_tip", "parent", "parent_ref", "parent_role", "fork_sha", "ahead", "behind", "unpushed", "ticket", "own",
             "status", "_sig")

    def facts(self, r):
        return {b: {k: rec.get(k) for k in self.FACTS} for b, rec in r.data.branches.items()}


class Repositories(Shops):
    """Tracker.refresh"""
    BRANCHES = 2

    def test_what_a_run_has_no_time_for_comes_first_in_the_next(self):
        rx = self.refresh()
        self.assertEqual((self.read, "repos_left" in self.state), (self.NAMES, False))
        before = self.facts(rx["shop-b"])
        self.shops["shop-b"].move("qa")
        rx = self.refresh(late=lambda: len(self.read) >= 1)
        self.assertEqual(self.read, ["shop-a"])
        self.assertEqual(self.state["repos_left"], {"repos": ["shop-a", "shop-b", "shop-c"], "cut": "shop-a"})  # its PRs were still to come
        self.assertEqual(sorted(rx), self.NAMES)
        b = rx["shop-b"]
        self.assertTrue(b.kept)
        self.assertEqual(self.facts(b), before)                                          # as the last read left it
        self.assertEqual(b.sha("origin/qa"), self.shops["shop-b"].sha[self.shops["shop-b"].tips["qa"]])  # the target is today's
        rx = self.refresh(late=lambda: len(self.read) >= 2)
        self.assertEqual((self.read, self.state["repos_left"]["repos"]), (["shop-a", "shop-b"], ["shop-b", "shop-c"]))
        rx = self.refresh()
        self.assertEqual((self.read, "repos_left" in self.state), (["shop-b", "shop-c", "shop-a"], False))
        self.assertEqual({r.kept for r in rx.values()}, {False})
        self.assertEqual({rec["behind"] for rec in rx["shop-b"].data.branches.values()}, {1})

    def test_a_repository_never_read_waits_for_its_turn(self):
        rx = self.refresh(late=lambda: len(self.read) >= 1)
        self.assertEqual(sorted(rx), ["shop-a"])
        rx = self.refresh(late=lambda: len(self.read) >= 2)
        self.assertEqual((self.read, sorted(rx)), (["shop-a", "shop-b"], ["shop-a", "shop-b"]))
        self.assertEqual(sorted(self.refresh()), self.NAMES)

    def test_a_repository_git_cannot_list_is_not_taken_for_empty(self):
        self.refresh()
        with self.counted(lambda a: (124, "", "timeout after 60s") if a[0] == "for-each-ref" else None):
            self.assertEqual(self.refresh(late=lambda: True), {})
        self.assertEqual(self.state["repos_left"]["repos"], self.NAMES)

    def test_a_read_that_stops_between_branches_goes_on_there(self):
        """A first read of hundreds of branches takes longer than one run has: it used to start again every time."""
        from chitragupta import gittrack
        whole = {n: self.facts(r) for n, r in self.refresh(state={}).items()}
        rmtree(os.path.join(self.home, "data", "git"))
        real, done, runs = gittrack.Tracker.commit_facts, [], 0

        def facts(tr, r, rec, *rest):
            done.append(rec["branch"])
            return real(tr, r, rec, *rest)
        with mock.patch.object(gittrack.Tracker, "commit_facts", facts):
            while not runs or "repos_left" in self.state:
                runs += 1
                limit = 3 * runs  # three branches are worked out in each run
                rx = self.refresh(late=lambda: len(done) >= limit)
                self.assertEqual(len(done), min(limit, 6))  # it stops in the middle, and none is worked out twice
        self.assertEqual(runs, 3)
        self.assertEqual({x: self.facts(r) for x, r in rx.items()}, whole)

    def test_a_read_that_stops_between_reflogs_goes_on_there(self):
        whole = self.facts(self.refresh(state={})["shop-a"])
        rmtree(os.path.join(self.home, "data", "git"))
        reflogs = lambda: [c for c in self.kinds("log") if "-g" in c]  # noqa: E731
        with self.counted():
            rx = self.refresh(late=lambda: len(reflogs()) >= 2)
            self.assertEqual((self.state["repos_left"]["cut"], rx["shop-a"].cut, self.facts(rx["shop-a"])), ("shop-a", True, {}))
            self.calls[:] = []
            self.assertEqual(self.facts(self.refresh()["shop-a"]), whole)
        self.assertEqual(len([c for c in reflogs() if c[0] == "shop-a"]), 4)  # HEAD, and three of the four local branches

    def test_the_fetch_of_an_interrupted_repository_is_not_tried_again_at_once(self):
        """An unreachable remote takes minutes. Its repository would never get to its branches."""
        from chitragupta import gittrack
        fetched = []
        with mock.patch.object(gittrack.Tracker, "maybe_fetch", lambda tr, path, *a: fetched.append(os.path.basename(path))):
            for late, want in ((lambda: len(fetched) >= 1, ["shop-a"]), (None, ["shop-b", "shop-c"]), (None, self.NAMES)):
                fetched[:] = []
                self.refresh(late)
                self.assertEqual(sorted(fetched), want)
            self.state["repos_left"] = {"repos": ["shop-b"], "cut": "shop-b"}
            fetched[:] = []
            self.refresh(repos=[self.shops["shop-b"].path], force_fetch=True)  # /cg:check fetches what it was asked for
        self.assertEqual(fetched, ["shop-b"])

    def test_a_check_of_some_repositories_leaves_the_others_in_the_queue(self):
        self.refresh()
        self.state["repos_left"] = {"repos": ["shop-c", "shop-a", "shop-b"], "cut": "shop-c"}
        self.refresh(repos=[self.shops["shop-a"].path])
        self.assertEqual(self.state["repos_left"], {"repos": ["shop-c", "shop-b"], "cut": "shop-c"})


class MovedBase(Shops):
    """One commit on qa made every branch cut from it ask git four things again. Only how far it is behind can change."""
    NAMES = ["shop-a"]
    BRANCHES = 6

    def moved(self, **kw):
        """The branch facts after qa moved, and the same worked out from nothing."""
        self.refresh()
        self.shops["shop-a"].move("qa")
        self.calls[:] = []
        with self.counted(kw.pop("answer", None)):
            got = self.facts(self.refresh(**kw)["shop-a"])
        calls = list(self.calls)
        rmtree(os.path.join(self.home, "data", "git"))
        self.assertEqual(got, self.facts(self.refresh(state={}, **kw)["shop-a"]))
        self.assertEqual({x["behind"] for x in got.values()}, {1})
        return got, calls

    def test_one_call_for_all_its_branches(self):
        got, calls = self.moved()
        self.assertEqual(len(got), 6)
        self.assertEqual([c[1] for c in calls if c[1] in ("rev-list", "merge-base")], [])
        self.assertEqual(len([c for c in calls if "ahead-behind" in " ".join(c)]), 1)
        self.assertLess(len(calls), 10)

    def test_an_older_git_counts_them_one_by_one(self):
        old = lambda a: (128, "", "fatal: unknown field name: ahead-behind") if "ahead-behind" in " ".join(a) else None  # noqa: E731
        _, calls = self.moved(answer=old)
        self.assertEqual(len([c for c in calls if c[1] == "rev-list"]), 6)

    def test_new_confirmed_emails_are_applied_as_before(self):
        self.refresh()
        self.shops["shop-a"].move("qa")
        both = dict(self.config, git_author_emails=[ME, SECOND])
        got = self.facts(self.refresh(cfg=both)["shop-a"])
        self.assertEqual({tuple(c["mine"] for c in x["own"]) for x in got.values()}, {(True, True)})


class Turns(Case):
    """Only two repositories are fetched in a run. When a run gets through a few of them only, none may be left out for good."""

    def test_every_repository_is_read_and_fetched_in_turn(self):
        from chitragupta import gittrack, store
        names = ["shop-%d" % i for i in range(9)]
        paths = [os.path.join(self.tmp, n) for n in names]
        for p in paths:
            os.makedirs(os.path.join(p, ".git"))
        cfg, state, read, fetched = {"ticket_prefixes": ["ABC"], "watched_repos": paths}, {}, [], []

        def refresh_repo(tr, path, fetch=True, **kw):
            read.append(os.path.basename(path))
            if fetch and tr._fetch_attempts < 2:  # as in maybe_fetch, when every one is due
                tr._fetch_attempts += 1
                tr.state["fetch_cursor"] = gittrack.storage_key(cfg, path)
                fetched.append(read[-1])
        with mock.patch.object(gittrack.Tracker, "refresh_repo", refresh_repo):
            for _ in range(15):
                began = len(read)
                gittrack.Tracker(cfg, state, store.Store(), late=lambda: len(read) - began >= 3).refresh()
        self.assertEqual({read.count(n) for n in names}, {5})
        self.assertEqual(sorted(set(fetched)), names)
        self.assertGreaterEqual(min(fetched.count(n) for n in names), 3)


class Activity(Case):
    def test_the_repositories_left_over_come_first_in_the_next_run(self):
        from chitragupta import activity, common
        paths = [os.path.join(self.tmp, n).replace("\\", "/") for n in ("shop-a", "shop-b", "shop-c")]
        for p in paths:
            os.makedirs(os.path.join(p, ".git"))
        write_config(self.home, {"watched_repos": paths, "ticket_prefixes": ["ABC"]})
        state, read = {}, []
        with mock.patch.object(activity, "refresh_repo", lambda cfg, pol, sig, window, path, *a, **k: read.append(path[-1])):
            for late, want, left in ((lambda: len(read) >= 1, "a", "bc"), (lambda: len(read) >= 1, "b", "ca"),
                                     (None, "cab", ""), (lambda: True, "", "abc"), (None, "abc", "")):
                read[:] = []
                activity.tick(None, common.load_config(), state, now=NOW, late=late)
                self.assertEqual(("".join(read), "".join(p[-1] for p in state.get("activity_left") or [])), (want, left))
        self.assertEqual(state, {})


class Clock:
    """Stands in for agent.py's `time`: it moves only when a test moves it."""

    def __init__(self):
        self.now = 5000.0

    def monotonic(self):
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


class Limits(Case):
    def agent(self, clock, due=lambda a: False):
        from chitragupta import agent
        write_config(self.home, {"ticket_prefixes": ["ABC"], "github_remote": ""})
        for p in (mock.patch.object(agent, "time", clock), mock.patch.object(agent.Agent, "message_due", due)):
            p.start()
            self.addCleanup(p.stop)
        return agent.Agent()

    def test_a_part_ends_on_time_but_gets_its_minute(self):
        clock = Clock()
        a = self.agent(clock)
        t0, minute = clock.now, 60
        for at, end in ((0, 5 * minute), (4.5 * minute, 5.5 * minute), (9 * minute, 10 * minute), (14.5 * minute, 15 * minute),
                        (16 * minute, 15 * minute)):  # never past the run's own time budget
            clock.now = t0 + at
            self.assertEqual(a.part_end(5 * minute) - t0, end, at)
        self.assertTrue(a.late(5 * minute)())
        clock.now = t0 + 2 * minute
        late = a.late(5 * minute)
        clock.now = t0 + 5 * minute - 1
        self.assertFalse(late())
        clock.now += 1
        self.assertTrue(late())

    def test_a_due_message_ends_it_and_is_looked_up_once_a_second(self):
        clock, asked, due = Clock(), [], []
        a = self.agent(clock, lambda a: asked.append(clock.now) or bool(due))
        late = a.late(300)
        for i in range(40):
            self.assertFalse(late())
            clock.now += 0.1
        self.assertLessEqual(len(asked), 5)
        due.append(1)
        clock.now += 1
        self.assertTrue(late())


class SlowDay(Shops):
    """The day this was written for: every git call takes ten seconds. A run used to be stopped after 20 minutes in the
    same place each time, with nothing saved."""
    NAMES = ["shop-a", "shop-b"]
    CALL_S = 10

    def run_once(self, clock):
        from chitragupta import agent, common, gitro
        real = gitro.run

        def run(*a, **kw):
            clock.now += self.CALL_S
            return real(*a, **kw)
        with mock.patch.object(agent, "time", clock), mock.patch.object(gitro, "run", run), \
                mock.patch.object(common, "now", return_value=NOW), mock.patch.object(agent.Agent, "message_due", lambda a: False):
            a = agent.Agent()
            began = clock.now
            a.run_branches()
            a._activity()
            a.checkpoint()
            return clock.now - began

    def test_a_run_without_time_for_repositories_asks_each_one_thing(self):
        """Their refs: the targets the tickets are checked against."""
        from chitragupta import agent, common, store
        with mock.patch.object(self, "CALL_S", 0):
            self.run_once(Clock())
        self.assertNotIn("repos_left", common.read_json(common.wl("state.json")))
        self.shops["shop-b"].move("qa")
        with mock.patch.multiple(agent, REPOS_BUDGET_S=0, ACTIVITY_BUDGET_S=0, PART_MIN_S=0), self.counted():
            self.run_once(Clock())
        self.assertEqual([c[1] for c in self.calls if c[0] == "shop-a"], ["for-each-ref"])
        self.assertEqual([c for c in self.calls if c[1] == "remote" or "-g" in c], [])  # shop-b: only its tickets, against the new qa
        state = common.read_json(common.wl("state.json"))
        self.assertEqual(state["repos_left"], {"repos": self.NAMES, "cut": ""})
        self.assertEqual([os.path.basename(p) for p in state["activity_left"]], self.NAMES)
        entry = lambda: common.read_json(store.ticket_path("ABC-1001"))["git"]["repos"]["shop-b"]  # noqa: E731
        self.assertEqual(entry()["evidence"]["targets"]["origin/qa"]["tip"], self.shops["shop-b"].sha[self.shops["shop-b"].tips["qa"]])
        self.assertEqual([b["behind"] for b in entry()["branches"]], [0])  # as the last read counted it ...
        with mock.patch.object(self, "CALL_S", 0), mock.patch("chitragupta.delivery.compute") as check:
            self.run_once(Clock())
        self.assertEqual([b["behind"] for b in entry()["branches"]], [1])  # ... until the repository has its turn
        check.assert_not_called()  # for a number alone no ticket is checked again

    def test_every_run_ends_in_time_and_all_the_work_gets_done(self):
        from chitragupta import common, store
        write_config(self.home, dict(self.config, releases={"enabled": True}))
        clock, took = Clock(), []
        for _ in range(12):
            took.append(self.run_once(clock))
            state = common.read_json(common.wl("state.json"))
            if not {"repos_left", "branches_left", "activity_left"} & set(state):
                break
        else:
            self.fail("still not done after %d runs: %s" % (len(took), took))
        self.assertLess(max(took), 15 * 60)  # five minutes to spare for the rest of the run
        self.assertGreater(len(took), 1)     # it is more than one run can do
        for key in ("ABC-1001", "ABC-1004"):
            tk = common.read_json(store.ticket_path(key))
            self.assertEqual(sorted(tk["git"]["repos"]), self.NAMES)
            self.assertTrue(tk["release"]["computed_at"])


if __name__ == "__main__":
    unittest.main()
