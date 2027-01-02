"""The branch step of a background run: it saves as it goes, stops in time, the next run goes on where it stopped, and
git answers that never change are asked for once (synthetic tickets ABC-…; real git in throwaway repositories).
"""
import datetime as dt
import json
import os
import unittest
from unittest import mock

from tests.support import Isolated, write_config
from tests.test_branch_tracking import NOW, T, TrackingCase, pr

A, B, C = "a" * 40, "b" * 40, "c" * 40
KEYS = [T, "ABC-1002", "ABC-1003"]


class Killed(BaseException):
    """The scheduler ends the process: nothing after this point runs."""


def no_time(name="BRANCH_BUDGET_S"):
    """Every run is late for this part: it gets no minute of its own either."""
    from chitragupta import agent
    return mock.patch.multiple(agent, **{name: 0, "PART_MIN_S": 0})


class Step(TrackingCase):
    """Three tickets, each with its own pushed branch. ABC-1003 was last worked on months ago: only its changed branch
    brings it into the step, so a run that leaves it out must hand it on."""

    def setUp(self):
        super().setUp()
        self.config = dict(self.cfg("qa-only", pr_source="git"), github_remote="", push_enabled=False)
        write_config(self.home, self.config)
        with open(os.path.join(self.home, "data", "tickets", "ABC-1003.json"), "w", encoding="utf-8") as f:
            json.dump({"id": "ABC-1003", "last": "2026-01-05"}, f)
        for t in KEYS:
            self.sb.branch("feature/" + t, "origin/qa")
            self.sb.commit(t + " add totals")
            self.sb.push("feature/" + t)
        self.asked = []  # (ticket, forced) of every check
        self.days = 0

    def tick(self, before=None, force=(), agent_setup=None):
        """One branch step. `before(ticket)` runs ahead of each ticket's check."""
        from chitragupta import agent, common, delivery
        real = delivery.update_ticket

        def update(store, key, rx, cfg, now=None, force=False):
            if before:
                before(key)
            self.asked.append((key, force))
            return real(store, key, rx, cfg, now, force)
        self.days += 1
        with mock.patch.object(common, "now", return_value=NOW + dt.timedelta(days=self.days)), \
                mock.patch.object(delivery, "update_ticket", update):
            a = agent.Agent()
            a.git_force = set(force)
            if agent_setup:
                agent_setup(a)
            a.run_branches()
            a.checkpoint()
        return a

    def state(self):
        from chitragupta import common
        return common.read_json(common.wl("state.json"))

    def checked(self):
        """The tickets whose delivery is on disk."""
        from chitragupta import common, store
        return [t for t in KEYS if (common.read_json(store.ticket_path(t)) or {}).get("git")]

    def test_a_late_run_leaves_the_rest_to_the_next_ones(self):
        with no_time():  # one ticket each
            self.tick()
            self.assertEqual(self.checked(), KEYS[:1])
            self.assertEqual(self.state()["branches_left"]["tickets"], KEYS[1:])
            self.tick()
            self.assertEqual(self.checked(), KEYS[:2])
            self.assertEqual(self.state()["branches_left"]["tickets"], [KEYS[2], T])  # a queue: ABC-1003 is next
            self.tick()
        self.assertEqual([t for t, _ in self.asked], KEYS)
        self.assertEqual(self.checked(), KEYS)
        self.tick()
        self.assertNotIn("branches_left", self.state())

    def test_a_message_that_becomes_due_ends_the_checks(self):
        """It waits for the check of one ticket at most, and the others come first in the next run."""
        from chitragupta import agent
        due = []
        with mock.patch.object(agent.Agent, "message_due", lambda a: bool(due)):
            a = self.tick(due.append)  # due from the first ticket's check on
            self.assertTrue(a._tracker().late())  # nor is another branch's PR asked for
            self.assertEqual(self.checked(), KEYS[:1])
            self.assertEqual(self.state()["branches_left"]["tickets"], KEYS[1:])
            due.clear()
            self.assertFalse(a._tracker().late())
            self.tick()
        self.assertEqual([t for t, _ in self.asked], KEYS + KEYS[:1])
        self.assertEqual(self.checked(), KEYS)

    def test_a_message_that_becomes_due_ends_the_release_checks(self):
        """Every ticket with a release has one before the branch checks and one right after its own. The message waits for
        one of them at most. The next run goes through all the tickets, the second time from where this one stopped."""
        from chitragupta import agent, release
        write_config(self.home, dict(self.config, releases={"enabled": True}))
        for phase, then in (("resolve", KEYS), ("evaluate", KEYS[1:] + KEYS[:1])):
            due, done, real = [], [], getattr(release, phase)

            def step(store, key, *rest):
                done.append(key)
                if len(done) == 1:
                    due.append(key)
                return real(store, key, *rest)
            with self.subTest(phase), mock.patch.object(release, phase, step), \
                    mock.patch.object(agent.Agent, "message_due", lambda a: bool(due)):
                self.tick()
                self.assertEqual(done, KEYS[:1])
                due.clear()
                self.tick()
                self.assertEqual(done, KEYS[:1] + then)

    def released(self):
        """The tickets whose release check is on disk."""
        from chitragupta import common, store
        return [t for t in KEYS if ((common.read_json(store.ticket_path(t)) or {}).get("release") or {}).get("computed_at")]

    def test_a_stopped_run_keeps_the_release_checks_it_made(self):
        """They were saved only when all of them were done: a run stopped before that started again with the first one."""
        from chitragupta import agent, release
        write_config(self.home, dict(self.config, releases={"enabled": True}))
        real, done = release.evaluate, []

        def evaluate(store, key, *rest):
            if len(done) == 2:
                raise Killed()
            done.append(key)
            return real(store, key, *rest)
        with mock.patch.object(release, "evaluate", evaluate), mock.patch.object(agent, "BRANCH_SAVE_S", 0):
            with self.assertRaises(Killed):
                self.tick()
            self.assertEqual(self.released(), KEYS[:2])
            self.assertEqual(self.state()["branches_left"]["tickets"], KEYS[2:])
            done[:] = []
            with self.assertRaises(Killed):
                self.tick()
            self.assertEqual(done, [KEYS[2], T])
        self.assertEqual(self.released(), KEYS)

    def test_a_ticket_is_never_judged_ahead_of_its_branch_check(self):
        """Its release check reads what the delivery check found. When that waits, a fresh fetch would make an old "not
        there yet" look like a fact."""
        from chitragupta import release
        write_config(self.home, dict(self.config, releases={"enabled": True}))
        real = release.evaluate

        def evaluate(store, key, *rest):
            self.asked.append((key, "release"))
            return real(store, key, *rest)
        with no_time(), mock.patch.object(release, "evaluate", evaluate):
            self.tick()
            self.tick()
        self.assertEqual(self.asked, [(T, False), (T, "release"), (KEYS[1], False), (KEYS[1], "release")])

    def test_an_idle_ticket_left_over_is_owed_its_release_check_only(self):
        """Nobody worked on ABC-1003 for months: waiting in the queue is no reason to check its delivery again."""
        from chitragupta import release
        write_config(self.home, dict(self.config, releases={"enabled": True}))
        self.tick()
        real, judged = release.evaluate, []

        def evaluate(store, key, *rest):
            judged.append(key)
            return real(store, key, *rest)
        self.asked[:] = []
        with no_time(), mock.patch.object(release, "evaluate", evaluate):
            self.tick()
            self.assertEqual(self.state()["branches_left"], {"tickets": KEYS[1:], "force": [], "release": KEYS[2:]})
            self.tick()
            self.tick()
        self.assertEqual((judged, [t for t, _ in self.asked]), (KEYS, KEYS[:2]))

    def test_a_stopped_run_keeps_the_tickets_it_checked(self):
        from chitragupta import agent, common

        def stop(key):
            if key == KEYS[2]:
                raise Killed()

        def learn(a):  # a config change of this run, as from an inbox line the checkpoint marks as read
            a.cfg["ticket_prefixes"], a.cfg_dirty = ["ABC", "XYZ"], True
        with mock.patch.object(agent, "BRANCH_SAVE_S", 0), self.assertRaises(Killed):
            self.tick(stop, agent_setup=learn)
        self.assertEqual(self.checked(), KEYS[:2])
        self.assertEqual(self.state()["branches_left"]["tickets"], KEYS[2:])
        self.assertEqual(common.load_config()["ticket_prefixes"], ["ABC", "XYZ"])
        self.assertTrue(common.read_json(os.path.join(self.home, "data", "git", "shop-api", "patch-ids.json")))
        self.tick()
        self.assertEqual(self.checked(), KEYS)

    def test_your_own_decision_comes_first_and_is_not_forgotten(self):
        with no_time():
            self.tick(force=KEYS[1:])
            self.assertEqual(self.state()["branches_left"], {"tickets": [KEYS[2], T], "force": [KEYS[2]]})
            self.tick()
        self.assertEqual(self.asked, [(KEYS[1], True), (KEYS[2], True)])

    def test_one_failing_ticket_does_not_hold_up_the_others(self):
        write_config(self.home, dict(self.config, releases={"enabled": True}))

        def fail(key):
            if key == T:
                raise ValueError("no such thing")
        self.tick(fail)
        self.assertEqual(self.checked(), KEYS[1:])
        self.assertEqual(self.released(), KEYS[1:])  # nor is it judged without its check


class LostLock(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        write_config(self.home, {"ticket_prefixes": ["ABC"], "github_remote": ""})

    def test_a_run_that_lost_its_lock_in_the_branch_step_ends(self):
        from chitragupta import agent
        a = agent.Agent()
        with mock.patch.object(a, "run_branches", side_effect=agent.LockLost("taken over")), \
                self.assertRaises(agent.LockLost):
            a.run_sources()

    def test_each_repository_keeps_the_lock_fresh(self):
        from chitragupta import gittrack
        repo = os.path.join(self.home, "shop")
        os.makedirs(os.path.join(repo, ".git"))
        calls = []
        tr = gittrack.Tracker({"watched_repos": [repo]}, {}, None, alive=lambda: calls.append("alive"))
        with mock.patch.object(tr, "refresh_repo", side_effect=lambda *a, **k: calls.append("repo")):
            tr.refresh([repo])
        self.assertEqual(calls, ["alive", "repo"])


class KeptAnswers(TrackingCase):
    """The same verdicts with and without the kept answers, and no question asked twice."""

    def look(self, facts):
        """One forced check in a new refresh -> (the ticket's delivery, [git subcommands of the check])."""
        from chitragupta import delivery, gitfacts, gitro, gittrack
        from chitragupta.store import Store
        cfg, store, real, seen = self.cfg("release-then-qa"), Store(), gitro.run, []
        tr = gittrack.Tracker(cfg, {}, store, now=NOW, pr_fetch=lambda r, b: [p for p in self.prs if p["source"] == b])
        rx = tr.refresh(fetch=False)
        if not facts:
            for r in rx.values():
                r.facts = None
        self.assertIsInstance(tr.facts, gitfacts.Facts)

        def run(c, path, args, **k):
            seen.append(args[0])
            return real(c, path, args, **k)
        with mock.patch.object(gitro, "run", run):
            delivery.update_ticket(store, T, rx, cfg, now=NOW, force=True)
        tr.save_answers(rx)
        return json.loads(json.dumps(store.ticket(T)["git"]["repos"]["shop-api"])), seen

    def test_the_second_check_asks_no_settled_question_again(self):
        sb, b = self.sb, "feature/" + T
        sb.branch(b, "origin/release/1.0")
        sb.commit(T + " add part1")
        sb.commit(T + " add part2")
        sb.push(b)
        merge, head = sb.merge(b, "release/1.0")
        self.prs.append(pr(5, b, "release/1.0", merge_commit=merge, head=head))
        merge, head = sb.merge(b, "qa")
        self.prs.append(pr(6, b, "qa", merge_commit=merge, head=head))
        sb.git("revert", "--no-edit", "-m", "1", merge)
        sb.push("qa")
        sb.branch(b + "-late", "origin/release/1.0")
        sb.commit(T + " add part3")  # in no PR
        sb.push(b + "-late")
        plain, asked = self.look(False)
        self.assertTrue({"merge-base", "patch-id"} <= set(asked))
        first, _ = self.look(True)
        again, asked = self.look(True)
        self.assertEqual(first, plain)
        self.assertEqual(again, plain)
        self.assertFalse({"merge-base", "patch-id"} & set(asked), asked)
        self.assertEqual({c["s"] for r in plain["rows"] for c in r["cells"].values()},
                         {"in", "reverted", "missing"})


class Facts(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()

    def repo(self, answers, shallow=False, refs=None):
        """A Repo whose git calls answer from {subcommand: (code, stdout)}."""
        from chitragupta import gitfacts, gitro, gittrack
        self.calls = []

        def run(cfg, path, args, timeout=60, input_text=None):
            self.calls.append(args[0])
            if "--is-shallow-repository" in args:
                return 0, "true\n" if shallow else "false\n", ""
            return answers.get(args[0], (0, "")) + ("",)
        p = mock.patch.object(gitro, "run", run)
        p.start()
        self.addCleanup(p.stop)
        r = gittrack.Repo({}, os.path.join(self.home, "shop"), facts=gitfacts.Facts("2026-10-10"))
        r.refs = {k: {"sha": v, "kind": "remote"} for k, v in (refs or {}).items()}
        return r

    def test_only_a_real_answer_is_kept(self):
        for code, kept in ((0, True), (1, False), (128, None)):  # 128: git could not tell
            r = self.repo({"merge-base": (code, "")})
            self.assertEqual(r.is_ancestor(A, B), code == 0)
            self.assertIs(r.facts.contains(B, A), kept)

    def test_a_branch_counts_by_its_tip(self):
        r = self.repo({"merge-base": (0, "")}, refs={"origin/qa": B})
        self.assertTrue(r.is_ancestor(A, "origin/qa"))
        self.assertIs(r.facts.contains(B, A), True)
        r.refs["origin/qa"]["sha"] = C
        self.assertIsNone(r.facts.contains(C, A))

    def test_a_shallow_clone_teaches_nothing(self):
        r = self.repo({"merge-base": (1, "")}, shallow=True)
        self.assertFalse(r.is_ancestor(A, B))
        self.assertIsNone(r.facts.contains(B, A))

    def test_containing_keeps_each_target_but_one_that_moved(self):
        refs = {"origin/qa": B, "origin/uat": C, "origin/main": "d" * 40}
        out = "refs/remotes/origin/qa %s\nrefs/remotes/origin/uat %s\n" % (B, "e" * 40)
        r = self.repo({"for-each-ref": (0, out)}, refs=refs)
        self.assertEqual(r.containing(A, sorted(refs)), {"origin/qa", "origin/uat"})
        self.assertEqual([r.facts.contains(x, A) for x in (B, C, "d" * 40)], [True, None, False])
        r.facts.put_contains(C, A, False)
        r._anc.clear()
        self.calls.clear()
        self.assertEqual(r.containing(A, sorted(refs)), {"origin/qa"})
        self.assertEqual(self.calls, [])

    def test_saved_read_back_and_dropped_when_unused(self):
        from chitragupta import common, gitfacts
        f = gitfacts.Facts("2026-10-10")
        f.put_contains(B, A, True)
        f.put_contains(B, C, False)
        f.put_undo(A, True, "")
        f.put_contains("HEAD", A, True)  # not a full id
        f.save()
        g = gitfacts.Facts("2026-10-30")
        self.assertEqual((g.contains(B, A), g.contains(B, C), g.contains("HEAD", A)), (True, False, None))
        self.assertEqual((g.undo(A, True), g.undo(A, False)), ("", None))
        g.save()  # used today: kept 30 days from now
        for day, known in (("2026-11-29", True), ("2026-12-31", None)):
            h = gitfacts.Facts(day)
            h.put_contains(C, A, True)
            h.save()
            self.assertIs(gitfacts.Facts(day).contains(B, A), known, day)
        with open(common.wl("cache", "git-facts.json"), "w", encoding="utf-8") as x:
            x.write('{"tips": [1], "undo"')
        self.assertIsNone(gitfacts.Facts().contains(C, A))


if __name__ == "__main__":
    unittest.main()
