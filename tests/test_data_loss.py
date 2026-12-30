"""What was recorded stays recorded: a file another program holds, a damaged file, a run that lost its lock, text that
is not UTF-8, hooks writing at the same moment, a session part the model always refuses, TODOs of several days closed
in one run, and a session resumed after a week. Synthetic data only (ABC-…); the model is a stub."""
import contextlib
import datetime as dt
import errno
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from tests.support import Isolated, rmtree, write_config
from tests.test_tick_checkpoint import ITEM, TickCase

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T1, T2 = "ABC-1001", "ABC-1002"


@contextlib.contextmanager
def held(*held_paths, reads=None):
    """Other programs hold these files: opening one for reading is refused, `reads` times at most when given."""
    from chitragupta import common
    real, keys = open, {os.path.normcase(os.path.abspath(p)) for p in held_paths}
    left = [reads]

    def refuse(file, mode="r", *a, **k):
        if isinstance(file, (str, os.PathLike)) and "r" in mode and "+" not in mode and left[0] != 0 \
                and os.path.normcase(os.path.abspath(file)) in keys:
            if left[0]:
                left[0] -= 1
            raise PermissionError(errno.EACCES, "Permission denied", str(file))
        return real(file, mode, *a, **k)
    wait = getattr(common, "READ_WAIT_S", ()) if reads else ()
    with mock.patch("builtins.open", refuse), mock.patch.object(common, "READ_WAIT_S", wait, create=True):
        yield


def rd(path):
    with open(path, "rb") as f:
        return f.read()


def wr(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))


class Home(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        write_config(self.home, {"ticket_prefixes": ["ABC"], "jira_worklog": {"enabled": False}})

    def ticket(self, key=T1, n=40):
        from chitragupta import store
        s = store.Store()
        s.ticket(key)["items"] = {"i%d" % i: {"id": "i%d" % i, "kind": "finding", "title": "finding %d" % i,
                                              "date": "2026-10-01"} for i in range(n)}
        s.touch_ticket(key)
        s.save()
        return store.ticket_path(key)


class Files(Home):
    def test_a_held_file_is_not_an_empty_one_and_is_never_replaced(self):
        from chitragupta import common
        p = common.wl("things.json")
        self.assertEqual(common.read_json(p, {"none": 1}), {"none": 1})
        common.write_json(p, {"a": 1})
        with held(p):
            self.assertEqual(common.read_json(p), {})
            with self.assertRaises(common.Unreadable):
                common.read_json(p, strict=True)
        with self.assertRaises(common.Unreadable):  # free again, but this content was built without the old one
            common.write_json(p, {"b": 2})
        self.assertEqual(json.loads(rd(p)), {"a": 1})
        self.assertEqual(common.read_json(p), {"a": 1})
        common.write_json(p, {"a": 1, "b": 2})
        self.assertEqual(common.read_json(p), {"a": 1, "b": 2})

    @unittest.skipUnless(os.name == "nt", "only Windows refuses to open a file another program holds")
    def test_a_file_held_for_a_moment_is_waited_for(self):
        from chitragupta import common
        p = common.wl("things.json")
        common.write_json(p, {"a": 1})
        with held(p, reads=3):
            self.assertEqual(common.read_json(p), {"a": 1})

    def test_a_damaged_file_is_copied_before_it_is_started_again(self):
        from chitragupta import agent, common, store
        p = self.ticket()
        whole = rd(p)
        wr(p, whole[:-20])
        s = store.Store()
        s.ticket(T1)
        s.touch_ticket(T1)
        s.save()
        folder = common.wl("backups", "damaged")
        self.assertEqual([rd(os.path.join(folder, n)) for n in os.listdir(folder)], [whole[:-20]])
        a = agent.Agent()
        a.update_health()
        self.assertTrue([w for w in a.health["warnings"] if "damaged" in w and T1 + ".json" in w], a.health["warnings"])
        s.touch_ticket(T1)
        s.save()
        self.assertEqual(len(os.listdir(folder)), 1)  # once
        for p in (common.hp("data", "a", "same.json"), common.hp("data", "b", "same.json")):
            wr(p, "{" + p)
            common.read_json(p)
            common.write_json(p, {})
        self.assertEqual(len(os.listdir(folder)), 3)

    def test_a_ticket_that_cannot_be_read_keeps_its_items_and_the_others_are_saved(self):
        from chitragupta import common, store
        p = self.ticket()
        before = rd(p)
        s = store.Store()
        with held(p):
            with self.assertRaises(common.Unreadable):
                s.ticket(T1)
        s.ticket(T2)["items"]["x"] = {"id": "x", "kind": "finding", "title": "new", "date": "2026-10-02"}
        s.touch_ticket(T2)
        with self.assertRaises(common.Unreadable):  # the work on ABC-1001 was not done: not a clean save
            s.save()
        self.assertEqual(rd(p), before)
        self.assertEqual(list(common.read_json(store.ticket_path(T2))["items"]), ["x"])

    def test_one_record_that_cannot_be_written_does_not_stop_the_others(self):
        from chitragupta import common, store
        s = store.Store()
        for i in range(6):
            s.ticket("ABC-200%d" % i)
            s.touch_ticket("ABC-200%d" % i)
        real = common.write_json

        def full(path, *a, **k):
            if path.endswith("ABC-2003.json"):
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(path, *a, **k)
        with mock.patch.object(common, "write_json", full), self.assertRaises(OSError):
            s.save()
        self.assertEqual(store.Store.all_ticket_ids(), ["ABC-200%d" % i for i in (0, 1, 2, 4, 5)])

    def test_a_run_that_cannot_read_its_state_or_config_does_nothing(self):
        from chitragupta import agent, common
        self.assertEqual(agent.cmd_tick(), 0)  # the settings file in its current form
        state = {"sessions": {"s": {"files": {}}}, "transcripts_baselined": True}
        common.write_json(common.wl("state.json"), state)
        common.write_json(common.wl("health.json"), {"cost_by_day": {"2026-10-01": 1.5}})
        for name in ("state.json", "health.json", "config.json"):
            before = {n: rd(common.wl(n)) for n in ("state.json", "health.json", "config.json")}
            with self.subTest(name), held(common.wl(name)):
                self.assertEqual(agent.cmd_tick(), 1)
            self.assertEqual({n: rd(common.wl(n)) for n in before}, before, name)

    def test_a_damaged_config_stops_the_run_and_stays_as_it_is(self):
        from chitragupta import agent, common
        wr(common.wl("config.json"), "{not json")
        self.assertEqual(agent.cmd_tick(), 1)
        self.assertEqual(rd(common.wl("config.json")), b"{not json")
        self.assertIsInstance(common.load_config(), dict)  # hooks and pages go on with the defaults

    def test_what_was_posted_or_sent_never_looks_like_nothing(self):
        from chitragupta import common, jirapost, jiraworklog
        for path, load in ((jirapost.ledger_path(), jirapost.load_ledger), (jiraworklog.cal_path(), jiraworklog.load_cal),
                           (jiraworklog.sheet_path("2026-10-01"), lambda: jiraworklog.load_sheet("2026-10-01"))):
            self.assertFalse(load())
            common.write_json(path, {"entries": {"x": {"status": "posted"}}})
            with self.subTest(path), held(path), self.assertRaises(OSError):
                load()
            self.assertTrue(load())
        wr(jirapost.ledger_path(), "{not json")
        with self.assertRaises(OSError):
            jirapost.load_ledger()

    def test_a_page_whose_notes_cannot_be_read_waits(self):
        from chitragupta import common, render
        a, b = common.hp("tickets", T1, "README.md"), common.hp("tickets", T2, "README.md")
        for p in (a, b):
            render.write_view(p, "old\n" + render.NOTES_BLOCK)
            wr(p, rd(p).replace(render.NOTES_START.encode(), render.NOTES_START.encode() + b"\nask about the coupon"))
        with held(a):
            self.assertFalse(render.write_view(a, "new\n" + render.NOTES_BLOCK))
            self.assertTrue(render.write_view(b, "new\n" + render.NOTES_BLOCK))
        self.assertIn(b"old", rd(a))
        self.assertTrue(render.write_view(a, "new\n" + render.NOTES_BLOCK))
        for p in (a, b):
            self.assertIn(b"ask about the coupon", rd(p))
            self.assertIn(b"new", rd(p))

    def test_setup_never_replaces_a_claude_md_it_cannot_read(self):
        from chitragupta import plugin, setup
        p = plugin.claude_md_path()
        wr(p, "# My rules\n\nalways run the tests\n")
        with held(p):
            self.assertFalse(setup.install_block()["ok"])
        self.assertEqual(rd(p), b"# My rules\n\nalways run the tests\n")
        self.assertTrue(setup.install_block()["ok"])
        self.assertIn(b"always run the tests", rd(p))


class OtherEncodings(Home):
    """Files you or another program saved in the older Windows encoding, or as UTF-16."""

    def test_the_lines_that_are_utf8_stay_as_they_are(self):
        from chitragupta import common
        p = common.wl("n.txt")
        for data, text in (("a\r\né\r\n".encode("utf-8"), "a\né\n"), (b"Caf\xe9\r\n" + "naïve ✓\r\n".encode("utf-8"), None),
                           ("é ✓\r\n".encode("utf-16"), None), (b"", "")):
            wr(p, data)
            got = common.read_text(p)
            if text is not None:
                self.assertEqual(got, text)
            else:
                self.assertIn("✓", got)
                self.assertNotIn("\r", got)

    def test_your_notes_survive_and_the_run_goes_on(self):
        from chitragupta import common, render
        p = common.hp("tickets", T1, "README.md")
        render.write_view(p, "old\n" + render.NOTES_BLOCK)
        wr(p, rd(p).replace(render.NOTES_START.encode(), render.NOTES_START.encode() + b"\nCaf\xe9 release"))
        self.assertTrue(render.write_view(p, "new\n" + render.NOTES_BLOCK))
        self.assertIn(b" release", rd(p))
        self.assertIn("Caf", rd(p).decode("utf-8"))

    def test_sql_files_are_read_and_a_held_one_is_offered_again(self):
        from chitragupta import common, sources
        box = tempfile.mkdtemp(prefix="cg-sql-")
        self.addCleanup(rmtree, box)
        cfg, state = dict(common.load_config(), sql_folders=[box]), {}
        with mock.patch.object(sources, "sql_roots", return_value=[box]):
            self.assertEqual(sources.scan_sql(cfg, state), [])
            a, b = os.path.join(box, "ABC-1001.sql"), os.path.join(box, "ABC-1002.sql")
            wr(a, b"select 1 -- caf\xe9")
            wr(b, "select 2")
            with held(b):
                self.assertEqual([x["ticket"] for x in sources.scan_sql(cfg, state)], [T1])
            self.assertEqual([x["ticket"] for x in sources.scan_sql(cfg, state)], [T2])
            self.assertEqual(sources.scan_sql(cfg, state), [])

    def test_a_dropped_file_that_cannot_be_read_waits_and_the_others_are_filed(self):
        from chitragupta import agent, common, store
        names = ("ABC-1001_a.md", "ABC-1002_b.md", "ABC-1003_c.txt")
        for n in names:
            wr(common.hp("_drop", n), (b"# Caf\xe9 notes\n" if n.endswith(".txt") else b"# notes " + n.encode()) + b" about the coupon" * 5)
            os.utime(common.hp("_drop", n), (time.time() - 60,) * 2)
        a = agent.Agent()
        with held(common.hp("_drop", names[0])):
            with self.assertRaises(OSError):
                a.features.process_artifacts()
        self.assertEqual(os.listdir(common.hp("_drop")), [names[0]])
        a.features.process_artifacts()
        self.assertEqual(os.listdir(common.hp("_drop")), [])
        a.store.save()
        for t in (T1, T2, "ABC-1003"):
            arts = list(common.read_json(store.ticket_path(t))["artifacts"].values())
            self.assertIn(b"notes", rd(common.hp("tickets", t, "artifacts", arts[0]["stored"])))


class Appends(Isolated, unittest.TestCase):
    CODE = ("import sys, time, json\nfrom chitragupta import common\nw, n, start = int(sys.argv[1]), int(sys.argv[2]), "
            "float(sys.argv[3])\nwhile time.time() < start: pass\nfor i in range(n): "
            "common.append_line(common.wl('raw', '2026-10-01', 's.jsonl'), json.dumps({'w': w, 'i': i, 'pad': 'x' * (300 if "
            "i % 2 else 40000)}))\n")

    def setUp(self):
        self.isolate()

    def test_lines_written_at_the_same_moment_are_all_kept_whole(self):
        from chitragupta import common
        n, start = 150, time.time() + 1.5
        ps = [subprocess.Popen([sys.executable, "-c", self.CODE, str(w), str(n), str(start)], cwd=ROOT,
                               env=self.child_env()) for w in range(4)]
        self.assertEqual([p.wait(timeout=60) for p in ps], [0] * 4)
        rows = [json.loads(x) for x in rd(common.wl("raw", "2026-10-01", "s.jsonl")).splitlines()]
        self.assertEqual(len(rows), 4 * n)
        for w in range(4):
            self.assertEqual([r["i"] for r in rows if r["w"] == w], list(range(n)))

    def test_half_a_surrogate_pair_costs_one_character_not_the_line(self):
        from chitragupta import common
        p = common.wl("raw", "2026-10-01", "s.jsonl")
        common.append_line(p, "cut \ud83d here")
        common.append_line(p, "next")
        self.assertEqual(rd(p), b"cut ? here\nnext\n")
        common.write_text(common.wl("x.txt"), "cut \ud83d here")
        self.assertEqual(rd(common.wl("x.txt")), b"cut ? here")


class LostLock(Home):
    def take_over(self):
        """This run went quiet (the computer slept): another one takes the lock over, records something and ends."""
        from chitragupta import agent, common, store
        p = common.wl("locks", "agent.lock")
        old = time.time() - agent.LOCK_STALE_S - 60
        os.utime(p, (old, old))
        other = agent.Lock()
        self.assertTrue(other.acquire())
        s = store.Store()
        self.item(s, "from the other run")
        s.save()

    @staticmethod
    def item(s, name):
        s.ticket(T1)["items"][name] = {"id": name, "kind": "finding", "title": name, "date": "2026-10-02"}
        s.touch_ticket(T1)

    def items(self):
        from chitragupta import common, store
        return sorted(common.read_json(store.ticket_path(T1))["items"])

    def test_the_other_runs_work_is_never_overwritten(self):
        from chitragupta import agent, features
        self.ticket(n=1)

        def slow(fs, force=False, give_way=None):
            self.item(fs.store, "from this run")
            self.take_over()
        steps = []
        with mock.patch.object(features.Features, "curate_and_generate", slow), \
                mock.patch.object(agent.Agent, "close_days", lambda a: steps.append("close_days")):
            self.assertEqual(agent.cmd_tick(), 1)
        self.assertEqual(self.items(), ["from the other run", "i0"])
        self.assertEqual(steps, [])  # the next step doesn't start either

    def test_a_check_says_so_and_writes_nothing(self):
        from chitragupta import agent, common, gittrack
        self.ticket(n=1)
        common.write_json(common.wl("state.json"), {"x": 1})

        def refresh(tr, *a, **k):
            self.item(tr.store, "from this run")
            self.take_over()
            return {}
        with mock.patch.object(gittrack.Tracker, "refresh", refresh):
            self.assertIn("another run", agent.cmd_branch_check(T1).get("skipped", ""))
        self.assertEqual(self.items(), ["from the other run", "i0"])
        self.assertEqual(common.read_json(common.wl("state.json")), {"x": 1})

    def test_no_further_day_is_closed(self):
        from chitragupta import agent, store
        s = store.Store()
        for d in ("2026-10-01", "2026-10-02"):
            s.day(d)
            s.touch_day(d)
        s.save()
        tried = []

        def close(a, day):
            tried.append(day)
            raise agent.LockLost("another run")
        with mock.patch.object(agent.Agent, "_close_day", close), self.assertRaises(agent.LockLost):
            agent.Agent().close_days()
        self.assertEqual(tried, ["2026-10-01"])

    def test_a_lock_file_held_for_a_moment_is_still_this_runs(self):
        from chitragupta import agent
        lock = agent.Lock()
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        with held(lock.path, reads=2) if os.name == "nt" else contextlib.nullcontext():
            self.assertTrue(lock.held())


class Refused(TickCase):
    """A part of a session the model never answers for."""

    def run_hours(self, hours):
        from chitragupta import agent, common
        for _ in range(hours):
            self.off += dt.timedelta(hours=1)
            a = agent.Agent()
            a.ingest()
            a.run_extractions()
            self.assertTrue(a.save_store())
            agent.save_state(a)
        a.update_health()
        return a, common.read_json(common.wl("state.json"))["sessions"]

    def setUp(self):
        super().setUp()
        from chitragupta import common, extract
        self.off, real, self.texts, self.up = dt.timedelta(), common.now, [], True
        for p in (mock.patch.object(common, "now", lambda: real() + self.off),
                  mock.patch.object(extract, "call_claude", self.model)):
            p.start()
            self.addCleanup(p.stop)

    def model(self, kind, text, cfg, timeout=None, **kw):
        from chitragupta import extract
        self.texts.append(text)
        if not self.up:
            raise extract.ExtractError("claude rc=1: not signed in")
        if "POISON" in text:
            raise extract.ExtractError("claude rc=1: API Error: refused", cost=0.3)
        return {"items": [dict(ITEM, title="found (%d)" % len(self.texts))]}, 0.01

    def test_it_is_left_out_in_the_end_and_said_so(self):
        from chitragupta import agent, common, render, store
        self.session("bad", ticket=T1)
        p = common.wl("raw", self.day, "bad.jsonl")
        wr(p, rd(p).replace(b"null coupon", b"POISON coupon"))
        self.session("good", ticket=T2)
        a, sessions = self.run_hours(12)
        self.session("good2", ticket=T2)  # the model answers after the first failure too
        a, sessions = self.run_hours(24)
        n = sum("POISON" in t for t in self.texts)
        self.assertLessEqual(n, agent.EXTRACT_TRIES + 3)
        f = next(iter(sessions["bad"]["files"].values()))
        self.assertEqual(f["read"], f["extracted"])
        self.assertAlmostEqual(sum(a.health["cost_by_day"].values()), 0.3 * n + 0.01 * (len(self.texts) - n), 3)
        dd = store.Store().day(self.day)
        self.assertTrue([r for r in dd["fallback"].values() if r.get("left_out")], dd["fallback"])
        self.assertIn("No AI summary", render.render_day(store.Store(), self.day, a.cfg, a.health))
        self.assertTrue([w for w in a.health["warnings"] if "could not be summarised" in w], a.health["warnings"])
        self.assertTrue(os.path.exists(p))

    def test_the_rest_of_the_same_session_goes_on(self):
        from chitragupta import common, extract
        with mock.patch.object(extract, "DIGEST_CAP", 1000):
            for k in range(4):
                self.session("s1", minutes_ago=60 - 10 * k)
            p = common.wl("raw", self.day, "s1.jsonl")
            wr(p, rd(p).replace(b"null coupon", b"POISON coupon", 1))
            a, sessions = self.run_hours(30)
            self.session("other", ticket=T2)  # shows that the model answers
            a, sessions = self.run_hours(30)
        f = next(iter(sessions["s1"]["files"].values()))
        self.assertEqual(f["read"], f["extracted"])
        self.assertTrue(self.items())
        self.assertEqual(len(a.health["left_out"]), 1)

    def test_nothing_is_left_out_while_the_model_cannot_be_reached(self):
        from chitragupta import common
        self.up = False
        self.session("s1")
        self.session("s2", ticket=T2)
        a, sessions = self.run_hours(24 * 6)
        self.assertNotIn("left_out", a.health)
        for s in sessions.values():
            for f in s["files"].values():
                self.assertEqual(f["extracted"], 0)
        self.up = True
        a, sessions = self.run_hours(12)
        self.assertNotIn("left_out", a.health)
        self.assertTrue(self.items(T1) and common.read_json(common.wl("state.json"))["extract_ok_at"])

    def test_a_failed_call_that_cost_money_is_counted(self):
        from chitragupta import extract, modelbudget
        from chitragupta.safety import claude, commands
        answer = json.dumps({"type": "result", "is_error": True, "result": "API Error: refused", "total_cost_usd": 0.31,
                             "usage": {"input_tokens": 300, "output_tokens": 1}})
        with mock.patch.object(extract, "resolve_claude", return_value=["claude"]), \
                mock.patch.object(claude, "build", return_value=["claude"]), \
                mock.patch.object(commands, "run", return_value=(1, answer, "")):
            with self.assertRaises(extract.ExtractError) as e:
                self._call("extract", "text", {})
        health = {}
        modelbudget.drain(health)
        self.assertEqual((e.exception.cost, [d["usd"] for d in health["model_usage"].values()]), (0.31, [0.31]))
        self.assertIn("API Error: refused", str(e.exception))


class UnreadableTicketInARun(TickCase):
    def test_its_events_are_read_again(self):
        from chitragupta import agent, store
        self.session("s0")
        self.assertEqual(agent.cmd_tick(), 0)
        before = self.items()
        self.session("s1")
        with held(store.ticket_path(T1)):
            agent.cmd_tick()
        self.assertEqual(self.items(), before)
        self.assertNotIn("s1", self.state()["sessions"])
        from chitragupta import common
        h = common.read_json(common.wl("health.json"))
        h.pop("store_failed", None)  # the wait before model work goes on
        common.write_json(common.wl("health.json"), h)
        self.assertEqual(agent.cmd_tick(), 0)
        self.assertGreater(len(self.items()), len(before))


class Todos(Home):
    def close(self, days, today, carried=()):
        from chitragupta import agent, extract, store
        s = store.Store()
        for d in list(days) + [today]:
            s.day(d)["tickets"][T1] = {"minutes": 5, "item_ids": [], "query_ids": [], "api_keys": [], "table_keys": [],
                                       "integration_keys": [], "files_changed": [], "what_i_did": []}
            s.touch_day(d)
        s.day(today)["carried_todos"] = [{"text": t} for t in carried]
        s.save()

        def model(kind, text, cfg, timeout=None, **kw):
            got = json.loads(text)
            return {"day_summary": "s", "standup": {}, "per_ticket": [],
                    "open_todos": got["previous_open_todos"] + ["finish " + got["day"]]}, 0.0
        with mock.patch.object(extract, "call_claude", model):
            a = agent.Agent()
            a.close_days()
            a.store.save()
        s = store.Store()
        return [x["text"] for x in s.day(today)["carried_todos"]], a.state.get("carry_todos")

    def days(self):
        from chitragupta import common
        t = dt.date.fromisoformat(common.workday(common.now(), common.load_config()))
        return [(t - dt.timedelta(days=n)).isoformat() for n in (2, 1)], t.isoformat()

    def test_two_days_closed_in_one_run_both_pass_theirs_on(self):
        (d1, d2), today = self.days()
        got, waiting = self.close([d1, d2], today)
        self.assertEqual((got, waiting), (["finish " + d1, "finish " + d2], None))

    def test_the_days_own_list_is_kept(self):
        (d1, d2), today = self.days()
        got, _ = self.close([d2], today, carried=["call the shop"])
        self.assertEqual(got, ["call the shop", "finish " + d2])


class ResumedSession(Home):
    def test_a_session_recorded_from_its_transcript_is_followed_after_a_week_off(self):
        from chitragupta import agent, common, sources
        tx = tempfile.mkdtemp(prefix="cg-tx-")
        self.addCleanup(rmtree, tx)
        os.environ["CHITRAGUPTA_TRANSCRIPTS_DIR"] = tx
        repo = os.path.join(tx, "work", "shop")
        os.makedirs(os.path.join(repo, ".git"))
        path = os.path.join(sources.transcripts_root(), "p", "s1.jsonl")
        os.makedirs(os.path.dirname(path))
        off, now, clock = [dt.timedelta()], common.now, time.time
        for p in (mock.patch.object(common, "now", lambda: now() + off[0]),
                  mock.patch("time.time", lambda: clock() + off[0].total_seconds())):
            p.start()
            self.addCleanup(p.stop)

        def say(text):
            ts = common.now().astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"type": "user", "timestamp": ts, "cwd": repo, "sessionId": "s1",
                                    "message": {"content": text}}) + "\n")
            os.utime(path, (time.time(),) * 2)

        def tick(**wait):
            off[0] += dt.timedelta(**wait)
            a = agent.Agent()
            a.safety_net(False)
            a.ingest()
            a.store.save()
            agent.save_state(a)

        def prompts():
            return [json.loads(x)["payload"]["prompt"] for _, _, p in agent.raw_files() for x in rd(p).splitlines()]
        tick()
        say("ABC-1001 first")
        tick()
        tick(minutes=5)
        self.assertEqual(prompts(), ["ABC-1001 first"])
        for _ in range(9):
            tick(days=1)
        say("ABC-1001 second")
        tick(minutes=5)
        self.assertEqual(prompts(), ["ABC-1001 first", "ABC-1001 second"])
        st = common.read_json(common.wl("state.json"))  # an install that had already forgotten the transcript
        st["transcripts"] = {}
        common.write_json(common.wl("state.json"), st)
        off[0] += dt.timedelta(days=9)
        say("ABC-1001 third")
        tick(minutes=5)
        self.assertEqual(prompts(), ["ABC-1001 first", "ABC-1001 second", "ABC-1001 third"])


if __name__ == "__main__":
    unittest.main()
