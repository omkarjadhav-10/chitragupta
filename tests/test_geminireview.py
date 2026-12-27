"""Live-review entry points with synthetic Jira and Google transports."""
import json
import os
from unittest import mock

from chitragupta import common, companion, companionjobs as jobs, geminireview as gemini, mcpjobs, workflowstore
from chitragupta.safety import net
from chitragupta.verificationstatus import check_id
from tests import test_companion_jobs as jobfixtures, test_companion_state as statefixtures
from tests.support import write_config


def enable(test):
    test.cfg.update(gemini={"call_usd": 0.03}, mcp={"jira": {"enabled": True}})
    write_config(common.home(), test.cfg)
    env = mock.patch.dict(os.environ, GEMINI_API_KEY="synthetic-test-credential")
    env.start()
    test.addCleanup(env.stop)


def jira_result():
    issue = {"key": "ABC-1001", "self": "https://jira.acme.test/rest/api/2/issue/1",
             "fields": {"description": "Keep the chosen filter after reload.", "summary": "Filter orders",
                        "reporter": "Private Reporter"}}
    return {"calls": [{"name": "mcp__jira__jira_get_issue", "input": {"issue_key": "ABC-1001"},
                       "result": json.dumps(issue)}], "out": {"found": True}}


def classify(body, key):
    request = json.loads(body)
    return json.dumps({"answers": {qid: {"type": "choice", "choice": "partial"}
                                  for qid in request["questions"]}}).encode()


class PlanReview(jobfixtures.Base):
    def test_claude_plan_queues_independent_review_and_detects_jira_change(self):
        enable(self)
        plan_job = self.act(self.create(), "generate_plan")["job"]
        jobs.run(plan_job["id"], caller=jobfixtures.Caller())
        self.assertEqual(len(self.spawned), 2)
        review_job = self.spawned[1]
        with mock.patch.object(mcpjobs, "run", return_value=jira_result()) as jira, \
                mock.patch.object(net, "gemini_decisions", side_effect=classify) as google:
            result = jobs.run(review_job)
            jobs.run(review_job)
        self.assertEqual(result["state"], "succeeded", result)
        jira.assert_called_once()
        google.assert_called_once()
        packet = json.loads(google.call_args.args[0])
        self.assertEqual(packet["model"], "gemini-decision-1")
        self.assertEqual(set(packet["questions"]), {"q0", "q1", "q2"})
        self.assertNotIn("Private Reporter", packet["input"])
        state = json.loads(packet["input"])
        self.assertEqual(state["jira"]["description"], "Keep the chosen filter after reload.")
        rec = companion.get(result["workflow"])
        self.assertEqual(state["plan"]["text"], rec["plans"][rec["selected_plan"]]["text"])
        view = gemini.view(rec, gemini.PLAN, self.cfg)
        self.assertEqual(view["report"]["answers"]["ac1"], "partial")
        self.assertFalse(view["stale"])
        path = common.hp("data", "jira", "ABC-1001.json")
        cached = common.read_json(path)
        cached["raw"]["fields"]["description"] = "Include archived orders."
        common.write_json(path, cached)
        self.assertTrue(gemini.view(rec, gemini.PLAN, self.cfg)["stale"])

    def test_no_cached_fallback_or_send_on_refusal(self):
        enable(self)
        rec = self.planned()
        for scenario in ("wrong key", "wrong site", "missing read", "sensitive"):
            with self.subTest(scenario=scenario):
                res = jira_result()
                issue = json.loads(res["calls"][0]["result"])
                if scenario == "wrong key":
                    issue["key"] = "ABC-1002"
                elif scenario == "wrong site":
                    issue["self"] = "https://another.acme.test/rest/api/2/issue/1"
                elif scenario == "sensitive":
                    issue["fields"]["description"] = "Read /home/private/config"
                res["calls"][0]["result"] = json.dumps(issue)
                if scenario == "missing read":
                    res["calls"] = []
                with mock.patch.object(mcpjobs, "run", return_value=res), mock.patch.object(net, "gemini_decisions") as send:
                    job = jobs.run(rec["job"]["id"])
                    self.assertEqual(job["state"], "failed")
                    send.assert_not_called()
                rec = self.act(companion.get(rec["id"]), gemini.PLAN)

    def test_distinct_jira_criterion_has_a_decision_and_label(self):
        enable(self)
        rec = self.planned()
        res = jira_result()
        issue = json.loads(res["calls"][0]["result"])
        issue["fields"]["description"] = "Acceptance criteria: - Export must retain the filter."
        res["calls"][0]["result"] = json.dumps(issue)
        with mock.patch.object(mcpjobs, "run", return_value=res), mock.patch.object(net, "gemini_decisions",
                                                                                 side_effect=classify):
            result = jobs.run(rec["job"]["id"])
        report = companion.get(rec["id"])["gemini_reviews"][gemini.PLAN]
        self.assertEqual(result["state"], "succeeded")
        self.assertEqual(report["answers"]["Jira item 1"], "partial")
        self.assertEqual(report["labels"]["Jira item 1"], "Export must retain the filter.")

    def test_new_plan_replaces_queued_review(self):
        enable(self)
        first = self.planned()
        edited = dict(jobfixtures.manual(), text="An improved approach")
        second = companion.save_plan(first["id"], first["revision"], edited)
        self.assertNotEqual(first["job"]["id"], second["job"]["id"])
        self.assertEqual(jobs.run(first["job"]["id"])["state"], "superseded")
        self.assertEqual(self.ledger()[first["job"]["reservation"]]["state"], "released")
        self.assertEqual(second["job"]["plan"], second["selected_plan"])

    def test_cancel_during_jira_read_skips_google(self):
        enable(self)
        rec = self.planned()
        def read(*args, **kwargs):
            jobs.cancel_job(rec["id"], rec["revision"], rec["job"]["id"])
            return jira_result()
        with mock.patch.object(mcpjobs, "run", side_effect=read), mock.patch.object(net, "gemini_decisions") as send:
            result = jobs.run(rec["job"]["id"])
        send.assert_not_called()
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(self.ledger()[result["reservation"]]["state"], "released")

    def test_malformed_answer_cannot_pass(self):
        self.assertEqual(gemini.answers('{"answers":{"q0":{"type":"choice","choice":"execute"}}}', ["ticket", "ac1"]),
                         {"ticket": "unverified", "ac1": "unverified"})

    def test_transport_rejects_media_or_unexpected_options(self):
        q = {"q0": {"type": "choice", "instructions": "Evaluate", "criteria": gemini.OPTIONS}}
        for body in ({"model": gemini.MODEL, "input": [{"uri": "file:///tmp/issue"}], "questions": q},
                     {"model": gemini.MODEL, "input": "Review", "questions": {"q0": {"type": "other"}}}):
            with mock.patch.object(net.http.client, "HTTPSConnection") as connect, self.assertRaises(ValueError):
                net.gemini_decisions(json.dumps(body).encode(), "synthetic-test-credential")
            connect.assert_not_called()

    def test_fixed_origin_refuses_redirects(self):
        with mock.patch.object(net.http.client, "HTTPSConnection") as connect:
            conn = connect.return_value
            conn.getresponse.return_value.status = 307
            with self.assertRaisesRegex(ValueError, "307"):
                net.gemini_decisions(json.dumps({"model": gemini.MODEL, "input": "Review a plan",
                                                 "questions": {"q0": {"type": "choice", "instructions": "Evaluate",
                                                                      "criteria": gemini.OPTIONS}}}).encode(),
                                     "synthetic-test-credential")
            connect.assert_called_once_with("generativelanguage.googleapis.com", timeout=30)
            self.assertEqual(conn.request.call_args.args, ("POST", "/v1beta/decisions"))
            conn.request.assert_called_once()
            conn.close.assert_called_once()


class CompletionReview(statefixtures.Base):
    def test_completion_preserves_each_pin_description_when_a_source_is_reused(self):
        rec = self.started()
        self.captured_test(rec, "t1")
        rec = self.map(rec, evidence="test:t1", criteria=["ac1"], coverage="partial")
        earlier = rec["evidence"][-1]
        rec["evidence"].append(dict(earlier, version="later", label="Retested checkout", limits="QA only"))
        with mock.patch.object(gemini, "ticket_source", return_value=({"summary": "Review checkout", "description": ""}, "today")):
            packet = gemini.packet(rec, gemini.COMPLETION, self.cfg)
        observations = json.loads(json.loads(packet.body)["input"])["evidence"]["ac1"]["observations"]
        self.assertEqual([(o["label"], o["limits"]) for o in observations],
                         [(earlier["label"], ""), ("Retested checkout", "QA only")])

    def test_completion_queues_review_of_current_observations(self):
        rec = self.started()
        rec = companion.request_verification(rec["id"], rec["revision"], ["Manual QA"])
        rec = self.observe(rec)
        self.captured_test(rec, "t1")
        rec = self.map(rec, evidence="test:t1", criteria=["ac1"], checks=[check_id("Manual QA")], coverage="complete")
        enable(self)
        with mock.patch.object(jobs, "spawn_runner") as spawn:
            rec = companion.complete(rec["id"], rec["revision"], "Verified", pr_not_required="Fixture", closing="known_work",
                                     rationale="Only this criterion is confirmed")
        self.assertEqual(rec["job"]["kind"], gemini.COMPLETION)
        spawn.assert_called_once()
        with mock.patch.object(mcpjobs, "run", return_value=jira_result()), \
                mock.patch.object(net, "gemini_decisions", side_effect=classify) as google:
            result = jobs.run(rec["job"]["id"])
        self.assertEqual(result["state"], "succeeded", result)
        data = json.loads(json.loads(google.call_args.args[0])["input"])
        self.assertNotIn("plan", data)
        self.assertEqual(data["evidence"]["ac1"]["status"], "Verified")
        self.assertEqual(data["evidence"]["ac1"]["observations"][0]["outcome"], "passed")
        after = workflowstore.load(rec["id"])
        self.assertEqual(after["stage"], "completed")
        self.assertEqual(after["verifications"], rec["verifications"])
        self.assertEqual(after["gemini_reviews"][gemini.COMPLETION]["answers"]["Full Jira ticket"], "partial")
