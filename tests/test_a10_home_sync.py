"""A10: Home's assigned tickets (chitragupta/assignment_sync.py, dashboard/assignments.py, kbjobs.py): the saved list, the
one check every three hours, and Add to planner.

Synthetic data only (ABC-…, acme.test), a frozen clock and temp homes. Jira is a stub at mcpjobs.run that answers like
mcp-atlassian and spends one unit of the daily budget per run. No Jira, Slack, Git host or model is called.
"""
import datetime as dt
import http.client
import json
import os
import re
import time
import unittest
from unittest import mock

from tests.support import ROOT, Isolated, write_config
from tests.test_a08_background_work import Background
from tests.test_worklog_attribution import A, D, ME, at, iso

NEXT = "2026-11-05"
SEARCH = "jira-active"


def issue(key, status="In Development", owner=ME, category="In Progress", **fields):
    """One ticket as mcp-atlassian returns it."""
    return dict({"id": key.split("-")[1], "key": key, "summary": "Title of " + key,
                 "status": {"name": status, "category": category, "color": "blue"},
                 "assignee": {"account_id": owner, "display_name": "Dev Example"} if owner
                 else {"display_name": "Unassigned"}}, **fields)


class Server:
    """mcpjobs.run: `rows` are the search result, `page` its markers, `cards` {KEY: the issue a card read returns}.
    `down` fails every run without a tool call, `during` runs once while a job is under way."""

    def __init__(self, inner=None):
        self.rows, self.page, self.cards, self.jobs = [], {}, {}, []
        self.down, self.during, self.inner = False, None, inner

    def count(self, prefix=SEARCH):
        return len([j for _, j in self.jobs if j.startswith(prefix)])

    def at(self, prefix=SEARCH):
        return [t for t, j in self.jobs if j.startswith(prefix)]

    def __call__(self, job, servers, reads, writes, task, schema, cfg, health, **kw):
        from chitragupta import common, mcpjobs
        self.jobs.append((common.now().strftime("%H:%M"), job))
        during, self.during = self.during, None
        if during:
            during()
        if self.inner and job == "jira-worklog-tickets":
            return self.inner(job, servers, reads, writes, task, schema, cfg, health, **kw)
        if self.down:
            raise mcpjobs.JobError("server unreachable", skip=True)
        day = common.workday(common.now(), cfg)
        calls = health.setdefault("mcp", {}).setdefault("calls", {})
        calls[day] = int(calls.get(day) or 0) + 1
        srv = mcpjobs.server_name(cfg, "jira")
        if job.startswith("jira-card-"):
            key = task.split("issue_key=")[1].split(",")[0]
            got = self.cards.get(key) or issue(key)
            return {"calls": [{"name": mcpjobs.mcp_tool(srv, "jira_get_issue"), "input": {"issue_key": key},
                               "is_error": False, "result": json.dumps(got)}],
                    "out": {"found": True, "title": got.get("summary"), "status": "x", "summary": "Synthetic."}}
        jql = json.JSONDecoder().raw_decode(task.split("jql=")[1])[0]
        rows = self.rows if job == SEARCH else []
        page = dict({"issues": rows, "total": len(rows), "start_at": 0, "max_results": 50}, **self.page)
        return {"calls": [{"name": mcpjobs.mcp_tool(srv, "jira_search"), "is_error": False, "result": json.dumps(page),
                           "input": {"jql": jql, "fields": task.split('fields="')[1].split('"')[0], "limit": 50}}]}


class Home(Isolated, unittest.TestCase):
    BUDGET = 10

    def setUp(self):
        from chitragupta import common, jiraserver, mcpjobs
        self.isolate()
        self.cfg = {"ticket_prefixes": ["ABC"], "day_starts_at": "04:00", "releases": {"enabled": False},
                    "mcp": {"daily_call_budget": self.BUDGET, "jira": {"enabled": True}},
                    "jira_worklog": {"attribution": {"enabled": False}},  # its own read: WorklogFirst below
                    "profile": {"accounts": [{"provider": "jira", "instance": "acme.test", "id": ME}],
                                "jira_projects": ["ABC"]}}
        self.save_cfg()
        self.source = {"status": "resolved", "source": "synthetic", "server": "fake", "instance": "acme.test"}
        self.jira = Server()
        self.jira.rows = [issue("ABC-1001"), issue("ABC-1002", "To Do", category="To Do")]
        self.now = at(D, 9, 0)
        for target, name, kw in ((common, "now", {"side_effect": lambda: self.now}),
                                 (jiraserver, "resolve", {"side_effect": lambda *a, **k: dict(self.source)}),
                                 (mcpjobs, "ensure_files", {}), (mcpjobs, "run", {"new": self.jira})):
            p = mock.patch.object(target, name, **kw)
            p.start()
            self.addCleanup(p.stop)

    def save_cfg(self, **mcp):
        self.cfg["mcp"].update(mcp)
        write_config(self.home, self.cfg)

    def clock(self, hh, mm, day=D):
        self.now = at(day, hh, mm)

    def tick(self, hh=None, mm=0, day=D, lock=None):
        """The MCP step of one background run: a fresh Agent from disk (so every tick is a restart), the jobs, the save."""
        from chitragupta import agent
        if hh is not None:
            self.clock(hh, mm, day)
        a = agent.Agent()
        a.lock = lock
        a.jobs.tick()
        try:
            a.store.save()
        except agent.LockLost:  # another run's data now: nothing is written
            return a
        if lock is None or lock.held():
            agent.save_state(a)
        return a

    def view(self):
        from chitragupta.dashboard import api
        return api.home("tickets")

    def keys(self, v=None):
        return [t["key"] for t in (v or self.view())["current"]]

    def row(self, key, v=None):
        return next(t for t in (v or self.view())["current"] if t["key"] == key)

    def spend(self, n, day=D):
        from chitragupta import common
        h = common.read_json(common.wl("health.json"), {})
        h.setdefault("mcp", {}).setdefault("calls", {})[day] = n
        common.write_json(common.wl("health.json"), h)

    def spent(self, day=D):
        from chitragupta import common
        return common.read_json(common.wl("health.json"), {})["mcp"]["calls"].get(day, 0)

    def tree(self, *skip):
        out = {}
        for dp, _, files in os.walk(self.home):
            for fn in files:
                p = os.path.join(dp, fn)
                rel = os.path.relpath(p, self.home).replace(os.sep, "/")
                if not rel.startswith(skip or ("\0",)):
                    with open(p, "rb") as f:
                        out[rel] = f.read()
        return out


class Http:
    """The dashboard's own server, for requests as the page sends them."""

    def serve(self):
        from chitragupta.dashboard import server
        self.srv, _ = server.start_in_thread(0)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def http(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=30)
        try:
            c.request(method, path, body=body, headers=headers or {})
            r = c.getresponse()
            return r.status, r.read().decode("utf-8")
        finally:
            c.close()

    def token(self):
        return re.search(r'<meta name="cg-token" content="([^"]+)">', self.http("GET", "/")[1]).group(1)

    def post(self, name, payload, token="", origin=None, ctype="application/json", raw=None):
        headers = {"Content-Type": ctype, "Origin": origin or "http://127.0.0.1:%d" % self.srv.port}
        if token:
            headers["X-Chitragupta-Token"] = token
        code, out = self.http("POST", "/api/actions/" + name, raw if raw is not None else json.dumps(payload), headers)
        return code, json.loads(out)


# =============================================================================== AC01: opening only reads

class Opening(Http, Home):
    def test_ten_opens_in_two_tabs_while_the_agent_is_busy(self):
        from chitragupta import agent
        self.tick(9)
        self.serve()
        lock = agent.Lock()
        self.assertTrue(lock.acquire())
        self.clock(12, 1)  # the next check is due as well
        before = self.tree()
        for _ in range(10):
            for _tab in range(2):
                code, body = self.http("GET", "/api/home?view=tickets")
                self.assertEqual(code, 200)
                self.assertEqual(self.keys(json.loads(body)), ["ABC-1001", "ABC-1002"])
        self.assertEqual(self.tree(), before, "opening writes nothing")
        self.assertEqual(self.jira.count(), 1)
        lock.release()
        self.assertEqual(self.jira.count(), 1, "nothing waits for the lock")
        self.tick(12, 5)
        self.tick(12, 10)
        self.assertEqual(self.jira.at(), ["09:00", "12:05"])

    def test_first_use_says_when_the_first_check_can_happen(self):
        v = self.view()
        self.assertEqual((v["state"], v["current"], v["checked_at"], v["reason"]), ("first_use", [], None, "due"))
        self.assertEqual(self.jira.jobs, [])
        self.tick(9)
        self.assertEqual(self.view()["state"], "fresh")

    def test_the_old_refresh_action_is_gone_and_spends_nothing(self):
        self.serve()
        for body in ({}, {"force": True}):
            self.assertEqual(self.post("active-tickets-refresh", body, self.token())[0], 404)
        self.assertEqual(self.jira.jobs, [])

    def test_the_page_has_no_second_refresh(self):
        with open(os.path.join(ROOT, "chitragupta", "dashboard", "app", "pages", "today.js"), encoding="utf-8") as f:
            js = f.read()
        for gone in ("active-tickets-refresh", "Refresh Jira", "agent_busy", "expires_in * 1000", "300000"):
            self.assertNotIn(gone, js)

    def test_a_lapsed_check_stays_visible(self):
        self.tick(9)
        for (hh, mm), state in (((9, 6), "fresh"), ((11, 59), "fresh"), ((12, 0), "waiting"), ((23, 0), "waiting")):
            self.clock(hh, mm)
            v = self.view()
            self.assertEqual((v["state"], self.keys(v)), (state, ["ABC-1001", "ABC-1002"]), (hh, mm))
            self.assertEqual(v["checked_at"], iso(D, 9, 0))
        self.assertEqual(self.jira.count(), 1)


# =============================================================================== AC02: the schedule

class Schedule(Home):
    def test_09_00_success_11_59_none_12_00_one_and_no_repeat(self):
        for hh, mm in ((9, 0), (9, 5), (11, 55), (11, 59), (12, 0), (12, 0), (12, 5), (14, 59), (15, 0)):
            self.tick(hh, mm)
        self.assertEqual(self.jira.at(), ["09:00", "12:00", "15:00"])
        v = self.view()
        self.assertEqual((v["state"], v["checked_at"], v["next_due_at"]), ("fresh", iso(D, 15, 0), iso(D, 18, 0)))

    def test_a_failure_keeps_the_rows_and_backs_off_5_15_60_minutes(self):
        self.save_cfg(daily_call_budget=20)  # room for every try; the default day is in Limits
        self.tick(9)
        self.jira.page = {"errorMessages": ["unavailable"]}
        for m in range(0, 4 * 60, 5):
            self.tick(12 + m // 60, m % 60)
        self.assertEqual(self.jira.at()[1:], ["12:00", "12:05", "12:20", "13:20", "14:20", "15:20"])
        v = self.view()
        self.assertEqual((v["state"], v["reason"]), ("stale", "failed"))
        self.assertEqual((v["checked_at"], v["next_due_at"]), (iso(D, 9, 0), iso(D, 16, 20)))
        self.assertEqual(self.keys(v), ["ABC-1001", "ABC-1002"])
        self.assertFalse(any(t["add"] == "offer" for t in v["current"]), "a stale list imports nothing")
        self.jira.page, self.jira.rows = {}, [issue("ABC-1002", "In Review")]
        self.tick(16, 20)  # recovery
        v = self.view()
        self.assertEqual((v["state"], v["checked_at"], self.keys(v)), ("fresh", iso(D, 16, 20), ["ABC-1002"]))
        self.tick(16, 25)
        self.jira.page = {"errorMessages": ["unavailable"]}
        for hh, mm in ((19, 20), (19, 24), (19, 25)):  # the back-off starts afresh after a success
            self.tick(hh, mm)
        self.assertEqual(self.jira.at()[-3:], ["16:20", "19:20", "19:25"])

    def test_a_failed_first_check_says_so(self):
        self.jira.down = True
        self.tick(9)
        v = self.view()
        self.assertEqual((v["state"], v["reason"], v["next_due_at"], v["current"]), ("first_use", "failed", iso(D, 9, 5), []))

    def test_a_failed_search_does_not_hold_back_the_other_jira_jobs(self):
        self.jira.page = {"errorMessages": ["unavailable"]}
        a = self.tick(9)
        self.assertNotIn("jira", a.health["mcp"].get("skip") or {})
        self.assertIn(SEARCH, a.health["mcp"]["job_errors"])

    def test_one_catch_up_after_sleep_and_restart(self):
        self.tick(9)
        for hh, mm in ((21, 30), (21, 35), (21, 40)):  # asleep for four intervals
            self.tick(hh, mm)
        self.assertEqual(self.jira.at(), ["09:00", "21:30"])

    def test_a_killed_run_is_not_repeated_at_once(self):
        from chitragupta import agent
        self.tick(9)

        def killed():
            raise KeyboardInterrupt
        self.jira.during = killed
        self.clock(12, 0)
        a = agent.Agent()
        with self.assertRaises(KeyboardInterrupt):
            a.jobs.tick()  # neither state.json nor health.json was saved
        self.assertEqual((self.view()["reason"], self.keys()), ("running", ["ABC-1001", "ABC-1002"]))
        self.tick(12, 4)
        self.tick(12, 5)
        self.tick(12, 10)
        self.assertEqual(self.jira.at(), ["09:00", "12:00", "12:05"])

    def test_a_killed_run_is_not_shown_as_running_for_long(self):
        from chitragupta import common
        self.tick(9)
        self.jira.page = {"errorMessages": ["unavailable"]}
        self.tick(12)
        self.tick(12, 5)
        rec = common.read_json(common.wl("cache", "jira-active.json"))
        rec["attempt"]["state"] = "running"  # as the run that was killed at 12:05 left it
        common.write_json(common.wl("cache", "jira-active.json"), rec)
        self.clock(12, 14)
        self.assertEqual((self.view()["reason"], self.view()["refresh_in"]), ("running", 61))
        self.clock(12, 15)
        v = self.view()
        self.assertEqual((v["state"], v["reason"], v["next_due_at"]), ("stale", "failed", iso(D, 12, 20)))

    def test_a_verified_zero_clears_the_list(self):
        self.tick(9)
        self.jira.rows = []
        self.tick(12)
        v = self.view()
        self.assertEqual((v["state"], v["current"], v["count"], v["checked_at"]), ("fresh", [], 0, iso(D, 12, 0)))

    def test_an_empty_answer_that_proves_nothing_is_not_zero(self):
        self.tick(9)
        self.jira.rows, self.jira.page = [], {"total": 3}
        self.tick(12)
        v = self.view()
        self.assertEqual((v["state"], self.keys(v)), ("partial", ["ABC-1001", "ABC-1002"]))
        self.assertTrue(all(t["older"] for t in v["current"]))

    def test_no_old_row_after_an_account_source_or_project_change(self):
        changes = {
            "account": lambda: self.cfg["profile"].update(accounts=[{"provider": "jira", "instance": "acme.test", "id": "jira-new"}]),
            "source": lambda: self.source.update(source="other"),
            "projects": lambda: self.cfg["profile"].update(jira_projects=["XYZ"]),
            "identity": lambda: self.cfg["profile"].update(accounts=[]),
            "unresolved": lambda: self.source.update(status="missing"),
        }
        for name, change in changes.items():
            with self.subTest(name):
                self.tick(9)
                self.assertEqual(self.keys(), ["ABC-1001", "ABC-1002"])
                change()
                self.save_cfg()
                v = self.view()
                self.assertEqual(v["current"], [])
                self.assertIn(v["state"], ("first_use", "setup"))
                self.assertIsNone(v["checked_at"])
                n = self.jira.count()
                self.jira.rows = [issue("ABC-1009", owner="jira-new")]
                self.tick(9, 5)
                self.assertEqual(self.jira.count() - n, 0 if v["state"] == "setup" else 1, "due at once")
                self.assertNotIn("ABC-1001", json.dumps(self.view()))
            self.tearDown()
            self.doCleanups()
            self.setUp()

    def test_a_switch_back_does_not_bring_the_old_list_back_once_replaced(self):
        self.tick(9)
        self.source["source"] = "other"
        self.jira.rows = [issue("ABC-1005")]
        self.tick(9, 5)
        self.assertEqual(self.keys(), ["ABC-1005"])
        self.source["source"] = "synthetic"
        self.assertEqual(self.keys(), [])

    def test_elapsed_seconds_across_a_clock_change(self):
        from chitragupta import assignment_sync as S
        for before, after, due in (("2026-10-25T01:30:00+02:00", "2026-10-25T03:29:00+01:00", False),
                                   ("2026-10-25T01:30:00+02:00", "2026-10-25T03:30:00+01:00", True),
                                   ("2026-03-29T01:30:00+01:00", "2026-03-29T05:29:00+02:00", False),
                                   ("2026-03-29T01:30:00+01:00", "2026-03-29T05:30:00+02:00", True)):
            now = dt.datetime.fromisoformat(after)
            self.assertEqual(S.elapsed(dt.datetime.fromisoformat(before), now), due, (before, after))

    def test_a_clock_set_back_does_not_stop_the_checks(self):
        self.tick(9, day=NEXT)
        self.tick(9)  # the clock is a day earlier now
        self.assertEqual(self.jira.count(), 2)

    def test_a_paused_a_lost_and_a_used_up_run_start_nothing(self):
        from chitragupta import agent, common
        common.write_text(common.wl("PAUSED"), "x")
        self.tick(9)
        self.assertEqual((self.view()["state"], self.view()["reason"]), ("first_use", "paused"))
        os.remove(common.wl("PAUSED"))
        lock = agent.Lock()
        self.assertTrue(lock.acquire())
        with open(lock.path, "w", encoding="utf-8") as f:
            f.write("another run")
        self.tick(9, 5, lock=lock)
        os.remove(lock.path)
        with mock.patch.object(agent.Agent, "time_up", return_value=True):
            self.tick(9, 10)
        self.assertEqual(self.jira.jobs, [])
        self.tick(9, 15)
        self.assertEqual(self.jira.at(), ["09:15"])

    def test_a_result_after_a_lost_lock_or_a_scope_change_is_not_saved(self):
        from chitragupta import agent, common
        self.tick(9)
        lock = agent.Lock()
        self.assertTrue(lock.acquire())
        self.jira.rows = [issue("ABC-1007")]

        def taken():
            with open(lock.path, "w", encoding="utf-8") as f:
                f.write("another run")
        self.jira.during = taken
        self.tick(12, lock=lock)
        os.remove(lock.path)
        self.assertEqual(self.keys(), ["ABC-1001", "ABC-1002"])

        def switched():
            self.cfg["profile"]["accounts"][0]["id"] = "jira-new"
            self.save_cfg()
        self.jira.during = switched
        self.tick(12, 5)
        self.assertEqual(self.jira.count(), 3)
        self.assertNotIn("ABC-1007", json.dumps(common.read_json(common.wl("cache", "jira-active.json"))))
        self.assertEqual(self.view()["current"], [])


# =============================================================================== AC03: budget, partial, newer evidence

class Limits(Home):
    def test_early_release_reads_leave_room_after_an_overnight_wait(self):
        from chitragupta import agent, kbjobs, personalrelease
        self.tick(12)
        self.clock(9, 0, NEXT)
        self.cfg.update(git_author_emails=["test@acme.test"], releases={"enabled": True})
        self.save_cfg()
        self.spend(5, NEXT)
        a = agent.Agent()
        with mock.patch.object(personalrelease, "_search") as search:
            personalrelease.sync(a)
            search.assert_not_called()
        self.assertEqual(kbjobs.enrichment_reserve(a.cfg, NEXT), 5)
        self.jira.rows = [issue("ABC-1006")]
        a.jobs.tick()
        agent.save_state(a)
        self.assertEqual((self.keys(), self.spent(NEXT)), (["ABC-1006"], 6))
        self.assertEqual(kbjobs.enrichment_reserve(a.cfg, NEXT), 4)
        self.tick(12, day=NEXT)
        self.assertEqual((self.jira.at(), self.spent(NEXT)), (["12:00", "09:00", "12:00"], 7))

    def test_no_assignment_reserve_without_a_usable_connection(self):
        from chitragupta import kbjobs
        self.assertEqual(kbjobs.enrichment_reserve(self.cfg, D), 5)
        self.source["status"] = "missing"
        self.assertEqual(kbjobs.enrichment_reserve(self.cfg, D), 3)
        self.source["status"] = "resolved"
        self.cfg["dashboard"] = {"preview_buttons": False}
        self.assertEqual(kbjobs.enrichment_reserve(self.cfg, D), 3)

    def test_busy_card_queue_leaves_room_for_the_next_search(self):
        from chitragupta import kbjobs
        # Three evening jobs, four earlier jobs and three ordinary jobs left at 09:00.
        self.spend(4)
        with mock.patch.object(kbjobs.KBJobs, "jira_wanted", return_value=["ABC-1003", "ABC-1004"]):
            self.tick(9)
            self.tick(10)
            self.assertEqual((self.jira.count("jira-card-"), self.spent()), (1, 6))
            self.jira.rows = [issue("ABC-1002", "In Review"), issue("ABC-1005")]
            self.tick(12)
        self.assertEqual(self.jira.at(), ["09:00", "12:00"])
        self.assertEqual(self.keys(), ["ABC-1002", "ABC-1005"])
        self.assertEqual(self.row("ABC-1002")["status"], "In Review")
        self.assertEqual(self.spent(), 7)

    def test_the_last_slot_is_free_when_the_next_search_is_tomorrow(self):
        from chitragupta import kbjobs
        self.spend(5)
        with mock.patch.object(kbjobs.KBJobs, "jira_wanted", return_value=["ABC-1003"]):
            self.tick(1, day=NEXT)  # 01:00 + three hours is exactly the workday boundary
        self.assertEqual((self.jira.count(), self.jira.count("jira-card-"), self.spent()), (1, 1, 7))

    def test_the_room_follows_your_interval(self):
        """Checked once a day, the list needs no room for a second search today."""
        from chitragupta import assignment_sync as sync
        kept = []
        for minutes in (180, 1440):
            self.cfg["mcp"]["jira"]["assignment_refresh_minutes"] = minutes
            kept.append(sync.reads_kept(self.cfg, D))
        self.save_cfg()
        self.tick(9)
        for minutes in (180, 1440):
            self.cfg["mcp"]["jira"]["assignment_refresh_minutes"] = minutes
            kept.append(sync.reads_kept(self.cfg, D))
        self.assertEqual(kept, [2, 1, 1, 0])  # before today's first search, then after it

    def test_a_refresh_you_asked_for_gets_its_room(self):
        from chitragupta import assignment_sync as sync
        self.cfg["mcp"]["jira"]["assignment_refresh_minutes"] = 1440
        self.save_cfg()
        self.tick(9)
        self.clock(9, 6)
        self.assertEqual(sync.reads_kept(self.cfg, D), 0)
        self.assertEqual(sync.request_refresh(self.cfg, self.now)[1]["state"], "queued")
        self.assertEqual(sync.reads_kept(self.cfg, D), 1)
        self.tick(9, 10)
        self.assertEqual((self.jira.count(), sync.reads_kept(self.cfg, D)), (2, 0))

    def test_budget_blocked_list_recovers_on_increase_or_workday_rollover(self):
        self.cfg["day_starts_at"] = "07:00"
        self.save_cfg()
        self.tick(12)
        self.spend(7)
        self.tick(16)
        v = self.view()
        self.assertEqual(v["budget"], {"limit": 10, "remaining": 3, "reserved": 3})
        self.assertEqual(v["next_due_at"], iso(NEXT, 7, 0))
        self.save_cfg(daily_call_budget=11)
        self.assertEqual(self.view()["reason"], "due")
        self.tick(16, 5)
        self.assertEqual((self.jira.count(), self.spent()), (2, 8))
        self.tick(6, 59, NEXT)
        self.assertEqual(self.view()["reason"], "budget")
        self.jira.rows = [issue("ABC-1006")]
        self.tick(7, 0, NEXT)
        self.assertEqual((self.jira.count(), self.keys(), self.spent(NEXT)), (3, ["ABC-1006"], 1))

    def test_ten_units_with_seven_spent(self):
        self.tick(9)
        self.spend(7)
        self.tick(12)
        self.assertEqual((self.jira.count(), self.spent()), (1, 7))
        v = self.view()
        self.assertEqual((v["state"], v["reason"], v["next_due_at"]), ("budget", "budget", iso(NEXT, 4, 0)))
        self.assertEqual(self.keys(v), ["ABC-1001", "ABC-1002"])
        self.spend(6)
        self.tick(12, 5)
        self.assertEqual((self.jira.count(), self.spent()), (2, 7), "one ordinary unit was left")
        self.spend(7)
        self.tick(4, 0, day=NEXT)  # a new work day has its own units
        self.assertEqual(self.jira.count(), 3)

    def test_first_use_with_no_unit_left(self):
        self.spend(7)
        self.tick(9)
        v = self.view()
        self.assertEqual((v["state"], v["current"], v["next_due_at"]), ("budget", [], iso(NEXT, 4, 0)))
        self.assertEqual(self.jira.jobs, [])

    def test_empty_run_limit_is_reported_without_changing_the_counters(self):
        from chitragupta import common
        common.write_json(common.wl("health.json"), {"mcp": {"empty": {D: 10}, "calls": {D: 1}}})
        before = self.tree()
        self.assertEqual(self.view()["budget"], {"limit": 10, "remaining": 0, "reserved": 3})
        self.assertEqual(self.tree(), before)
        self.assertFalse(self.jira.jobs)

    def test_a_full_page_is_partial_and_an_omission_completes_nothing(self):
        self.tick(9)
        self.jira.rows = [issue("ABC-%d" % (2000 + i)) for i in range(50)]
        self.jira.page = {"total": -1, "next_page_token": "more"}  # Jira Cloud gives no total
        self.tick(12)
        v = self.view()
        self.assertEqual((v["state"], v["partial"], v["count"]), ("partial", True, 52))
        older = {t["key"]: t["seen_at"] for t in v["current"] if t["older"]}
        self.assertEqual(older, {"ABC-1001": iso(D, 9, 0), "ABC-1002": iso(D, 9, 0)})
        self.assertEqual(v["complete_at"], iso(D, 9, 0))
        self.assertNotEqual(self.row("ABC-1001")["add"], "offer", "only what this check verified can be added")
        self.jira.rows[-1] = issue("ABC-1002", owner="someone-else")  # on the page, and not yours any more
        self.tick(15)
        self.assertNotIn("ABC-1002", self.keys())
        self.assertIn("ABC-1001", self.keys())
        self.jira.rows[-1] = issue("ABC-2099")
        self.tick(18)
        self.assertNotIn("ABC-1002", self.keys(), "a later partial page does not bring it back")
        self.assertIn("ABC-2049", self.keys())
        self.jira.rows, self.jira.page = [issue("ABC-1003")], {}
        self.tick(21)
        self.assertEqual((self.view()["state"], self.keys()), ("fresh", ["ABC-1003"]))

    def test_only_verified_assignments(self):
        self.jira.rows = [issue("ABC-1001"), issue("ABC-1002", owner="someone-else"), issue("ABC-1003", owner=None),
                          issue("ABC-1004", "Shipped", category="Done"), issue("XYZ-1005"), issue("ABC-1006", "")]
        self.tick(9)
        v = self.view()
        self.assertEqual((self.keys(v), v["state"]), (["ABC-1001"], "partial"))
        self.assertNotIn(ME, json.dumps(v))
        self.assertNotIn("acme.test", json.dumps(v))
        self.assertNotIn("synthetic", json.dumps(v))

    def test_a_newer_card_decides_only_about_its_own_ticket(self):
        from chitragupta import common
        from chitragupta.dashboard import api
        self.tick(9)
        path = common.hp("data", "jira", "ABC-1001.json")
        cursor = api.changes(max_age=0)["cursor"]
        self.clock(9, 30)
        for card, want in ((issue("ABC-1001", owner="someone-else"), None), (issue("ABC-1001", owner=None), None),
                           (issue("ABC-1001", "Shipped", category="Done"), None),
                           (issue("ABC-1001", "Odd", category=None), None),
                           (issue("ABC-1001", "In Review"), "In Review")):
            common.write_json(path, {"key": "ABC-1001", "raw": card, "fields": "status,assignee",
                                     "fetched_at": iso(D, 9, 30)})
            v = self.view()
            self.assertEqual({t["key"]: t["status"] for t in v["current"]},
                             dict({"ABC-1002": "To Do"}, **({"ABC-1001": want} if want else {})))
            self.assertEqual(v["hidden"], 0 if want else 1)
        self.assertNotEqual(api.changes(max_age=0)["cursor"], cursor)
        common.write_json(path, {"key": "ABC-1001", "raw": issue("ABC-1001", owner="someone-else"), "fields": "assignee",
                                 "fetched_at": iso(D, 8, 0)})
        self.assertEqual(len(self.keys()), 2, "an older card says nothing about a later check")

    def test_disabled_settings_start_nothing_and_show_no_rows(self):
        self.tick(9)
        for section, key in (("dashboard", "preview_buttons"), ("mcp", None)):
            if key:
                self.cfg["dashboard"] = {"preview_buttons": False}
            else:
                self.cfg["dashboard"], self.cfg["mcp"]["jira"]["cards"] = {}, False
            self.save_cfg()
            self.tick(13)
            v = self.view()
            self.assertEqual((v["state"], v["current"], v["next_due_at"]), ("setup", [], None))
            self.assertTrue(v["message"])
        self.assertEqual(self.jira.count(), 1)

    def test_an_unreachable_server_waits_with_the_other_jobs(self):
        from chitragupta import common
        self.tick(9)
        h = common.read_json(common.wl("health.json"))
        h["mcp"].update(skip={"jira": iso(D, 11, 0)}, skip_source={"jira": "synthetic"})
        common.write_json(common.wl("health.json"), h)
        self.tick(12)
        v = self.view()
        self.assertEqual((v["state"], v["reason"], v["next_due_at"]), ("waiting", "offline", iso(D, 13, 0)))
        self.tick(13)
        self.assertEqual(self.jira.at(), ["09:00", "13:00"])


class WithWorklog(Background):
    def setUp(self):
        super().setUp()
        from chitragupta import jiraserver
        p = mock.patch.object(jiraserver, "resolve", lambda *a, **k: {
            "status": "resolved", "source": "synthetic", "server": "fake", "instance": "acme.test"})
        p.start()
        self.addCleanup(p.stop)


class WorklogFirst(WithWorklog):
    """The worklog's own read runs first and keeps its share of the day."""

    def setUp(self):
        super().setUp()
        from chitragupta import mcpjobs
        self.config(lambda c: c["mcp"]["jira"].pop("cards"))
        self.server = Server(self.jira_server)
        self.server.rows = [issue("ABC-1005")]
        self.jira_server.add(A)
        p = mock.patch.object(mcpjobs, "run", self.server)
        p.start()
        self.addCleanup(p.stop)

    def spend(self, n):
        from chitragupta import common
        h = common.read_json(common.wl("health.json"), {})
        h.setdefault("mcp", {}).setdefault("calls", {})[D] = n
        common.write_json(common.wl("health.json"), h)

    def test_the_last_ordinary_unit_goes_to_the_worklog(self):
        self.turn("s1", 9, 0, 30, "feature/ABC-1001-cache")
        self.spend(6)
        self.tick(D, 9, 40)
        self.assertEqual([j for _, j in self.server.jobs], ["jira-worklog-tickets"])

    def test_the_reads_kept_for_the_worklog_are_not_homes(self):
        """After the worklog's first read two more are kept, beside the evening's three: Home may not go below five."""
        self.turn("s1", 9, 0, 30, "feature/ABC-1001-cache")
        for spent, jobs in ((4, ["jira-worklog-tickets"]), (3, [SEARCH])):
            self.spend(spent)
            self.tick(D, 9, 40 + 5 * (4 - spent))
            self.assertEqual([j for _, j in self.server.jobs], jobs)
            self.server.jobs.clear()
            self.spend(5)

    def test_both_run_in_order_with_room_for_both(self):
        self.turn("s1", 9, 0, 30, "feature/ABC-1001-cache")
        self.tick(D, 9, 40)
        self.assertEqual([j for _, j in self.server.jobs][:2], ["jira-worklog-tickets", SEARCH])

    def test_repeated_work_does_not_burn_the_afternoon_reads_in_the_morning(self):
        self.spend(2)
        for hour in range(9, 13):
            self.turn("s%d" % hour, hour, 0, 30, "feature/ABC-1001-cache")
            self.tick(D, hour, 40)
        self.assertEqual(self.server.at(), ["09:40", "12:40"])
        self.assertEqual(self.jira_server.at, ["09:40"])
        self.tick(D, 14, 0)
        self.assertEqual(self.jira_server.at, ["09:40", "14:00"])


# =============================================================================== AC04: Add to planner

class Planner(Http, Home):
    KEY = "ABC-1002"

    def setUp(self):
        super().setUp()
        self.serve()
        self.tok = self.token()
        self.tick(9)
        self.clock(9, 1)

    def add(self, key=None, generation=None, **kw):
        kw.setdefault("token", self.tok)
        return self.post("planner-add", {"key": key or self.KEY,
                                         "generation": generation or self.view()["generation"]}, **kw)

    def ticket(self, key=None):
        from chitragupta import common, store
        return common.read_json(store.ticket_path(key or self.KEY), {})

    def card(self, key=None):
        from chitragupta import common
        return common.read_json(common.hp("data", "jira", (key or self.KEY) + ".json"), {})

    def planner(self):
        from chitragupta import companionviews
        return [c for c in companionviews.read({"operation": "planner"})["items"] if c["ticket"] == self.KEY]

    def nothing_stored(self):
        self.assertEqual((self.ticket(), self.card()), ({}, {}))

    def test_opening_creates_nothing_and_a_double_click_creates_one_card(self):
        from chitragupta import workflowstore
        before = self.tree()
        self.assertEqual(self.row(self.KEY)["add"], "offer")
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.planner(), [])
        gen = self.view()["generation"]
        first, second = self.add(generation=gen), self.add(generation=gen)
        self.assertEqual((first[0], first[1]["state"], first[1]["duplicate"]), (200, "queued", False))
        self.assertEqual((second[0], second[1]["state"], second[1]["duplicate"]), (200, "queued", True))
        self.nothing_stored()
        self.assertEqual(self.row(self.KEY)["add"], "queued")
        self.assertEqual(self.jira.count("jira-card-"), 0, "the click itself reads nothing")
        self.tick(9, 5)
        self.tick(9, 10)
        self.assertEqual(self.jira.count("jira-card-" + self.KEY), 1)
        own = self.ticket()["ownership"]
        self.assertEqual((own["state"], own["account"]), ("you", ME))
        cards = self.planner()
        self.assertEqual(len(cards), 1)
        self.assertEqual((cards[0]["group"], cards[0]["workflow"], cards[0]["action"]), ("new", None, "Set up task"))
        row = self.row(self.KEY)
        self.assertEqual((row["linked"], row["add"]), (True, "added"))
        self.assertEqual(self.add(generation=gen)[1]["state"], "added")
        self.assertEqual(self.jira.count("jira-card-"), 1)
        self.assertEqual(workflowstore.ids(), [], "no workflow")
        self.assertEqual([p for p in self.tree() if p.startswith(("data/timesheets", "data/days", "data/workflows"))], [])

    def test_the_request_is_checked_like_every_other_write(self):
        gen = self.view()["generation"]
        for name, kw, want in (("no token", {"token": ""}, 403), ("wrong token", {"token": "x"}, 403),
                               ("another origin", {"origin": "http://evil.test"}, 403),
                               ("null origin", {"origin": "null"}, 403),
                               ("a form", {"ctype": "application/x-www-form-urlencoded"}, 415),
                               ("too large", {"raw": json.dumps({"key": self.KEY, "generation": "x" * 400})}, 413),
                               ("not JSON", {"raw": "{"}, 400)):
            self.assertEqual(self.add(generation=gen, **kw)[0], want, name)
        for body in ({}, {"key": self.KEY}, {"key": "abc", "generation": gen}, {"key": self.KEY + "\n", "generation": gen},
                     {"key": 5, "generation": gen}, {"key": self.KEY, "generation": 5},
                     {"key": self.KEY, "generation": gen, "jql": "x"}, {"key": "../x", "generation": gen}):
            self.assertEqual(self.post("planner-add", body, self.tok)[0], 400, body)
        self.tick(9, 5)
        self.assertEqual(self.jira.count("jira-card-"), 0)
        self.nothing_stored()

    def test_only_a_ticket_of_this_check_can_be_added(self):
        gen = self.view()["generation"]
        self.assertEqual(self.add(key="ABC-7777")[0], 409, "not on the list")
        self.assertEqual(self.add(generation="0" * 16)[0], 409)
        self.tick(12)
        self.assertNotEqual(self.view()["generation"], gen)
        self.assertEqual(self.add(generation=gen)[0], 409, "an earlier list")
        self.clock(15, 0)
        self.assertEqual(self.add()[0], 409, "the list is due for a check")
        self.tick(15, 5)
        self.assertEqual(self.jira.count("jira-card-"), 0)
        self.nothing_stored()

    def test_a_wrong_card_stores_nothing(self):
        for name, card, reason in (("assignee", issue(self.KEY, owner="someone-else"), "owner"),
                                   ("unassigned", issue(self.KEY, owner=None), "owner"),
                                   ("no assignee", {k: v for k, v in issue(self.KEY).items() if k != "assignee"}, "owner"),
                                   ("done", issue(self.KEY, "Shipped", category="Done"), "status"),
                                   ("configured done", issue(self.KEY, "Closed", category=None), "status"),
                                   ("another key", issue("ABC-1003"), "key"),
                                   ("no key", {k: v for k, v in issue(self.KEY).items() if k != "key"}, "key"),
                                   ("another site", issue(self.KEY, self="https://other.test/rest/api/2/issue/1"), "source")):
            with self.subTest(name):
                self.jira.cards[self.KEY] = card
                self.assertEqual(self.add()[1]["state"], "queued")
                self.tick(9, 5)
                self.tick(9, 10)
                self.nothing_stored()
                self.assertEqual(self.jira.count("jira-card-"), 1, "refused once, not asked again")
                row = self.row(self.KEY)
                self.assertEqual((row["add"], row["add_reason"]), ("refused", reason))
                last = os.path.join(self.home, ".worklog", "cache", "mcp", "jira-card-%s.last.jsonl" % self.KEY)
                self.assertFalse(os.path.exists(last))
                self.jira.cards.clear()  # and once Jira agrees, asking again works
                self.assertEqual(self.add()[1]["state"], "queued")
                self.tick(9, 15)
                self.assertEqual(self.row(self.KEY)["add"], "added")
            self.tearDown()
            self.doCleanups()
            self.setUp()

    def test_a_failed_read_is_tried_again_and_then_given_up(self):
        self.add()
        self.jira.down = True
        for m in range(5, 60, 5):
            self.tick(9, m)
        self.assertEqual(self.jira.at("jira-card-"), ["09:05", "09:10", "09:25"])
        self.nothing_stored()
        self.assertEqual((self.row(self.KEY)["add"], self.row(self.KEY)["add_reason"]), ("refused", "failed"))
        self.jira.down = False
        self.assertEqual(self.add()[1]["state"], "queued")
        self.tick(10, 0)
        self.assertEqual(self.row(self.KEY)["add"], "added")

    def test_a_failed_read_recovers_by_itself(self):
        self.add()
        self.jira.down = True
        self.tick(9, 5)
        self.jira.down = False
        self.tick(9, 10)
        self.assertEqual(self.row(self.KEY)["add"], "added")

    def test_the_scope_is_checked_again_before_and_after_the_read(self):
        def switch():
            self.cfg["profile"]["accounts"][0]["id"] = "jira-new"
            self.save_cfg()
        self.add()
        switch()
        self.tick(9, 5)
        self.assertEqual(self.jira.count("jira-card-"), 0, "cancelled without a read")
        self.cfg["profile"]["accounts"][0]["id"] = ME
        self.save_cfg()
        self.nothing_stored()
        self.tick(9, 10)
        self.assertEqual(self.jira.count("jira-card-"), 0, "and it stays cancelled")
        self.tick(12, 30)
        self.jira.rows = []
        self.assertEqual(self.add()[1]["state"], "queued")
        self.jira.during = switch
        self.tick(12, 35)
        self.assertEqual(self.jira.count("jira-card-"), 1)
        self.nothing_stored()

    def test_a_ticket_that_left_the_list_meanwhile_is_not_read(self):
        self.clock(11, 59)
        self.add()
        self.jira.rows = [issue("ABC-1001")]
        self.tick(12, 0)
        self.assertEqual(self.jira.count("jira-card-"), 0)
        self.nothing_stored()

    def test_an_import_keeps_the_evening_units_and_says_so(self):
        self.add()
        self.spend(7)
        self.tick(9, 5)
        self.assertEqual(self.jira.count("jira-card-"), 0)
        v = self.view()
        self.assertEqual((self.row(self.KEY, v)["add"], v["adding"]["reason"], v["adding"]["next_at"]),
                         ("queued", "budget", iso(NEXT, 4, 0)))
        self.spend(6)
        self.tick(9, 10)
        self.assertEqual((self.row(self.KEY)["add"], self.spent()), ("added", 7))

    def test_a_lost_lock_during_the_read_stores_nothing(self):
        from chitragupta import agent
        self.add()
        lock = agent.Lock()
        self.assertTrue(lock.acquire())

        def taken():
            with open(lock.path, "w", encoding="utf-8") as f:
                f.write("another run")
        self.jira.during = taken
        self.tick(9, 5, lock=lock)
        os.remove(lock.path)
        self.nothing_stored()
        self.tick(9, 10)
        self.assertEqual(self.row(self.KEY)["add"], "added")

    def test_a_store_that_cannot_be_saved_keeps_the_request(self):
        from chitragupta import store
        self.add()
        with mock.patch.object(store.Store, "save", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.tick(9, 5)
        self.assertEqual((self.ticket(), self.row(self.KEY)["add"]), ({}, "queued"))
        self.tick(9, 10)
        self.assertEqual(self.row(self.KEY)["add"], "added")

    def test_a_ticket_you_worked_on_is_linked_and_one_that_was_reassigned_can_come_back(self):
        from chitragupta import common, store
        tk = dict(store.new_ticket(self.KEY), timeline={D: {"minutes": 30}})
        common.write_json(store.ticket_path(self.KEY), tk)  # your own work, its assignee never read
        self.assertEqual((self.row(self.KEY)["linked"], self.row(self.KEY)["add"]), (True, ""))
        self.assertEqual(len(self.planner()), 1)
        tk["ownership"] = {"state": "other", "account": ME, "checked_at": iso(D, 8, 0), "history": []}
        common.write_json(store.ticket_path(self.KEY), tk)
        self.assertEqual((self.row(self.KEY)["linked"], self.row(self.KEY)["add"], self.planner()), (False, "offer", []))
        self.add()
        self.tick(9, 5)
        self.assertEqual((self.row(self.KEY)["add"], len(self.planner())), ("added", 1))
        self.assertEqual(self.ticket()["timeline"], tk["timeline"], "the earlier work is kept")

    def test_an_old_request_lapses(self):
        self.add()
        self.spend(7)
        self.tick(9, 5)
        self.tick(9, 5, day=NEXT)
        self.assertEqual(self.jira.count("jira-card-"), 0)
        self.nothing_stored()

    def test_the_choice_is_in_the_settings_history(self):
        from chitragupta import configstore
        self.add()
        rows = [h for h in configstore.history() if h["key"] == "action:planner-add"]
        self.assertEqual((len(rows), rows[0]["new"], rows[0]["note"]), (1, "ok", self.KEY))


# =============================================================================== Home is no evidence

class NoEvidence(WithWorklog):
    """The same day's draft and evening message, with and without Home's list and an imported ticket."""

    def day(self, home):
        from chitragupta import agent, assignment_sync as S, common, jirapost, mcpjobs
        self.jira_server.add(A)
        server = Server(self.jira_server)
        server.rows = [issue("ABC-1005"), issue("ABC-1006")]
        self.turn("s1", 9, 0, 30, "feature/ABC-1001-cache")
        self.turn("s2", 10, 0, 45, "main", prompt="Look at the export.")
        if home:
            self.config(lambda c: c["mcp"]["jira"].pop("cards"))
        with mock.patch.object(mcpjobs, "run", server):
            self.tick(D, 10, 50)
            if home:
                v = S.view(common.load_config(), common.now())
                self.assertEqual(S.queue(common.load_config(), "ABC-1005", v["generation"], common.now())[0], 200)
                self.tick(D, 10, 55)
                self.assertTrue(common.read_json(common.hp("data", "tickets", "ABC-1005.json"), {})["ownership"])
            self.clock(D, 19, 30)
            a = self.agent()
            res = a.jwl.build(D, facts=None, condense=False, delivery=False)
            draft = jirapost.ensure(D, common.load_config(), rebuild=True)
            jira = common.read_json(common.hp("data", "jira", "_worklog", "tickets.json"))
            server.jobs.clear()
            self.sent.clear()
            self.tick(D, 20, 0)
        return {"message": res.get("text"), "entries": res["entries"], "pending": res.get("pending_minutes"),
                "draft": [(e["issue_key"], e["minutes"], e["comment"]) for e in draft["entries"]],
                "held": [(h["code"], h["minutes"]) for h in draft["held"]], "sent": list(self.sent),
                "evidence": sorted(jira["issues"]), "asked": sorted({k for b in self.jira_server.batches for k in b})}

    def test_draft_and_evening_are_the_same_with_and_without_home(self):
        without = self.day(False)
        self.tearDown()
        self.doCleanups()
        self.setUp()
        with_home = self.day(True)
        self.assertEqual(with_home, without)
        self.assertTrue(without["sent"] and without["entries"], "the day has a message and an entry to compare")
        self.assertNotIn("ABC-1005", json.dumps(with_home, default=str))


# =============================================================================== the saved file across versions

class Upgrade(Home):
    def path(self):
        from chitragupta import common
        return common.wl("cache", "jira-active.json")

    def test_a_snapshot_of_the_earlier_version_is_shown_and_counts_as_a_check(self):
        from chitragupta import common
        self.tick(9)
        new = common.read_json(self.path())
        old = {"binding": new["binding"], "at": iso(D, 9, 0), "partial": False,
               "rows": [{"key": "ABC-1001", "title": "Title", "status": "To Do"}]}
        common.write_json(self.path(), old)
        self.clock(9, 30)
        v = self.view()
        self.assertEqual((v["state"], self.keys(v), v["next_due_at"]), ("fresh", ["ABC-1001"], iso(D, 12, 0)))
        self.assertTrue(v["generation"])
        self.tick(9, 30)
        self.assertEqual(self.jira.count(), 1)
        self.tick(12)
        self.assertEqual(self.jira.count(), 2)

    def test_a_failure_record_of_the_earlier_version_is_due(self):
        from chitragupta import common
        self.tick(9)
        common.write_json(self.path(), {"binding": common.read_json(self.path())["binding"], "failed": True})
        self.assertEqual(self.view()["state"], "first_use")
        self.tick(9, 5)
        self.assertEqual(self.view()["state"], "fresh")

    def test_the_earlier_version_can_read_the_file(self):
        """It uses these four fields, and refuses a record with `failed`."""
        from chitragupta import common
        self.tick(9)
        self.jira.down = True
        self.tick(12)  # a failed check leaves the fields alone as well
        rec = common.read_json(self.path())
        self.assertEqual((rec["at"], rec["partial"]), (iso(D, 9, 0), False))
        self.assertNotIn("failed", rec)
        self.assertEqual([(r["key"], r["title"], r["status"]) for r in rec["rows"]],
                         [("ABC-1001", "Title of ABC-1001", "In Development"), ("ABC-1002", "Title of ABC-1002", "To Do")])

    def test_a_damaged_file_is_first_use(self):
        from chitragupta import common
        self.tick(9)
        good = common.read_json(self.path())
        for bad in ([], {}, dict(good, rows="x"), dict(good, rows=[{"key": "../x"}]), dict(good, at="soon"),
                    dict(good, rows=[{"key": "ABC-1001"}]), dict(good, attempt="x", rows=None)):
            common.write_json(self.path(), bad)
            self.assertEqual((self.view()["state"], self.view()["current"]), ("first_use", []), bad)


class Speed(Home):
    def test_a_read_opens_no_process_and_writes_nothing(self):
        self.tick(9)
        before, t0 = self.tree(), time.monotonic()
        from chitragupta.safety import commands
        with mock.patch.object(commands, "run", side_effect=AssertionError("a process")):
            for _ in range(30):
                self.view()
        self.assertEqual(self.tree(), before)
        self.assertLess(time.monotonic() - t0, 30)


if __name__ == "__main__":
    unittest.main()
