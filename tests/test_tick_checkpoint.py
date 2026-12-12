"""The background tick keeps what it did: the store is saved before state.json moves its offsets past the events, each
extracted session is a checkpoint, and one time budget leaves the rest for the next run (stdlib unittest, synthetic
data only: ABC-…; the model is a stub, nothing leaves the machine).
"""
import datetime as dt
import json
import os
import tempfile
import unittest
from unittest import mock

from tests.support import Isolated, rmtree, write_config

ITEM = {"kind": "root_cause", "ticket": "ABC-1001", "title": "Null coupon dereferenced in checkout", "detail": "d",
        "evidence": [], "confidence": "confirmed", "time": "", "updates": None, "phase": None, "line": 2}


class TickCase(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        box = tempfile.mkdtemp(prefix="cg-work-")  # a work repo: outside Chitragupta's own folders
        self.addCleanup(rmtree, box)
        self.work = os.path.join(box, "work", "shop")
        os.makedirs(os.path.join(self.work, ".git"))
        with open(os.path.join(self.work, ".git", "HEAD"), "w", encoding="utf-8") as f:
            f.write("ref: refs/heads/feature/ABC-1001-null-check\n")
        write_config(self.home, {"ticket_prefixes": ["ABC"], "github_remote": "", "push_enabled": False,
                                 "capture_scope": {"include_paths": [os.path.dirname(self.work)]},
                                 "extract_triggers": {"min_new_chars": 10, "idle_minutes": 0},
                                 "mcp": {"jira": {"enabled": False}}})
        from chitragupta import common, extract
        self.calls = []
        self.answer = lambda kind, n: ({"items": [dict(ITEM, title="%s (%s)" % (ITEM["title"], n))]}
                                       if kind.startswith("extract") else {}, 0.01)
        self._call = extract.call_claude

        def fake(kind, text, cfg, timeout=None, **kw):
            self.calls.append(kind)
            return self.answer(kind, len(self.calls))
        extract.call_claude = fake
        self.now = common.now()
        self.day = common.workday(self.now, common.load_config())
        for p in (mock.patch("chitragupta.gitsync.ensure_repo"), mock.patch("chitragupta.gitsync.commit",
                                                                             return_value=False)):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        from chitragupta import extract
        extract.call_claude = self._call

    def session(self, sid, ticket="ABC-1001", minutes_ago=30):
        from chitragupta import common

        def ev(e, ago, **p):
            return json.dumps({"ts": (self.now - dt.timedelta(minutes=ago)).isoformat(timespec="seconds"), "event": e,
                               "session_id": sid, "source": "hook", "cwd": self.work, "repo_root": self.work,
                               "branch": "feature/%s-null-check" % ticket, "payload": p})
        p = common.wl("raw", self.day, sid + ".jsonl")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(ev("user-prompt", minutes_ago, prompt="%s why does checkout fail on a null coupon? " % ticket * 5)
                    + "\n" + ev("stop", minutes_ago - 5, message="The coupon lookup returns None. " * 5) + "\n")

    def state(self):
        from chitragupta import common
        return common.read_json(common.wl("state.json"), {}) or {}

    def offsets(self, sid):
        f = self.state()["sessions"][sid]["files"]["%s/%s.jsonl" % (self.day, sid)]
        return f["read"], f["extracted"]

    def items(self, key="ABC-1001"):
        from chitragupta import common, store
        tk = common.read_json(store.ticket_path(key), {}) or {}
        return sorted(i["title"] for i in (tk.get("items") or {}).values())


class StoreBeforeState(TickCase):
    """ingest#3: a later step that fails never leaves state.json past events whose results weren't saved."""

    def test_a_failing_step_keeps_the_extracted_items(self):
        from chitragupta import agent
        self.session("s1")
        with mock.patch.object(agent.Agent, "run_sources", side_effect=RuntimeError("git log blew up")):
            self.assertEqual(agent.cmd_tick(), 1)
        self.assertEqual(self.calls, ["extract"])
        self.assertEqual(len(self.items()), 1)  # saved with the offsets that say it was extracted
        read, extracted = self.offsets("s1")
        self.assertEqual(read, extracted)
        self.assertEqual(agent.cmd_tick(), 0)
        self.assertEqual(self.calls, ["extract"])  # not extracted twice
        self.assertEqual(len(self.items()), 1)

    def test_a_store_that_cannot_be_saved_keeps_the_old_offsets(self):
        from chitragupta import agent, store
        self.session("s1")
        with mock.patch.object(store.Store, "save", side_effect=OSError("disk full")):
            self.assertEqual(agent.cmd_tick(), 1)
        self.assertEqual(self.items(), [])
        self.assertNotIn("s1", self.state().get("sessions") or {})  # nothing on disk moved past the events
        self.assertEqual(agent.cmd_tick(), 0)
        self.assertEqual(self.calls, ["extract", "extract"])  # read and extracted again: nothing lost
        self.assertEqual(len(self.items()), 1)

    def test_one_bad_source_item_does_not_stop_the_rest(self):
        from chitragupta import agent, common, sources
        with open(common.hp("inbox.md"), "w", encoding="utf-8") as f:
            f.write("ABC-1001: the coupon table is shared with the cart\nABC-1002: check the refund path too\n")
        a = agent.Agent()
        real = a._inbox_line

        def line(n):
            if n["ticket"] == "ABC-1001":
                raise RuntimeError("bad line")
            return real(n)
        a._inbox_line = line
        with mock.patch.object(sources, "scan_bruno", side_effect=RuntimeError("bad collection")):
            a.run_sources()
        self.assertEqual(len(a.store.ticket("ABC-1002")["items"]), 1)
        self.assertEqual(sorted(a.health["step_errors"]), ["bruno", "inbox"])


class TimeBudget(TickCase):
    """ingest#2: a checkpoint after each extracted session, and one deadline for the tick."""

    def test_each_session_is_a_checkpoint(self):
        from chitragupta import agent
        for sid, ago in (("s1", 50), ("s2", 40), ("s3", 30)):
            self.session(sid, minutes_ago=ago)
        a = agent.Agent()
        a.ingest()
        seen = []

        def answer(kind, n):
            if n == 2:  # the run is stopped (a scheduler kill) during the second session's call
                seen.append((self.items(), self.offsets("s1")))
                raise SystemExit("killed")
            return {"items": [dict(ITEM, title="%s (%d)" % (ITEM["title"], n))]}, 0.01
        self.answer = answer
        with self.assertRaises(SystemExit):
            a.run_extractions()
        items, (read, extracted) = seen[0]
        self.assertEqual(len(items), 1)  # the first session's item is on disk
        self.assertEqual(read, extracted)  # with the offsets that say so

    def test_the_rest_waits_for_the_next_run(self):
        from chitragupta import agent, common
        for sid, ago in (("s1", 50), ("s2", 40), ("s3", 30)):
            self.session(sid, minutes_ago=ago)
        a = agent.Agent()
        a.ingest()

        def answer(kind, n):
            a.deadline = 0  # the time budget is used during the first call
            return {"items": [dict(ITEM, title="%s (%d)" % (ITEM["title"], n))]}, 0.01
        self.answer = answer
        a.run_extractions()
        self.assertEqual(self.calls, ["extract"])
        st = self.state()["sessions"]
        done = [sid for sid in ("s1", "s2", "s3") if st[sid]["pending_chars"] == 0]
        self.assertEqual(len(done), 1)
        self.assertEqual(agent.TICK_BUDGET_S, 15 * 60)
        b = agent.Agent()  # the next run does the rest
        self.answer = lambda kind, n: ({"items": [dict(ITEM, title="%s (%d)" % (ITEM["title"], n))]}, 0.01)
        b.run_extractions()
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(len(self.items()), 3)
        self.assertTrue(all(s["pending_chars"] == 0 for s in common.read_json(common.wl("state.json"))["sessions"].values()))

    def test_a_day_stopped_between_chunks_resumes_after_them(self):
        from chitragupta import agent, extract
        p = mock.patch.object(extract, "DIGEST_CAP", 1000)
        p.start()
        self.addCleanup(p.stop)
        for k in range(4):  # four turns of one session, one chunk each
            self.session("s1", minutes_ago=60 - 10 * k)
        a = agent.Agent()
        a.ingest()
        digests = []

        def answer(kind, n):
            if n == 2:
                a.deadline = 0  # used during the second chunk's call
            return {"items": [dict(ITEM, title="%s (%d)" % (ITEM["title"], n))]}, 0.01
        self.answer = answer
        real = extract.call_claude

        def spy(kind, text, cfg, timeout=None, **kw):
            digests.append(text)
            return real(kind, text, cfg, timeout)
        extract.call_claude = spy
        a.run_extractions()
        self.assertEqual(len(digests), 2)
        read, extracted = self.offsets("s1")
        self.assertLess(extracted, read)  # the day isn't done: it resumes next run
        b = agent.Agent()
        b.run_extractions()
        first_turns = {line for d in digests[:2] for line in d.splitlines() if line.startswith("=== TURN")}
        later_turns = {line for d in digests[2:] for line in d.splitlines() if line.startswith("=== TURN")}
        self.assertEqual((len(first_turns), len(later_turns)), (2, 2))  # only the turns not run yet
        self.assertFalse(first_turns & later_turns)
        read, extracted = self.offsets("s1")
        self.assertEqual(read, extracted)


class AgentLock(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        write_config(self.home, {"ticket_prefixes": ["ABC"]})

    def test_release_leaves_a_lock_another_run_took_over(self):
        from chitragupta import agent, common
        a = agent.Lock()
        self.assertTrue(a.acquire())
        old = os.path.getmtime(a.path) - agent.LOCK_STALE_S - 60
        os.utime(a.path, (old, old))  # a run that went quiet for longer than the stale limit
        b = agent.Lock()
        self.assertTrue(b.acquire())  # the next run takes the stale lock over
        a.release()  # the first run ends: it must not remove the second run's lock
        self.assertTrue(os.path.exists(b.path))
        with open(b.path, encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("%d " % os.getpid()))
        b.release()
        self.assertFalse(os.path.exists(common.wl("locks", "agent.lock")))

    def test_a_checkpoint_keeps_the_lock_fresh(self):
        from chitragupta import agent
        lock = agent.Lock()
        self.assertTrue(lock.acquire())
        old = os.path.getmtime(lock.path) - 3600
        os.utime(lock.path, (old, old))
        a = agent.Agent()
        a.lock = lock
        a.checkpoint()
        self.assertGreater(os.path.getmtime(lock.path), old + 3000)
        lock.release()


if __name__ == "__main__":
    unittest.main()
