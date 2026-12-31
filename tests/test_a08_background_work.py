"""A08: when Jira is read in the background, what late evidence corrects, and the agent lock (chitragupta/worklogrefresh.py,
kbjobs.py, jiraworklog.py, agent.py).

Synthetic data only (ABC-…, acme.test), a frozen clock and temp homes. Jira is a stub at mcpjobs.run that answers like
mcp-atlassian and spends one unit of the daily budget per run; Slack is a stub too. Nothing leaves the machine.

Two PR policies exist (`jira_worklog.attribution.pr_policy`). Every test writes the one it needs. Expectations of the
strict one are marked `@strict`: skipped until the attribution code knows that setting, run by themselves after it does.
"""
import contextlib
import ctypes
import datetime as dt
import io
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from tests.support import PY, Isolated, run_hook, write_config
from tests.test_a02_jira_evidence import DEV, DONE, TODO, history, issue, moved
from tests.test_worklog_attribution import A, B, C, D, GH_ME, ME, REPO, at, iso
from tests.test_worklog_pipeline import Pipeline

NEXT = "2026-11-05"
BRANCH = "feature/" + A + "-cache"
COMPLETED_ONLY, STRICT = "completed_only", "authored_same_workday"
NO_FACTS = {"comments": [], "worklogs": [], "status_changes": []}


def knows_policies():
    from chitragupta import worklogattr
    return "pr_policy" in worklogattr.settings({"jira_worklog": {"attribution": {"pr_policy": STRICT}}})


def strict(test):
    """A test of the strict policy: it needs attribution code that has the setting."""
    def run(self, *a, **k):
        if not knows_policies():
            self.skipTest("the strict PR policy is not in this build")
        return test(self, *a, **k)
    run.__name__, run.__doc__ = test.__name__, test.__doc__
    return run


class Jira:
    """mcpjobs.run for `jira-worklog-tickets`: `rows` {KEY: issue row}, `changes` {KEY: changelog entries}. A key in
    `omit` is left out of the changelog answer; `down` raises, `page` overrides the search page's markers."""

    def __init__(self, case):
        self.case, self.rows, self.changes, self.omit, self.page = case, {}, {}, set(), {}
        self.down, self.batches, self.at = False, [], []

    def add(self, key, status=DEV, *changes, **kw):
        self.rows[key] = issue(key, status, **kw)
        self.changes[key] = list(changes)

    def __call__(self, job, servers, reads, writes, task, schema, cfg, health, **kw):
        from chitragupta import common, mcpjobs
        self.case.assertEqual(job, "jira-worklog-tickets", "no other Jira job belongs in these tests")
        now = common.now()
        day = common.workday(now, cfg)
        self.at.append(now.strftime("%H:%M" if day == D else "+%H:%M"))
        if self.down:
            raise mcpjobs.JobError("the Jira server is not reachable", skip=True)
        calls = health.setdefault("mcp", {}).setdefault("calls", {})
        calls[day] = int(calls.get(day) or 0) + 1
        srv = mcpjobs.server_name(cfg, "jira")
        jql, _ = json.JSONDecoder().raw_decode(task[task.index("jql=") + 4:])
        asked = task.split('issue_ids_or_keys="')[1].split('"')[0].split(",") if "issue_ids_or_keys=" in task else []
        self.batches.append(asked)
        named = set(jql.split("key in (")[1].split(")")[0].replace(" ", "").split(",")) if "key in (" in jql else set()
        mine = {k for k, r in self.rows.items() if (r["assignee"].get("account_id") == ME and r["status"]["name"] in (DEV, DONE))}
        rows = [self.rows[k] for k in sorted(self.rows) if k in mine | named]
        page = dict({"issues": rows, "total": len(rows), "start_at": 0, "max_results": 50}, **self.page)
        out = [{"name": mcpjobs.mcp_tool(srv, "jira_search"), "is_error": False, "result": json.dumps(page),
                "input": {"jql": jql, "fields": task.split('fields="')[1].split('"')[0], "limit": 50}}]
        if asked:
            hist = [history(k, *self.changes[k]) for k in asked if k in self.rows and k not in self.omit]
            out.append({"name": mcpjobs.mcp_tool(srv, "jira_batch_get_changelogs"), "is_error": False,
                        "input": {"issue_ids_or_keys": ",".join(asked), "fields": "assignee,status"},
                        "result": json.dumps(hist)})
        return {"calls": out, "result": '{"done": true}'}


class Background(Pipeline):
    policy = COMPLETED_ONLY

    def setUp(self):
        super().setUp()
        from chitragupta import common, jiraworklog, mcpjobs, slack
        cfg = common.read_json(common.wl("config.json"))
        cfg["jira_worklog"]["attribution"]["pr_policy"] = self.policy
        cfg["mcp"]["jira"].update(cards=False)
        write_config(self.home, cfg)
        self.jira_server, self.sent, self.answer = Jira(self), [], {"ok": True, "ts": "1700000000.0001"}
        self.facts_jobs = 0

        def send(cfg, text, health):
            self.sent.append(text)
            return dict(self.answer)

        def facts(day, tickets, cfg, health):
            self.facts_jobs += 1
            return dict(NO_FACTS)
        for target, name, new in ((mcpjobs, "run", self.jira_server), (mcpjobs, "jira_evening", facts),
                                  (slack, "state", lambda cfg: "ready"), (slack, "send", send),
                                  (jiraworklog, "delivery_block", lambda store, tickets: "")):
            p = mock.patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)

    def config(self, change):
        from chitragupta import common
        cfg = common.read_json(common.wl("config.json"))
        change(cfg)
        write_config(self.home, cfg)

    def tick(self, day, hh, mm, lock=None):
        """The worklog part of one background run: a fresh Agent from disk, the message step, the jobs, the save."""
        from chitragupta import agent
        self.clock(day, hh, mm)
        a = self.agent()
        a.lock = lock
        a.jwl.tick()
        a.jobs.tick()
        a.store.save()
        agent.save_state(a)
        return a

    def read(self, day, hh, mm, **kw):
        """One due check of the attribution read -> (jobs run, the Agent), its state saved like a tick's."""
        from chitragupta import agent
        self.clock(day, hh, mm)
        a = self.agent()
        n = a.jobs.worklog_tickets(day, a.state.setdefault("kbjobs", {}), **kw)
        agent.save_state(a)
        return n, a

    def commit(self, a, hh, mm, key=A, day=D):
        sha = "%040x" % (hh * 100 + mm)
        a._commit(dict(date=iso(day, hh, mm), repo=REPO, ticket=key, sha=sha, short=sha[:9], repo_name="shop-api",
                       ref=BRANCH, subject=key + " add totals", files=[]))

    def record(self):
        from chitragupta import common, worklogattr
        return common.read_json(worklogattr.tickets_path())

    def verified(self, key):
        return self.record()["issues"][key]["evidence"]["last_verified_at"]

    def sheet(self, day=D):
        from chitragupta import jiraworklog
        return jiraworklog.load_sheet(day)

    def said(self, a):
        return a.health["jira_worklog"]["jira_read"]

    def held(self):
        return [(h["code"], h["minutes"]) for h in self.draft()["held"]]


# =============================================================================== AC01: every known ticket gets its turn

class Rotation(Background):
    def tickets(self, n, start=1101):
        keys = ["ABC-%d" % (start + i) for i in range(n)]
        for k in keys:
            self.jira_server.add(k)
        self.page()
        return keys

    def page(self):
        """More than 50 rows never come back; with exactly the total the search is complete."""

    def test_r12_all_41_known_tickets_in_two_batches(self):
        keys = self.tickets(41)
        self.turn("s1", 9, 0, 30, "feature/ABC-1140-work")
        self.assertEqual(self.read(D, 9, 40)[0], 1)   # the first read only learns the list and the ticket worked on
        self.assertIn("ABC-1140", self.jira_server.batches[0])
        self.jira_server.batches.clear()
        self.assertEqual(self.read(D, 9, 51)[0], 1)
        n = 1
        while n < 3 and self.read(D, 10, 2 + 11 * n)[0]:
            n += 1
        rec = self.record()
        self.assertEqual([k for k in keys if not rec["issues"][k]["evidence"]["last_verified_at"]], [])
        self.assertLessEqual(len(self.jira_server.batches), 2)
        self.assertLessEqual(max(map(len, self.jira_server.batches)), 40)

    def known(self, n):
        """`n` tickets Jira listed before, none with a history yet (a changelog batch that failed)."""
        keys = self.tickets(n)
        self.jira_server.omit = set(keys)
        self.read(D, 7, 5)
        self.jira_server.omit = set()
        self.jira_server.batches.clear()
        self.assertEqual(sorted(k for k, r in self.record()["issues"].items() if r["match"]), keys)
        return keys

    def unverified(self, keys):
        return [k for k in keys if not self.verified(k)]

    def test_41_stable_known_keys_and_two_successful_batches(self):
        keys = self.known(41)
        self.turn("s1", 9, 0, 30, "feature/ABC-1140-work")
        self.assertEqual(self.read(D, 9, 40)[0], 1)
        self.assertEqual(self.jira_server.batches[0][0], "ABC-1140")  # 30 minutes of work: asked first
        self.assertEqual(len(self.unverified(keys)), 1)
        self.assertEqual(self.read(D, 9, 51)[0], 1)  # the one left over does not wait for refresh_minutes
        self.assertEqual(self.unverified(keys), [])
        self.assertEqual([len(b) for b in self.jira_server.batches], [40, 40])
        for hh, mm in ((10, 2), (12, 0), (15, 0)):
            self.assertEqual(self.read(D, hh, mm)[0], 0, "nothing new: no read at %02d:%02d" % (hh, mm))
        self.assertEqual(self.held(), [])

    def test_50_known_keys(self):
        keys = self.known(50)
        self.read(D, 9, 0)
        self.read(D, 9, 11)
        self.assertEqual(self.unverified(keys), [])
        self.assertLessEqual(max(map(len, self.jira_server.batches)), 40)

    def test_a_missing_response_is_never_verified_and_does_not_hold_up_the_rest(self):
        keys = self.known(50)
        self.jira_server.omit = {"ABC-1105"}
        self.read(D, 9, 0)
        self.assertIn("ABC-1105", self.jira_server.batches[0])
        self.read(D, 9, 11)
        self.assertEqual(self.unverified(keys), ["ABC-1105"])
        self.assertIn("ABC-1105", self.record()["histories"]["missing"])
        self.jira_server.omit = set()
        self.read(NEXT, 9, 0)
        self.assertEqual(self.unverified(keys), [])

    def test_more_than_40_tickets_of_your_work_take_turns_and_leave_room(self):
        from chitragupta import worklogrefresh as R
        worked = ["ABC-%d" % (1200 + i) for i in range(60)]
        others = ["ABC-%d" % (1300 + i) for i in range(10)]
        tickets = {k: at(D, 9, 0) for k in worked}
        through = {k: None for k in worked + others[:5]}
        through.update({k: at(D, 7, 0) for k in others[5:]})
        asked, seen, sizes = {}, set(), []
        for turn in range(3):
            first, rest = R.batch(*R.groups(worked + others, tickets, through, asked))
            sizes.append(len(first) + len(rest))
            self.assertEqual(len(set(first + rest)), len(first + rest))
            if turn < 2:  # the others get their reserved places while your work alone would fill the batch
                self.assertTrue(set(first + rest) & set(others[:5]))
                self.assertTrue(set(rest) & set(others[5:]))
            asked.update({k: iso(D, 9 + turn, 0) for k in first + rest})
            seen |= set(first + rest)  # Jira answers none of them: they still take turns
        self.assertEqual(sizes, [40, 40, 40])
        self.assertEqual(seen, set(worked + others))

    def test_churn(self):
        keys = self.known(41)
        self.read(D, 9, 0)
        left = self.unverified(keys)
        gone = [k for k in keys if k not in left][:3]
        for k in gone:
            del self.jira_server.rows[k]
        new = ["ABC-1501", "ABC-1502"]
        for k in new:
            self.jira_server.add(k)
        self.turn("s1", 9, 30, 30, "feature/ABC-1501-work")
        self.read(D, 10, 1)
        self.assertIn("ABC-1501", self.jira_server.batches[-1])
        self.read(D, 10, 12)
        self.assertEqual(self.unverified(left + new), [])
        state = self.agent().state["kbjobs"]["worklog_tickets"]
        self.assertFalse(set(gone) & set(state["waits"]))

    def test_the_cursor_survives_a_restart_even_without_saved_state(self):
        from chitragupta import common
        keys = self.known(50)
        before = common.read_text(common.wl("state.json"))
        self.read(D, 9, 0)
        first = set(self.jira_server.batches[-1])
        with open(common.wl("state.json"), "w", encoding="utf-8") as f:
            f.write(before)  # the run stopped after the record was written, before its state was
        self.assertEqual(self.read(D, 9, 5)[0], 0)  # the attempt is known from the record
        self.read(D, 9, 11)
        self.assertEqual(self.unverified(keys), [])
        self.assertTrue(set(keys) - first <= set(self.jira_server.batches[-1]))

    def test_another_scope_starts_afresh(self):
        self.known(41)
        self.read(D, 9, 0)
        old = self.agent().state["kbjobs"]["worklog_tickets"]
        self.config(lambda c: c["jira_worklog"]["attribution"].update(dev_statuses=[DEV, "In Review"]))
        n, a = self.read(D, 9, 5)  # at once: what was read no longer counts
        cur = a.state["kbjobs"]["worklog_tickets"]
        self.assertEqual(n, 1)
        self.assertEqual(cur["scope_key"], self.record()["scope_key"])
        self.assertNotEqual(cur["scope_key"], old["scope_key"])
        self.assertEqual((cur["asked"], cur["waits"]), ({}, {}))
        self.assertEqual(self.said(a)["code"], "scope_changed")
        n, a = self.read(D, 9, 16)
        self.assertEqual(set(a.state["kbjobs"]["worklog_tickets"]["asked"].values()), {iso(D, 9, 16)})


# =============================================================================== the ticket Jira always leaves out

class LeftOut(Background):
    def setUp(self):
        super().setUp()
        self.jira_server.add(A)
        self.jira_server.add(B)
        self.jira_server.omit = {A}  # no status or assignee change since it was created

    def test_one_stubborn_ticket_leaves_reads_for_later_work(self):
        self.turn("s1", 9, 0, 30, BRANCH)
        for m in range(0, 7 * 60, 5):  # ticks from 09:35 to 16:30
            self.read(D, *divmod(9 * 60 + 35 + m, 60))
        self.assertEqual(self.jira_server.at, ["09:35", "09:45", "10:45"])
        a = self.agent()
        wait = a.state["kbjobs"]["worklog_tickets"]["waits"][A]
        self.assertEqual((wait["n"], wait["why"], wait["next"]), (3, "omitted", iso(NEXT, 7, 0)))
        said = self.said(a)
        self.assertEqual((said["state"], said["code"], said["next_at"]), ("waiting", "retry", iso(NEXT, 7, 0)))
        self.assertEqual(said["left_out"][A]["why"], "omitted")
        self.assertIsNone(self.verified(A))
        # later work, also on a ticket Jira never heard of, still gets its read
        self.jira_server.add(C)
        self.turn("s2", 16, 35, 30, "feature/ABC-1003-retry")
        self.assertEqual(self.read(D, 17, 10)[0], 1)
        self.assertIn(C, self.jira_server.batches[-1])
        self.assertIsNotNone(self.verified(C))

    def test_an_answer_ends_the_wait_and_a_moved_ticket_is_asked_soon(self):
        self.turn("s1", 9, 0, 30, BRANCH)
        self.read(D, 9, 35)
        self.read(D, 9, 45)
        self.jira_server.add(A, "In Review", moved(9, 50, DEV, "In Review"))
        self.jira_server.omit = {A}
        self.turn("s1", 11, 0, 30, BRANCH)
        _, a = self.read(D, 11, 40)
        self.assertEqual(a.state["kbjobs"]["worklog_tickets"]["waits"][A]["n"], 1)  # it moved: Jira has an entry now
        self.jira_server.omit = set()
        n, a = self.read(D, 11, 51)
        self.assertEqual((n, a.state["kbjobs"]["worklog_tickets"]["waits"]), (1, {}))
        self.assertIsNotNone(self.verified(A))

    def test_several_stubborn_tickets_share_two_retries_a_day(self):
        self.jira_server.omit = {A, B, C}
        self.turn("s1", 9, 0, 30, BRANCH)
        for m in range(0, 180, 5):
            self.read(D, *divmod(9 * 60 + 35 + m, 60))
        self.jira_server.add(C)
        self.turn("s2", 12, 40, 30, "feature/ABC-1003-retry")
        for m in range(0, 240, 5):
            self.read(D, *divmod(13 * 60 + 15 + m, 60))
        self.assertEqual(self.jira_server.at, ["09:35", "09:45", "09:55", "10:55", "13:15"])  # none only for C

    def test_the_last_read_of_the_day_is_never_a_retry(self):
        self.config(lambda c: c["jira_worklog"]["attribution"].update(reads_per_day=2))
        del self.jira_server.rows[B]
        self.turn("s1", 9, 0, 30, BRANCH)
        for m in range(0, 180, 5):
            self.read(D, *divmod(9 * 60 + 35 + m, 60))
        self.assertEqual(self.jira_server.at, ["09:35"])
        self.turn("s1", 13, 0, 30, BRANCH)
        self.assertEqual(self.read(D, 13, 35)[0], 1)
        self.turn("s1", 15, 0, 30, BRANCH)
        n, a = self.read(D, 15, 35)
        self.assertEqual((n, self.said(a)["state"], self.said(a)["code"]), (0, "blocked", "reads_used"))
        self.assertIn("work after the last Jira read", self.said(a)["reason"])

    def test_a_failed_batch_is_tried_again_soon(self):
        self.jira_server.omit = {A, B}
        self.read(D, 9, 0)
        self.jira_server.omit = set()
        self.assertEqual(self.read(D, 9, 5)[0], 0)
        self.assertEqual(self.read(D, 9, 10)[0], 1)
        self.assertEqual(self.read(D, 9, 20)[0], 0)


# =============================================================================== AC02: a commit counts as work

class CommitOnly(Background):
    def setUp(self):
        super().setUp()
        self.jira_server.add(A)
        self.read(D, 11, 45)  # learns the ticket
        self.read(D, 12, 0)   # and its history
        self.jira_server.at.clear()

    def test_r13_a_commit_in_memory_makes_one_pre_send_read(self):
        self.clock(D, 20, 0)
        a = self.agent()
        self.commit(a, 14, 0)  # found by this tick, not saved yet
        self.assertEqual(a.jobs.pre_send_read(), 1)
        self.assertEqual(a.jobs.pre_send_read(), 0)  # unchanged: no call
        self.assertEqual(self.jira_server.at, ["20:00"])
        a.store.save()
        self.assertEqual(self.draft_minutes(self.draft()), {A: 15})
        self.assertEqual(self.held(), [])

    def test_a_saved_commit_and_the_next_tick(self):
        from chitragupta import agent
        self.clock(D, 14, 5)
        a = self.agent()
        self.commit(a, 14, 0)
        a.store.save()
        agent.save_state(a)
        self.assertEqual(self.held(), [("jira_read", 15)])
        self.tick(D, 20, 0)
        self.tick(D, 20, 5)
        self.assertEqual(self.jira_server.at, ["20:00"])
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("waiting for a Jira read", self.sent[0])

    def test_the_revision_follows_the_work_and_not_the_reads_or_the_files(self):
        from chitragupta import common, worklogrefresh as R

        def rev():
            return R.work(self.agent(), [D])[D]["rev"]
        self.turn("s1", 9, 0, 30, BRANCH)
        one = rev()
        self.read(D, 15, 0)
        raw = common.wl("raw", D, "s1.jsonl")
        os.utime(raw, (at(D, 18, 0).timestamp(),) * 2)  # touched, no new event
        self.assertEqual(rev(), one)
        self.nav_turn("s2", 16, 0, "git branch --list", BRANCH)
        self.assertEqual(rev(), one)
        self.assertEqual(self.read(D, 18, 30)[0], 0)  # neither is work after the last read
        self.recovered_copy("s1")
        self.assertEqual(rev(), one)
        self.pick("active: 09:00 ABC-1003 in " + REPO)
        self.assertNotEqual(rev(), one)

    def test_an_unchanged_day_is_not_read_again(self):
        from chitragupta import agent, worklogrefresh as R
        self.turn("s1", 9, 0, 30, BRANCH)
        a = self.agent()
        first = R.work(a, [D])
        agent.save_state(a)
        with mock.patch.object(R, "day_work", side_effect=AssertionError("read again")):
            self.assertEqual(R.work(self.agent(), [D]), first)

    def test_a_picked_ticket_jira_was_not_asked_about(self):
        self.jira_server.add(C)
        self.jira_server.rows[C]["status"]["name"] = "In Review"
        self.pick("active: 09:00 ABC-1003 in " + REPO)
        self.assertEqual(self.read(D, 13, 0)[0], 1)
        self.assertIn(C, self.jira_server.batches[-1])
        self.assertEqual(self.read(D, 15, 0)[0], 0)

    def test_your_jira_comment_is_work(self):
        from chitragupta import common
        common.write_json(common.hp("data", "jira", "_evening", D + ".json"), {"day": D, "fetched_at": iso(D, 16, 0), "facts":
                          dict(NO_FACTS, comments=[{"ticket": A, "time": iso(D, 15, 0), "text": "Found the cause."}])})
        self.assertEqual(self.read(D, 16, 5)[0], 1)
        self.assertEqual(self.read(D, 18, 0)[0], 0)


class CommitOnlyStrict(Background):
    policy = STRICT

    def setUp(self):
        super().setUp()
        self.jira_server.add(A)
        self.read(D, 11, 45)  # learns the ticket
        self.read(D, 12, 0)   # and its history
        self.clock(D, 20, 0)
        a = self.agent()
        self.commit(a, 14, 0)
        self.assertEqual(a.jobs.pre_send_read(), 1)
        a.store.save()

    @strict
    def test_without_a_pr_the_reason_names_it(self):
        self.assertEqual(self.draft_minutes(self.draft()), {})
        self.assertTrue(self.held()[0][0].startswith("pr"), self.held())

    @strict
    def test_with_a_pr_of_the_day_it_is_allocated(self):
        self.prs([{"number": 7, "branch": BRANCH, "title": A + " Add totals", "created_at": iso(D, 14, 5)}],
                 fetched_at=iso(D, 19, 55))
        self.assertEqual(self.draft_minutes(self.draft()), {A: 15})


# =============================================================================== AC03: evidence after the message

class LatePR(Background):
    def setUp(self):
        super().setUp()
        self.jira_server.add(A, DONE, moved(9, 0, DEV, DONE))
        self.my_branch(A, BRANCH)
        self.turn("s1", 10, 0, 60, BRANCH)
        self.lines(A, [(10, 0, 10, 55, "Updated the order form validation.")])
        self.prs([], fetched_at=iso(D, 19, 5))
        self.tick(D, 19, 30)
        self.jira_server.at.clear()
        self.tick(D, 20, 0)
        self.assertEqual((len(self.sent), self.sheet()["pending_minutes"]), (1, 60))

    def pr(self, hh=20, mm=30, number=13, created=(19, 40)):
        self.prs([{"number": number, "branch": BRANCH, "title": A + " Order form validation", "created_at": iso(D, *created)}],
                 fetched_at=iso(D, hh, mm))

    def test_r14_one_correction_without_a_jira_read(self):
        self.tick(D, 20, 25)
        self.pr()
        self.tick(D, 20, 30)
        sh = self.sheet()
        self.assertTrue(sh["pending_correction"])
        self.assertEqual({k: sh["settlement"][k] for k in ("of", "before", "after", "state", "cutoff")},
                         {"of": 1, "before": 60, "after": 0, "state": "marked", "cutoff": iso(D, 20, 0)})
        self.assertEqual(len(self.sent), 1)  # debounced
        self.tick(D, 20, 40)
        self.assertEqual(len(self.sent), 1)
        self.tick(D, 20, 45)
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(self.sent[1].startswith("Corrected update for 4 Nov"), self.sent[1][:60])
        self.assertIn("1h", self.sent[1])
        self.assertEqual(self.jira_server.at, [])  # no read of Jira in between
        sh = self.sheet()
        self.assertEqual([v["why"] for v in sh["versions"]], ["first", "correction"])  # the original is kept
        self.assertEqual(sh["versions"][0]["text"], self.sent[0])
        self.assertEqual((sh["settlement"]["state"], sh["versions"][1]["correction_id"]), ("sent", sh["settlement"]["id"]))
        # the same PR read again, another one, later work, the next days: nothing more
        self.pr(21, 0)
        self.tick(D, 21, 5)
        self.pr(21, 30, number=14)
        self.turn("s2", 21, 0, 30, "main")
        self.tick(D, 21, 40)
        self.tick(D, 22, 30)
        self.tick(NEXT, 9, 0)
        self.assertEqual(len(self.sent), 2)

    def test_the_same_evidence_is_not_decided_again(self):
        from chitragupta import jiraworklog
        self.tick(D, 20, 5)
        with mock.patch.object(jiraworklog.JiraWorklog, "_settled", side_effect=AssertionError("decided again")):
            self.prs([], fetched_at=iso(D, 19, 5))
            self.clock(D, 20, 10)
            self.assertEqual(self.agent().jwl.check_settled(), [])

    def test_a_pr_of_another_day_or_author_settles_nothing(self):
        self.prs([{"number": 13, "branch": BRANCH, "created_at": iso("2026-11-03", 19, 40)},
                  {"number": 14, "branch": BRANCH, "created_at": iso(D, 19, 40), "by": ["github", "github.com", "202"]}],
                 fetched_at=iso(D, 20, 30))
        self.tick(D, 20, 30)
        self.assertNotIn("pending_correction", self.sheet())

    def test_later_work_alone_is_no_correction(self):
        self.turn("s2", 20, 10, 60, "feature/ABC-1003-retry")
        self.commit(a := self.agent(), 20, 40, C)
        a.store.save()
        self.tick(D, 21, 15)
        self.tick(D, 21, 40)
        self.assertNotIn("settlement", self.sheet())
        self.assertEqual(len(self.sent), 1)

    def test_after_the_window_nothing_is_marked(self):
        self.pr()
        self.clock("2026-11-08", 9, 0)
        self.assertEqual(self.agent().jwl.check_settled(), [])
        self.clock("2026-11-07", 9, 0)
        self.assertEqual(self.agent().jwl.check_settled(), [D])

    def test_a_few_minutes_are_not_worth_a_second_message(self):
        from chitragupta import jiraworklog
        self.pr()
        self.clock(D, 20, 30)
        with mock.patch.object(jiraworklog.JiraWorklog, "_settled", return_value=(56, 4)):
            self.assertEqual(self.agent().jwl.check_settled(), [])

    def test_a_day_that_ends_without_a_pr_is_no_news(self):
        """Pending becomes kept out for good: no message, and the day's one correction stays unspent."""
        self.prs([], fetched_at=iso(NEXT, 9, 0))  # a complete read after the day: no PR was opened
        self.tick(NEXT, 9, 0)
        self.tick(NEXT, 9, 20)
        self.clock(NEXT, 9, 20)
        res = self.agent().jwl.attribution(D)["held"]
        self.assertEqual([(h["state"], h["code"], h["minutes"]) for h in res], [("held", "pr_missing", 60)])
        self.assertEqual(len(self.sent), 1)
        self.assertFalse({"settlement", "settle_correction", "pending_correction"} & set(self.sheet()))
        self.pr()  # the host lists your PR of that day after all
        for mm in (30, 45, 59):
            self.tick(NEXT, 9, mm)
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(self.sent[1].startswith("Corrected update for 4 Nov"), self.sent[1][:60])

    def test_only_the_part_a_ticket_gets_counts(self):
        """90 minutes wait. 30 are kept out for good and 60 get a ticket: one update, for the 60."""
        self.jira_server.add(C, DONE, moved(9, 0, DEV, DONE))
        self.clock(D, 20, 5)
        held = [{"state": "held", "minutes": 30}]
        a = self.agent()
        with mock.patch.object(a.jwl, "attribution", return_value={"held": held}):
            self.assertEqual(a.jwl._settled(D, at(D, 20, 0), 90, 90), (0, 60))
            self.assertEqual(a.jwl._settled(D, at(D, 20, 0), 30, 30), (0, 0))
            self.assertEqual(a.jwl._settled(D, at(D, 20, 0), 30, 60), (0, 30))  # 30 were kept out before already

    def test_evidence_that_is_withdrawn_before_the_send(self):
        self.pr()
        self.tick(D, 20, 30)
        self.prs([], fetched_at=iso(D, 20, 40))
        self.tick(D, 20, 50)
        sh = self.sheet()
        self.assertEqual((len(self.sent), sh["status"], sh["settlement"]["state"]), (1, "sent", "dropped"))
        self.pr(21, 0)
        self.tick(D, 21, 0)
        self.tick(D, 21, 20)
        self.assertEqual(len(self.sent), 2)


class LatePRStrict(Background):
    """The same with a ticket still In Development: under the strict policy it waits for its PR too."""
    policy = STRICT

    @strict
    def test_the_pr_settles_a_ticket_in_development(self):
        self.jira_server.add(A)
        self.my_branch(A, BRANCH)
        self.turn("s1", 10, 0, 60, BRANCH)
        self.prs([], fetched_at=iso(D, 19, 5))
        self.tick(D, 19, 30)
        self.tick(D, 20, 0)
        self.assertEqual((len(self.sent), self.sheet()["pending_minutes"]), (1, 60))
        self.prs([{"number": 13, "branch": BRANCH, "title": A + " Order form validation", "created_at": iso(D, 19, 40)}],
                 fetched_at=iso(D, 20, 30))
        for hh, mm in ((20, 30), (20, 45), (21, 0), (21, 30)):
            self.tick(D, hh, mm)
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(self.sent[1].startswith("Corrected update for 4 Nov"), self.sent[1][:60])
        self.assertNotIn("pending_minutes", self.sheet())

    @strict
    def test_a_day_without_a_pr_sends_nothing_the_next_morning(self):
        self.jira_server.add(A)
        self.my_branch(A, BRANCH)
        self.turn("s1", 10, 0, 60, BRANCH)
        self.prs([], fetched_at=iso(D, 19, 5))
        self.tick(D, 19, 30)
        self.tick(D, 20, 0)
        self.assertEqual(self.sheet()["pending_minutes"], 60)
        self.prs([], fetched_at=iso(NEXT, 9, 0))
        for mm in (0, 20, 40):
            self.tick(NEXT, 9, mm)
        self.assertEqual([h["state"] for h in self.agent().jwl.attribution(D)["held"]], ["held"])
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("settle_correction", self.sheet())


class PullRequestInputs(Background):
    """One long-running JiraWorklog sees a branch unlink (data/git/<repo>/repo.json) without a new command or tick."""

    def test_the_index_is_rebuilt_after_an_unlink_and_only_then(self):
        from chitragupta import common
        self.prs([{"number": 7, "branch": BRANCH, "created_at": iso(D, 9, 0)}])
        repo = common.hp("data", "git", "shop-api", "repo.json")
        common.write_json(repo, {"path": REPO})
        common.write_json(common.hp("data", "git", "shop-api", "branches.json"), {})
        jwl = self.agent().jwl
        _, first = jwl._attr_inputs()
        self.assertIs(jwl._attr_inputs()[1], first)
        common.write_json(common.hp("data", "git", "shop-api", "branches.json"), {"branches": {"main": {}}})
        self.assertIs(jwl._attr_inputs()[1], first)  # a fetch says nothing about your PRs
        self.assertEqual(jwl.ledger_reads, 1)
        common.write_json(repo, {"path": REPO, "unlinked": {BRANCH: [A]}})
        self.assertIsNot(jwl._attr_inputs()[1], first)
        jwl._attr_inputs()
        self.assertEqual(jwl.ledger_reads, 2)


# =============================================================================== AC04: budgets and stops

class Limits(Background):
    def setUp(self):
        super().setUp()
        self.jira_server.add(A)
        self.read(D, 11, 45)  # learns the ticket
        self.read(D, 12, 0)   # and its history
        self.jira_server.at.clear()
        self.turn("s1", 14, 0, 30, BRANCH)

    def left(self, a, n):
        a.health.setdefault("mcp", {})["calls"] = {D: 10 - n}

    def test_three_units_left_belong_to_the_evening(self):
        from chitragupta import common, worklogattr
        noon = self.record()
        self.clock(D, 19, 0)
        a = self.agent()
        self.left(a, 3)
        a.jobs.tick()
        self.assertEqual(self.jira_server.at, [])
        self.assertEqual((self.said(a)["state"], self.said(a)["code"]), ("blocked", "work"))
        self.assertIn("evening's part", self.said(a)["reason"])
        self.assertEqual(self.said(a)["last_ok_at"], iso(D, 12, 0))
        for evening, units, runs in ((True, 3, 1), (True, 2, 0), (False, 1, 1), (False, 0, 0)):
            with self.subTest(evening=evening, units=units):
                self.jira_server.at.clear()
                self.config(lambda c: c["mcp"]["jira"].update(evening=evening))
                self.clock(D, 20, 0)
                a = self.agent()
                self.left(a, units)
                self.assertEqual(a.jobs.pre_send_read(), runs)
                self.assertEqual(len(self.jira_server.at), runs)
                common.write_json(worklogattr.tickets_path(), noon)

    def test_a_stopped_run_starts_nothing(self):
        from chitragupta import agent, common
        self.clock(D, 20, 0)

        def runs(prepare):
            a = self.agent()
            prepare(a)
            a.jobs.tick()
            return a.jobs.pre_send_read(), list(self.jira_server.at), self.said(a)["reason"]
        lock = agent.Lock()
        self.assertTrue(lock.acquire())

        def lost(a):
            a.lock = lock
            with open(lock.path, "w", encoding="utf-8") as f:
                f.write("another run")
        self.assertEqual(runs(lost)[:2], (0, []))
        self.assertIn("time is used", runs(lambda a: setattr(a, "deadline", 0))[2])
        open(common.wl("PAUSED"), "w").close()
        n, at_, why = runs(lambda a: None)
        self.assertEqual((n, at_), (0, []))
        self.assertIn("paused", why)
        os.remove(common.wl("PAUSED"))
        self.assertEqual(self.agent().jobs.pre_send_read(), 1)

    def test_a_run_that_lost_its_lock_sends_nothing_and_writes_nothing(self):
        from chitragupta import agent, slack
        self.clock(D, 20, 0)
        lock = agent.Lock()
        self.assertTrue(lock.acquire())
        a = self.agent()
        a.lock = lock
        real = a.jwl.build

        def build(*x, **k):
            res = real(*x, **k)
            with open(lock.path, "w", encoding="utf-8") as f:
                f.write("another run")  # it took the lock over while this one composed
            return res
        a.jwl.build = build
        with mock.patch.object(slack, "send", side_effect=AssertionError("sent")), self.assertRaises(agent.LockLost):
            a._guarded("worklog", "jira worklog", a.jwl.tick)
        self.assertEqual(self.sheet(), {})

    def test_a_failed_attempt_is_no_success(self):
        self.jira_server.down = True
        n, a = self.read(D, 15, 0)
        cur = a.state["kbjobs"]["worklog_tickets"]
        self.assertEqual((n, cur["at"], cur["ok_at"]), (0, iso(D, 15, 0), iso(D, 12, 0)))
        said = self.said(a)
        self.assertEqual((said["state"], said["last_attempt_at"], said["last_ok_at"], said["coverage"]),
                         ("failed", iso(D, 15, 0), iso(D, 12, 0), "failed"))
        self.assertIn("not reachable", said["error"])
        self.assertEqual(self.record()["last_complete_at"], iso(D, 12, 0))
        self.jira_server.down = False
        a = self.tick(D, 16, 5)  # the server's own back-off (2 hours) still holds
        self.assertEqual((self.said(a)["state"], self.jira_server.at), ("blocked", ["15:00"]))
        self.assertEqual(self.said(self.tick(D, 17, 5))["last_ok_at"], iso(D, 17, 5))

    def test_a_read_cut_short_for_the_message_is_no_attempt(self):
        """Its time was up, which says nothing about Jira: the next regular read is due as if it had not been tried."""
        from chitragupta import mcpjobs
        self.clock(D, 20, 0)
        a = self.agent()
        self.commit(a, 14, 0)
        before = self.record(), dict(a.state["kbjobs"]["worklog_tickets"])
        cut = mcpjobs.JobError("claude rc=124: timeout after 210s", skip=True, transient=True, cut=True)
        with mock.patch.object(mcpjobs, "run", side_effect=cut):
            self.assertEqual(a.jobs.pre_send_read(), 0)
        self.assertEqual((self.record(), a.state["kbjobs"]["worklog_tickets"]), before)
        self.assertEqual(self.said(a)["state"], "waiting")
        self.assertIn("took too long", self.said(a)["reason"])
        self.assertNotIn("last_error", a.health.get("mcp") or {})
        a.jobs.tick()
        self.assertEqual((self.jira_server.at[-1], self.said(a)["state"]), ("20:00", "read"))

    def test_the_worklog_read_comes_before_the_optional_jobs(self):
        from chitragupta import kbjobs
        order = []
        self.config(lambda c: c["mcp"]["jira"].update(cards=True))
        self.clock(D, 15, 0)
        a = self.agent()
        with mock.patch.object(kbjobs.KBJobs, "worklog_tickets", lambda *x, **k: order.append("read") or 1), \
                mock.patch.object(kbjobs.KBJobs, "jira_cards", lambda *x, **k: order.append("cards") or 0), \
                mock.patch.object(kbjobs.KBJobs, "jira_completion_batch", lambda *x, **k: 0):
            a.jobs.tick()
        self.assertEqual(order, ["read", "cards"])


# =============================================================================== AC05: one automatic correction

class OneCorrection(LatePR):
    """The scenarios of LatePR's setUp, marked at 20:30 and due at 20:45."""

    def setUp(self):
        super().setUp()
        self.pr()
        self.tick(D, 20, 30)
        self.assertTrue(self.sheet()["pending_correction"])

    test_r14_one_correction_without_a_jira_read = test_the_same_evidence_is_not_decided_again = None
    test_a_pr_of_another_day_or_author_settles_nothing = test_later_work_alone_is_no_correction = None
    test_after_the_window_nothing_is_marked = test_a_few_minutes_are_not_worth_a_second_message = None
    test_evidence_that_is_withdrawn_before_the_send = test_a_day_that_ends_without_a_pr_is_no_news = None
    test_only_the_part_a_ticket_gets_counts = None

    def later(self, *times):
        for hh, mm in times:
            a = self.tick(D, hh, mm)
        return a

    def whys(self):
        return [v["why"] for v in self.sheet()["versions"]]

    def test_a_stop_before_the_send_recovers_with_the_same_identity(self):
        from chitragupta import jiraworklog
        mark = self.sheet()["settlement"]["id"]
        real = jiraworklog.save_sheet

        def stop(day, sh):
            real(day, sh)
            if sh.get("status") == "composed" and sh["versions"][-1].get("sending_at") is None:
                raise SystemExit
        with mock.patch.object(jiraworklog, "save_sheet", stop), self.assertRaises(SystemExit):
            self.tick(D, 20, 45)
        self.assertEqual((len(self.sent), self.sheet()["status"]), (1, "composed"))
        self.later((20, 50), (21, 1), (21, 20), (21, 40))
        self.assertEqual(len(self.sent), 2)
        sh = self.sheet()
        self.assertEqual((sh["status"], sh["settlement"]["state"], sh["settlement"]["id"]), ("sent", "sent", mark))
        self.assertEqual({v["correction_id"] for v in sh["versions"][1:]}, {mark})
        self.assertEqual(self.whys()[0], "first")

    def test_a_stop_after_slack_got_it_is_left_for_you(self):
        from chitragupta import slack

        def taken(cfg, text, health):
            self.sent.append(text)
            raise SystemExit  # the run is killed before the answer is saved
        with mock.patch.object(slack, "send", taken), self.assertRaises(SystemExit):
            self.tick(D, 20, 45)
        a = self.later((20, 50), (21, 1), (21, 20))
        self.assertEqual(len(self.sent), 2)
        sh = self.sheet()
        self.assertEqual((sh["status"], sh["settlement"]["state"]), ("sent", "uncertain"))
        self.assertTrue(sh["versions"][-1]["slack"]["uncertain"])
        self.assertIn("resend: " + D, a.health["jira_worklog"]["send_warning"])
        from chitragupta import jiraworklog
        self.assertIn("did not confirm", jiraworklog.daily_section(D)[1])
        a.jwl.handle_inbox({"text": "resend: " + D})  # yours to ask for
        self.later((21, 30), (22, 0))
        self.assertEqual((len(self.sent), self.whys()[-1]), (3, "resend"))

    def test_an_answer_that_never_came_is_not_sent_again(self):
        self.answer = {"ok": False, "error": "send crashed: TimeoutError()"}
        a = self.later((20, 45), (20, 50), (21, 5), (21, 30))
        self.assertEqual(len(self.sent), 2)
        self.assertEqual((self.sheet()["status"], self.sheet()["settlement"]["state"]), ("sent", "uncertain"))
        self.assertIn("not sent again by itself", " ".join(a.health["jira_worklog"]["send_warning"].split()))

    def test_a_refused_send_is_tried_again_as_the_same_correction(self):
        self.answer = {"ok": False, "error": "send tool error: channel_not_found"}
        self.tick(D, 20, 45)
        self.assertEqual((self.sheet()["status"], self.sheet()["settlement"]["state"]), ("failed", "failed"))
        self.answer = {"ok": True, "ts": "1.3"}
        self.later((20, 50), (21, 10))
        self.assertEqual(len(self.sent), 3)  # one refused, one delivered
        self.assertTrue(self.sent[2].startswith("Corrected update for 4 Nov"), self.sent[2][:60])
        self.assertEqual(self.sheet()["settlement"]["state"], "sent")

    def test_a_restart_after_the_receipt(self):
        from chitragupta import common
        before = common.read_text(common.wl("state.json"))
        self.tick(D, 20, 45)
        with open(common.wl("state.json"), "w", encoding="utf-8") as f:
            f.write(before)  # stopped before state.json was saved
        self.later((20, 50), (21, 10))
        self.assertEqual(len(self.sent), 2)

    def test_a_manual_resend_takes_its_place(self):
        self.clock(D, 20, 40)
        self.agent().jwl.handle_inbox({"text": "resend: " + D})
        self.later((20, 40), (20, 45), (21, 0), (21, 30))
        self.assertEqual((len(self.sent), self.whys()), (2, ["first", "resend"]))
        self.assertEqual(self.sheet()["settlement"]["state"], "replaced")
        self.assertNotIn("pending_minutes", self.sheet())

    def test_a_line_of_yours_during_the_wait_is_sent_as_yours(self):
        from chitragupta import agent
        self.clock(D, 20, 40)
        a = self.agent()
        a.jwl.handle_inbox({"text": "time: %s 30m ABC-1003 Planned the rollout." % D})
        agent.save_state(a)
        self.later((20, 50), (20, 55), (21, 10), (21, 40))
        self.assertEqual(len(self.sent), 2)
        self.assertIn("Planned the rollout.", self.sent[1])
        self.assertEqual(self.sheet()["settlement"]["state"], "replaced")

    def test_no_jira_job_but_the_messages_own(self):
        self.facts_jobs = 0
        self.jira_server.at.clear()
        self.later((20, 45), (20, 50), (21, 30))
        self.assertEqual((self.jira_server.at, self.facts_jobs), ([], 1))


# =============================================================================== a day of ticks

class ADay(Background):
    def test_job_counts_of_one_day(self):
        self.jira_server.add(A)
        self.jira_server.add(B)
        self.jira_server.omit = {B}
        for hh, mins in ((9, 60), (11, 60), (14, 120), (17, 60)):
            self.turn("s%d" % hh, hh, 0, mins, BRANCH)
        full = {}
        from chitragupta import common
        for name in ("s9", "s11", "s14", "s17"):
            p = common.wl("raw", D, name + ".jsonl")
            with open(p, encoding="utf-8") as f:
                full[p] = [(common.parse_ts(json.loads(x)["ts"]), x) for x in f]
            os.remove(p)
        for m in range(9 * 60, 22 * 60, 10):  # the events appear as they happen
            now = at(D, *divmod(m, 60))
            for p, rows in full.items():
                have = [x for t, x in rows if t <= now]
                if have and (not os.path.exists(p) or os.path.getsize(p) != sum(map(len, have))):
                    with open(p, "w", encoding="utf-8", newline="\n") as f:
                        f.writelines(have)
            self.tick(D, *divmod(m, 60))
        # 09:00 and 20:00 come before a first message (an earlier day's, then this one's) and are counted apart
        self.assertEqual(self.jira_server.at, ["09:00", "09:10", "09:20", "10:20", "11:20", "12:20", "14:00", "20:00"])
        pre = self.agent().state["kbjobs"]["worklog_tickets"]["pre_send"]
        self.assertEqual((pre, self.record()["reads"]), ({D: 2}, {D: 8}))  # 6 regular ones: reads_per_day
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("waiting for a Jira read", self.sent[0])
        self.assertIn("5h", self.sent[0])


class KeptReads(Background):
    """The day's other jobs leave three of its ten units for this read, beside the evening's three, and those three last
    until the evening."""

    def setUp(self):
        super().setUp()
        from chitragupta import kbjobs
        self.jira_server.add(A, TODO)
        self.read("2026-11-03", 18, 0)  # known since the day before
        self.jira_server.at.clear()
        self.config(lambda c: c["mcp"]["jira"].update(cards=True))
        self.cards = 0

        def cards(jobs, today, limit=2, force=None):  # there is always another ticket card to read
            calls = jobs.h.setdefault("calls", {})
            calls[today] = int(calls.get(today) or 0) + limit
            self.cards += limit
            return limit
        for name, new in (("jira_cards", cards), ("jira_completion_batch", lambda *a, **k: 0)):
            p = mock.patch.object(kbjobs.KBJobs, name, new)
            p.start()
            self.addCleanup(p.stop)

    def hours(self, first, last):
        """Ticks every 10 minutes; from 10:00 on you work 55 minutes of each hour on the ticket's branch."""
        for m in range(first * 60, last * 60 + 1, 10):
            hh, mm = divmod(m, 60)
            if mm == 0 and hh > 10:
                self.turn("s%d" % hh, hh - 1, 0, 55, BRANCH)
            self.tick(D, hh, mm)

    def test_a_ticket_moved_in_the_afternoon_is_known_before_the_evening(self):
        self.hours(7, 16)
        self.assertEqual((self.cards, self.jira_server.at), (4, ["11:00", "14:00"]))
        self.assertEqual(self.draft_minutes(self.draft()), {})
        self.jira_server.add(A, DEV, moved(16, 5, TODO, DEV))
        self.hours(17, 17)
        self.assertEqual(self.draft_minutes(self.draft()), {A: 7 * 55})  # from the first work at 10:00
        self.hours(18, 20)
        self.assertEqual((self.cards, self.jira_server.at), (4, ["11:00", "14:00", "17:00", "20:00"]))
        self.assertEqual(self.agent().health["mcp"]["calls"][D], 8)  # the 20:00 call and its retry had their units

    def test_a_ticket_jira_was_never_asked_about_does_not_wait_that_long(self):
        self.hours(7, 11)
        self.jira_server.add(C, DEV)
        self.turn("n1", 11, 10, 30, "feature/ABC-1003-retry")
        self.tick(D, 11, 50)
        self.assertEqual(self.jira_server.at, ["11:00"])
        self.tick(D, 12, 0)
        self.assertEqual(self.jira_server.at, ["11:00", "12:00"])
        self.assertIsNotNone(self.verified(C))

    def test_how_many_are_kept(self):
        from chitragupta import common, kbjobs, worklogattr as W
        cfg = common.load_config()
        for budget, kept in ((3, 0), (4, 0), (5, 1), (10, 3), (12, 4), (40, 6)):  # never more than reads_per_day
            cfg["mcp"]["daily_call_budget"] = budget
            self.assertEqual((budget, kbjobs.status_reads_kept(cfg, D)), (budget, kept))
        cfg["mcp"]["daily_call_budget"] = 10
        for made, kept in ((1, 2), (3, 0), (5, 0)):
            common.write_json(W.tickets_path(), dict(self.record(), reads={D: made}))
            self.assertEqual((kbjobs.status_reads_kept(cfg, D), kbjobs.reserve(cfg, D)), (kept, 3 + kept))
        self.assertEqual(kbjobs.status_reads_kept(cfg, NEXT), 3)
        cfg["jira_worklog"]["attribution"]["enabled"] = False
        self.assertEqual(kbjobs.reserve(cfg, NEXT), 3)


# =============================================================================== the agent lock

CONTENDER = r"""
import collections, json, sys, time
from chitragupta.agent import Lock
end, seen = time.monotonic() + float(sys.argv[1]), collections.Counter()
while time.monotonic() < end:
    lock = Lock()
    try:
        got = lock.acquire()
    except OSError as e:
        seen[type(e).__name__] += 1
        continue
    seen["got" if got else "busy"] += 1
    if got:
        lock.release()
print(json.dumps(seen))
"""


@contextlib.contextmanager
def deleting(path):
    """`path` marked deleted while a handle on it stays open: what another process's delete looks like from here."""
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = w.HANDLE
    k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    k.SetFileInformationByHandle.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
    k.CloseHandle.argtypes = [w.HANDLE]
    h = k.CreateFileW(path, 0x80010000, 7, None, 3, 0x80, None)  # GENERIC_READ | DELETE, shared, existing
    yes = ctypes.c_ubyte(1)
    if not k.SetFileInformationByHandle(h, 4, ctypes.byref(yes), 1):  # FileDispositionInfo
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        k.CloseHandle(h)


class AgentLock(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        write_config(self.home, {"ticket_prefixes": ["ABC"], "capture_scope": {"include_paths": [], "exclude_paths": []}})

    def lock(self):
        from chitragupta import agent
        lock = agent.Lock()
        self.addCleanup(lock.release)
        return lock

    def blocked_folder(self):
        """No file can be created in .worklog/locks: it is a file itself (the same on every OS)."""
        from chitragupta import common
        if os.path.isdir(common.wl("locks")):
            os.rmdir(common.wl("locks"))
        with open(common.wl("locks"), "w") as f:
            f.write("not a folder")

    @unittest.skipUnless(os.name == "nt", "only Windows keeps a deleted file's name while it is open")
    def test_a_lock_file_being_deleted_is_busy(self):
        held = self.lock()
        self.assertTrue(held.acquire())
        with deleting(held.path):
            t = time.monotonic()
            self.assertFalse(self.lock().acquire())
            self.assertLess(time.monotonic() - t, 5)
        self.assertEqual(os.listdir(os.path.dirname(held.path)), [])  # the probe is gone too
        self.assertTrue(self.lock().acquire())

    def test_a_refusal_that_passes_is_retried(self):
        from chitragupta.safety import paths
        real, n = paths.create_exclusive, []

        def create(path, data=b"", caller=""):
            n.append(path)
            if len(n) < 3:
                raise PermissionError(13, "Permission denied", path)
            return real(path, data)
        with mock.patch.object(paths, "create_exclusive", create):
            self.assertTrue(self.lock().acquire())
        self.assertEqual(len(n), 3)

    def test_processes_racing_for_the_lock_never_fail(self):
        kids = [subprocess.Popen([PY, "-c", CONTENDER, "3"], stdout=subprocess.PIPE, env=self.child_env(),
                                 cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) for _ in range(4)]
        seen = [json.loads(k.communicate(timeout=60)[0]) for k in kids]
        self.assertEqual({k for s in seen for k in s} - {"got", "busy"}, set(), seen)
        self.assertGreater(sum(s.get("got", 0) for s in seen), 0)
        self.assertTrue(self.lock().acquire())  # nothing was left behind

    def test_release_retries_while_another_run_reads_the_file(self):
        from chitragupta.safety import paths
        real, n = paths.delete, []

        def delete(path, caller=""):
            n.append(path)
            if len(n) < 3:
                raise PermissionError(13, "in use", path)
            return real(path)
        lock = self.lock()
        self.assertTrue(lock.acquire())
        with mock.patch.object(paths, "delete", delete):
            lock.release()
        self.assertFalse(os.path.exists(lock.path))

    def test_a_folder_that_cannot_be_written_is_not_busy(self):
        from chitragupta import agent
        from chitragupta.safety import paths

        def denied(path, data=b"", caller=""):
            raise PermissionError(13, "Permission denied", path)
        with mock.patch.object(paths, "create_exclusive", denied):
            with self.assertRaises(agent.LockUnavailable):
                self.lock().acquire()
        self.blocked_folder()
        t = time.monotonic()
        with self.assertRaisesRegex(agent.LockUnavailable, r"agent\.lock can't be written") as e:
            self.lock().acquire_wait(120)
        self.assertLess(time.monotonic() - t, 5)  # not waited out in silence
        self.assertNotIn(self.home, str(e.exception))

    def test_a_stale_lock_that_cannot_be_removed_is_not_busy(self):
        from chitragupta import agent
        from chitragupta.safety import paths
        lock = self.lock()
        self.assertTrue(lock.acquire())
        with mock.patch.object(paths, "delete", side_effect=PermissionError(13, "Permission denied")):
            self.assertFalse(self.lock().acquire())
            old = time.time() - agent.LOCK_STALE_S - 60
            os.utime(lock.path, (old, old))
            with self.assertRaises(agent.LockUnavailable):
                self.lock().acquire()

    def test_every_caller_says_so(self):
        from chitragupta import agent, common, jiraworklog, ticklog
        self.blocked_folder()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(agent.main(["tick"]), 1)
            self.assertEqual(agent.main(["worklog-send", D]), 1)
        self.assertIn("can't be written", err.getvalue())
        self.assertEqual([r["outcome"] for r in ticklog.recent()], ["lock-unavailable"])
        got = jiraworklog._locked(60, lambda a: self.fail("ran"))
        self.assertIn("can't be written", got["skipped"])
        self.assertNotIn("busy", got["skipped"])
        self.assertIn("can't be written", agent.cmd_branch_check(wait_s=60)["skipped"])
        warn = ticklog.stale_warning({"last_tick_ok": (common.now() - dt.timedelta(hours=1)).isoformat()},
                                     last_event=time.time())
        self.assertIn("lock-unavailable x1", warn)

    def test_a_hook_still_captures(self):
        from chitragupta import common
        self.blocked_folder()
        r = run_hook("user-prompt", {"session_id": "s1", "hook_event_name": "UserPromptSubmit", "prompt": "ABC-1001 go on",
                                     "cwd": self.home}, self.child_env())
        self.assertEqual((r.returncode, r.stdout), (0, b""), r.stderr)
        self.assertTrue(os.path.isdir(common.wl("raw")) or os.path.isdir(common.wl("logs")))


if __name__ == "__main__":
    unittest.main()
