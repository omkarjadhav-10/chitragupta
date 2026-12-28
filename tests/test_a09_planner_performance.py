"""A09: the Companion snapshot and the Daily Planner read slim facts, and only what changed.

Deterministic work counts, invalidation, fallback and access tests. Timings are in
tests.test_companion_views.Scale. Synthetic data only (ABC-…, acme.test), isolated homes, frozen clock.
"""
import builtins
import errno
import io
import json
import os
import threading
from contextlib import redirect_stdout
from unittest import mock

from tests.support import write_config
from tests.test_companion_state import HEAD1, JIRA, plan_body
from tests.test_companion_views import ViewBase, tree
from chitragupta import (common, companion, companion_mcp, companionplanning as planning, companionviews as views,
                         prlink, profile, store, workflowmodel as model, workflowstore)
from chitragupta.dashboard import api, companion_api
from chitragupta.safety import workflowio

CACHES = ("_RECORDS", "_SLIM", "_JIRA", "_ROWS", "_CARDS")


def summaries_dir():
    return common.hp("data", "workflows", ".summaries")


class A09Base(ViewBase):
    def setUp(self):
        super().setUp()
        self.cold()

    def cold(self):
        """What a new process starts with."""
        for name in CACHES:
            getattr(views, name).clear()
        api._cache.clear()
        api._SCOPE.clear()

    def config(self, **profile_fields):
        cfg = json.loads(json.dumps(self.cfg))
        cfg["profile"].update(profile_fields)
        write_config(common.home(), cfg)
        return cfg

    def tasks(self, n):
        """n visible tickets, ABC-2000.., each with a saved plan of its own."""
        self.config(include_tickets=dict(self.cfg["profile"]["include_tickets"],
                                         **{"ABC-%d" % (2000 + i): "Task %d" % i for i in range(n)}))
        self.cfg = common.load_config()
        out = []
        for i in range(n):
            common.write_json(store.ticket_path("ABC-%d" % (2000 + i)), store.new_ticket("ABC-%d" % (2000 + i)))
            out.append(self.planned(key="ABC-%d" % (2000 + i)))
        return out

    def opened(self, fn):
        """(result, {kind: files opened}) of one read."""
        seen, real = [], builtins.open

        def spy(path, *a, **k):
            seen.append(str(path).replace("\\", "/"))
            return real(path, *a, **k)
        with mock.patch.object(builtins, "open", spy):
            out = fn()
        kinds = {"checkpoint": "/checkpoints/", "summary": "/.summaries/", "head": "/head.json",
                 "ticket": "/data/tickets/", "jira": "/data/jira/"}
        return out, {k: sum(1 for p in seen if part in p) for k, part in kinds.items()}

    def answer(self, **args):
        """A read without what names the moment it was made."""
        return {k: v for k, v in views.read(args).items() if k not in ("generated_at", "generated_local")}

    def both(self):
        return self.answer(operation="planner"), self.answer(operation="snapshot")

    def without_summaries(self):
        """The same answers from the canonical checkpoints alone."""
        self.cold()
        with mock.patch.object(workflowstore, "_read_shard", lambda path: {}):
            out = self.both()
        self.cold()
        return out


class Work(A09Base):
    """AC03: what one read loads."""

    def test_a_first_read_opens_no_checkpoint(self):
        self.tasks(12)
        self.cold()
        out, n = self.opened(lambda: self.read("planner"))
        self.assertEqual(sum(1 for c in out["items"] if c["workflow"]), 12)
        self.assertEqual(n["checkpoint"], 0, "no plan body is read for a listing")
        self.assertEqual((n["head"], n["ticket"]), (12, 14))
        self.assertLessEqual(n["summary"], 12)

    def test_an_unchanged_read_opens_and_builds_nothing(self):
        self.tasks(6)
        self.read("planner")
        self.read("snapshot")
        with mock.patch.object(planning, "card", side_effect=AssertionError("card rebuilt")), \
                mock.patch.object(api, "ticket_summary", side_effect=AssertionError("row rebuilt")), \
                mock.patch.object(workflowstore, "load", side_effect=AssertionError("checkpoint loaded")):
            for op in ("planner", "snapshot"):
                _, n = self.opened(lambda: self.read(op))
                self.assertEqual(set(n.values()), {0}, (op, n))

    def test_one_changed_head_reloads_only_that_task(self):
        recs = self.tasks(6)
        self.read("planner")
        rec = companion.review(recs[2]["id"], recs[2]["revision"], "Looks right")
        built = []
        real = planning.card
        with mock.patch.object(planning, "card", lambda row, *a, **k: built.append(row["key"]) or real(row, *a, **k)):
            out, n = self.opened(lambda: self.read("planner"))
        self.assertEqual(built, ["ABC-2002"])
        self.assertEqual((n["checkpoint"], n["head"], n["summary"]), (0, 1, 1))
        self.assertEqual({c["ticket"]: c["stage"] for c in out["items"]}["ABC-2002"], rec["stage"])

    def test_a_location_is_resolved_once_per_read_and_again_in_the_next(self):
        self.tasks(6)
        real, asked = profile.Policy.repo_in_scope, []
        with mock.patch.object(profile.Policy, "repo_in_scope", lambda s, p: asked.append(p) or real(s, p)):
            self.read("planner")
            self.assertEqual(len(asked), 1)
            self.read("planner")
            self.assertEqual(len(asked), 2, "a permission is never kept for the next answer")

    def test_ticket_folder_is_listed_once_per_read(self):
        self.tasks(3)
        walks = []
        real = views._stats
        with mock.patch.object(views, "_stats", lambda folder: walks.append(os.path.basename(folder)) or real(folder)), \
                mock.patch.object(api, "_ticket_records", side_effect=AssertionError("walked again")):
            self.read("snapshot")
        self.assertEqual(sorted(walks), ["jira", "tickets"])


class Summary(A09Base):
    """The stored summary is derived: with it, without it or with a wrong one the answer is the same."""

    def shard_of(self, wid):
        return workflowstore._shard(wid)

    def test_it_holds_no_plan_text_and_equals_the_checkpoint(self):
        rec = self.planned()
        entry = workflowstore._read_shard(self.shard_of(rec["id"]))[rec["id"]]
        self.assertEqual(entry["slim"], workflowstore.slim(workflowstore.load(rec["id"])))
        with open(self.shard_of(rec["id"]), encoding="utf-8") as f:
            text = f.read()
        for hidden in (plan_body()["text"], "Expected behavior", "Recorded design detail"):
            self.assertNotIn(hidden, text)

    def test_missing_corrupt_older_and_stale_give_the_same_answer_and_a_read_never_repairs(self):
        recs = self.tasks(5)
        self.cold()
        want = self.both()
        self.assertEqual(want, self.without_summaries())
        path = self.shard_of(recs[0]["id"])
        with open(path, encoding="utf-8") as f:
            good = json.load(f)

        def variant(**changed):
            return json.dumps(dict(json.loads(json.dumps(good)), **changed))
        wrong = json.loads(json.dumps(good["entries"]))
        wrong[recs[0]["id"]]["slim"]["stage"] = "completed"
        other = json.loads(json.dumps(wrong))
        other[recs[0]["id"]]["digest"] = "0" * 64
        moved = json.loads(json.dumps(wrong))
        moved[recs[0]["id"]]["slim"]["id"] = recs[1]["id"]
        newer = json.loads(json.dumps(wrong))
        newer[recs[0]["id"]]["schema_version"] = model.SCHEMA + 1
        bodies = {"cut": variant()[:-40], "empty": "", "not an object": "[1]", "null": "null",
                  "older version": variant(v=0, entries=wrong, check=model.digest(wrong)),
                  "changed content": variant(entries=wrong),
                  "another checkpoint": variant(entries=other, check=model.digest(other)),
                  "another task": variant(entries=moved, check=model.digest(moved)),
                  "newer schema": variant(entries=newer, check=model.digest(newer)),
                  "no entries": variant(entries={}, check=model.digest({}))}
        for name, body in bodies.items():
            with self.subTest(name):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(body)
                self.cold()
                before = tree(self.home, self.user_dir)
                self.assertEqual(self.both(), want)
                self.assertEqual(tree(self.home, self.user_dir), before, "reading writes nothing")
        with self.subTest("missing"):
            os.remove(path)
            self.cold()
            self.assertEqual(self.both(), want)
            self.assertFalse(os.path.exists(path))

    def test_a_summary_that_cannot_be_written_never_fails_a_save(self):
        rec = self.planned()
        real = workflowio.durable_json

        def full(path, value):
            if ".summaries" in path:
                raise OSError(errno.ENOSPC, "No space left on device")
            real(path, value)
        with mock.patch.object(workflowio, "durable_json", full):
            rec = companion.review(rec["id"], rec["revision"], "Looks right")
        self.cold()
        self.assertEqual(self.both(), self.without_summaries())
        self.assertEqual(self.read("snapshot", workflow=rec["id"])["workflow_context"]["revision"], rec["revision"])

    def test_interrupted_publication_keeps_the_earlier_task_and_its_summary(self):
        rec = self.planned()
        real = workflowio.durable_json

        def fail(path, value):
            if path.endswith("head.json"):
                raise OSError(errno.ENOSPC, "No space left on device")
            real(path, value)
        with mock.patch.object(workflowio, "durable_json", fail), self.assertRaises(workflowstore.NotSaved):
            companion.review(rec["id"], rec["revision"], "Looks right")
        self.cold()
        out, n = self.opened(lambda: self.read("planner"))
        self.assertEqual(n["checkpoint"], 0)
        self.assertEqual([c["stage"] for c in out["items"] if c["workflow"]], [rec["stage"]])
        self.assertTrue(workflowstore.recover(rec["id"])["quarantined"])
        self.cold()
        self.assertEqual(self.both(), self.without_summaries())
        self.assertEqual(workflowstore.load(rec["id"]), rec, "the earlier checkpoint is intact")

    def test_a_save_by_a_version_without_summaries_is_noticed(self):
        rec = self.planned()
        with mock.patch.object(workflowstore, "_write_summary", lambda *a: False):
            rec = companion.review(rec["id"], rec["revision"], "Looks right")
        self.cold()
        card = next(c for c in self.read("planner")["items"] if c["workflow"])
        self.assertEqual(card["stage"], rec["stage"])

    def test_a_damaged_or_missing_checkpoint_hides_the_task_as_before(self):
        a, b = self.planned(), self.planned(key="ABC-1002", repo=self.repo_b)
        paths = {}
        for rec in (a, b):
            head = common.read_json(os.path.join(workflowstore.root(rec["id"]), "head.json"))
            paths[rec["id"]] = os.path.join(workflowstore.root(rec["id"]), "checkpoints", head["digest"] + ".json")
        with open(paths[a["id"]], "a", encoding="utf-8") as f:
            f.write(" x")
        os.remove(paths[b["id"]])
        self.cold()
        self.assertEqual([c["workflow"] for c in self.read("planner")["items"]], [None, None])

    def test_restored_head_and_maintenance(self):
        recs = self.tasks(4)
        for name in os.listdir(summaries_dir()):
            os.remove(os.path.join(summaries_dir(), name))
        heads = {r["id"]: common.read_text(os.path.join(workflowstore.root(r["id"]), "head.json")) for r in recs}
        self.assertEqual(workflowstore.write_summaries(limit=3), 3)
        self.assertEqual(workflowstore.write_summaries(), 1)
        self.assertEqual(workflowstore.write_summaries(), 0, "nothing left to do")
        for r in recs:
            self.assertEqual(common.read_text(os.path.join(workflowstore.root(r["id"]), "head.json")), heads[r["id"]])
        self.cold()
        _, n = self.opened(lambda: self.read("planner"))
        self.assertEqual(n["checkpoint"], 0)
        wid = recs[0]["id"]
        with open(os.path.join(workflowstore.root(wid), "head.json"), "w", encoding="utf-8") as f:
            f.write("{")
        self.assertEqual(workflowstore.write_summaries(), 0, "an unreadable task is left for recovery")
        report = workflowstore.recover(wid)
        self.assertEqual(report["state"], "recovery_required")
        self.assertEqual(workflowstore.recover(wid, restore=report["last_complete"])["restored"], report["last_complete"])
        self.cold()
        _, n = self.opened(lambda: self.read("planner"))
        self.assertEqual(n["checkpoint"], 0)


class Maintenance(A09Base):
    """write_summaries as the background run calls it: cheap when nothing is missing, one write per file otherwise."""

    def run_counted(self, **kw):
        n = {"reads": 0, "writes": 0, "locks": 0, "loads": 0}

        def count(name, real):
            def f(*a, **k):
                n[name] += 1
                return real(*a, **k)
            return f
        with mock.patch.object(workflowstore, "_read_shard", count("reads", workflowstore._read_shard)), \
                mock.patch.object(workflowstore, "_put_shard", count("writes", workflowstore._put_shard)), \
                mock.patch.object(workflowstore, "_checkpoint", count("loads", workflowstore._checkpoint)), \
                mock.patch.object(workflowio, "lock", count("locks", workflowio.lock)):
            return workflowstore.write_summaries(**kw), n

    def drop(self):
        for name in os.listdir(summaries_dir()):
            os.remove(os.path.join(summaries_dir(), name))

    def test_reads_writes_and_locks(self):
        recs = self.tasks(20)
        files = len({workflowstore._shard(r["id"]) for r in recs})
        self.assertLess(files, 20, "several tasks share a file")
        with self.subTest("nothing missing"):
            self.assertEqual(self.run_counted(), (0, {"reads": files, "writes": 0, "locks": 0, "loads": 0}))
        with self.subTest("all missing"):
            self.drop()
            self.assertEqual(self.run_counted(),
                             (20, {"reads": 2 * files, "writes": files, "locks": files, "loads": 20}))
        with self.subTest("one stale"):
            with mock.patch.object(workflowstore, "_write_summary", lambda *a: None):
                companion.review(recs[3]["id"], recs[3]["revision"], "Looks right")
            self.assertEqual(self.run_counted(),
                             (1, {"reads": files + 1, "writes": 1, "locks": 1, "loads": 1}))
        with self.subTest("limit"):
            self.drop()
            done, n = self.run_counted(limit=7)
            self.assertEqual((done, n["loads"]), (7, 7))
            self.assertEqual([self.run_counted(limit=7)[0] for _ in range(3)], [7, 6, 0])
        self.cold()
        self.assertEqual(self.both(), self.without_summaries())

    def test_a_save_meanwhile_wins_and_a_held_lock_is_not_waited_for(self):
        rec = self.planned()
        self.drop()
        real = workflowstore._published

        def saved_meanwhile(wid):
            out = real(wid)
            companion.review(rec["id"], rec["revision"], "Looks right")
            return out
        with mock.patch.object(workflowstore, "_published", saved_meanwhile):
            self.assertEqual(workflowstore.write_summaries(), 0)
        entry = workflowstore._read_shard(workflowstore._shard(rec["id"]))[rec["id"]]
        self.assertEqual(entry["slim"]["revision"], rec["revision"] + 1)
        self.drop()

        def busy(timeout=5.0):
            self.assertLessEqual(timeout, 1.0)
            raise TimeoutError("busy")
        with mock.patch.object(workflowio, "lock", busy):
            self.assertEqual(workflowstore.write_summaries(), 0)
        self.assertEqual(workflowstore.write_summaries(), 1)


class Invalidation(A09Base):
    """AC03: every change of an input shows in the next answer, and equals a cold read."""

    def check(self):
        warm = self.both()
        self.cold()
        self.assertEqual(warm, self.both())
        return {c["ticket"]: c for c in warm[0]["items"]}, [c["ticket"] for c in warm[0]["items"]]

    def test_pins_new_ticket_archive_deleted_head_and_replaced_files(self):
        recs = self.tasks(4)
        _, order = self.check()
        self.assertEqual([c["ticket"] for c in self.read("planner", pinned=["ABC-2003", "ABC-2001"])["items"]][:2],
                         ["ABC-2003", "ABC-2001"])
        self.assertEqual([c["ticket"] for c in self.read("planner", pinned=["ABC-2001", "ABC-2003"])["items"]][:2],
                         ["ABC-2001", "ABC-2003"])
        cards, again = self.check()
        self.assertEqual(again, order, "a pin is one request's input")
        self.assertFalse(any(c["pinned"] for c in cards.values()))

        self.config(include_tickets=dict(self.cfg["profile"]["include_tickets"], **{"ABC-2050": "New"}))
        common.write_json(store.ticket_path("ABC-2050"), store.new_ticket("ABC-2050"))
        self.assertIn("ABC-2050", [c["ticket"] for c in self.read("planner")["items"]])
        write_config(common.home(), self.cfg)
        os.remove(store.ticket_path("ABC-2050"))
        cards, _ = self.check()
        self.assertNotIn("ABC-2050", cards)

        companion.archive(recs[0]["id"], recs[0]["revision"], "No longer needed")
        cards, _ = self.check()
        self.assertIsNone(cards["ABC-2000"]["workflow"])

        os.remove(os.path.join(workflowstore.root(recs[1]["id"]), "head.json"))
        cards, _ = self.check()
        self.assertIsNone(cards["ABC-2001"]["workflow"])

        self.put("ABC-2002", title="Renamed", title_source="jira", last="2026-11-07T10:00:00+00:00")
        cards, _ = self.check()
        self.assertEqual((cards["ABC-2002"]["title"], cards["ABC-2002"]["history"]["last"][:10]), ("Renamed", "2026-11-07"))

    def test_jira_card_dependency_visibility_and_rules(self):
        self.tasks(3)

        def jira(priority):
            common.write_json(common.hp("data", "jira", "ABC-2000.json"), {
                "fetched_at": "2026-11-08T09:00:00+00:00", "card": {"priority": priority, "status": "Open", "comments": []},
                "raw": {"key": "ABC-2000", "fields": {"issuelinks": [{"type": {"inward": "is blocked by"}, "inwardIssue": {
                    "key": "ABC-2001", "fields": {"status": {"name": "Open"}}}}]}}})
        jira("Low")
        cards, _ = self.check()
        self.assertEqual((cards["ABC-2000"]["priority"], cards["ABC-2000"]["dependencies"]["outside"]), ("Low", 0))
        jira("Highest")
        self.assertEqual(self.check()[0]["ABC-2000"]["priority"], "Highest")
        keep = {k: v for k, v in self.cfg["profile"]["include_tickets"].items() if k != "ABC-2001"}
        self.config(include_tickets=keep)  # the blocking ticket leaves your scope: counted, no longer named
        card = next(c for c in self.read("planner")["items"] if c["ticket"] == "ABC-2000")
        self.assertEqual(card["dependencies"], {"state": "known", "unresolved": [], "outside": 1})
        os.remove(common.hp("data", "jira", "ABC-2000.json"))
        card = next(c for c in self.read("planner")["items"] if c["ticket"] == "ABC-2000")
        self.assertEqual(card["priority"], "Unavailable")

    def test_another_home_shares_nothing(self):
        self.planned()
        self.read("planner")
        other = os.path.join(self.user_dir, "second-home")
        write_config(other, dict(self.cfg, profile=dict(self.cfg["profile"], repos=[]), watched_repos=[]))
        with mock.patch.dict(os.environ, {"CHITRAGUPTA_HOME": other}):
            out = self.read("planner")
        self.assertEqual((out["items"], out["state"]), ([], "empty"))
        self.assertFalse(any(getattr(views, c) for c in CACHES), "one home at a time")


class Access(A09Base):
    """AC04: access is decided for every answer; nothing of a hidden task stays behind."""

    def retained(self):
        return repr([getattr(views, c) for c in ("_SLIM", "_JIRA", "_ROWS", "_CARDS")])

    def test_removed_repository_revoked_account_and_return(self):
        a = self.planned()
        b = self.planned(key="ABC-1002", repo=self.repo_b)
        companion.save_plan(b["id"], b["revision"], plan_body(text="Second version"))
        self.put("ABC-1002", title="Quarterly export", title_source="jira")
        common.write_json(common.hp("data", "jira", "ABC-1002.json"), {
            "fetched_at": "2026-11-08T09:00:00+00:00", "card": {"summary": "Quarterly export detail", "comments": []}})
        before = self.both()
        self.assertIn("Quarterly export", json.dumps(before))
        for fields in ({"repos": [self.repo]}, {"accounts": [dict(self.cfg["profile"]["accounts"][0], instance="https://o.acme.test")]}):
            self.config(**fields)
            out = json.dumps(self.both())
            for wid in (a["id"], b["id"]):
                self.assertNotIn(wid, out)
            for row in list(views._SLIM.values()):
                self.assertEqual(set(row[1]), {"id", "binding", "archived"}, "only what the access check needs")
        self.config(include_tickets={"ABC-1001": "My task"})
        self.assertNotIn("Quarterly export", json.dumps(self.both()))
        self.assertNotIn("Quarterly export", self.retained())
        self.assertNotIn("ABC-1002", repr([views._JIRA, views._ROWS, views._CARDS]))
        write_config(common.home(), self.cfg)
        self.assertEqual(self.both(), before, "the same profile again gives the same answer")

    def test_no_confirmed_identity_empties_the_caches(self):
        self.planned()
        self.read("planner")
        write_config(common.home(), {"profile": {"repos": [self.repo]}, "watched_repos": [self.repo]})
        self.assertEqual(self.read("planner")["state"], "identity_unconfirmed")
        self.assertFalse(any(getattr(views, c) for c in CACHES))

    def test_profile_change_between_pages_refuses_the_cursor(self):
        self.tasks(55)
        first = self.read("planner")
        self.assertTrue(first["cursor"])
        self.config(repos=[self.repo])
        with self.assertRaisesRegex(ValueError, "reload"):
            self.read("planner", cursor=first["cursor"])
        write_config(common.home(), self.cfg)
        self.assertEqual(len(self.read("planner", cursor=first["cursor"])["items"]), 7)

    def test_simultaneous_readers_agree_and_own_their_answers(self):
        self.tasks(8)
        self.cold()
        want, results, errors = self.both(), [], []
        self.cold()

        def reader():
            try:
                for _ in range(3):
                    got = self.both()
                    results.append(json.dumps(got, sort_keys=True))
                    for card in got[0]["items"]:  # what a caller does to its answer stays with that caller
                        card["criteria"]["label"] = "changed"
                        card["gaps"].append("changed")
                        card["history"].clear()
            except Exception as e:  # noqa: BLE001 - reported below
                errors.append(repr(e))
        threads = [threading.Thread(target=reader) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(set(results), {json.dumps(want, sort_keys=True)})
        self.assertEqual(self.both(), want)

    def test_rows_and_scope_are_the_dashboards(self):
        self.put("ABC-1001", last="2026-11-07", status="Accepted", ownership={"state": "other", "account": "dev-a", "history": [
            {"state": "you", "account": "dev-a", "at": "2026-11-01"}]})
        self.config(include_tickets={"ABC-1002": "Other task"})
        cfg = common.load_config()
        data = views._Read(cfg)
        self.assertEqual(list(data.records), list(api._ticket_records()))
        want = api.tickets(cfg=cfg)["tickets"]
        self.assertEqual(len(want), 2)
        self.assertEqual([dict(r, ownership={"state": r["ownership"]["state"]}, scope={"basis": r["scope"]["basis"]})
                          for r in want], data.rows())
        self.assertEqual(next(r["status_stage"] for r in want if r["key"] == "ABC-1001"), "in_progress")

        cfg["progress"] = dict(cfg.get("progress") or {}, done_statuses=["Accepted"])
        self.assertEqual(next(r["status_stage"] for r in views._Read(cfg).rows() if r["key"] == "ABC-1001"), "done")


class ImportedTicket(A09Base):
    """The path A10 uses: a verified import writes a ticket record (and may cache its card); the next read lists it."""

    def test_a_ticket_without_plan_history_gets_the_ordinary_new_card(self):
        self.read("planner")
        tk = store.new_ticket("ABC-3001")
        tk["ownership"] = {"state": "you", "account": "dev-a", "checked_at": self.stamp(), "history": []}
        common.write_json(store.ticket_path("ABC-3001"), tk)
        common.write_json(common.hp("data", "jira", "ABC-3001.json"), {
            "key": "ABC-3001", "fetched_at": self.stamp(), "instance": JIRA,
            "card": {"status": "To Do", "priority": "High", "comments": [],
                     "description": "Acceptance criteria: - Filter orders - Save the filter"}})
        before = tree(self.home, self.user_dir)
        stack, calls = self.side_effect_free()
        with stack:
            card = next(c for c in self.read("planner")["items"] if c["ticket"] == "ABC-3001")
            snap = self.read("snapshot", ticket="ABC-3001")
        self.assertEqual((card["group"], card["stage"], card["workflow"], card["action"]), ("new", "new", None, "Generate Plan"))
        self.assertEqual((card["priority"], card["jira_status"], card["criteria"]["count"]), ("High", "To Do", 2))
        self.assertEqual((snap["context"]["state"], snap["context"]["workflow"]), ("explicit", None))
        self.assertEqual((snap["next_action"]["id"], snap["workflow_context"]), ("setup_task", None))
        self.assertEqual(calls, [])
        self.assertEqual(workflowstore.ids(), [], "selecting a ticket starts nothing")
        self.assertEqual(tree(self.home, self.user_dir), before)

    def test_someone_elses_or_unverified_ticket_is_not_listed(self):
        for key, state, account in (("ABC-3002", "other", "dev-a"), ("ABC-3003", "you", "dev-old")):
            tk = store.new_ticket(key)
            tk["ownership"] = {"state": state, "account": account, "history": []}
            common.write_json(store.ticket_path(key), tk)
        listed = [c["ticket"] for c in self.read("planner")["items"]]
        self.assertEqual(sorted(listed), ["ABC-1001", "ABC-1002"])
        self.assertEqual(self.read("snapshot", ticket="ABC-3002")["context"]["state"], "absent")


class SharedDecisions(A09Base):
    def test_a_pull_request_counts_as_work_only_for_its_own_ticket(self):
        cfg = dict(self.cfg, ticket_prefixes=["ABC"])
        write_config(common.home(), cfg)
        cases = {("feature/ABC-1001", "Order filter"): "legacy", ("feature/x", "Order filter"): "legacy",
                 ("feature/ABC-1001-ABC-1002", "Order filter"): "new", ("feature/ABC-1002", "Order filter"): "new"}
        for (source, title), stage in cases.items():
            with self.subTest(source):
                self.put(git={"repos": {"scratch": {"branches": [], "prs": [
                    {"number": 7, "state": "open", "source": source, "target": "main", "title": title}]}}})
                card = next(c for c in self.read("planner")["items"] if c["ticket"] == "ABC-1001")
                self.assertEqual(card["stage"], stage)
                self.assertEqual([p["number"] for p in card["prs"]], [7], "still shown as recorded")
                link = prlink.resolve(source, title, ["ABC"])
                self.assertEqual(stage == "legacy", link["ticket"] in (None, "ABC-1001") and link["state"] != "ambiguous")

    def test_dashboard_cli_and_bridge_agree_on_cards_and_next_actions(self):
        from chitragupta import cli
        rec = self.started()
        self.observe(rec, HEAD1)
        self.planned(key="ABC-1002", repo=self.repo_b)

        def bridge(**args):
            got = companion_mcp.Server().handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                 "params": {"name": "companion_read", "arguments": args}})["result"]
            self.assertFalse(got["isError"])
            return got["structuredContent"]
        direct = self.read("planner")
        for got in (companion_api.read("planner"), bridge(operation="planner")):
            self.assertEqual(got["items"], direct["items"])
        want = self.read("snapshot", workflow=rec["id"])
        for got in (companion_api.read("snapshot", rec["id"]), bridge(operation="snapshot", workflow=rec["id"])):
            for k in ("context", "next_action", "workflow_context", "suggestion", "items"):
                self.assertEqual(got[k], want[k], k)
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli.main(["companion", "planner"]), 0)
        for card in direct["items"]:
            self.assertIn(card["ticket"], buf.getvalue())
            self.assertIn(card["why"], buf.getvalue())


from tests.test_v010 import Case as _V010  # noqa: E402  (agent fixture: isolated home, stubbed model and Slack)


class TickStep(_V010):
    def test_a_background_run_fills_in_what_an_upgrade_left_missing(self):
        """Bounded, in a step of its own: a failure shows in Health and never fails the run; nothing while paused."""
        from chitragupta import agent, gitsync
        self.clock("2026-10-16", 10, 0)
        a = self.agent()
        calls = []

        def write(limit=200):
            calls.append(limit)
            if len(calls) == 1:
                raise RuntimeError("synthetic summary failure")
            return 0
        with mock.patch.object(workflowstore, "write_summaries", write), \
                mock.patch.object(gitsync, "commit", return_value=False), mock.patch.object(gitsync, "ensure_repo"), \
                mock.patch.object(gitsync, "check_privacy"), mock.patch.object(gitsync, "unpushed", return_value=0):
            a.tick()
            self.assertEqual(calls, [agent.SUMMARY_BATCH])
            self.assertIn("planner_summaries", a.health.get("step_errors") or {})
            self.assertTrue(a.health.get("last_tick_ok"))
            a.tick()
            self.assertNotIn("planner_summaries", a.health.get("step_errors") or {})
            common.write_text(common.wl("PAUSED"), "paused")
            a.tick()
            self.assertEqual(len(calls), 2, "skipped while capture is paused")


if __name__ == "__main__":
    import unittest
    unittest.main()
