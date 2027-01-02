"""A11: unchanged worklog calculations are used again, and nothing else is (chitragupta/worklogcache.py,
JiraWorklog.snapshot, jirapost.ensure_range).

Counts instead of seconds: how many days are read from their raw events, how often the shared inputs are read, which
files a view writes. Every answer that used a stored timeline is compared with one made from the raw files alone, and
the folder-by-folder decision with the whole-day one it replaced (`reference`). Synthetic data only (ABC-…, acme.test);
Jira is a fake and nothing reaches a host, Slack or a model.
"""
import datetime as dt
import json
import os
import random
import shutil
import tempfile
import unittest
from unittest import mock

from tests.support import rmtree
from tests.test_a07_eligibility import COMPAT, DEV, DONE, STRICT, Strict, pr
from tests.test_worklog_attribution import A, B, C, D, ME, REPO, WT2, iso

DAYS = ["2026-11-01", "2026-11-02", "2026-11-03", D]
BRANCH_A, BRANCH_C = "feature/ABC-1001-cache", "feature/ABC-1003-retry"


def plain(x):
    return json.loads(json.dumps(x, sort_keys=True, default=str))


class Speed(Strict):
    """Four work days: ABC-1001 and ABC-1003 are yours, each with a PR of yours every day."""

    def setUp(self):
        super().setUp()
        self.jira({A: (DEV, True, []), B: (DEV, False, []), C: (DEV, True, [])})
        self.my_branch(A, BRANCH_A)
        self.my_branch(C, BRANCH_C)
        self.daily_prs()
        for day in DAYS:
            self.turn("s1", 10, 0, 60, BRANCH_A, "Continue the cache change.", day=day)
            self.turn("s2", 10, 30, 60, "main", "Look at how the release handles it.", repo=WT2, day=day)
            self.turn("s1", 14, 0, 30, BRANCH_C, "Switch my work to ABC-1003.", day=day)
            self.lines(A, [(10, 0, 11, 0, "Updated the order form validation.")], day=day)
            self.lines(C, [(14, 0, 14, 30, "Traced where the retry stopped.")], day=day)

    def daily_prs(self, **kw):
        self.prs([pr(10 * n + k, t, day=day, **kw) for n, day in enumerate(DAYS) for k, t in enumerate((A, C))])

    # ------------------------------------------------------------------ what is measured
    def counted(self, fn):
        """(fn(), the days read from their raw events, {what: how often} of the shared inputs)."""
        from chitragupta import agent, jiraworklog, worklogattr
        days, n = [], {}
        real = agent.Agent.day_events

        def read(s, day, *a, **k):
            if os.path.isdir(os.path.dirname(self.raw(day))):  # a day without events is no work
                days.append(day)
            return real(s, day, *a, **k)

        def count(obj, name):
            fn_ = getattr(obj, name)

            def f(*a, **k):
                n[name] = n.get(name, 0) + 1
                return fn_(*a, **k)
            return mock.patch.object(obj, name, f)
        with mock.patch.object(agent.Agent, "day_events", read), count(worklogattr, "ledgers"), \
                count(worklogattr, "Evidence"), count(jiraworklog, "load_cal"), count(agent, "Agent"):
            return fn(), sorted(days), n

    def range(self, **kw):
        from chitragupta import jirapost
        return jirapost.ensure_range(DAYS, self.cfg(), **kw)

    def clean(self):
        """The drafts as a home without any stored timeline gives them, the saved drafts untouched."""
        from chitragupta import worklogcache
        folder, aside = worklogcache.folder(), tempfile.mkdtemp(prefix="cg-aside-")
        self.addCleanup(rmtree, aside)
        if os.path.isdir(folder):
            shutil.copytree(folder, os.path.join(aside, "t"))
        worklogcache.clear()
        out = self.range(stored=False)
        self.assertFalse(os.path.isdir(folder))
        if os.path.isdir(os.path.join(aside, "t")):
            shutil.copytree(os.path.join(aside, "t"), folder)
        return plain(out)

    def agree(self, reread):
        """The drafts shown now equal clean ones, and exactly the days `reread` were read again. -> the drafts."""
        got, days, _ = self.counted(self.range)
        self.assertEqual(days, sorted(reread))
        self.assertEqual(plain(got), self.clean())
        return got

    def raw(self, day, name="s1.jsonl"):
        from chitragupta import common
        return common.wl("raw", day, name)

    def swap(self, path, old, new):
        """Replace the file by one of the same size and time."""
        st = os.stat(path)
        with open(path, "rb") as f:
            data = f.read()
        self.assertIn(old, data)
        self.assertEqual(len(old), len(new))
        with open(path, "wb") as f:
            f.write(data.replace(old, new))
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual((os.stat(path).st_size, os.stat(path).st_mtime_ns), (st.st_size, st.st_mtime_ns))


# =============================================================================== A11-AC02

class AC02SharedWork(Speed):
    def test_a_range_reads_its_shared_inputs_once_and_makes_no_call(self):
        _, days, n = self.counted(lambda: self.range(rebuild=True))
        self.assertEqual(n, {"ledgers": 1, "Evidence": 1, "load_cal": 1, "Agent": 1})
        self.assertEqual(len(days), len(set(days)))  # each day at most once, carried days included
        self.assertEqual((self.forbidden, self.model_calls), ([], []))

    def test_an_unchanged_range_reads_no_day_again_and_says_the_same(self):
        first = self.range(rebuild=True)
        for rebuild in (False, True):
            again, days, _ = self.counted(lambda: self.range(rebuild=rebuild))
            self.assertEqual(days, [])
            self.assertEqual(plain(again), plain(first))
        self.assertEqual(sum(e["minutes"] for d in first for e in d["entries"]), 300)
        self.assertTrue(all(e["comment"] for d in first for e in d["entries"]))

    def test_the_days_shown_alone_or_together_are_the_same(self):
        from chitragupta import jirapost, jiraworklog
        together = self.range(rebuild=True)
        for d in together:
            self.assertEqual(plain(jirapost.ensure(d["day"], self.cfg(), rebuild=True)), plain(d))
        pvs = jiraworklog.previews(DAYS)
        for day in DAYS:
            alone = jiraworklog.preview(day)
            self.assertEqual({k: v for k, v in pvs[day].items() if k not in ("text", "delivery")},
                             {k: v for k, v in alone.items() if k not in ("text", "delivery")})

    def test_a_view_writes_nothing(self):
        from chitragupta import common, jiraworklog, worklogcache
        from chitragupta.dashboard import api

        def files():
            return sorted((os.path.join(p, fn), os.stat(os.path.join(p, fn)).st_mtime_ns)
                          for p, _, fs in os.walk(common.home()) for fn in fs)
        before = files()
        jiraworklog.preview(D)
        jiraworklog.previews(DAYS)
        api.worklog_preview(D, self.cfg())
        self.assertEqual(files(), before)
        self.assertFalse(os.path.exists(worklogcache.folder()))
        self.range()  # /cg:worklog: a command of yours
        before = files()
        self.turn("s1", 16, 0, 20, BRANCH_A)  # a stale entry, and a view that finds it so
        before = [f for f in before if f[0] != self.raw(D)] + [f for f in files() if f[0] == self.raw(D)]
        jiraworklog.preview(D)
        self.assertEqual(files(), sorted(before))

    def test_a_pr_that_proves_the_time_needs_no_ticket_record(self):
        from chitragupta import jiraworklog
        self.set_cfg(lambda c: c["jira_worklog"]["attribution"].update(pr_policy=COMPAT))
        self.jira({A: (DONE, True, []), C: (DEV, True, [])})
        self.turn("s4", 16, 0, 30, "main", "Prepare the PR for ABC-1001.")
        with mock.patch.object(jiraworklog.JiraWorklog, "_ticket_repos", side_effect=AssertionError("read")):
            self.assertIn(A, [e["issue_key"] for e in self.range()[-1]["entries"]])

    def test_the_snapshot_ends_with_the_request(self):
        jwl = self.agent().jwl
        with self.assertRaises(RuntimeError):
            with jwl.snapshot():
                jwl.attribution(D)
                raise RuntimeError
        self.assertIsNone(jwl._snap)


# =============================================================================== A11-AC03

class AC03Changes(Speed):
    """Sessions s1 and s2 go on every day, so each day also depends on its sessions' files of the day before."""

    def setUp(self):
        super().setUp()
        self.first = plain(self.range(rebuild=True))

    def changed(self, got):
        return [d["day"] for d, was in zip(plain(got), self.first) if d["hash"] != was["hash"]]

    def test_a_turn_on_the_last_day(self):
        self.turn("s1", 16, 0, 20, BRANCH_A, "Work on ABC-1001: the missing check.")
        self.assertEqual(self.changed(self.agree([D])), [D])

    def test_a_pick_on_the_first_day_reaches_the_days_that_carry_it(self):
        """The folder on main has no choice of its own: it follows yesterday's pick for as long as carry_days says."""
        self.pick("active: %s 10:00 ABC-1003 in %s" % (DAYS[0], WT2))
        got = self.agree([])  # no raw event changed: no day is read again, every day is decided again
        self.assertEqual(self.changed(got), DAYS)
        self.set_cfg(lambda c: c["jira_worklog"]["attribution"].update(carry_days=1))
        got = self.range()
        self.assertEqual(plain(got), self.clean())
        held = [any(h["state"] == "pending" for h in d["held"]) for d in got]
        self.assertEqual(held, [False, False, True, True])  # the independent later days are as without the pick

    def test_a_file_replaced_with_the_same_size_and_time(self):
        self.swap(self.raw(DAYS[1]), b"feature/ABC-1001-cache", b"feature/ABC-1003-cache")
        self.assertIn(DAYS[1], self.changed(self.agree([DAYS[1], DAYS[2]])))

    def test_a_deleted_row_and_a_deleted_file(self):
        with open(self.raw(DAYS[1]), "rb") as f:
            rows = f.read().splitlines(True)
        with open(self.raw(DAYS[1]), "wb") as f:
            f.write(b"".join(rows[:5] + rows[13:]))
        self.assertIn(DAYS[1], self.changed(self.agree([DAYS[1], DAYS[2]])))
        os.remove(self.raw(DAYS[1]))
        self.agree([DAYS[1], DAYS[2]])

    def test_the_tail_of_the_day_before_names_the_first_turn(self):
        """A session that runs past the start of the day: its next day depends on yesterday's prompt too."""
        self.turn("night", 23, 0, 30, "main", "Work on ABC-1001: the missing check.", day=DAYS[2])
        self.turn("night", 9, 0, 30, "main", "Keep going.", day=D)
        with open(self.raw(D, "night.jsonl"), "rb") as f:
            rows = f.read().splitlines(True)[1:]  # no prompt of its own
        with open(self.raw(D, "night.jsonl"), "wb") as f:
            f.write(b"".join(rows))
        self.agree([DAYS[2], D])
        self.swap(self.raw(DAYS[2], "night.jsonl"), b"Work on ABC-1001", b"Work on ABC-1003")
        self.agree([DAYS[2], D])

    def test_a_time_only_session(self):
        from chitragupta import common
        p = common.wl("raw", D, "time", "home.jsonl")
        os.makedirs(os.path.dirname(p))
        with open(p, "w", encoding="utf-8") as f:
            for m in (0, 10, 20):
                f.write(json.dumps({"ts": iso(D, 17, m), "event": "user-prompt", "session_id": "home", "ticket": A,
                                    "ticket_src": "prompt", "intent": ["switch", A, []]}) + "\n")
        self.agree([D])
        self.swap(p, b"ABC-1001", b"ABC-1003")
        self.agree([D])

    def test_what_a_day_looks_up_outside_its_files(self):
        """An Epic is never a turn's ticket; an ignored folder's events don't count; both without a changed raw file."""
        from chitragupta import common
        # No folder of these events has a card yet: a new card of a named ticket is noticed.
        common.write_json(common.hp("data", "jira", C + ".json"), {"card": {"type": "Epic"}})
        self.agree([DAYS[0], DAYS[1], DAYS[2], D])
        folder = tempfile.mkdtemp(prefix="cg-repo-")
        self.addCleanup(rmtree, folder)
        self.turn("s5", 17, 0, 30, "main", "Work on ABC-1001 here.", repo=folder.replace("\\", "/"))
        self.agree([D])
        with open(os.path.join(folder, ".worklog-ignore"), "w"):
            pass
        self.agree([D])

    def test_settings(self):
        for change in (lambda c: c.update(day_starts_at="04:00"),
                       lambda c: c.update(ticket_prefixes=["ABC", "XYZ"]),
                       lambda c: c["capture_scope"].update(exclude_paths=[WT2]),
                       lambda c: c["profile"]["accounts"].append(
                           {"provider": "jira", "instance": "acme.test", "id": "jira-second"})):
            self.set_cfg(change)
            self.agree(DAYS)
            self.agree([])

    def test_another_home_another_clock_another_build(self):
        from chitragupta import common, worklogcache as W
        files, cfg = W.raw(D), self.cfg()
        now = W.key(D, files, cfg)
        self.assertEqual(W.key(D, files, cfg), now)
        self.assertTrue(W.load(D, now, self.agent().capture_rule))
        with mock.patch.object(common, "home", return_value="C:/other/home"):
            self.assertNotEqual(W.key(D, files, cfg), now)
        with mock.patch.object(common, "day_bounds", return_value=("other", "bounds")):
            self.assertNotEqual(W.key(D, files, cfg), now)
        with mock.patch.object(W.time, "tzname", ("Elsewhere", "Elsewhere")):
            self.assertNotEqual(W.key(D, files, cfg), now)
        with mock.patch.object(W, "_CODE", ["another build"]):
            self.assertNotEqual(W.key(D, files, cfg), now)
        self.assertIsNone(W.load(D, W.key(DAYS[0], files, cfg), self.agent().capture_rule))
        files["day"]["s1.jsonl"] = None  # locked by another program: neither used nor stored
        self.assertIsNone(W.key(D, files, cfg))

    def test_a_home_copied_with_its_cache_uses_none_of_it(self):
        from chitragupta import common
        copy = tempfile.mkdtemp(prefix="cg-copy-")
        self.addCleanup(rmtree, copy)
        shutil.copytree(common.home(), copy, dirs_exist_ok=True)
        with mock.patch.dict(os.environ, {"CHITRAGUPTA_HOME": copy}):
            self.assertEqual(common.home(), os.path.abspath(copy))
            _, days, _ = self.counted(self.range)
        self.assertEqual(days, DAYS)

    def test_evidence_is_never_stored(self):
        """A PR by someone else, an unlinked branch, a changed Jira record: seen at once, no day read again."""
        self.daily_prs(by=["github", "github.com", "202"])
        self.assertEqual([e for d in self.agree([]) for e in d["entries"]], [])
        self.daily_prs()
        self.assertEqual(self.changed(self.agree([])), [])
        self.jira({A: (DEV, False, []), C: (DEV, True, [])})
        self.assertNotIn(A, [e["issue_key"] for d in self.agree([]) for e in d["entries"]])

    def test_a_long_run_notices_evidence_replaced_with_the_same_size_and_time(self):
        """The background run keeps one JiraWorklog: a ledger swapped under it is read again, without a changed stat."""
        from chitragupta import common
        jwl = self.agent().jwl
        self.assertIn("allocated", [r["state"] for r in jwl.attribution(D)["intervals"]])
        self.swap(common.hp("data", "activity", "shop-api-0000aaaa.json"), b'"101"', b'"202"')
        self.assertNotIn("allocated", [r["state"] for r in jwl.attribution(D)["intervals"]])
        self.assertEqual(jwl.ledger_reads, 2)
        jwl.attribution(D)
        self.assertEqual(jwl.ledger_reads, 2)


# =============================================================================== A11-AC04

class AC04SameAnswers(Speed):
    """Random homes: every way to an answer gives the same one."""
    KEYS = [A, B, C, "ABC-1004"]
    SAY = ["Continue the change.", "Switch my work to %s.", "Work on %s: the missing check.", "Does %s have the same bug?",
           "Compare %s with ABC-1001.", "Look at how %s works.", "Prepare the PR for %s.", "/cg:ticket %s",
           "See https://acme.test/browse/%s for context.", "Why?\n<pasted_content>Shop / ABC-1002 / %s</pasted_content>"]

    def setUp(self):
        super().setUp()
        self.r = None

    def home_of(self, seed):
        """Sessions side by side, checkouts, picks, `time:` lines, statuses that move, late and foreign PRs, commits,
        Jira worklogs and comments; the lines of every raw file in random order, their times fixed."""
        from chitragupta import common
        r = self.r = random.Random(seed)
        shutil.rmtree(common.wl("raw"))
        issues = {}
        for k in self.KEYS:
            hist, st = [], r.choice([DEV, DONE, "To Do"])
            for h in sorted(r.sample(range(8, 19), r.randrange(0, 3))):
                new = r.choice([x for x in (DEV, DONE, "Ready for QA") if x != st])
                hist.append((h, 0, st, new))
                st = new
            issues[k] = (st, r.random() < .8, hist)
        self.jira(issues, read_at=iso(D, r.choice([12, 19]), 0))
        self.prs([pr(n, r.choice(self.KEYS), r.randrange(9, 19), day=r.choice(DAYS), by=["github", "github.com", r.choice(
            ["101", "101", "101", "202"])]) for n in range(r.randrange(4, 14))])
        for day in DAYS:
            for s in range(r.randrange(1, 4)):
                self.session(day, "%s-%d" % (day, s))
        cal = {"active": {}, "time": {}}
        for day in DAYS:
            for _ in range(r.randrange(0, 3)):
                cal["active"].setdefault(day, []).append(dict(
                    {"start": "%02d:%s" % (r.randrange(9, 17), r.choice(["00", "30"])), "ticket": r.choice(self.KEYS)},
                    **({"ctx": r.choice([REPO, WT2])} if r.random() < .8 else {})))
            if r.random() < .4:
                cal["time"][day] = [{"ticket": r.choice(self.KEYS), "minutes": 30, "text": "Synced with the team.",
                                     "start": "%02d:15" % r.randrange(9, 16)}]
        common.write_json(common.hp("data", "calendar.json"), cal)
        if r.random() < .6:
            self.evening(worklogs=[(r.choice(self.KEYS), r.randrange(9, 16), 0, r.choice([15, 45]), ME)],
                         comments=[(r.choice(self.KEYS), r.randrange(9, 16), 0, "Looked at it.", ME)])

    def session(self, day, sid):
        r, repo, minute = self.r, self.r.choice([REPO, WT2]), self.r.randrange(9 * 60, 15 * 60)
        for _ in range(r.randrange(2, 7)):
            say = r.choice(self.SAY)
            branch = r.choice([BRANCH_A, BRANCH_C, "main", "release/2026.11", "feature/ABC-1002-x", "fix/retry"])
            n = r.choice([10, 15, 30, 45])
            self.turn(sid, *divmod(minute, 60), n, branch, say % r.choice(self.KEYS) if "%s" in say else say, repo, day)
            minute += n + r.choice([0, 5, 25])
            if minute > 20 * 60:
                break
        with open(self.raw(day, sid + ".jsonl"), "rb") as f:
            rows = f.read().splitlines(True)
        r.shuffle(rows)
        with open(self.raw(day, sid + ".jsonl"), "wb") as f:
            f.write(b"".join(rows))

    def reference(self, day):
        """attribution() as it was decided before: every day whole, the carried days replayed one after another, the
        shared inputs new for each."""
        from chitragupta import common, jiraworklog as J, worklogattr as W
        jwl = self.agent().jwl
        until = common.now() if day == D else None
        ivs, cal = jwl.intervals(day, until), J.load_cal()
        contexts = {i["ctx"] for i in ivs if i.get("ctx")}
        left, history = W.settings(jwl.cfg)["carry_days"], []

        def resolver(d, carried):
            return W.Resolver(jwl.cfg, d, ev=W.Evidence(jwl.cfg), prs=W.PRIndex(jwl.cfg), cal=cal, carried=carried,
                              verify=jwl.verified_branch, link=jwl.branch_link, scope=lambda t: set(jwl.ticket_repos(t)))
        for n in range(1, J.CARRY_CAP_DAYS + 1):
            d = (dt.date.fromisoformat(day) - dt.timedelta(days=n)).isoformat()
            got, ctls = jwl.intervals(d), jwl.controls(d)
            history.append((d, [i for i in got if i["ctx"] in contexts], [c for c in ctls if c["ctx"] in contexts]))
            if got or J.T.day_kind(d, cal, jwl.ts) in ("workday", "half_day"):
                left -= 1
            if left <= 0:
                break
        carried = {}
        for d, got, ctls in reversed(history):
            res = resolver(d, dict(carried)).resolve(got, ctls, contexts)
            for ctx in res["seen"]:
                carried.pop(ctx, None)
            carried.update(res["final"])
        return resolver(day, carried).resolve(ivs, jwl.controls(day, until))

    def test_random_homes_in_both_policies(self):
        minutes = kept = 0
        for policy in (STRICT, COMPAT):
            self.set_cfg(lambda c: c["jira_worklog"]["attribution"].update(pr_policy=policy))
            for seed in range(6):
                with self.subTest(policy=policy, seed=seed):
                    from chitragupta import common
                    self.home_of(seed)
                    shutil.rmtree(common.hp("data", "jira", "worklog-drafts"), ignore_errors=True)
                    got = self.agree(self.counted(lambda: self.range(stored=False))[1])  # nothing stored fits this home
                    minutes += sum(e["minutes"] for d in got for e in d["entries"])
                    kept += sum(h["minutes"] for d in got for h in d["held"])
                    for day in DAYS:
                        jwl = self.agent().jwl
                        res = jwl.attribution(day, common.now() if day == D else None)
                        want = self.reference(day)
                        self.assertEqual(plain(res["intervals"]), plain(want["intervals"]))
                        self.assertEqual(plain(res["final"]), plain(want["final"]))
                    self.session(D, "late")  # late work, a late proof and an edit on top of the stored days
                    self.prs([pr(50, k, day=D) for k in self.KEYS])
                    got = self.agree([D])
                    if got[-1]["entries"]:
                        from chitragupta import jirapost
                        jirapost.edit(D, jirapost.entry_id(got[-1]["entries"][0]), self.cfg(), time_spent="25m",
                                      comment="Reviewed the change.")
                        self.agree([])
        self.assertGreater(minutes, 1000)
        self.assertGreater(kept, 1000)

    def test_a_folder_is_decided_again_for_another_carried_selection(self):
        """_decided shares an answer only for a selection the resolver can't tell apart."""
        from chitragupta import jiraworklog as J, worklogattr as W
        sel = {"ticket": A, "since": iso(DAYS[0], 10, 0), "source": "confirmed", "branch": BRANCH_A, "bind": False}

        def key(**kw):
            return J._selection_key(dict(sel, **kw), W)
        for other in ({"ticket": C}, {"since": iso(DAYS[1], 10, 0)}, {"branch": BRANCH_C}, {"branch": None}, {"bind": True},
                      {"source": "only"}):
            self.assertNotEqual(key(**other), key(), other)
        for same in ({"source": "switch"}, {"source": "carried", "hold": True}, {"by": "s1|0"}):  # how it was made
            self.assertEqual(key(**same), key(), same)
        self.assertEqual(key(source="only", branch=BRANCH_C), key(source="branch", branch=None))  # holds on no branch
        self.assertIsNone(J._selection_key(None, W))

    def test_session_file_order_is_independent_of_directory_listing(self):
        from chitragupta import worklogcache as W
        listed = W._listed
        with mock.patch.object(W, "_listed", side_effect=lambda path: sorted(listed(path))):
            forward = W.raw(D)
        with mock.patch.object(W, "_listed", side_effect=lambda path: sorted(listed(path), reverse=True)):
            reverse = W.raw(D)
        a = self.agent()
        self.assertGreater(len(forward["day"]), 1)
        self.assertEqual(a.day_events(D), a.day_events(D, reverse))
        self.assertEqual(W.key(D, forward, a.cfg), W.key(D, reverse, a.cfg))

    def test_stored_rows_are_the_rows(self):
        from chitragupta import worklogcache as W
        for seed in range(4):
            self.home_of(seed)
            for day in DAYS:
                a = self.agent()
                files, seen = W.raw(day), []
                turns, ctls = a.jwl._read_timeline(day, files, seen.extend)
                key = W.key(day, files, a.cfg)
                W.keep({day: W.entry(day, key, turns, ctls, *W.depends(seen, a.capture_rule))})
                self.assertEqual(W.load(day, key, a.capture_rule), (turns, ctls))
                self.assertEqual(json.dumps(a.day_events(day), default=str),
                                 json.dumps(self.agent().day_events(day, files), default=str))


# =============================================================================== A11-AC05

class AC05RecoveryAndPosting(Speed):
    def entry_path(self, day=D):
        from chitragupta import worklogcache
        return os.path.join(worklogcache.folder(), day + ".jsonl")

    def ledger(self):
        from chitragupta import common, jirapost
        return common.read_text(jirapost.ledger_path())

    def test_a_damaged_old_or_half_written_entry_is_rebuilt(self):
        self.range()
        fj = self.fake_jira()
        self.assertTrue(self.post(self.range()[-1]["hash"])["ok"])
        ledger, posted = self.ledger(), len(fj.posts)
        self.range()
        with open(self.entry_path(), "rb") as f:
            good = f.read()
        head, _, body = good.partition(b"\n")
        version = json.loads(head)["v"]
        older = json.dumps(dict(json.loads(head), v=version - 1)).encode() + b"\n" + body
        cases = {"empty": b"", "half": good[:len(good) // 2], "no body": head, "text": b"not json\n[]", "a list": b"[]\n[]",
                 "older": older, "other rows": head + b"\n" + body.replace(b"main", b"qain"),
                 "no fields": json.dumps({"v": version}).encode() + b"\n" + body}
        for name, data in cases.items():
            with self.subTest(name):
                self.assertNotEqual(data, good)
                with open(self.entry_path(), "wb") as f:
                    f.write(data)
                self.agree([D])
                with open(self.entry_path(), "rb") as f:
                    self.assertEqual(f.read(), good)
        self.assertEqual((self.ledger(), len(fj.posts)), (ledger, posted))

    def test_an_interrupted_write_costs_only_time(self):
        from chitragupta.safety import paths
        real, wrote = paths.write_bytes, []

        def stop(path, data, caller=""):
            if len(wrote) == 2:
                raise OSError("the disk is full")
            wrote.append(path)
            return real(path, data, caller)
        with mock.patch.object(paths, "write_bytes", stop):
            first = self.range()
        self.assertEqual(plain(first), self.clean())
        got, days, _ = self.counted(self.range)
        self.assertEqual(len(days), len(DAYS) - 2)
        self.assertEqual(plain(got), plain(first))
        self.agree([])

    def test_the_folder_stays_small(self):
        from chitragupta import worklogcache as W
        os.makedirs(W.folder())
        for n in range(60):
            day = (dt.date(2026, 8, 1) + dt.timedelta(days=n)).isoformat()
            with open(self.entry_path(day), "wb") as f:
                f.write(b"{}\n")
        with open(self.entry_path(D) + ".1.2.tmp", "wb"):
            pass
        os.utime(self.entry_path(D) + ".1.2.tmp", (0, 0))
        self.range()
        names = sorted(os.listdir(W.folder()))
        self.assertEqual(len(names), W.KEEP)
        self.assertTrue(set(d + ".jsonl" for d in DAYS) <= set(names))
        W.prune(before=DAYS[2])  # the background run: never longer than the raw events
        self.assertEqual(sorted(os.listdir(W.folder())), [DAYS[2] + ".jsonl", D + ".jsonl"])

    def test_the_background_run_removes_what_outlived_its_events(self):
        self.range()
        self.clock("2026-12-20", 12, 0)
        self.agent().prune()
        self.assertFalse(os.path.exists(self.entry_path()))

    def test_a_forged_timeline_reaches_no_post(self):
        """What a stored entry says is never what a post stands on: it works the day out from the raw events."""
        from chitragupta import worklogcache as W
        self.range()
        with open(self.entry_path(), "rb") as f:
            head, _, body = f.read().partition(b"\n")
        rows = json.loads(body)
        end = rows[0]["fields"].index("end")
        for r in rows[0]["rows"]:
            r[end] = (dt.datetime.fromisoformat(r[end]) + dt.timedelta(hours=2)).isoformat()
        body = json.dumps(rows, separators=(",", ":")).encode()
        head = json.dumps(dict(json.loads(head), body=W.hashlib.sha256(body).hexdigest()), sort_keys=True).encode()
        with open(self.entry_path(), "wb") as f:
            f.write(head + b"\n" + body)
        d = self.range()[-1]
        self.assertNotEqual(d["hash"], self.clean()[-1]["hash"])  # the review was misled ...
        self.range()
        fj = self.fake_jira()
        res = self.post(d["hash"])  # ... and still nothing can be added on it
        self.assertFalse(res["ok"])
        self.assertIn("changed since you reviewed it", res["error"])
        self.assertEqual(fj.jobs, [])

    def test_a_warm_draft_is_checked_again_when_you_post(self):
        """Changed, revoked and posted already: each is noticed at the post although every day is stored."""
        cases = {
            "more work": lambda: self.turn("s1", 16, 0, 20, BRANCH_A),
            "same size and time": lambda: self.swap(self.raw(D), b"feature/ABC-1001-cache", b"feature/ABC-1002-cache"),
            "the PR is someone else's": lambda: self.daily_prs(by=["github", "github.com", "202"]),
            "the project is gone": lambda: self.set_cfg(lambda c: c["profile"].update(jira_projects=["XYZ"])),
            "another account": lambda: self.set_cfg(lambda c: c["profile"]["accounts"][0].update(id="jira-new")),
            "the rule changed": lambda: self.set_cfg(
                lambda c: c["jira_worklog"]["attribution"].update(pr_policy=COMPAT)),
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.again()
                self.range()
                d = self.range()[-1]
                self.assertTrue(d["entries"])
                fj = self.fake_jira()
                change()
                res = self.post(d["hash"])
                self.assertFalse(res["ok"])
                self.assertEqual((fj.jobs, self.ledger()), ([], ""))

    def test_every_post_reads_jira_first_and_a_posted_entry_never_goes_twice(self):
        from chitragupta import jirapost
        self.range()
        d = self.range()[-1]
        fj = self.fake_jira()
        self.assertTrue(self.post(d["hash"])["ok"])
        self.assertEqual(fj.jobs[0], "jira-worklog-check")
        self.assertEqual(len(fj.posts), len(d["entries"]))
        warm, days, _ = self.counted(self.range)
        self.assertEqual(days, [])
        groups = jirapost.ledger_groups(D)
        self.assertEqual({(e["issue_key"], 1) for e in warm[-1]["entries"]}, set(groups))
        self.assertIn("[in Jira", jirapost.table([warm[-1]], self.cfg()))
        self.assertNotIn("[to post", jirapost.table([warm[-1]], self.cfg()))
        again = self.post(self.range()[-1]["hash"])
        self.assertEqual({r["status"] for r in again["results"]}, {"skipped-already-posted"})
        self.assertEqual(len(fj.posts), len(d["entries"]))
        # a day nothing was posted for, and Jira holds a worklog the review didn't count: the check stops the add
        other = self.range()[1]
        fj.remote[A].append({"id": "555", "started": iso(DAYS[1], 10, 0), "time_spent": "20m", "author": {"account_id": ME}})
        res = self.post(other["hash"], day=DAYS[1])
        self.assertEqual([r["status"] for r in res["results"] if r["issue_key"] == A], ["failed"])

    def test_a_receipt_written_while_the_days_were_worked_out_shows(self):
        """The ledger is read after the previews: a post that ended meanwhile is never shown as still to do."""
        from chitragupta import jirapost, jiraworklog
        e = next(x for x in self.range()[-1]["entries"] if x["issue_key"] == A)
        self.turn("s1", 16, 0, 30, BRANCH_A)
        real = jiraworklog.previews

        def meanwhile(*a, **k):
            out = real(*a, **k)
            jirapost._ledger_put(e["hash"], {"day": D, "issue_key": A, "time_spent": e["time_spent"], "started": e["started"],
                                             "status": "posted", "worklog_id": "70009", "measured": e["measured"],
                                             "windows": e["windows"]})
            return out
        with mock.patch.object(jiraworklog, "previews", meanwhile):
            got = self.range()[-1]
        self.assertEqual([(jirapost.entry_id(x), x["minutes"]) for x in got["entries"] if x["issue_key"] == A],
                         [(A, e["minutes"]), (A + "#2", 30)])  # posted as it was, and only the new half hour is offered


# =============================================================================== the benchmark

class Benchmark(unittest.TestCase):
    def test_an_emptier_draft_is_refused(self):
        from scripts import bench_worklog as W
        entry = {"issue_key": W.DEV[0], "minutes": 500, "comment": "Checked it.", "hash": "x"}
        with self.assertRaises(SystemExit):
            W.check([{"day": "2026-11-02", "entries": []}], 14, 7, W.STRICT)
        with self.assertRaises(SystemExit):
            W.check([{"day": "2026-11-02", "entries": [entry]}], 1, 1, W.LOOSE)

    def test_the_corpora_are_deterministic_and_differ_only_in_the_rule(self):
        from scripts import bench_worklog as W
        a = W.dataset_signature(days=2, seed=7, policy=W.STRICT)
        self.assertEqual(a, W.dataset_signature(days=2, seed=7, policy=W.STRICT))
        self.assertNotEqual(a, W.dataset_signature(days=2, seed=7, policy=W.LOOSE))

    def test_the_percentile_is_the_nearest_rank(self):
        from scripts import bench_worklog as W
        self.assertEqual((W._pct(range(1, 21), 95), W._pct([3, 1, 2], 95), W._pct([5], 95)), (19, 3, 5))


if __name__ == "__main__":
    unittest.main()
