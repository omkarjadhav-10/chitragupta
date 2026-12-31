"""Single-entry dashboard review to the pinned Jira job, with synthetic data and no providers."""
import contextlib
import io
import threading
from unittest import mock

from tests import test_jira_worklog_post as fixtures, test_settings_writes, test_worklog_pipeline as pipeline
from chitragupta import common, configstore, extract, jirapost, mcpjobs, settings, setup
from chitragupta.dashboard import actions, server, writes  # noqa: F401 — register actions
from chitragupta.safety import approval

DAY = fixtures.DAY
TEXT = "Reviewed the upload fix in QA and wrote the analysis."


def call(name, **data):
    handler, _ = writes.route("POST", "/api/actions/worklog-" + name)
    return handler(data)


def prepare(row, day=DAY, **edit):
    return {"day": day, **{k: row[k] for k in ("entry", "revision", "start", "duration", "comment")}, **edit}


def submit(token):
    return call("post", confirmation=token)


class ReviewTests(fixtures.Base):
    def setUp(self):
        super().setUp()
        self.jira = pipeline.FakeJira()
        mcpjobs.run = self.jira
        configstore.update({jirapost.DASHBOARD_SETTING: True}, "setup")

    def draft_view(self):
        status, view = call("draft", day=DAY)
        self.assertEqual(status, 200, view)
        self.assertEqual(len(view["entries"]), 2)
        return view

    def review(self, **edit):
        data = prepare(self.draft_view()["entries"][0], **edit)
        status, view = call("prepare", **data)
        self.assertEqual(status, 200, view)
        return view["confirmation"]

    def test_only_the_one_edited_entry_and_receipt(self):
        before = common.read_json(common.hp("data", "timesheets", DAY + ".json"))
        token = self.review(start="01:05", duration="85m", comment="  " + TEXT + "  ")
        self.assertFalse(self.jira.jobs)
        self.assertEqual(call("post", confirmation=token, ticket="ABC-1002")[0], 400)
        self.assertEqual(submit("x" * 43)[0], 409)
        with mock.patch.object(jirapost, "post_one", wraps=jirapost.post_one) as add:
            status, result = submit(token)
            self.assertTrue(result["ok"], result)
            self.assertEqual((status, result["status"], result["worklog_id"]), (200, "posted", "70001"))
            self.assertEqual(add.call_count, 1)
        self.assertEqual(self.jira.reads, [["ABC-1001"]])
        self.assertEqual(self.jira.posts, [{"issue_key": "ABC-1001", "started": jirapost.started(DAY, "01:05"),
                                           "time_spent": "1h 25m", "comment": TEXT}])
        self.assertFalse(mcpjobs.asked())
        self.assertEqual(submit(token)[0], 409)
        first, other = self.draft_view()["entries"]
        self.assertEqual((first["state"], first["worklog_id"], other["state"]), ("posted", "70001", "draft"))
        self.assertEqual(call("prepare", **prepare(first))[0], 409)
        self.assertEqual(common.read_json(common.hp("data", "timesheets", DAY + ".json")), before)
        history = common.read_text(configstore.history_path())
        self.assertIn("action:worklog-post", history)
        self.assertNotIn(TEXT, history)
        self.assertNotIn(token, history)

    def test_setup_command_only_stays_command_only(self):
        for mode, cli, dashboard in (("on", True, False), ("dashboard", True, True), ("off", False, False)):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(setup.main(["jira-worklog-post", mode]), 0)
            self.assertEqual(jirapost.state(self.cfg()) == "on", cli)
            view = self.draft_view()
            self.assertEqual(view["enabled"], dashboard)
            status, saved = call("prepare", **prepare(view["entries"][0], comment=TEXT))
            self.assertEqual(status, 200, saved)
            self.assertEqual("confirmation" in saved, dashboard)
        keys = {jirapost.SETTING: True, jirapost.DASHBOARD_SETTING: True}
        self.assertEqual(set(settings.validate(keys)[1]), set(keys))
        self.assertFalse(self.jira.jobs)

    def test_off_after_review_or_during_preflight(self):
        for key in ("mcp.jira.enabled", jirapost.SETTING, jirapost.DASHBOARD_SETTING):
            token = self.review()
            configstore.update({key: False}, "setup")
            self.assertEqual(submit(token)[0], 409)
            configstore.update({key: True}, "setup")
            self.assertEqual(submit(token)[0], 409)
        self.assertFalse(self.jira.jobs)

        def disable(*args, **kw):
            answer = self.jira(*args, **kw)
            configstore.update({jirapost.DASHBOARD_SETTING: False}, "setup")
            return answer
        mcpjobs.run = disable
        result = submit(self.review())[1]
        self.assertFalse(result["ok"])
        self.assertEqual(self.jira.jobs, ["jira-worklog-check"])

    def test_malformed_entries_and_sensitive_lines_never_saved(self):
        for day in ("today", "2026-11-31", "2999-10-12", "../file"):
            self.assertGreaterEqual(call("draft", day=day)[0], 400)
        row = self.draft_view()["entries"][0]
        for change in ({"duration": "0m"}, {"duration": "16h 1m"}, {"start": "24:00"}, {"start": "12:00\n"},
                       {"duration": 10}, {"comment": "  "}, {"comment": "Tested ABC-1002."},
                       {"comment": "Checked src/app/main.py"}, {"comment": "Checked [SECRET]"},
                       {"comment": "x" * 1001}, {"entry": "ABC-9988"}, {"entry": "ABC-1001#2"},
                       {"comment": "Verified.\x00"}, {"issue_key": "ABC-1002"}):
            status, result = call("prepare", **prepare(row, **change))
            self.assertGreaterEqual(status, 400, (change, result))
        self.assertEqual(row, self.draft_view()["entries"][0])
        self.assertFalse(self.jira.jobs)

    def test_stale_editor_cannot_overwrite_or_submit(self):
        old = self.draft_view()["entries"][0]
        token = self.review(comment=TEXT)
        self.assertEqual(call("prepare", **prepare(old, comment="Different."))[0], 409)
        jirapost.edit(DAY, "ABC-1001", self.cfg(), time_spent="2h")
        self.assertEqual(submit(token)[0], 409)
        self.assertFalse(self.jira.jobs)
        self.assertEqual(self.draft_view()["entries"][0]["duration"], "2h")

    def test_expired_confirmation_and_changed_scope(self):
        with mock.patch.object(approval, "REVIEW_TTL_S", -1):
            token = self.review()
        self.assertEqual(submit(token)[0], 409)
        token = self.review()
        configstore.update({"profile.jira_projects": ["XYZ"]}, "setup")
        self.assertEqual(submit(token)[0], 409)
        self.assertFalse(self.jira.jobs)

    def test_simultaneous_confirmations_and_lost_reply(self):
        self.jira.lose = True
        tokens = [self.review(), self.review()]
        answers = []
        workers = [threading.Thread(target=lambda t=t: answers.append(submit(t))) for t in tokens]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(10)
        self.assertEqual(sorted(s for s, _ in answers), [200, 409], answers)
        self.assertEqual(next(r for s, r in answers if s == 200)["status"], "unknown")
        row = self.draft_view()["entries"][0]
        self.assertEqual(row["state"], "unresolved")
        self.assertEqual(call("prepare", **prepare(row, start="11:00"))[0], 409)
        self.assertEqual(submit(self.review())[1]["status"], "skipped-duplicate")
        self.assertTrue(self.draft_view()["entries"][0]["matched"])
        self.assertEqual(len(self.jira.posts), 1)

    def test_incomplete_preflight_never_sends(self):
        with mock.patch.object(mcpjobs, "run", return_value={"calls": []}):
            result = submit(self.review())[1]
        self.assertFalse(result["ok"])
        self.assertIn("could not check", result["why"])
        self.assertFalse(jirapost.load_ledger())

    def test_rephrase_is_optional_and_suggestion_is_never_saved_automatically(self):
        row = self.draft_view()["entries"][0]
        req = {k: v for k, v in prepare(row).items() if k not in ("start", "duration")}
        with mock.patch.object(extract, "call_claude") as model:
            self.assertEqual(call("rephrase", **dict(req, comment="Read app.py"))[0], 422)
            model.assert_not_called()
            model.return_value = {"descriptions": [{"i": 0, "text": TEXT}]}, 0.01
            self.assertEqual(call("rephrase", **req), (200, {"suggestion": TEXT}))
            self.assertNotIn("ABC-1002", model.call_args.args[1])
            model.return_value = {"descriptions": [{"i": 0, "text": "Deployed to production."}]}, 0
            self.assertEqual(call("rephrase", **req)[0], 422)
            model.side_effect = RuntimeError("private provider detail")
            status, error = call("rephrase", **req)
            self.assertEqual(status, 422)
            self.assertNotIn("private provider", str(error))
            configstore.update({"budget.model_daily_usd": 0}, "setup")
            self.assertEqual(call("rephrase", **req)[0], 409)
            self.assertEqual(model.call_count, 3)
        self.assertEqual(self.draft_view()["entries"][0], row)
        self.assertFalse(self.jira.jobs)

    def test_dashboard_writes_require_origin_and_page_token(self):
        srv, _ = server.start_in_thread(0)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.port = srv.port
        path = "/api/actions/worklog-draft"
        self.assertEqual(self.get(path)[0].status, 404)
        self.assertEqual(self.write(path, {"day": DAY}, method="POST")[0], 403)
        self.assertEqual(self.write(path, {"day": DAY}, method="POST", token=srv.page_token, origin="null")[0], 403)
        status, result = self.write(path, {"day": DAY}, method="POST", token=srv.page_token)
        self.assertEqual(status, 200)
        self.assertEqual(len(result["entries"]), 2)

    get = test_settings_writes.WriteProtectionTests.get
    write = test_settings_writes.WriteProtectionTests.write


class MeasuredTests(pipeline.Pipeline):
    def test_fresh_measured_follow_up_uses_exact_part(self):
        from tests.test_worklog_attribution import A, D
        configstore.update({jirapost.DASHBOARD_SETTING: True}, "setup")
        self.jira({A: ("In Development", True, [])})
        self.turn("s1", 10, 0, 30, "feature/ABC-1001-validation", "Review validation.")
        self.lines(A, [(10, 0, 10, 25, "Reviewed the validation.")])
        fake = self.fake_jira()
        row = call("draft", day=D)[1]["entries"][0]
        token = call("prepare", **prepare(row, D, comment="Reviewed validation.", duration="35m"))[1]["confirmation"]
        self.assertTrue(submit(token)[1]["ok"])
        self.turn("s2", 15, 0, 20, "feature/ABC-1001-validation", "Checked more cases.")
        rows = call("draft", day=D)[1]["entries"]
        self.assertEqual([(e["entry"], e["state"]) for e in rows], [(A, "posted"), (A + "#2", "draft")])
        token = call("prepare", **prepare(rows[1], D, comment="Checked additional cases."))[1]["confirmation"]
        self.assertTrue(submit(token)[1]["ok"])
        self.assertEqual([p["time_spent"] for p in fake.posts], ["35m", "15m"])  # 50 measured less the edited 35


def serve():
    """Isolated test server for scripts/ui/jira-review.js, including the real dashboard HTTP handlers."""
    import json
    import sys
    case = ReviewTests()
    case.setUp()
    try:
        sheet = common.hp("data", "timesheets", DAY + ".json")
        rows = [dict(fixtures.ROWS[0], desc="Checked the discount calculation and reproduced the issue."),
                dict(fixtures.ROWS[1], desc="Reviewed checkout timeouts.")]
        common.write_json(sheet, {"day": DAY, "status": "sent", "entries": rows,
                                  "versions": [{"v": 1, "text": "Original evening message."}]})
        common.write_json(common.hp("data", "days", DAY[:4], DAY + ".json"),
                          {"date": DAY, "tickets": {r["ticket"]: {"minutes": r["minutes"]} for r in rows}})
        for row, title in zip(rows, ["Order total is wrong for discounted items", "Checkout timeout"]):
            common.write_json(common.hp("data", "tickets", row["ticket"] + ".json"),
                              {"id": row["ticket"], "title": title, "title_source": "jira"})
        suggestion = "Reproduced the incorrect order total and reviewed how discounts are calculated."
        extract.call_claude = mock.Mock(return_value=({"descriptions": [{"i": 0, "text": suggestion}]}, 0.01))
        srv, _ = server.start_in_thread(0)
        case.addCleanup(srv.server_close)
        case.addCleanup(srv.shutdown)
        print(json.dumps({"base": "http://127.0.0.1:%d/" % srv.port, "day": DAY, "suggestion": suggestion}), flush=True)
        for line in sys.stdin:
            if line.strip() == "stop":
                break
            if line.strip() == "off":
                configstore.update({jirapost.DASHBOARD_SETTING: False}, "setup")
            print(json.dumps({"posts": case.jira.posts, "jobs": case.jira.jobs, "model": extract.call_claude.call_count}),
                  flush=True)
    finally:
        case.doCleanups()


if __name__ == "__main__":
    import sys
    import unittest
    if sys.argv[1:] == ["--serve"]:
        serve()
    else:
        unittest.main()
