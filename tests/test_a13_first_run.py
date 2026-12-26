"""A13: what you can do now (chitragupta/readiness.py), on the Setup page, in `setup ready` and in `doctor`.

Synthetic data only (ABC-…, acme.test, temp homes). Jira, git, claude and the scheduler are fakes or tripwires: no test
here runs a real setup, and `Guards` checks that the real folders are out of reach.

`make(name, …)` builds one capability state as files. scripts/ui/first-use.js serves the same states to a real browser:

    python tests/test_a13_first_run.py --serve <state>      prints {"base": …}; "account" on stdin changes the account
    python tests/test_a13_first_run.py --states             the states as readiness answers, for the next owners
"""
import contextlib
import datetime as dt
import http.client
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.support import ROOT, Isolated, rd, rmtree, write_config
from tests.test_setup import SetupCase

ME, OTHER = "jira-account-0001", "jira-account-0002"
KEY = "ABC-1001"
TICKET = re.compile(r"[A-Z][A-Z0-9]+-\d+")
JIRA_JSON = {"mcpServers": {"mcp-atlassian": {"type": "stdio", "command": "uvx", "args": ["mcp-atlassian"],
                                              "env": {"JIRA_URL": "https://acme.test"}}}}


# ------------------------------------------------------------------------------- the states

def put(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(value if isinstance(value, str) else json.dumps(value))


def stamp(now, **ago):
    return (now - dt.timedelta(**ago)).isoformat(timespec="seconds")


def config(repo=None, jira=True, account=ME, **more):
    cfg = {"ticket_prefixes": ["ABC"], "watched_repos": [repo] if repo else [], "git_author_emails": ["dev@acme.test"],
           "mcp": {"jira": {"enabled": jira, "account_id": account}},
           "jira_worklog": {"attribution": {"pr_policy": "completed_only"}}}
    cfg.update(more)
    return cfg


def ticket(key, now, account=ME, title="Keep the filter after a page change", minutes=45, days=1):
    day = (now - dt.timedelta(days=days)).date().isoformat()
    return {"id": key, "title": title, "title_source": "jira", "jira": {"status": "In Development"}, "first": day, "last": day,
            "timeline": {day: {"minutes": minutes}} if minutes else {},
            "ownership": {"state": "you", "account": account, "checked_at": stamp(now, hours=26), "history": []}}


def runtime(user, version=None, build=None):
    """An installed copy with only the files the comparison by metadata looks at."""
    from chitragupta import __version__, common, runtime as rt
    version = version or __version__
    root = os.path.join(user, "runtime")
    put(os.path.join(root, "run.py"), "# launcher\n")
    put(os.path.join(root, version, "chitragupta", "__init__.py"), '__version__ = "%s"\n' % version)
    if build:
        put(os.path.join(root, version, "in-use"), "")
        put(os.path.join(root, version, "build.json"), {"generation": "", "build_id": build, "components": {},
                                                                "source": rt._source_id(common.PACKAGE_DIR)})
    put(os.path.join(root, "current"), version + "\n")


def event(home, now, **ago):
    """One recorded hook event, `ago` before now."""
    t = now - dt.timedelta(**ago)
    p = os.path.join(home, ".worklog", "raw", t.date().isoformat(), "s1.jsonl")
    put(p, json.dumps({"ts": t.isoformat(timespec="seconds"), "ev": "prompt"}) + "\n")
    os.utime(p, (t.timestamp(), t.timestamp()))


def session(claude, now, **ago):
    t = (now - dt.timedelta(**ago)).timestamp()
    p = os.path.join(claude, "projects", "C--work-shop", "s1.jsonl")
    put(p, "{}\n")
    os.utime(p, (t, t))


def saved_list(cfg, now, keys=(KEY,), state="ok", **ago):
    """Home's saved list, checked `ago` before now under the accounts of cfg (assignment_sync's own binding)."""
    from chitragupta import assignment_sync, common
    binding, why = assignment_sync.scope(cfg)
    if binding is None:
        raise AssertionError(why)
    at = stamp(now, **ago)
    rec = {"v": 2, "binding": assignment_sync.signature(binding), "at": at, "partial": False,
           "rows": [{"key": k, "title": "Keep the filter after a page change", "status": "In Development", "seen_at": at} for k in keys],
           "attempt": {"at": at, "state": "ok", "failures": 0, "next_at": None}}
    if state == "failed":
        rec["attempt"] = {"at": stamp(now, minutes=4), "state": "failed", "failures": 3, "next_at": stamp(now, minutes=-56)}
    put(common.wl("cache", "jira-active.json"), rec)


def make(name, home, user, claude, now):
    """Build one state in empty folders. -> its config."""
    repo = os.path.join(user, "work", "shop api")
    os.makedirs(repo, exist_ok=True)
    put(os.path.join(claude, ".claude.json"), JIRA_JSON)
    health = {"last_tick": stamp(now, minutes=2), "last_tick_ok": stamp(now, minutes=2)}
    cfg = config(repo)
    if name == "empty":  # setup has just ended: nothing chosen, recorded or connected
        cfg = {"ticket_prefixes": [], "watched_repos": [], "jira_worklog": {"attribution": {"pr_policy": "authored_same_workday"}}}
        health = {}
    elif name == "local":  # no Jira, no planning, no pane: work you recorded here
        cfg = config(repo, jira=False)
        cfg["mcp"]["jira"].pop("account_id")
    elif name == "stopped":  # the hooks have been silent while Claude Code was used
        cfg = config(repo, jira=False)
    write_config(home, cfg)
    put(os.path.join(home, ".worklog", "health.json"), health)
    runtime(user, version="0.0.1" if name == "older" else None, build="0" * 64 if name == "mismatch" else None)
    if name == "empty":
        return cfg
    tk = os.path.join(home, "data", "tickets", KEY + ".json")
    if name == "local":
        rec = ticket(KEY, now)
        rec.pop("ownership")
        put(tk, rec)
    elif name == "unplanned":  # listed by Jira, no record of it here
        pass
    else:
        put(tk, ticket(KEY, now))
    if name == "stopped":
        event(home, now, hours=50)
        session(claude, now, hours=1)
        return cfg
    event(home, now, minutes=9)
    if cfg["mcp"]["jira"]["enabled"]:
        if name in ("offline", "mismatch", "older"):
            saved_list(cfg, now, state="failed", hours=26)
        else:
            saved_list(cfg, now, hours=1)
    return cfg


STATES = ("empty", "local", "offline", "fresh", "unplanned", "stopped", "mismatch", "older")
SERVED_BUILD = "1" * 16  # what a dashboard started from this checkout says about itself in these tests


def tree(*roots):
    out = {}
    for root in roots:
        for dp, dirs, files in os.walk(root):
            for n in dirs + files:
                p = os.path.join(dp, n)
                st = os.stat(p)
                out[p] = (st.st_mtime_ns, st.st_size) if n in files else "folder"
    return out


class Home(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        from chitragupta import common, mcpjobs, plugin, readiness
        self.r = readiness
        mcpjobs.claude_json = lambda: common.read_json(plugin.claude_json_path(), {})  # restored by Isolated
        readiness._SESSIONS["root"] = None
        self.now = common.now()

    def state(self, name):
        for d in (self.home, self.user_dir):
            for n in os.listdir(d):
                p = os.path.join(d, n)
                rmtree(p) if os.path.isdir(p) else os.remove(p)
        self.r._SESSIONS["root"] = None
        self.cfg = make(name, self.home, self.user_dir, self.claude_dir, self.now)
        return self.read()

    def read(self, later=0, **kw):
        return self.r.read(now=self.now + dt.timedelta(minutes=later), build=SERVED_BUILD, **kw)

    def cap(self, r, cid):
        return next(c for c in r["capabilities"] if c["id"] == cid)

    @contextlib.contextmanager
    def tripwires(self):
        """Any process, provider, job, file change or installation fails the test."""
        from chitragupta import assignment_sync, common, configstore, install, mcpjobs, runtime as rt, scheduler, setup
        from chitragupta.safety import commands, net, paths
        hit = []

        def trap(name):
            def f(*a, **k):
                hit.append(name)
                raise AssertionError("readiness reached " + name)
            return f
        targets = [(subprocess, "Popen"), (commands, "run"), (commands, "spawn"), (mcpjobs, "run"), (setup, "_run"),
                   (assignment_sync, "check"), (assignment_sync, "imports"), (assignment_sync, "queue"), (scheduler, "register"),
                   (scheduler, "status"), (install, "_run"), (rt, "install"), (configstore, "write"), (configstore, "update"),
                   (common, "write_text"), (common, "log")]
        targets += [(paths, n) for n in ("write_text", "write_bytes", "append_text", "replace", "copy", "delete", "rmtree", "makedirs")]
        targets += [(net, n) for n in ("github_status", "local_get", "gemini_decisions")]
        with contextlib.ExitStack() as st:
            for obj, name in targets:
                st.enter_context(mock.patch.object(obj, name, trap(name)))
            yield hit


# =============================================================================== the guards of this module

class Guards(SetupCase):
    def test_the_real_folders_and_the_scheduled_task_are_out_of_reach(self):
        from chitragupta import common, install, plugin
        self.assertEqual(os.environ.get("CHITRAGUPTA_NO_TASK"), "1")
        self.assertIsNotNone(install.RUNNER, "schtasks is faked")
        box, real = os.path.realpath(tempfile.gettempdir()), os.path.expanduser("~")
        for p in (common.home(), common.user_dir(), plugin.claude_dir(), install.startup_dir()):
            self.assertTrue(common.path_within(os.path.realpath(p), box), p)
        for p in (os.path.join(real, ".claude"), os.path.join(real, ".chitragupta")):
            self.assertFalse(common.path_within(common.user_dir(), p))
            self.assertFalse(common.path_within(plugin.claude_dir(), p))


# =============================================================================== AC01: an empty profile, a read that only reads

class EmptyProfile(Home):
    def test_the_next_step_is_the_first_session_and_no_ticket_is_made_up(self):
        r = self.state("empty")
        self.assertEqual(r["next"]["code"], "first_capture")
        self.assertEqual(len(r["next"]["guide"]), 3)
        self.assertIsNone(r["task"])
        self.assertEqual((r["ready"], r["summary"]), (True, "Ready. Nothing is recorded yet."))
        self.assertFalse(TICKET.findall(json.dumps(r).replace("UTF-8", "")), "a ticket was made up")
        self.assertIn("The next background run turns recorded sessions into notes", r["after"])
        self.assertEqual({c["id"]: c["state"] for c in r["capabilities"]},
                         {"setup": "available", "read": "available", "capture": "unknown", "background": "unknown",
                          "runtime": "available", "repos": "disabled", "identity": "disabled", "jira": "disabled",
                          "planning": "disabled", "posting": "disabled", "pane": "unknown"})

    def test_one_step_at_a_time_after_the_first_session(self):
        self.state("empty")
        event(self.home, self.now, minutes=1)
        self.assertEqual((self.read()["next"]["label"], self.read()["next"]["run"]), ("Choose repositories", "/cg:setup"))
        write_config(self.home, dict(self.cfg, watched_repos=[self.user_dir]))
        self.assertEqual(self.read()["next"]["code"], "processing")
        put(os.path.join(self.home, ".worklog", "health.json"), {"last_tick_ok": stamp(self.now, minutes=1)})
        self.assertEqual(self.read()["next"]["href"], "#/profile?section=identity")
        write_config(self.home, dict(self.cfg, watched_repos=[self.user_dir], git_author_emails=["dev@acme.test"]))
        r = self.read()
        self.assertEqual((r["next"]["code"], r["next"]["href"], r["task"]), ("review", "#/worklog", None))

    def test_not_set_up_and_unreadable_settings(self):
        rmtree(os.path.join(self.home, ".worklog"))
        r = self.read()
        self.assertEqual((r["ready"], r["next"]["run"], r["next"]["title"]), (False, "/cg:setup", "Set up Chitragupta"))
        self.assertEqual(r["after"], "")
        put(os.path.join(self.home, ".worklog", "config.json"), "{not json")
        r = self.read()
        self.assertEqual((r["ready"], self.cap(r, "read")["code"], r["next"]["run"]), (False, "config_unreadable", "/cg:doctor"))


class OnlyReads(Home):
    def test_every_state_is_read_without_a_process_a_provider_or_a_write(self):
        from chitragupta.dashboard import api
        for name in STATES:
            with self.subTest(name):
                self.state(name)
                before = tree(self.home, self.user_dir)
                with self.tripwires() as hit:
                    r = self.read()
                    self.r.text(r)
                    api._readiness(self.cfg, self.now, {}, {"build_id": SERVED_BUILD})
                self.assertEqual(hit, [])
                self.assertEqual(tree(self.home, self.user_dir), before)

    def test_the_tripwires_work(self):
        from chitragupta import common, setup
        with self.tripwires() as hit:
            for f in (lambda: common.write_json(common.wl("x.json"), {}), lambda: setup._run(["git"], "git-probe")):
                self.assertRaises(AssertionError, f)
        self.assertEqual(hit, ["write_text", "_run"])

    def test_the_page_and_the_command_line_read_the_same_home_unchanged(self):
        from chitragupta import common, setup
        from chitragupta.dashboard import server
        self.state("offline")
        srv, _ = server.start_in_thread(0)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def get(path):
            c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=60)
            try:
                c.request("GET", path)
                a = c.getresponse()
                return a.status, json.loads(a.read())
            finally:
                c.close()
        get("/api/status")
        before = tree(self.home)
        with mock.patch.object(subprocess, "Popen", side_effect=AssertionError("a process was started")):
            for _ in range(10):
                code, page = get("/api/status")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = setup.main(["ready", "--json"])
        self.assertEqual((code, rc), (200, 0))
        self.assertEqual(tree(self.home), before)
        self.assertEqual(self.forbidden, [])
        cli = json.loads(out.getvalue())
        for r in (cli, page["readiness"]):
            r.pop("checked_at")
            r["export"] = re.sub(r"made \S+", "", r["export"])
        self.assertEqual(page["readiness"], cli)

    def test_doctor_and_setup_check_end_with_the_same_reasons(self):
        from chitragupta import doctor, setup
        self.state("offline")
        want = self.r.text(self.read()).splitlines()
        with mock.patch.object(doctor, "run", return_value=[]), io.StringIO() as out, contextlib.redirect_stdout(out):
            doctor.main(["--fast"])
            got = out.getvalue()
        self.assertIn(want[1], got)
        self.assertIn(want[2], got)
        with mock.patch.object(setup, "environment", return_value=[]), mock.patch.object(setup, "installed", return_value={}), \
                mock.patch.object(setup, "detect", return_value={"repos": [], "prefixes": [], "bruno": []}):
            c = setup.check(probe_mcp=False)
        self.assertEqual((c["ready"]["next"], c["last_setup"]["state"]), (self.read()["next"], None))


# =============================================================================== AC02: the saved task

class SavedTask(Home):
    def test_offline_the_task_its_age_and_the_way_to_it(self):
        r = self.state("offline")
        t = r["task"]
        self.assertEqual((t["key"], t["status"], t["source"]), (KEY, "In Development", "jira"))
        self.assertEqual(t["at"], stamp(self.now, hours=26))
        self.assertIn("In Development in Jira, as read 26 hours ago (", t["text"])
        self.assertIn("can't be reached now", t["note"])
        self.assertEqual((r["next"]["code"], r["next"]["href"]), ("task", "#/tickets/%s?tab=plan" % KEY))
        jira = self.cap(r, "jira")
        self.assertEqual((jira["state"], jira["code"], jira["at"]), ("blocked", "jira_failing", t["at"]))
        self.assertTrue(r["ready"], "a missing connection is no local fault")
        self.assertEqual(r["summary"], "You can work now.")
        self.assertIn("26 hours ago", self.read()["task"]["text"])
        self.assertIn("27 hours ago", self.read(later=60)["task"]["text"], "the age is the real one, not a saved text")

    def test_the_link_is_the_ticket_page_the_dashboard_serves(self):
        from chitragupta.dashboard import api
        self.state("offline")
        self.assertEqual(api.ticket(KEY)["key"], KEY)

    def test_a_changed_account_removes_the_old_task_at_once(self):
        for name in ("offline", "fresh", "unplanned"):
            for account in (OTHER, ""):
                with self.subTest(name, account=account):
                    self.assertIn(KEY, json.dumps(self.state(name)))
                    write_config(self.home, config(self.cfg["watched_repos"][0], account=account))
                    r = self.read()
                    self.assertIsNone(r["task"])
                    self.assertNotIn(KEY, json.dumps(r))
                    self.assertNotIn("Keep the filter", json.dumps(r))
                    jira = self.cap(r, "jira")
                    self.assertEqual(jira["code"], "jira_unproven" if account else "jira_account")

    def test_an_answer_that_is_a_day_old_proves_no_connection(self):
        self.state("fresh")
        self.assertEqual(self.cap(self.read(), "jira")["code"], "jira_read")
        self.assertEqual(self.cap(self.read(later=24 * 60), "jira")["state"], "unknown")

    def test_a_saved_sign_in_alone_is_not_a_connection(self):
        self.state("fresh")
        os.remove(os.path.join(self.home, ".worklog", "cache", "jira-active.json"))
        r = self.read()
        self.assertEqual((self.cap(r, "jira")["state"], self.cap(r, "jira")["code"]), ("unknown", "jira_unproven"))

    def test_without_any_optional_part(self):
        r = self.state("local")
        self.assertEqual({c["id"]: c["state"] for c in r["capabilities"] if c["id"] in ("jira", "planning", "posting", "pane")},
                         {"jira": "disabled", "planning": "disabled", "posting": "disabled", "pane": "unknown"})
        self.assertTrue(r["ready"])
        self.assertEqual((r["next"]["code"], r["task"]["source"], r["task"]["key"]), ("task", "local", KEY))
        self.assertEqual(self.cap(r, "pane")["repair"]["href"], "#/companion")
        self.assertFalse([c for c in r["capabilities"] if c["state"] == "blocked"])

    def test_a_listed_ticket_that_is_not_in_the_planner(self):
        r = self.state("unplanned")
        self.assertEqual((r["task"]["href"], r["task"]["label"]), ("#/today", "Open Today"))
        self.assertIn("with Add to planner", r["task"]["note"])

    def test_the_ticket_worked_on_last_comes_first_and_finished_ones_are_left_out(self):
        self.state("local")
        d = os.path.join(self.home, "data", "tickets")
        for key, days, status in (("ABC-1002", 0, "In Development"), ("ABC-1003", 0, "Done")):
            rec = ticket(key, self.now, days=days)
            rec.pop("ownership")
            rec["jira"]["status"] = status
            put(os.path.join(d, key + ".json"), rec)
        t = self.read()["task"]
        self.assertEqual((t["key"], t["more"]), ("ABC-1002", 1))

    def test_someone_elses_ticket_is_never_offered(self):
        self.state("local")
        rec = ticket(KEY, self.now)
        rec["ownership"]["state"] = "other"
        put(os.path.join(self.home, "data", "tickets", KEY + ".json"), rec)
        write_config(self.home, config(self.user_dir, jira=False))
        self.assertIsNone(self.read()["task"])


# =============================================================================== capability states and separate repairs

class Repairs(Home):
    def test_a_stopped_hook_and_a_mismatched_copy_have_their_own_repair(self):
        r = self.state("stopped")
        hook = self.cap(r, "capture")
        self.assertEqual((hook["code"], hook["repair"]["run"]), ("capture_stopped", "/plugin"))
        self.assertEqual((r["next"]["code"], r["next"]["run"], r["ready"]), ("repair", "/plugin", False))
        self.assertEqual(self.cap(r, "read")["state"], "available", "reading has its own status")
        self.assertIn("1 hour ago", hook["reason"])
        self.assertEqual(r["after"], "", "nothing new is recorded, so nothing new appears")
        self.assertEqual(self.cap(r, "runtime")["state"], "available")
        self.assertEqual(r["task"]["key"], KEY, "the saved task can still be reached")
        for name, code in (("mismatch", "runtime_mismatch"), ("older", "runtime_older")):
            r = self.state(name)
            copy = self.cap(r, "runtime")
            self.assertEqual((copy["state"], copy["repair"]["run"]), ("blocked", "/cg:setup"))
            self.assertEqual(copy["code"], code)
            self.assertEqual(self.cap(r, "capture")["state"], "available")
            self.assertEqual((r["ready"], r["next"]["code"]), (True, "task"), "it doesn't stand in the way of work")

    def test_every_blocker_says_what_it_means_and_what_to_do(self):
        for code, (state, effect, repair) in self.r.CODES.items():
            self.assertIn(state, self.r.STATES)
            if state in ("blocked", "disabled"):
                self.assertTrue(effect, code)
            if state == "blocked":
                self.assertTrue(repair and (repair["run"] or repair["href"]), code)

    def test_background_runs(self):
        def code(later=0):
            return self.cap(self.read(later), "background")["code"]
        self.state("local")
        self.assertEqual(code(), "tick_ok")
        self.assertEqual(code(later=120), "tick_late")
        health = os.path.join(self.home, ".worklog", "health.json")
        put(health, {"last_tick_ok": stamp(self.now, hours=3), "last_tick": stamp(self.now, minutes=1), "last_error": "secret"})
        r = self.read()
        self.assertEqual((code(), self.cap(r, "background")["repair"]["run"]), ("tick_failing", "/cg:doctor"))
        self.assertNotIn("secret", json.dumps(r))
        put(health, {})
        self.assertEqual((code(), code(later=30)), ("tick_waiting", "tick_never"))
        put(self.r.setup_path(), {"v": 1, "state": "done", "at": stamp(self.now, hours=1), "task": "declined"})
        off = self.cap(self.read(later=30), "background")
        self.assertEqual((off["state"], off["code"]), ("disabled", "tick_declined"))

    def test_recording(self):
        def code():
            self.r._SESSIONS["root"] = None
            return self.cap(self.read(later=60), "capture")["code"]
        self.state("empty")
        self.assertEqual(code(), "capture_waiting")
        session(self.claude_dir, self.now, minutes=1)  # the session setup ran in
        self.assertEqual(code(), "capture_waiting")
        session(self.claude_dir, self.now, minutes=-50)
        self.assertEqual(code(), "capture_stopped")
        event(self.home, self.now, hours=30)
        session(self.claude_dir, self.now, hours=31)
        self.assertEqual(code(), "capture_idle")
        put(os.path.join(self.home, ".worklog", "PAUSED"), "")
        r = self.read()
        self.assertEqual((self.cap(r, "capture")["state"], r["next"]["run"]), ("disabled", "/cg:pause resume"))

    def test_the_switches(self):
        def codes(**mcp):
            cfg = json.loads(json.dumps(self.cfg))
            cfg["mcp"]["jira"].update(mcp.pop("jira", {}))
            cfg.update(mcp)
            write_config(self.home, cfg)
            r = self.read()
            return tuple(self.cap(r, c)["code"] for c in ("jira", "planning", "posting"))
        self.state("fresh")
        self.assertEqual(codes(), ("jira_read", "planning_off", "posting_off"))
        self.assertEqual(codes(jira={"worklog_post": True}, budget={"companion_call_usd": 0.5, "model_daily_usd": 5}),
                         ("jira_read", "planning_on", "posting_on"))
        self.assertEqual(codes(budget={"companion_call_usd": 9, "model_daily_usd": 1})[1], "planning_cap")
        self.assertEqual(codes(jira={"worklog_post": True, "enabled": False})[2], "posting_blocked")
        self.state("offline")
        self.assertEqual(codes(jira={"worklog_post": True})[2], "posting_unproven")

    def test_a_damaged_record_is_one_unknown_row(self):
        self.state("fresh")
        write_config(self.home, dict(self.cfg, watched_repos=7))
        put(os.path.join(self.home, ".worklog", "health.json"), "[]")
        put(self.r.setup_path(), "[1]")
        r = self.read()
        self.assertEqual((self.cap(r, "repos")["code"], self.cap(r, "read")["state"]), ("unreadable", "available"))

    def test_the_pull_request_rule_is_shown_and_left_alone(self):
        for name, value in (("empty", "authored_same_workday"), ("fresh", "completed_only")):
            self.state(name)
            path = os.path.join(self.home, ".worklog", "config.json")
            before = rd(path)
            r = self.read()
            self.assertEqual(r["pr_rule"]["value"], value)
            self.assertIn(value, self.r.text(r))
            self.assertEqual(rd(path), before)


# =============================================================================== AC03: setup stopped, run again, run twice

class SetupAgain(SetupCase):
    KEPT = {("data", "jira", "worklog-posted.json"): {"v": 1, "entries": {"a": {"id": "10001"}}},
            ("data", "jira", "worklog-drafts", "2026-11-04.json"): {"hash": "abc", "entries": []},
            ("data", "workflows", "w_1", "head.json"): {"digest": "d", "revision": 4},
            (".worklog", "raw", "2026-11-04", "s1.jsonl"): "{}\n"}

    def setUp(self):
        super().setUp()
        from chitragupta import readiness
        self.r = readiness
        readiness._SESSIONS["root"] = None

    def created(self):
        return [c for c in self.task_calls if c[1] == "/create"]

    def kept(self):
        return {k: rd(os.path.join(self.home, *k)) for k in self.KEPT}

    def cfg(self):
        return json.loads(rd(os.path.join(self.home, ".worklog", "config.json")))

    def existing(self):
        """A profile in use, before pr_policy existed, with an approval, a receipt and a plan."""
        for k, v in self.KEPT.items():
            put(os.path.join(self.home, *k), v)
        put(os.path.join(self.home, "data", "tickets", KEY + ".json"), {"id": KEY})
        write_config(self.home, {"ticket_prefixes": ["XYZ"], "mine": {"a": 1}, "mcp": {"jira": {"enabled": False, "worklog_post": True}},
                                 "budget": {"companion_call_usd": 0.5}})
        return self.kept()

    def code(self, cid="setup"):
        return next(c["code"] for c in self.r.read()["capabilities"] if c["id"] == cid)

    def test_a_second_pass_keeps_choices_approvals_receipts_and_one_task(self):
        before = self.existing()
        first = self.apply(run_doctor=False)
        self.assertTrue(first["ok"], first["steps"])
        one = self.cfg()
        for _ in range(2):
            self.assertTrue(self.apply(run_doctor=False)["ok"])
        self.assertEqual(self.cfg(), one)
        self.assertEqual((one["mine"], one["mcp"]["jira"]["worklog_post"], one["budget"]["companion_call_usd"]), ({"a": 1}, True, 0.5))
        self.assertEqual(one["jira_worklog"]["attribution"]["pr_policy"], "completed_only")
        self.assertEqual(self.kept(), before)
        self.assertEqual(json.loads(rd(os.path.join(self.home, "data", "tickets", KEY + ".json")))["id"], KEY)
        self.assertEqual({c[c.index("/tn") + 1] for c in self.created()}, {"Chitragupta"}, "one job, replaced and never added")
        self.assertTrue(all("/f" in c for c in self.created()))
        self.assertEqual((self.code(), self.r.setup_state()["task"]), ("setup_done", "registered"))

    def test_a_declined_task_stays_declined_until_you_ask_for_it(self):
        from chitragupta import doctor
        self.assertTrue(self.apply(task=False, run_doctor=False)["ok"])
        res = self.apply(run_doctor=False)
        self.assertEqual(self.created(), [])
        self.assertIn("as you chose earlier", next(s["detail"] for s in res["steps"] if s["step"] == "task"))
        row = next(r for r in doctor.run(mcp={}) if r["name"] == "task")
        self.assertTrue(row["ok"], "a declined task is no fault")
        self.assertEqual(self.code("background"), "tick_declined")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.setup_mod.main(["apply", "--home", self.home, "--task", "--json"]), 0)
        self.assertEqual((len(self.created()), self.r.setup_state()["task"]), (1, "registered"))

    def test_cancelled_before_it_starts_nothing_is_written(self):
        before = tree(self.home, self.user_dir)
        self.setup_mod.check(probe_mcp=False)
        self.assertEqual(tree(self.home, self.user_dir), before)
        self.assertEqual(self.created(), [])

    def test_stopped_in_the_middle_says_so_and_the_next_run_finishes(self):
        from chitragupta import runtime as rt
        before = self.existing()
        self.apply(task=False, run_doctor=False)
        with mock.patch.object(rt, "install", side_effect=KeyboardInterrupt):
            self.assertRaises(KeyboardInterrupt, self.apply, run_doctor=False)
        self.assertEqual((self.r.setup_state()["state"], self.r.setup_state()["task"]), ("stopped", "declined"))
        r = self.r.read()
        self.assertEqual((r["next"]["run"], r["ready"], self.code()), ("/cg:setup", False, "setup_unfinished"))
        self.assertTrue(self.apply(run_doctor=False)["ok"])
        self.assertEqual((self.code(), self.created(), self.kept()), ("setup_done", [], before))

    def test_a_killed_setup_is_shown_as_running_and_then_as_unfinished(self):
        from chitragupta import common
        self.apply(task=False, run_doctor=False)
        for minutes, code in ((1, "setup_running"), (11, "setup_unfinished")):
            rec = dict(self.r.setup_state(), state="running", at=stamp(common.now(), minutes=minutes))
            put(self.r.setup_path(), rec)
            self.assertEqual(self.code(), code)

    def test_a_failed_part_is_named(self):
        put(os.path.join(self.claude_dir, "skills", "chitragupta", "SKILL.md"), "---\nname: something-else\n---\n")
        self.assertFalse(self.apply(task=False, run_doctor=False)["ok"])
        cap = self.r.read()["capabilities"][0]
        self.assertEqual(cap["code"], "setup_failed")
        self.assertIn("this part: skill.", cap["reason"])

    def test_a_folder_name_with_spaces(self):
        self.home = os.environ["CHITRAGUPTA_HOME"] = os.path.join(self.home, "my work log")
        res = self.apply(task=False)
        self.assertTrue(res["ok"], res["steps"])
        self.assertEqual(rd(os.path.join(self.user_dir, "home")).strip(), self.home)
        self.assertEqual((res["ready"]["ready"], self.code("runtime")), (True, "runtime_ok"))

    def test_an_older_installed_copy_is_repaired_by_setup_and_the_hook_is_not_blamed(self):
        self.apply(task=False, run_doctor=False)
        put(os.path.join(self.user_dir, "runtime", "current"), "0.0.1\n")
        put(os.path.join(self.user_dir, "runtime", "0.0.1", "chitragupta", "__init__.py"), '__version__ = "0.0.1"\n')
        self.assertEqual((self.code("runtime"), self.code("capture")), ("runtime_older", "capture_waiting"))
        self.apply(run_doctor=False)
        self.assertEqual(self.code("runtime"), "runtime_ok")

    def test_the_build_the_dashboard_reports_shows_a_same_version_mismatch(self):
        self.apply(task=False, run_doctor=False)
        build = self.setup_mod._build()
        runtime_of = lambda b: next(c["code"] for c in self.r.read(build=b)["capabilities"] if c["id"] == "runtime")
        self.assertEqual((runtime_of(build), runtime_of("f" * 16)), ("runtime_ok", "runtime_mismatch"))


# =============================================================================== AC04: the diagnostic text

class Export(Home):
    LINE = re.compile(r"(chitragupta-diagnostic 1|made TS|package V|installed (V|-) build ([0-9a-f]{16}|-)|"
                      r"python \d\.\d+ system (windows|macos|linux)|"
                      r"(setup|read|capture|background|runtime|repos|identity|jira|planning|posting|pane) "
                      r"(available|unknown|disabled|blocked) [a-z_]+ (TS|-)|task (jira|local|none)|next [a-z_]+|"
                      r"pr_rule (authored_same_workday|completed_only|blocked))"
                      .replace("TS", r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ").replace("V", r"\d+(\.\d+)+"))
    PRIVATE = ["Dana Example", "dana@acme.test", "ABC-1001", "ABC-9999", "tok_1234567890abcdef", "C:/work/secret-shop",
               "secret-shop", "acme.test", "jira-account-0001", "feature/hidden-branch", "Hidden title", "mcp-hidden"]

    def seeded(self, name):
        """Private values in every file and field the projection reads, also where a time or a version belongs."""
        self.state(name)
        cfg = self.cfg
        cfg.update(watched_repos=["C:/work/secret-shop"], git_author_emails=["dana@acme.test"], github_remote="https://acme.test/secret-shop",
                   api_key=self.PRIVATE[4], profile={"display_name": "Dana Example", "email": "dana@acme.test",
                                                            "include_tickets": {"ABC-9999": "Hidden title"}})
        cfg["mcp"]["jira"].update(server="mcp-hidden", worklog_post=True)
        write_config(self.home, cfg)
        put(os.path.join(self.home, ".worklog", "health.json"), {
            "last_tick_ok": "C:/work/secret-shop", "last_tick": "dana@acme.test", "last_hook_event": "ABC-9999",
            "last_error": "tok_1234567890abcdef feature/hidden-branch", "mcp": {"jobs": {"mcp-hidden": {"at": "Dana Example"}}}})
        rec = ticket(KEY, self.now, title="Hidden title for dana@acme.test")
        rec["branches"] = ["feature/hidden-branch"]
        put(os.path.join(self.home, "data", "tickets", KEY + ".json"), rec)
        put(self.r.setup_path(), {"v": 1, "state": "failed", "at": "dana@acme.test", "version": "Dana Example", "task": "C:/work/secret-shop",
                                  "failed": ["C:/work/secret-shop", "skill"]})
        put(os.path.join(self.user_dir, "runtime", "current"), "C:/work/secret-shop\n")

    def test_only_allowlisted_lines_and_no_private_value(self):
        for name in STATES:
            for seed in (False, True):
                with self.subTest(name, seeded=seed):
                    self.seeded(name) if seed and name != "empty" else self.state(name)
                    text = self.read()["export"]
                    for line in text.splitlines():
                        self.assertTrue(self.LINE.fullmatch(line), line)
                    self.assertEqual(len(text.splitlines()), 5 + 11 + 3)
                    for value in self.PRIVATE + [self.home, self.user_dir, os.path.basename(self.home)]:
                        self.assertNotIn(value.lower(), text.lower())

    def test_the_answer_for_the_page_masks_your_identity(self):
        from chitragupta.dashboard import api
        self.state("local")
        self.cfg["git_author_emails"] = ["dana@acme.test"]
        write_config(self.home, self.cfg)
        rec = ticket(KEY, self.now, title="Mail from dana@acme.test")
        rec.pop("ownership")
        put(os.path.join(self.home, "data", "tickets", KEY + ".json"), rec)
        r = api._readiness(self.cfg, self.now, {}, None)
        self.assertEqual(r["task"]["key"], KEY)
        self.assertNotIn("dana@acme.test", json.dumps(r))

    def test_the_command_prints_the_same_text(self):
        from chitragupta import setup
        self.state("offline")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            setup.main(["ready", "--export"])
        for line in out.getvalue().splitlines():
            self.assertTrue(self.LINE.fullmatch(line), line)


# =============================================================================== AC05: the cost of the answer

class Cost(Home):
    def test_a_warm_answer_opens_few_files(self):
        """The dashboard asks with every status answer, so the work may not grow with the home: at most LOCAL_LOOK ticket
        records are read, whatever their number."""
        self.state("local")
        rec = ticket(KEY, self.now)
        rec.pop("ownership")
        for i in range(300):
            put(os.path.join(self.home, "data", "tickets", "ABC-%d.json" % (2000 + i)), dict(rec, id="ABC-%d" % (2000 + i)))
        seen = []

        def reader(path, default=None):
            from chitragupta import common
            seen.append(path)
            return common.read_json(path, default)
        self.read(reader=reader)
        self.assertLessEqual(len([p for p in seen if os.sep + "tickets" + os.sep in p]), self.r.LOCAL_LOOK)


# =============================================================================== the states for a browser

def _isolate():
    """The same sandbox for `--serve` and `--states`: temp folders only, no scheduled task."""
    for k in [k for k in os.environ if k.startswith(("CHITRAGUPTA_", "WORKLOG_"))]:
        del os.environ[k]
    home, user = tempfile.mkdtemp(prefix="cg-first-home-"), tempfile.mkdtemp(prefix="cg-first-user-")
    claude = os.path.join(user, "claude")
    os.environ.update(CHITRAGUPTA_HOME=home, CHITRAGUPTA_USER_DIR=user, CHITRAGUPTA_CLAUDE_DIR=claude, CHITRAGUPTA_NO_TASK="1",
                      CHITRAGUPTA_NO_MAINTENANCE="1", CHITRAGUPTA_DASHBOARD="0", CHITRAGUPTA_STARTUP_DIR=os.path.join(user, "startup"))
    return home, user, claude


def serve(name):
    from chitragupta import common, mcpjobs
    from chitragupta.dashboard import server
    from chitragupta.safety import commands
    home, user, claude = _isolate()
    started = []

    def refused(*a, **k):
        started.append(1)
        return 1, "", "not run in this fixture"
    commands.run = refused
    mcpjobs.run = lambda job, *a, **k: started.append(job) or (_ for _ in ()).throw(mcpjobs.JobError("not run", skip=True))
    try:
        cfg = make(name, home, user, claude, common.now())
        srv, _ = server.start_in_thread(0)
        before = tree(home)
        print(json.dumps({"base": "http://127.0.0.1:%d/" % srv.port, "key": KEY}), flush=True)
        for line in sys.stdin:
            word = line.strip()
            if word == "account":
                write_config(home, config((cfg.get("watched_repos") or [None])[0], account=OTHER))
                before = tree(home)
            elif word == "home":  # processes and jobs started, files changed since the last question
                now = tree(home)
                print(json.dumps({"started": len(started), "changed": sorted(os.path.relpath(p, home) for p in set(before) | set(now)
                                                                               if before.get(p) != now.get(p))}), flush=True)
                continue
            elif word == "stop":
                break
            print("{}", flush=True)
        srv.shutdown()
        srv.server_close()
    finally:
        rmtree(home)
        rmtree(user)


def states():
    from chitragupta import common, readiness
    out = {}
    for name in STATES:
        home, user, claude = _isolate()
        try:
            readiness._SESSIONS["root"] = None
            now = common.now()
            make(name, home, user, claude, now)
            out[name] = readiness.read(now=now, build=SERVED_BUILD)
        finally:
            rmtree(home)
            rmtree(user)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    if "--serve" in sys.argv:
        serve(sys.argv[sys.argv.index("--serve") + 1])
    elif "--states" in sys.argv:
        states()
    else:
        unittest.main()
