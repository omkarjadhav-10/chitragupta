"""A16: only captured work on the ticket itself, after the approval, can start an attempt (chitragupta/sessionproof.py,
Agent.ingest, companionexecution.associate).

Most tests go the whole way: raw lines as the hooks write them, the background run's ingestion, the decision and the
developer's own association. Synthetic data only (ABC-…, acme.test), a frozen clock, and no process may start
(tests.test_companion_state.Base).
"""
import builtins
import datetime as dt
import json
import os
import random
import tempfile
import threading
import time
import unittest
from unittest import mock

from tests.support import rmtree, write_config
from tests.test_companion_state import JIRA, T0, Base, criteria, plan_body
from chitragupta import agent, common, companion, companionexecution as execution, store, workflowstore
from chitragupta.safety import paths, workflowio

A, B = "ABC-1001", "ABC-1002"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def proofs():
    from chitragupta import sessionproof
    return sessionproof


class Captured(Base):
    """Real folders outside the data home: two clones with the same branch name, and a linked worktree of the first."""

    def setUp(self):
        super().setUp()
        self.work = os.path.realpath(tempfile.mkdtemp(prefix="cg-a16-"))
        self.addCleanup(rmtree, self.work)
        self.shop = self.clone("shop")
        self.other = self.clone("other-shop")
        self.linked = self.clone("shop-wt", linked=True)
        self.cfg["profile"]["repos"] = [self.shop, self.other, self.linked]
        self.cfg.update(watched_repos=list(self.cfg["profile"]["repos"]), ticket_prefixes=["ABC"], day_starts_at="00:00")
        write_config(common.home(), self.cfg)
        self.day = T0.astimezone().date().isoformat()

    def clone(self, name, linked=False, branch="main"):
        d = os.path.join(self.work, name)
        os.makedirs(d)
        if linked:
            with open(os.path.join(d, ".git"), "w") as f:
                f.write("gitdir: ../shop/.git/worktrees/" + name + "\n")
        else:
            os.makedirs(os.path.join(d, ".git"))
            with open(os.path.join(d, ".git", "HEAD"), "w") as f:
                f.write("ref: refs/heads/%s\n" % branch)
        return d

    # ---- captured events
    def event(self, kind, ts=None, repo=None, branch="main", **payload):
        repo = self.shop if repo is None else repo
        return {"ts": ts or self.stamp(), "event": kind, "source": "hook", "cwd": repo, "repo_root": repo,
                "branch": branch, "ticket": None, "ticket_src": None, "payload": payload}

    def write(self, sid, *rows, day=None):
        path = common.wl("raw", day or self.day, sid + ".jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(dict(r, session_id=sid), ensure_ascii=False) + "\n")
        return path

    def turn(self, sid, prompt, repo=None, branch="main", minutes=1, tool=True):
        """The clock moves on `minutes`, you ask, and a tool runs 10 seconds later."""
        self.advance(minutes=minutes)
        rows = [self.event("user-prompt", repo=repo, branch=branch, prompt=prompt)]
        if tool:
            self.advance(seconds=10)
            rows.append(self.event("post-tool", repo=repo, branch=branch, tool="Bash", input={"command": "ls"}))
        self.write(sid, *rows)

    def ingest(self, save=True):
        a = agent.Agent()
        a.ingest()
        if save:
            agent.save_state(a)
        return a

    def cite(self, sid, key=A):
        """What extraction leaves on the ticket: all the earlier rule had to go by."""
        tk = self.tk(key)
        tk["items"]["it-" + sid] = {"id": "it-" + sid, "kind": "note", "title": "Captured work", "date": self.day,
                                    "ref": "raw/%s/%s.jsonl:1" % (self.day, sid)}
        common.write_json(store.ticket_path(key), tk)

    def task(self, key=A, repo=None):
        """An approved task in a worktree; the approval is saved now."""
        rec = companion.create(key, repo or self.shop, JIRA, criteria(1))
        return self.approve(companion.save_plan(rec["id"], rec["revision"], plan_body()))

    def refused(self, rec, sid, result=None, code=None):
        """The developer asks for `sid` and is refused: nothing about the task changes. -> the decision."""
        saved = workflowstore.load(rec["id"])
        with self.assertRaises(ValueError) as caught:
            execution.associate(rec["id"], rec["revision"], sid)
        self.assertEqual(workflowstore.load(rec["id"]), saved, "stage, revision and owner stay")
        d = getattr(caught.exception, "decision", None)
        if code:
            self.assertEqual((d["result"], d["code"]), (result, code))
            self.assertIsNone(d["evidence"])
        return d

    def starts(self, rec, sid):
        got = execution.associate(rec["id"], rec["revision"], sid)
        self.assertEqual((got["stage"], got["session"], got["revision"]), ("in_development", sid, rec["revision"] + 1))
        self.assertEqual(got["owner"]["session"], sid)
        return got

    def shown(self, rec):
        return {s["id"]: (s["result"], s["code"]) for s in execution.observed_sessions(rec)}


# =============================================================================== A16-AC01

class AC01TwoTickets(Captured):
    def test_work_on_another_ticket_after_the_approval_does_not_start_this_one(self):
        """H04: ABC-1001 before the approval, only ABC-1002 after it, one session."""
        self.turn("s1", "Work on ABC-1001: add the order filter")
        self.ingest()
        self.cite("s1")
        self.advance(minutes=10)
        rec = self.task()
        self.turn("s1", "Switch my work to ABC-1002 and fix the badge")
        self.ingest()
        self.cite("s1", B)
        self.refused(rec, "s1", "waiting", "other_ticket")

    def test_matching_work_starts_it_only_when_you_associate_it(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the order filter")
        self.ingest()
        self.cite("s1")
        self.assertEqual(self.shown(rec), {"s1": ("matched", "matched")})
        for _ in range(2):  # reads, views and further runs start nothing
            execution.attempt_status(rec)
            companion.resume(rec["id"])
            self.ingest()
            self.tick()
        self.assertEqual(workflowstore.load(rec["id"])["stage"], "approved")
        self.assertIsNone(workflowstore.load(rec["id"])["owner"])
        rec = workflowstore.load(rec["id"])
        got = self.starts(rec, "s1")
        proof = got["execution_attempt"]["proof"]
        self.assertEqual((proof["ref"], proof["how"], proof["source"]),
                         ("raw/%s/s1.jsonl:1" % self.day, "named", "hook"))
        self.assertGreater(common.parse_ts(proof["at"]), common.parse_ts(got["approvals"][-1]["at"]))
        self.assertEqual(got["approvals"][-1]["dispatch"], "started")

    def test_only_earlier_work_is_refused(self):
        self.turn("s1", "Work on ABC-1001: add the order filter")
        self.ingest()
        self.cite("s1")
        self.advance(minutes=10)
        rec = self.task()
        self.refused(rec, "s1", "waiting", "before_approval")
        self.write("s1", dict(self.event("session-start", self.stamp(minutes=1)), payload={"source": "resume"}),
                   self.event("session-end", self.stamp(minutes=2), reason="exit"))
        self.ingest()
        self.refused(rec, "s1", "waiting", "session_closed")

    def test_the_turn_that_was_running_is_not_the_copy(self):
        self.turn("s1", "Work on ABC-1001: add the order filter")
        rec = self.task()
        self.advance(minutes=2)
        self.write("s1", self.event("post-tool", tool="Bash", input={"command": "ls"}),
                   self.event("user-prompt", prompt="<task-notification>\nABC-1001 build finished\n</task-notification>"),
                   self.event("stop", self.stamp(seconds=5), message="Done with ABC-1001"))
        self.ingest()
        self.cite("s1")
        self.refused(rec, "s1", "waiting", "running_turn")
        self.turn("s1", "yes, go on with the filter")
        self.ingest()
        self.starts(rec, "s1")

    def test_the_pasted_copy_counts_although_its_text_reads_like_a_comparison(self):
        rec = self.task()
        text = companion.packet(rec["id"])
        self.assertEqual(common.worklog_intent(text, ["ABC"])[0], "reference")  # why the attempt ID is looked for
        self.turn("s1", common.truncate_prompt(text, 4000))
        self.turn("s2", "Compare ABC-1001 with the way the badge does it")
        self.ingest()
        self.assertEqual(self.shown(rec), {"s1": ("matched", "matched"), "s2": ("ambiguous", "compared")})
        self.refused(rec, "s2", "ambiguous", "compared")
        self.assertEqual(self.starts(rec, "s1")["execution_attempt"]["proof"]["how"], "copy")

    def test_the_copy_of_an_earlier_approval_is_not_this_attempt(self):
        rec = self.task()
        old = companion.packet(rec["id"])
        rec = execution.record_dispatch(rec["id"], rec["revision"], rec["approvals"][-1]["attempt"], "cancelled")
        self.advance(minutes=1)
        rec = self.approve(rec)
        self.turn("s1", old)
        self.ingest()
        self.refused(rec, "s1", "stale", "other_attempt")

    def test_a_turn_whose_prompt_was_not_captured(self):
        rec = self.task()
        self.advance(minutes=1)
        tool = self.event("post-tool", branch="feature/ABC-1001-filter", tool="Bash", input={})
        before = (dt.date.fromisoformat(self.day) - dt.timedelta(days=1)).isoformat()
        self.write("s1", self.event("stop", self.stamp(days=-1), message="ok"), day=before)
        self.write("s1", tool)  # it may be yesterday's turn, still running
        self.write("s2", tool)  # nothing of this session is older than the approval
        self.ingest()
        self.refused(rec, "s1", "uncertain", "time_unknown")
        self.starts(rec, "s2")

    def test_lookups_administration_and_weak_links_are_not_work(self):
        self.turn("s1", "Work on ABC-1001: add the order filter")
        self.turn("s2", "Work on ABC-1001: add the order filter")
        rec = self.task()
        self.turn("s1", "/cg:ticket ABC-1001", minutes=40)
        self.turn("s2", "Explain how the nightly export builds its file and why the header row is sometimes written twice")
        self.ingest()
        self.refused(rec, "s1", "waiting", "before_approval")
        self.refused(rec, "s2", "ambiguous", "carried")
        self.turn("s3", "Explain how the nightly export builds its file and why the header row is sometimes written twice")
        self.ingest()
        self.refused(rec, "s3", "ambiguous", "no_ticket_named")
        self.turn("s4", "Add the filter now", branch="feature/ABC-1001-filter", minutes=0)
        self.ingest()
        self.assertEqual(execution.session_decision(rec, "s4")["code"], "expired_unsubmitted")  # 42 minutes later


# =============================================================================== A16-AC02

class AC02Boundaries(Captured):
    BRANCH = "feature/ABC-1001-filter"

    def test_the_same_branch_elsewhere_is_other_work(self):
        rec = self.task()
        for sid, repo in (("clone", self.other), ("linked", self.linked)):
            self.turn(sid, "Add the filter", repo=repo, branch=self.BRANCH)
            self.cite(sid)
        self.ingest()
        self.assertEqual(self.shown(rec), {})
        self.refused(rec, "clone", "wrong_scope", "other_worktree")
        self.refused(rec, "linked", "wrong_scope", "other_worktree")
        self.assertRaisesRegex(ValueError, "no captured work", execution.associate, rec["id"], rec["revision"], "linked")

    def test_a_command_run_in_the_other_worktree_does_not_move_the_turn_there(self):
        rec = self.task(repo=self.linked)
        self.turn("s1", "Work on ABC-1001: add the filter", branch=self.BRANCH)
        self.advance(seconds=5)
        self.write("s1", self.event("post-tool", repo=self.linked, branch=self.BRANCH, tool="Bash", input={}))
        self.ingest()
        self.cite("s1")
        d = self.refused(rec, "s1")
        self.assertEqual(d["result"], "wrong_scope")

    def test_a_session_started_outside_a_repository_counts_where_it_works(self):
        rec = self.task()
        self.advance(minutes=1)
        self.write("s1", dict(self.event("user-prompt", prompt="Work on ABC-1001 in the shop"), repo_root=None, cwd=self.work),
                   self.event("post-tool", self.stamp(seconds=9), tool="Bash", input={}))
        self.ingest()
        self.assertTrue(self.starts(rec, "s1")["execution_attempt"]["proof"]["ref"].endswith(":2"))

    def test_a_profile_change_ends_the_link_between_approval_and_work(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter")
        self.ingest()
        self.cite("s1")
        self.cfg["profile"]["accounts"].append({"provider": "github", "instance": "github.com", "id": "7", "login": "dev-a"})
        write_config(common.home(), self.cfg)
        with self.assertRaises(PermissionError):
            execution.associate(rec["id"], rec["revision"], "s1")
        self.assertEqual(companion.reconcile_profile()["reconciled"], 1)
        rec = workflowstore.load(rec["id"])
        self.refused(rec, "s1", "stale", "profile_changed")

    def test_work_captured_under_another_profile(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter")
        a = agent.Agent()
        a.cfg["day_starts_at"] = "05:00"  # what the run had loaded before you changed it
        a.ingest()
        agent.save_state(a)
        self.refused(rec, "s1", "wrong_scope", "other_profile")

    def test_a_stale_revision_is_a_conflict(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter")
        self.ingest()
        self.cite("s1")
        now = companion.observe_context(rec["id"], rec["revision"], {"head": "a1b2c3d4", "worktree": "clean"})
        with self.assertRaises(workflowstore.Conflict):
            execution.associate(rec["id"], rec["revision"], "s1")
        self.assertEqual(workflowstore.load(rec["id"]), now)
        d = execution.session_decision(now, "s1", expected=rec["revision"])
        self.assertEqual((d["result"], d["code"], d["action"]), ("stale", "task_changed", "reload"))

    def both(self):
        """Two approved tasks in one worktree, each with its own session's work."""
        self.cite("s1", A)  # before the approval: a changed record would end it
        self.cite("s2", B)
        one, two = self.task(A), self.task(B)
        self.turn("s1", "Work on ABC-1001: add the filter")
        self.turn("s2", "Work on ABC-1002: fix the badge")
        self.ingest()
        return one, two

    def race(self, *calls):
        """Run the calls at once; each has looked for another owner before any of them saves."""
        real, gate, out = companion.location_owners, threading.Barrier(len(calls)), {}

        def looked(rec):
            found = real(rec)
            if not found:
                try:
                    gate.wait(20)
                except threading.BrokenBarrierError:
                    pass
            return found

        def run(i, fn):
            try:
                out[i] = fn()["stage"]
            except Exception as exc:  # noqa: BLE001 - the outcome is what is compared
                out[i] = type(exc).__name__
        with mock.patch.object(companion, "location_owners", looked):
            threads = [threading.Thread(target=run, args=(i, fn)) for i, fn in enumerate(calls)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(60)
        return sorted(out.values())

    def test_two_tasks_at_once_do_not_both_get_the_worktree(self):
        one, two = self.both()
        self.assertEqual(self.race(lambda: execution.associate(one["id"], one["revision"], "s1"),
                                   lambda: execution.associate(two["id"], two["revision"], "s2")),
                         ["OwnershipConflict", "in_development"])
        owners = [r for r in (workflowstore.load(one["id"]), workflowstore.load(two["id"])) if r["owner"]]
        self.assertEqual(len(owners), 1)
        loser = workflowstore.load(two["id"] if owners[0]["id"] == one["id"] else one["id"])
        self.assertEqual((loser["stage"], loser["approvals"][-1]["dispatch"]), ("approved", "prepared"))
        self.assertEqual(set(self.shown(loser).values()), {("owner_conflict", "worktree_owned")})

    def test_the_same_request_twice_is_one_start(self):
        one, _ = self.both()
        got = self.race(*[lambda: execution.associate(one["id"], one["revision"], "s1")] * 2)
        self.assertEqual(got, ["Conflict", "in_development"])
        self.assertEqual(workflowstore.load(one["id"])["revision"], one["revision"] + 1)

    def test_a_direct_dispatch_takes_the_worktree_the_same_way(self):
        one, two = self.both()
        attempt = two["approvals"][-1]["attempt"]
        real, taken = companion.location_owners, []

        def looked(rec):
            found = real(rec)
            if rec["id"] == one["id"] and not taken:  # the other task is dispatched between the look and the save
                taken.append(execution.begin_dispatch(two["id"], two["revision"], attempt))
            return found
        with mock.patch.object(companion, "location_owners", looked), self.assertRaises(companion.OwnershipConflict) as c:
            execution.associate(one["id"], one["revision"], "s1")
        self.assertIn(B, str(c.exception))
        self.assertEqual(workflowstore.load(one["id"]), one)


# =============================================================================== A16-AC03

class AC03Time(Captured):
    def test_two_offsets_of_one_instant_are_equal(self):
        S = proofs()
        self.assertEqual(S.instant("2026-11-08T15:31:00+05:30"), S.instant("2026-11-08T10:01:00+00:00"))
        self.assertEqual(S.instant("2026-11-08T10:01:00.000+0000"), S.instant("2026-11-08T10:01:00Z"))
        for unknown in ("2026-11-08T10:01:00", "2026-11-08", "", None, "soon", 5):
            self.assertIsNone(S.instant(unknown), unknown)

    def test_later_text_is_not_later_work(self):
        """The work is ten minutes before the approval, but its text sorts after it."""
        self.write("s1", self.event("user-prompt", "2026-11-08T15:20:00+05:30", prompt="Work on ABC-1001: the filter"),
                   self.event("stop", "2026-11-08T15:21:00+05:30", message="Done"))
        self.ingest()
        self.cite("s1")
        rec = self.task()  # 10:00 UTC
        with mock.patch.object(common, "now_iso", lambda: common.now().isoformat(timespec="seconds")):
            self.refused(rec, "s1", "waiting", "before_approval")

    def test_earlier_text_is_not_earlier_work(self):
        rec = self.task()
        west = dt.timezone(dt.timedelta(hours=-8))
        at = (T0 + dt.timedelta(minutes=2)).astimezone(west).isoformat(timespec="seconds")
        self.assertLess(at, rec["approvals"][-1]["at"])
        self.write("s1", self.event("user-prompt", at, prompt="Work on ABC-1001: the filter"))
        self.advance(minutes=3)
        self.ingest()
        self.cite("s1")
        proof = self.starts(rec, "s1")["execution_attempt"]["proof"]
        self.assertEqual((proof["at"], proof["local_at"]), ("2026-11-08T10:02:00+00:00", at))

    def test_a_file_with_two_offsets_is_read_in_the_order_things_happened(self):
        rec = self.task()
        rows = [self.event("user-prompt", "2026-11-08T15:25:00+05:30", prompt="Work on ABC-1001: the filter"),   # 09:55
                self.event("user-prompt", "2026-11-08T10:02:00+00:00", prompt="Switch my work to ABC-1002"),     # 10:02
                self.event("post-tool", "2026-11-08T15:35:00+05:30", tool="Bash", input={})]                     # 10:05
        self.write("s1", *rows)
        self.advance(minutes=6)
        self.ingest()
        self.cite("s1")
        self.refused(rec, "s1", "waiting", "other_ticket")
        self.write("s1", self.event("user-prompt", "2026-11-08T15:37:00+05:30", prompt="Back to ABC-1001 now"))
        self.advance(minutes=2)
        self.ingest()
        self.assertEqual(self.shown(rec)["s1"], ("stale", "expired_unsubmitted"))  # 10:07, seven minutes after
        rec = execution.record_dispatch(rec["id"], rec["revision"], rec["approvals"][-1]["attempt"], "unknown")
        self.starts(rec, "s1")

    def test_a_time_without_a_zone_proves_nothing(self):
        rec = self.task()
        self.write("s1", self.event("user-prompt", "2026-11-08T23:59:00", prompt="Work on ABC-1001: the filter"),
                   self.event("post-tool", "2026-11-08T10:02:00+00:00", tool="Bash", input={}))
        self.advance(minutes=3)
        self.ingest()
        self.cite("s1")
        self.refused(rec, "s1", "uncertain", "time_unknown")

    def test_the_same_second_and_a_clock_ahead(self):
        rec = self.task()
        self.write("s1", self.event("user-prompt", prompt="Work on ABC-1001: the filter"))
        self.write("s2", self.event("user-prompt", self.stamp(hours=3), prompt="Work on ABC-1001: the filter"))
        self.ingest()
        self.cite("s1")
        self.cite("s2")
        self.refused(rec, "s1", "uncertain", "same_second")
        self.refused(rec, "s2", "uncertain", "clock_ahead")

    def test_two_prompts_in_one_second_keep_their_order_in_the_file(self):
        rec = self.task()
        self.advance(minutes=1)
        self.write("s1", self.event("user-prompt", prompt="Switch my work to ABC-1002"),
                   self.event("user-prompt", prompt="No: switch my work to ABC-1001"),
                   self.event("post-tool", self.stamp(seconds=30), tool="Bash", input={}))
        self.ingest()
        d = execution.session_decision(rec, "s1")
        self.assertEqual((d["code"], d["evidence"]["ref"][-2:]), ("matched", ":2"))
        self.assertGreater(d["evidence"]["until"], d["evidence"]["at"])

    def test_reading_the_same_events_twice_changes_nothing(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter")
        self.ingest()
        first = json.dumps(proofs().Index.load().rows("s1"))
        os.remove(common.wl("state.json"))  # every offset is lost: all of it is read again
        self.ingest()
        self.assertEqual(json.dumps(proofs().Index.load().rows("s1")), first)
        copied = dict(self.event("user-prompt", prompt="Work on ABC-1001: add the filter"), source="transcript")
        self.write("s1", copied)  # a recovered copy of the same prompt
        self.ingest()
        self.cite("s1")
        self.starts(rec, "s1")

    def test_a_late_line_counts_for_when_it_happened(self):
        before = self.stamp(minutes=-30)
        rec = self.task()
        self.turn("s1", "Work on ABC-1002: fix the badge")
        self.ingest()
        late = self.event("user-prompt", before, prompt="Work on ABC-1001: add the filter")
        self.write("s1", dict(late, source="transcript"))
        self.ingest()
        self.cite("s1")
        self.refused(rec, "s1", "waiting", "other_ticket")
        self.write("s1", dict(late, ts=self.stamp(seconds=-3), source="transcript"))
        self.ingest()
        self.starts(rec, "s1")


# =============================================================================== A16-AC04

class AC04Recovery(Captured):
    def index(self):
        ix = proofs().Index.load()
        return ix and (ix.files, {sid: ix.rows(sid) for sid in ix.sessions})

    def test_a_failed_write_never_stops_the_run_and_is_made_up_for(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter")
        with mock.patch.object(paths, "write_bytes", side_effect=OSError("No space left on device")):
            a = self.ingest()
        self.assertEqual(a.state["sessions"]["s1"]["files"][self.day + "/s1.jsonl"]["read"] > 0, True)
        self.assertIsNone(self.index())
        self.refused(rec, "s1", "uncertain", "index_missing")
        self.ingest()  # no new event: what was missed is read again
        self.assertEqual(self.shown(rec), {"s1": ("matched", "matched")})
        self.turn("s1", "Go on with the filter")
        with mock.patch.object(paths, "write_bytes", side_effect=OSError("No space left on device")):
            self.ingest()
        self.turn("s1", "Switch my work to ABC-1002")
        self.ingest()  # new events after missed ones: both are read
        kept = self.index()
        paths.delete(proofs().path())
        self.ingest()
        self.assertEqual(kept, self.index())
        self.assertEqual(len(kept[1]["s1"]), 3)
        self.starts(rec, "s1")

    def test_a_failure_while_making_references_leaves_everything_else(self):
        self.turn("s1", "Work on ABC-1001: add the filter")
        with mock.patch.object(proofs().Index, "take", side_effect=RuntimeError("synthetic")):
            a = self.ingest()
        self.assertEqual([t for _, t in a.state["recent_tickets"]], [A, A])
        self.assertGreater(a.store.day(self.day)["tickets"][A]["minutes"], 0)

    def test_stopped_between_the_references_and_the_offsets(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter")
        self.ingest(save=False)  # killed before state.json
        kept = self.index()
        self.assertFalse(os.path.exists(common.wl("state.json")))
        self.ingest()
        self.assertEqual(self.index(), kept)
        self.turn("s1", "Go on with it")
        self.ingest(save=False)
        self.turn("s1", "Now ABC-1002: fix the badge")
        self.ingest()
        clean = self.index()
        paths.delete(proofs().path())
        self.ingest()
        self.assertEqual(self.index(), clean, "a rebuild from the raw events gives the same")
        self.starts(rec, "s1")

    def test_references_are_on_disk_before_the_offsets_move(self):
        self.turn("s1", "Work on ABC-1001: add the filter")
        order = []
        real = paths.write_bytes, common.write_json

        def write_bytes(p, *a, **k):
            order.append(os.path.basename(p))
            return real[0](p, *a, **k)

        def write_json(p, *a, **k):
            order.append(os.path.basename(p))
            return real[1](p, *a, **k)
        with mock.patch.object(paths, "write_bytes", write_bytes), mock.patch.object(common, "write_json", write_json):
            self.ingest()
        self.assertLess(order.index("session-work.jsonl"), order.index("state.json"))

    def test_a_run_that_lost_its_lock_writes_no_references(self):
        self.turn("s1", "Work on ABC-1001: add the filter")
        a = agent.Agent()
        a.lock = mock.Mock(held=lambda: False)
        a.ingest()
        self.assertIsNone(self.index())

    def test_a_damaged_newer_or_missing_index_starts_nothing_and_is_rebuilt(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter")
        self.ingest()
        clean, p = self.index(), proofs().path()
        with open(p, "rb") as f:
            good = f.read()
        for bad in (good[:-20], good.replace(b'"named"', b'"names"'), b"", b"{}\n{}", good.replace(b'"v": 1', b'"v": 2')):
            with open(p, "wb") as f:
                f.write(bad)
            self.refused(rec, "s1", "uncertain", "index_missing")
            self.ingest()
            self.assertEqual(self.index(), clean)

    def test_an_older_version_that_ran_in_between_is_made_up_for(self):
        """79966cc reads events and moves its offsets without references; the index notices from its own offsets."""
        rec = self.task()
        self.turn("s1", "Look around")
        self.ingest()
        self.turn("s1", "Work on ABC-1001: add the filter")
        with mock.patch.object(agent, "SessionReferences", mock.Mock()):
            self.ingest()
        self.refused(rec, "s1", "waiting", "capture_behind")
        self.ingest()
        self.starts(rec, "s1")

    def test_catching_up_has_a_time_limit_and_goes_on_next_time(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter")
        with mock.patch.object(proofs().Index, "save", side_effect=OSError("synthetic")):
            self.ingest()
        with mock.patch.object(agent, "REFERENCE_S", -1):
            self.turn("s2", "Work on ABC-1001: add the filter")
            self.ingest()  # the new events are always taken, the missed ones wait
        self.assertEqual(self.shown(rec), {"s2": ("matched", "matched")})
        self.refused(rec, "s1", "waiting", "capture_behind")
        self.ingest()
        self.assertEqual(self.shown(rec), {"s1": ("matched", "matched"), "s2": ("matched", "matched")})

    def test_events_waiting_to_be_read_are_said(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter")
        self.refused(rec, "s1", "uncertain", "index_missing")
        self.ingest()
        self.turn("s2", "Work on ABC-1001: add the filter")
        self.refused(rec, "s2", "waiting", "capture_behind")
        self.refused(rec, "never-seen", "waiting", "session_unknown")
        for name in ("../s1", "", None, "a/b", 7):
            with self.assertRaisesRegex(ValueError, "name the captured session"):
                execution.associate(rec["id"], rec["revision"], name)

    def test_a_crash_around_the_association_keeps_the_checkpoint(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter")
        self.ingest()
        self.cite("s1")
        real = workflowio.durable_json
        for part in ("checkpoints", "head.json"):
            def durable(p, value, part=part):
                if part in p:
                    raise OSError(28, "No space left on device")
                real(p, value)
            with mock.patch.object(workflowio, "durable_json", durable), self.assertRaises(workflowstore.NotSaved):
                execution.associate(rec["id"], rec["revision"], "s1")
            self.assertEqual(workflowstore.load(rec["id"]), rec)
        self.starts(rec, "s1")

    def test_proof_that_is_gone_when_the_lock_is_held(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter")
        self.ingest()
        self.cite("s1")
        real = workflowstore.save

        def save(*a, **k):
            paths.delete(proofs().path())
            return real(*a, **k)
        with mock.patch.object(workflowstore, "save", save), self.assertRaises(execution.NotProven) as c:
            execution.associate(rec["id"], rec["revision"], "s1")
        self.assertEqual(c.exception.decision["code"], "index_missing")
        self.assertEqual(workflowstore.load(rec["id"]), rec)

    def test_an_uncertain_attempt_is_reconciled_never_repeated(self):
        rec = self.task()
        rec = execution.begin_dispatch(rec["id"], rec["revision"], rec["approvals"][-1]["attempt"])
        self.turn("s1", "Work on ABC-1001: add the filter")
        self.advance(minutes=20)
        self.assertEqual(execution.attempt_status(rec)["code"], "dispatch_unknown")
        with self.assertRaisesRegex(ValueError, "Execution status unknown"):
            self.approve(rec)
        self.ingest()
        self.cite("s1")
        rec = self.starts(rec, "s1")
        self.assertEqual([h["state"] for h in rec["approvals"][-1]["dispatch_history"]],
                         ["prepared", "dispatching", "unknown", "started"])
        with self.assertRaises(ValueError):
            companion.packet(rec["id"])

    def test_closing_the_pane_completes_nothing(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter")
        self.ingest()
        rec = execution.dismiss_handoff(rec["id"], rec["revision"], rec["approvals"][-1]["attempt"])
        self.assertEqual((rec["stage"], rec["approvals"][-1]["dispatch"], rec["owner"], rec["completions"]),
                         ("approved", "prepared", None, []))


class Expiry(Captured):
    def test_a_recorded_copy_is_reconciled_after_the_approval_ran_out(self):
        rec = self.task()
        rec = execution.record_dispatch(rec["id"], rec["revision"], rec["approvals"][-1]["attempt"], "copied")
        self.turn("s1", "Work on ABC-1001: add the filter", minutes=12)
        self.advance(hours=3)
        self.ingest()
        self.cite("s1")
        with self.assertRaisesRegex(ValueError, "expired"):
            companion.packet(rec["id"])
        self.assertTrue(execution.session_decision(rec, "s1")["evidence"]["after_expiry"])
        rec = self.starts(rec, "s1")
        with self.assertRaisesRegex(ValueError, "no current approved handoff"):
            companion.packet(rec["id"])
        self.assertEqual(len(rec["approvals"]), 1, "no new approval either")

    def test_work_while_the_approval_was_valid_needs_no_recorded_copy(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter", minutes=3)
        self.advance(hours=3)
        self.ingest()
        self.cite("s1")
        self.starts(rec, "s1")

    def test_a_proposal_that_ran_out_is_not_a_submission(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter", minutes=12)
        self.ingest()
        self.cite("s1")
        d = self.refused(rec, "s1", "stale", "expired_unsubmitted")
        self.assertEqual(d["allowed"], ["record_outcome", "approve_again"])
        rec = execution.record_dispatch(rec["id"], rec["revision"], rec["approvals"][-1]["attempt"], "unknown")
        self.starts(rec, "s1")

    def test_a_copy_pasted_late_is_its_own_proof(self):
        rec = self.task()
        text = companion.packet(rec["id"])
        self.turn("s1", text, minutes=30)
        self.ingest()
        self.cite("s1")
        self.starts(rec, "s1")


class Legacy(Captured):
    def test_a_session_known_only_by_a_citation_is_refused_with_a_way_on(self):
        rec = self.task()
        self.session("old-1", repo=self.shop, turn=False)
        self.refused(rec, "old-1", "uncertain", "index_missing")
        self.ingest()
        d = self.refused(rec, "old-1", "uncertain", "no_ticket_time")
        self.assertEqual(d["allowed"], ["wait", "record_outcome"])
        self.assertEqual(self.shown(rec), {"old-1": ("uncertain", "no_ticket_time")})
        rec = execution.record_dispatch(rec["id"], rec["revision"], rec["approvals"][-1]["attempt"], "rejected")
        self.assertEqual(self.approve(rec)["approvals"][-1]["dispatch"], "prepared")  # the explicit way on

    def test_a_file_time_is_never_evidence(self):
        self.turn("s1", "Work on ABC-1001: add the filter")
        self.ingest()
        self.cite("s1")
        self.advance(minutes=10)
        rec = self.task()
        later = (T0 + dt.timedelta(days=2)).timestamp()
        for p in (common.wl("raw", self.day, "s1.jsonl"), proofs().path(), common.wl("state.json")):
            os.utime(p, (later, later))
        self.refused(rec, "s1", "waiting", "before_approval")


# =============================================================================== A16-AC05

class AC05Bounds(Captured):
    EVENTS = 10_000

    def corpus(self):
        """One session, 10,000 events, two tickets that take turns; the last 500 turns are ABC-1002's alone. -> the raw
        turns [(instant, ticket)]."""
        turns, rows, at = [], [], T0 - dt.timedelta(hours=20)
        for i in range(self.EVENTS // 2):
            key = A if i % 2 == 0 and i < self.EVENTS // 2 - 500 else B
            at += dt.timedelta(seconds=10)
            rows += [self.event("user-prompt", at.isoformat(timespec="seconds"), prompt="Work on %s: part %d" % (key, i)),
                     self.event("post-tool", (at + dt.timedelta(seconds=4)).isoformat(timespec="seconds"), tool="Bash",
                                input={"command": "echo %d" % i})]
            turns.append((int(at.timestamp()), key))
        self.write("s1", *rows)
        return turns

    def test_ten_thousand_events_a_hundred_lookups(self):
        turns = self.corpus()
        recs = {A: self.task(A), B: self.task(B)}
        self.ingest()
        S = proofs()
        size, ix, rng = os.path.getsize(S.path()), S.Index.load(), random.Random(16)
        self.assertLessEqual(ix.count(), 2 * S.GROUP_ROWS)
        self.assertLess(size, 40_000)
        root = S.place(self.shop)
        for key, kept in ((A, [t for t, k in turns if k == A][-S.GROUP_ROWS]), (B, [t for t, k in turns if k == B][-S.GROUP_ROWS])):
            self.assertTrue(ix.lost_after("s1", key, root, kept - 60), "older turns were dropped")
            self.assertFalse(ix.lost_after("s1", key, root, kept - 1))
        opened, real, took, false_start, missed, incomplete = [], builtins.open, [], 0, 0, 0

        def watched(p, *a, **k):
            opened.append(str(p))
            return real(p, *a, **k)
        for n in range(100):
            key = (A, B)[n % 2]
            at = rng.randrange(turns[0][0], turns[-1][0] + 60) if n % 4 < 2 else rng.randrange(turns[-600][0], turns[-1][0] + 60)
            rec = recs[key]
            rec["approvals"][-1].update(at=S.utc(at), expires_at=S.utc(turns[-1][0] + 900))
            t0 = time.perf_counter()
            with mock.patch.object(builtins, "open", watched):
                d = execution.session_decision(rec, "s1")
            took.append(time.perf_counter() - t0)
            real_work = any(k == key and t > at for t, k in turns)
            false_start += d["result"] == "matched" and not real_work
            missed += real_work and d["result"] != "matched"
            incomplete += not d["complete"]
        self.assertEqual((false_start, missed), (0, 0))
        self.assertGreater(incomplete, 0, "dropped rows are said")
        self.assertFalse([p for p in opened if os.sep + "raw" + os.sep in p], "no captured event is read again")
        p95 = sorted(took)[94] * 1000
        if os.environ.get("CG_A16_REPORT"):
            print("\nA16 lookups: median %.1f ms, p95 %.1f ms, worst %.1f ms; %d rows kept of %d turns, %d bytes, raw %d bytes"
                  % (sorted(took)[49] * 1000, p95, max(took) * 1000, ix.count(), len(turns), size,
                     os.path.getsize(common.wl("raw", self.day, "s1.jsonl"))))
        self.assertLessEqual(p95, 100)

    def test_the_whole_index_is_bounded_and_says_what_it_dropped(self):
        S = proofs()
        t0 = S.instant(T0)
        with mock.patch.object(S, "ROWS", 50):
            work = S.Index(since=0)
            for n in range(80):
                at = S.utc(t0 + n)
                work.take(self.day, "s%03d" % n, 0, 1, [{"event": "user-prompt", "ts": at, "repo_root": self.shop, "_ln": 1,
                                                         "_t": A, "_src": "prompt", "_turn": {"at": at, "root": self.shop}}], "p")
            work.save()
        work = S.Index.load()
        self.assertEqual((work.count(), work.since), (50, t0 + 29))
        root = S.place(self.shop)
        self.assertTrue(work.lost_after("s001", A, root, t0 + 5))
        self.assertFalse(work.lost_after("s079", A, root, t0 + 30))

    def test_after_raw_retention_the_answer_is_incomplete_not_no(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1002: fix the badge")
        self.ingest()
        self.cite("s1")
        self.advance(days=40)
        a = agent.Agent()
        for f in a.state["sessions"]["s1"]["files"].values():
            f["extracted"] = f["read"]
        a.prune()
        agent.save_state(a)
        self.assertFalse(os.path.exists(common.wl("raw", self.day, "s1.jsonl")))
        self.assertEqual(proofs().Index.load().count(), 0)
        d = execution.session_decision(rec, "s1")
        self.assertEqual((d["result"], d["code"], d["complete"]), ("uncertain", "no_ticket_time", False))
        d = execution.session_decision(rec, "s9")
        self.assertEqual((d["result"], d["code"], d["complete"]), ("uncertain", "coverage_lost", False))

    def test_the_index_holds_references_only(self):
        self.write("s1", self.event("user-prompt", prompt="Work on ABC-1001: zebra prompt words"),
                   self.event("post-tool", self.stamp(seconds=2), tool="Bash", input={"command": "zebra command words"}),
                   self.event("stop", self.stamp(seconds=4), message="zebra answer words"))
        self.ingest()
        with open(proofs().path(), "rb") as f:
            data = f.read()
        self.assertNotIn(b"zebra", data)
        self.assertNotIn(b"transcript", data.lower())
        self.assertEqual(set(json.loads(data.split(b"\n")[1])), {"since", "files", "names", "sessions"})

    def test_the_hooks_know_nothing_of_it(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(common.__file__)))
        for rel in ("chitragupta/hook.py", "hooks/run.py", "chitragupta/capture.py"):
            with open(os.path.join(root, *rel.split("/")), encoding="utf-8") as f:
                self.assertNotIn("sessionproof", f.read())


class OneDecision(Captured):
    """The pure function alone, the answers a surface gets, and that every reason has a way on."""

    def want(self, **kw):
        S = proofs()
        return dict({"ticket": A, "root": S.place(self.shop), "scope": "p1", "approval_scope": "p1", "attempt": "x_1",
                     "approved_at": "2026-11-08T10:00:00+00:00", "expires_at": "2026-11-08T10:05:00+00:00",
                     "dispatch": "prepared", "copied": False, "stage": "approved", "revision": 4, "expected": 4,
                     "owned": False, "now": T0 + dt.timedelta(minutes=4)}, **kw)

    def row(self, minute, **kw):
        S = proofs()
        at = S.instant(T0) + minute * 60
        return dict(dict.fromkeys(S.FIELDS), **dict({"ticket": A, "root": S.place(self.shop), "how": "named",
                                                     "source": "hook", "scope": "p1", "day": self.day, "line": 3, "turn": at,
                                                     "first": at, "last": at + 30, "offset": 0}, **kw))

    def seen(self, *rows, **kw):
        return dict({"session": "s1", "known": True, "rows": list(rows), "ended": False, "cited": False, "index": True,
                     "indexed": True, "behind": False, "lost": False}, **kw)

    def test_the_attempt_is_checked_before_any_session(self):
        S = proofs()
        good = self.seen(self.row(1))
        self.assertEqual(S.decide(self.want(), good)["code"], "matched")
        for code, kw in (("task_changed", {"expected": 3}), ("no_handoff", {"attempt": None}),
                         ("handoff_closed", {"dispatch": "started"}), ("handoff_closed", {"dispatch": "cancelled"}),
                         ("not_prepared", {"stage": "paused"}), ("profile_changed", {"scope": "p2"}),
                         ("approval_time", {"approved_at": "2026-11-08T10:00:00"}), ("worktree_owned", {"owned": True})):
            d = S.decide(self.want(**kw), good)
            self.assertEqual((d["code"], d["evidence"]), (code, None))

    def test_the_answer_does_not_depend_on_the_order_of_the_rows(self):
        S = proofs()
        rows = [self.row(-20), self.row(1, how="compared"), self.row(2, ticket=B), self.row(3, line=9), self.row(2, line=7),
                self.row(4, root="elsewhere")]
        want, seen = {json.dumps(S.decide(self.want(), self.seen(*random.Random(n).sample(rows, len(rows)))), sort_keys=True)
                      for n in range(20)}, self.seen(*rows)
        self.assertEqual(len(want), 1)
        before = json.dumps(seen, sort_keys=True)
        self.assertTrue(S.decide(self.want(), seen)["evidence"]["ref"].endswith(":7"))
        self.assertEqual(json.dumps(seen, sort_keys=True), before, "nothing is changed")

    def test_incomplete_coverage_never_says_it_did_not_happen(self):
        S = proofs()
        for kw, code in (({"index": False}, "index_missing"), ({"behind": True}, "capture_behind"),
                         ({"lost": True}, "coverage_lost"), ({}, "before_approval")):
            d = S.decide(self.want(), self.seen(self.row(-20), **kw))
            self.assertEqual((d["code"], d["complete"]), (code, not kw))

    def test_every_reason_has_a_safe_sentence_and_a_way_on(self):
        S = proofs()
        for code, (result, text, allowed) in S.REASONS.items():
            self.assertIn(result, S.RESULTS)
            self.assertTrue(text.endswith(".") and allowed and set(allowed) <= set(S.ACTIONS), code)
            self.assertNotRegex(text, r"ABC-|[\\/]\w+[\\/]|%")
            self.assertEqual("associate" in allowed, code == "matched")
        self.assertEqual({r[0] for r in S.REASONS.values()}, set(S.RESULTS))
        codes = {c for c in S._WORST_LAST} | set(S._NOT_YET)
        self.assertLessEqual(codes, set(S.REASONS))

    def test_what_a_surface_gets(self):
        rec = self.task()
        self.ingest()
        st = execution.attempt_status(rec)
        self.assertEqual((st["result"], st["code"], st["sessions"], st["checkpoint"]["revision"]),
                         ("waiting", "no_session", [], rec["revision"]))
        self.turn("s1", "Work on ABC-1001: add the filter")
        self.assertEqual({k: execution.attempt_status(rec)[k] for k in ("code", "complete", "allowed")},
                         {"code": "events_waiting", "complete": False, "allowed": ["wait"]})
        self.ingest()
        got = execution.observed_sessions(rec)[0]
        self.assertLessEqual({"id", "last_event", "ended", "result", "code", "text", "action", "allowed", "evidence"}, set(got))
        self.assertEqual((got["id"], got["last_event"], got["ended"]), ("s1", self.stamp(), False))
        self.assertEqual(execution.attempt_status(rec)["result"], "matched")
        self.starts(rec, "s1")
        done = workflowstore.load(rec["id"])
        self.assertEqual(execution.attempt_status(done)["code"], "handoff_closed")
        self.refused(done, "s1", "stale", "handoff_closed")

    def test_a_continuation_needs_work_of_its_own(self):
        rec = self.task()
        self.turn("s1", "Work on ABC-1001: add the filter")
        self.ingest()
        rec = companion.pause(self.starts(rec, "s1")["id"], rec["revision"] + 1, "Lunch")
        self.advance(minutes=30)
        with mock.patch.object(companion, "new_intent", wraps=companion.new_intent) as made:
            rec = execution.approve_continuation(rec["id"], rec["revision"], companion.resume(rec["id"])["id"], True, "copy")
        self.assertEqual(made.call_count, 1)
        self.assertEqual(set(made.call_args.kwargs), {"continuation", "resume_stage"})
        self.refused(rec, "s1", "waiting", "before_approval")
        self.turn("s1", "yes, go on with ABC-1001")
        self.ingest()
        self.starts(rec, "s1")


if __name__ == "__main__":
    unittest.main()
