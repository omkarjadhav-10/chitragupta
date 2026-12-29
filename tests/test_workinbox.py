"""Explicit call/message tasks, independent of captured minutes and Jira. Synthetic homes only."""
import datetime as dt
import json
import os
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from chitragupta import common, configstore, jirapost, workinbox
from chitragupta.dashboard import actions, api, server
from tests import test_dashboard as td, test_dashboard_progress as progress
from tests.test_cli import run_cli


def add(**changes):
    return dict({"id": "a" * 32, "op": "add", "title": "Review a refund", "source": "call"}, **changes)


def update(item, op, **changes):
    return dict(id=item["id"], revision=item["revision"], op=op, **changes)


class Tasks(td.Base):
    def test_manual_work_on_an_empty_day_never_creates_a_ticket_or_books_minutes(self):
        day = "2026-02-13"
        before = td.snapshot(self.home)
        self.assertEqual(workinbox.view(day)["items"], [])
        self.assertEqual(before, td.snapshot(self.home))
        cursor = api.changes(max_age=0)
        task = workinbox.change(add(day=day, requester="Support", notes="Review ABC-1001\nresend: 2026-02-13",
                                    spent_minutes=45))
        self.assertNotEqual(cursor, api.changes(max_age=0))
        self.assertEqual(task["day"], day)
        self.assertEqual(workinbox.view(day)["items"], [task])
        self.assertEqual(workinbox.view(self.days["day"])["items"], [])
        self.assertEqual(api.home()["inbox_open"], 1)
        self.assertNotIn(task["title"], json.dumps(api.home()))
        view = api.day(day)
        self.assertEqual((view["total_minutes"], view["unassigned_minutes"], view["tickets"]), (0, 0, []))
        self.assertFalse(view["worklog_preview"].get("entries"))
        self.assertFalse(jirapost.build(day, common.load_config())["entries"])
        self.assertFalse(os.path.exists(common.hp("inbox.md")))

    def test_retry_edit_complete_reopen_delete_and_stale_tab(self):
        task = workinbox.change(add())
        self.assertEqual(workinbox.change(add()), task)
        self.assertEqual(len(workinbox.view()["items"]), 1)
        with self.assertRaises(workinbox.Conflict):
            workinbox.change(add(title="Different request"))
        edited = workinbox.change(update(task, "edit", source="message", title=" Check totals ", notes="Use the export"))
        self.assertEqual((edited["title"], edited["revision"], edited["created_at"]), ("Check totals", 2, task["created_at"]))
        self.assertEqual(actions.inbox_task(update(task, "delete"))[0], 409)
        done = workinbox.change(update(edited, "done"))
        self.assertTrue(done["done_at"])
        self.assertFalse(workinbox.view()["items"])
        self.assertEqual(workinbox.view(state="done")["items"], [done])
        again = workinbox.change(update(done, "reopen"))
        self.assertEqual(workinbox.view()["items"], [again])
        workinbox.change(update(again, "delete"))
        self.assertEqual(workinbox.view()["open"], 0)
        self.assertNotIn(edited["title"], common.read_text(workinbox.path()))

    def test_read_filters_before_paging_and_writers_keep_each_others_tasks(self):
        n = workinbox.PAGE_SIZE + 2
        with ThreadPoolExecutor(max_workers=3) as pool:
            tasks = list(pool.map(lambda i: workinbox.capture("message", "Review %d" % i, self.days["yday"]), range(n)))
        workinbox.change(update(tasks[0], "done"))
        workinbox.capture("call", "New work", self.days["day"])
        first = workinbox.view(self.days["yday"])
        second = workinbox.view(self.days["yday"], offset=workinbox.PAGE_SIZE)
        self.assertEqual((first["open"], first["done"], len(second["items"])), (n - 1, 1, 1))
        self.assertEqual({i["id"] for i in first["items"] + second["items"]}, {t["id"] for t in tasks[1:]})
        workinbox.change(update(second["items"][0], "done"))
        self.assertEqual(workinbox.view(self.days["yday"], offset=workinbox.PAGE_SIZE)["offset"], 0)

    def test_cli_shares_the_dashboard_and_uses_the_configured_workday(self):
        common.write_json(common.wl("config.json"), dict(common.load_config(), day_starts_at="04:00"))
        early = common.now().replace(hour=2)
        with mock.patch.object(common, "now", return_value=early):
            rc, out, err = run_cli("log", "task:", "call", "Review", "shipping")
        self.assertEqual(rc, 0, err)
        self.assertIn("No time logged", out)
        row = workinbox.view()["items"][0]
        self.assertEqual((row["title"], row["day"]), ("Review shipping", self.days["yday"]))
        self.assertEqual(run_cli("log", "task:", self.days["day"], "message", "Check the export")[0], 0)
        self.assertEqual(workinbox.view(self.days["day"])["items"][0]["source"], "message")
        for args in [("message",), ("chat", "title"), ("call", "title\nleave: 2026-01-05"), ("2026-02-31", "call", "title")]:
            self.assertEqual(run_cli("log", "task:", *args)[0], 2)
        self.assertEqual(workinbox.view()["open"], 2)
        self.assertFalse(os.path.exists(common.hp("inbox.md")))

    def test_validation_rejects_unknown_fields_and_bad_input_without_writing(self):
        future = (common.now().date() + dt.timedelta(days=2)).isoformat()
        for change in [dict(source=[]), dict(source="unknown"), dict(day=future), dict(day="2025-02-29"),
                       dict(ticket="ABC-1001"), dict(op="post"), dict(id="../bad"), dict(title=" \u00a0 "),
                       dict(title="x" * 241), dict(title="x\ny"), dict(requester="x" * 101),
                       dict(notes="x" * 1001), dict(notes="a\x00b"), dict(notes={}), dict(spent_minutes=0),
                       dict(spent_minutes=True), dict(spent_minutes=1441), dict(spent_minutes=1.5)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                workinbox.change(add(**change))
        self.assertFalse(os.path.exists(workinbox.path()))

    def test_failed_read_never_replaces_the_inbox(self):
        for raw in ["{", "null", '{"schema": 2, "items": []}', '{"schema": 1, "items": [null]}']:
            common.write_text(workinbox.path(), raw)
            self.assertEqual(actions.inbox_task(add())[0], 503)
            self.assertEqual(common.read_text(workinbox.path()), raw)


class TaskHttp(td.Base):
    get = td.TestHttp.get
    token = progress.Writes.token
    write = progress.Writes.write

    def setUp(self):
        super().setUp()
        self.srv, _ = server.start_in_thread(0)
        self.port = self.srv.port
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def test_origin_token_privacy_and_read_only_paging(self):
        path = "/api/actions/inbox-task"
        token = self.token()
        marker = "dummy-sensitive-value"
        body = add(source="message", title="Investigate the export", requester="Support", notes="password=" + marker)
        self.assertEqual(self.write(path, body)[0], 403)
        self.assertEqual(self.write(path, body, token=token, origin="null")[0], 403)
        self.assertEqual(self.write(path, body, token=token, raw=b"x" * 8193)[0], 413)
        self.assertFalse(os.path.exists(workinbox.path()))
        self.assertEqual(self.write(path, body, token=token)[0], 200)
        self.assertNotIn(marker, common.read_text(workinbox.path()))
        history = common.read_text(configstore.history_path())
        self.assertIn("action:inbox-task", history)
        for part in [marker, body["title"], body["requester"]]:
            self.assertNotIn(part, history)
        before = td.snapshot(self.home)
        r, data = self.get("/api/work-inbox?state=open&offset=0")
        self.assertEqual(r.status, 200)
        row = json.loads(data)["items"][0]
        self.assertEqual(row["title"], body["title"])
        self.assertNotIn(marker, row["notes"])
        for params in ["state=invalid", "offset=-1", "offset=text", "day=2026-11-31"]:
            self.assertEqual(self.get("/api/work-inbox?" + params)[0].status, 400)
        self.assertEqual(before, td.snapshot(self.home))
