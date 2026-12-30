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
        tx = tempfile.mkdtemp(prefix="cg-tx-")  # never the developer's real ~/.claude/projects
        self.addCleanup(rmtree, tx)
        os.environ["CHITRAGUPTA_TRANSCRIPTS_DIR"] = tx
        from chitragupta import common, extract
        self.calls = []
        self.answer = lambda kind, n: ({"items": [dict(ITEM, title="%s (%s)" % (ITEM["title"], n))]}
                                       if kind.startswith("extract") else {}, 0.01)
        self._call = extract.call_claude
        self.addCleanup(setattr, extract, "call_claude", self._call)  # after every patch a subclass puts over it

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

    def pin(self, hhmm):
        """The clock stands at hhmm of today, so a test does the same before and after the evening message is due."""
        from chitragupta import common
        self.now = common.workday_instant(self.day, hhmm, common.load_config())
        clock = mock.patch.object(common, "now", return_value=self.now)
        clock.start()
        self.addCleanup(clock.stop)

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

    def test_a_stopped_run_still_owes_the_pages_of_what_it_saved(self):
        from chitragupta import agent
        self.assertEqual(agent.cmd_tick(), 0)  # a home's first run writes every page
        a = agent.Agent()
        a.store.ticket("ABC-1001")["title"] = "Null coupon"
        a.store.touch_ticket("ABC-1001")
        a.checkpoint()
        page = os.path.join(self.home, "tickets", "ABC-1001", "README.md")
        self.assertFalse(os.path.exists(page))  # stopped here: saved, but its page is not written
        b = agent.Agent()
        b.checkpoint()  # the next run is stopped early, too
        self.assertEqual(agent.cmd_tick(), 0)
        self.assertTrue(os.path.exists(page))
        self.assertNotIn("unrendered", self.state())

    def test_a_store_that_cannot_be_saved_keeps_the_old_offsets(self):
        from chitragupta import agent, common, store
        self.pin("20:30")  # with the pre-send extraction
        self.session("s1")
        with mock.patch.object(store.Store, "save", side_effect=OSError("disk full")):
            self.assertEqual(agent.cmd_tick(), 1)
        self.assertEqual(self.items(), [])
        self.assertNotIn("s1", self.state().get("sessions") or {})  # nothing on disk moved past the events
        self.assertEqual(self.calls, [])  # the save failed before the extraction: no model work this run
        self.assertEqual(agent.cmd_tick(), 0)  # within the back-off: still no model work
        self.assertEqual(self.calls, [])
        self.assertEqual(agent.cmd_tick(force=True), 0)  # a manual tick doesn't wait for the back-off
        self.assertEqual(self.calls, ["extract"])  # read and extracted: nothing lost
        self.assertEqual(len(self.items()), 1)
        self.assertNotIn("store_failed", common.read_json(common.wl("health.json")))

    def test_the_store_is_saved_before_state_json(self):
        """tick#10: the store saves at the first checkpoint, then every save fails: state.json never moves past them."""
        from chitragupta import agent, store
        self.pin("12:00")
        self.session("s1")
        real, n = store.Store.save, [0]

        def flaky(st):
            n[0] += 1
            if n[0] >= 2:
                raise OSError("disk full")
            return real(st)
        with mock.patch.object(store.Store, "save", flaky):
            agent.cmd_tick()
        self.assertEqual(self.items(), [])
        self.assertNotIn("s1", self.state().get("sessions") or {})
        self.assertEqual(agent.cmd_tick(force=True), 0)
        self.assertEqual(self.calls, ["extract", "extract"])  # extracted again: nothing lost
        self.assertEqual(len(self.items()), 1)

    def test_a_store_that_keeps_failing_does_not_extract_every_tick(self):
        """tick#1: one ticket file that can't be written: the model is not called again on every tick."""
        from chitragupta import agent, common, store
        self.pin("12:00")
        self.session("s1")
        real = common.write_json

        def refused(path, *a, **k):
            if path == store.ticket_path("ABC-1001"):
                raise OSError("disk full")
            return real(path, *a, **k)
        with mock.patch.object(common, "write_json", refused):
            rcs = [agent.cmd_tick() for _ in range(4)]
        self.assertEqual(rcs[0], 1)
        self.assertEqual(self.calls, ["extract"])
        self.assertEqual(common.read_json(common.wl("health.json"))["store_failed"]["n"], 4)

    def test_a_ticket_that_cannot_be_read_costs_no_model_call(self):
        from chitragupta import agent, common, store
        self.session("s1")
        os.makedirs(store.ticket_path("ABC-1001"))  # a folder in its place: there, but not readable as a file
        self.assertEqual([agent.cmd_tick() for _ in range(4)], [1] * 4)
        self.assertEqual(self.calls, [])
        self.assertEqual(common.read_json(common.wl("health.json"))["store_failed"]["n"], 4)

    def test_a_failed_store_save_reads_the_inbox_again(self):
        """tick#5: the inbox lines a failed run read are read again once the store can be saved."""
        from chitragupta import agent, common, store
        with open(common.hp("inbox.md"), "w", encoding="utf-8") as f:
            f.write("ABC-1001: the coupon table is shared with the cart\n")
        with mock.patch.object(store.Store, "save", side_effect=OSError("disk full")):
            self.assertEqual(agent.cmd_tick(), 1)
        self.assertFalse(self.state().get("inbox_hashes"))
        self.assertEqual(agent.cmd_tick(force=True), 0)
        notes = [n for d in common.read_json(common.wl("state.json")).get("inbox_hashes", {}).values() for n in [d]]
        self.assertEqual(notes, [1])

    def test_a_failed_inbox_line_is_offered_again(self):
        """tick#9: a line that fails is not marked read; after INBOX_RETRIES failures it is given up, visibly."""
        from chitragupta import agent, common
        with open(common.hp("inbox.md"), "w", encoding="utf-8") as f:
            f.write("ABC-1001: the coupon table is shared with the cart\n")
        seen = []

        def run(fail):
            a = agent.Agent()
            real = a._inbox_line

            def line(n):
                seen.append(n["text"])
                if fail:
                    raise PermissionError("calendar.json is locked")
                return real(n)
            a._inbox_line = line
            a.run_sources()
            a.save_store()
            agent.save_state(a)
            return a
        run(True)
        a = run(False)
        self.assertEqual(len(seen), 2)  # offered again
        self.assertEqual(len(a.store.ticket("ABC-1001")["items"]), 1)
        run(False)
        self.assertEqual(len(seen), 2)  # and read once it went through
        with open(common.hp("inbox.md"), "a", encoding="utf-8") as f:
            f.write("ABC-1002: check the refund path too\n")
        for _ in range(agent.INBOX_RETRIES):
            a = run(True)
        self.assertEqual(len(seen), 2 + agent.INBOX_RETRIES)
        self.assertIn("refund path", " ".join(a.health["jira_worklog"]["invalid_inbox"]))
        run(True)
        self.assertEqual(len(seen), 2 + agent.INBOX_RETRIES)  # given up: not retried forever

    def test_a_failed_commit_is_offered_again(self):
        """tick#12: a commit whose step failed is not marked seen; the next scan offers it again."""
        from chitragupta import agent, sources
        when = self.now.isoformat(timespec="seconds")
        commits = [{"sha": "a" * 40, "date": when}, {"sha": "b" * 40, "date": when}]
        a = agent.Agent()
        tried = []

        def commit(c):
            tried.append(c["sha"][0])
            if c["sha"][0] == "b" and tried.count("b") == 1:
                raise RuntimeError("bad commit")
        a._commit = commit
        with mock.patch.object(sources, "scan_commits",
                               side_effect=lambda cfg, st, since: [c for c in commits if c["sha"] not in
                                                                   st.get("commits_seen", {})]):
            a.run_sources()
            self.assertEqual(sorted(a.state["commits_seen"]), ["a" * 40])
            a.run_sources()
        self.assertEqual(tried, ["a", "b", "b"])
        self.assertEqual(sorted(a.state["commits_seen"]), ["a" * 40, "b" * 40])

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
        for k in range(4):  # four turns of one session; the first run's chunks hold two turns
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
        activity = [l for d in digests[2:] for l in d.split("=== ACTIVITY", 1)[1].splitlines()[1:]
                    if l and not l.startswith("=== TURN") and l != "(continued)"]
        self.assertEqual(len(activity), len(set(activity)))  # nothing of the resumed run is sent twice
        first_turns = {line for d in digests[:2] for line in d.splitlines() if line.startswith("=== TURN")}
        later_turns = {line for d in digests[2:] for line in d.splitlines() if line.startswith("=== TURN")}
        self.assertEqual((len(first_turns), len(later_turns)), (2, 2))  # only the turns not run yet
        self.assertFalse(first_turns & later_turns)
        read, extracted = self.offsets("s1")
        self.assertEqual(read, extracted)


class TickBudgetSteps(TickCase):
    """tick#12 / tick#3: the steps that wait for the budget, a session over two days, and the hard stop."""

    def test_model_steps_wait_once_the_budget_is_used(self):
        from chitragupta import agent
        self.pin("12:00")
        a = agent.Agent()
        a.deadline = 0
        with mock.patch.object(a.features, "curate_and_generate") as cur, mock.patch.object(a.jobs, "tick") as jobs, \
                mock.patch.object(a.jwl, "tick") as jwl:
            a.tick()
        cur.assert_not_called()
        jobs.assert_not_called()
        jwl.assert_called_once()  # the worklog's step never waits

    def test_the_second_day_of_a_session_waits(self):
        from chitragupta import agent, common
        self.session("s1", minutes_ago=30)
        y = (dt.date.fromisoformat(self.day) - dt.timedelta(days=1)).isoformat()
        src = common.wl("raw", self.day, "s1.jsonl")
        dst = common.wl("raw", y, "s1.jsonl")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(src, encoding="utf-8") as f, open(dst, "w", encoding="utf-8") as g:
            g.write(f.read())
        a = agent.Agent()
        a.ingest()

        def answer(kind, n):
            a.deadline = 0
            return {"items": [dict(ITEM, title="%s (%d)" % (ITEM["title"], n))]}, 0.01
        self.answer = answer
        a.run_extractions()
        self.assertEqual(self.calls, ["extract"])
        files = self.state()["sessions"]["s1"]["files"]
        self.assertEqual(files["%s/s1.jsonl" % y]["read"], files["%s/s1.jsonl" % y]["extracted"])
        f = files["%s/s1.jsonl" % self.day]
        self.assertLess(f["extracted"], f["read"])
        self.answer = lambda kind, n: ({"items": [dict(ITEM, title="%s (%d)" % (ITEM["title"], n))]}, 0.01)
        agent.Agent().run_extractions()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(*self.offsets("s1"))

    def test_no_chunk_starts_that_could_run_past_the_hard_stop(self):
        from chitragupta import agent
        self.session("s1")
        a = agent.Agent()
        a.ingest()
        a.hard_deadline = __import__("time").monotonic() + 60  # less than the call's timeout is left
        a.run_extractions()
        self.assertEqual(self.calls, [])
        read, extracted = self.offsets("s1")
        self.assertLess(extracted, read)

    def test_each_chunk_is_a_checkpoint(self):
        from chitragupta import agent, extract
        p = mock.patch.object(extract, "DIGEST_CAP", 1000)
        p.start()
        self.addCleanup(p.stop)
        for k in range(4):
            self.session("s1", minutes_ago=60 - 10 * k)
        a = agent.Agent()
        a.ingest()
        seen = []

        def answer(kind, n):
            if n == 2:  # a kill during the second chunk's call
                seen.append((self.items(), self.state()["sessions"]["s1"]["files"]))
                raise SystemExit("killed")
            return {"items": [dict(ITEM, title="%s (%d)" % (ITEM["title"], n))]}, 0.01
        self.answer = answer
        with self.assertRaises(SystemExit):
            a.run_extractions()
        items, files = seen[0]
        self.assertEqual(len(items), 1)  # the first chunk's item is on disk
        self.assertTrue(all(f.get("resume") for f in files.values()))  # with where the next run starts


class AgentLock(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        write_config(self.home, {"ticket_prefixes": ["ABC"]})

    def test_lock_token_is_published_without_keeping_an_open_file(self):
        from chitragupta import agent
        from chitragupta.safety import paths
        lock = agent.Lock()
        self.addCleanup(lock.release)
        opened = []
        create = paths.create_exclusive

        def capture(*args):
            opened.append(create(*args))
            return opened[-1]

        with mock.patch.object(paths, "create_exclusive", side_effect=capture), mock.patch.object(
                os, "close", wraps=os.close) as close:
            self.assertTrue(lock.acquire())
            close.assert_any_call(opened[0])  # an open handle prevents stale-file removal on Windows
        self.assertTrue(lock.held())
        other = agent.Lock()
        self.assertFalse(other.acquire())
        other.release()
        self.assertTrue(lock.held())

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

    def test_a_run_whose_lock_was_taken_over_writes_nothing(self):
        from chitragupta import agent, common
        a = agent.Lock()
        self.assertTrue(a.acquire())
        old = os.path.getmtime(a.path) - agent.LOCK_STALE_S - 60
        os.utime(a.path, (old, old))
        b = agent.Lock()
        self.assertTrue(b.acquire())
        os.utime(b.path, (old, old))
        run = agent.Agent()
        run.lock = a
        with self.assertRaises(agent.LockLost):
            run.checkpoint()
        with self.assertRaises(agent.LockLost):
            agent.save_state(run)
        self.assertFalse(os.path.exists(common.wl("state.json")))
        a.refresh()
        self.assertLess(os.path.getmtime(b.path), old + 10)  # never refreshes the other run's lock
        b.release()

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
