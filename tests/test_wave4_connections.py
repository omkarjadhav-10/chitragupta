"""Where the plan check (A14), the approved copy (A15) and the session proof (A16) meet on one task, and what the integration
added to the shared views. Real modules on both sides, synthetic data, no model call."""
import datetime as dt
import json
import os
import unittest
from unittest import mock

from chitragupta import (common, companion, companioncli, companionexecution as execution, companionviews as views, extract,
                         modelbudget, plugin, workflowstore)
from chitragupta.safety import commands
from tests import test_companion_jobs as jobfix
from tests import test_companion_planning as planfix
from tests.support import run_hook
from tests.test_a14_plan_quality import CASES, Service, body, step
from tests.test_a16_session_attribution import Captured
from tests.test_companion_state import JIRA, Base, captured_turn, criteria, plan_body


class OneTask(Base):
    """An old plan, its free repair, the copy, and the session that ran it."""

    def older(self, steps):
        """A selected plan as an earlier version saved it, without today's checks."""
        rec = self.planned(n=2)
        wid, plan = rec["id"], dict(rec["plans"][rec["selected_plan"]], steps=steps)
        plan["id"] = "p_" + "0" * 64
        rec = workflowstore.load(wid)
        rec["plans"][plan["id"]] = plan
        rec.update(selected_plan=plan["id"], stage="planned")
        return workflowstore.save(rec, rec["revision"], lambda r: None)

    def test_from_a_blank_step_to_the_session_that_ran_the_copy(self):
        rec = self.older([{"id": "prepare", "text": "  ", "kind": "implementation", "criteria": [], "depends_on": []},
                          {"id": "build", "text": "Build it", "kind": "implementation", "criteria": ["ac1", "ac2"],
                           "depends_on": ["prepare"]}])
        before = json.dumps(workflowstore.load(rec["id"]), sort_keys=True)
        with self.assertRaisesRegex(ValueError, "Step prepare has no text"):
            self.approve(rec)
        self.assertEqual(json.dumps(workflowstore.load(rec["id"]), sort_keys=True), before, "a refusal changes nothing")

        rec = companion.save_plan(rec["id"], rec["revision"], plan_body([
            {"id": "prepare", "text": "Move the query", "criteria": [], "supporting": "The build reads it from there"},
            {"id": "build", "text": "Build it", "criteria": ["ac1"], "depends_on": ["prepare"]}]))
        rec = self.approve(rec)
        text, attempt = companion.packet(rec["id"]), companion.attempt_id(companion.latest_intent(rec))
        self.assertLess(text.index("Attempt: " + attempt), text.index("RULES"), "the attempt leads the copy")
        self.assertIn("\nTicket: ABC-1001\n", text)
        self.assertIn("Supporting step, leads to build", text)
        self.assertIn("- ac2 [not_covered]", text, "what the plan leaves open is in the copy, by criterion")

        self.session("other", "ABC-1002")
        self.session("ran-it", turn=False)
        captured_turn("ran-it", "ABC-1001", self.repo, self.stamp(minutes=2), copy=attempt)
        self.advance(minutes=9)  # the approval has run out: no new copy, but the work that followed it can be linked
        with self.assertRaisesRegex(ValueError, "approval expired"):
            companion.packet(rec["id"])
        with self.assertRaises(execution.NotProven):
            execution.associate(rec["id"], rec["revision"], "other")
        self.assertEqual(companion.get(rec["id"])["revision"], rec["revision"])
        rec = execution.associate(rec["id"], rec["revision"], "ran-it")
        self.assertEqual((rec["stage"], rec["execution_attempt"]["proof"]["how"]), ("in_development", "copy"))

    def test_the_command_line_never_offers_a_part_as_the_copy(self):
        rec = self.approve(self.planned())
        whole = "\n".join(companioncli.handoff_text(views.read(dict(operation="handoff", workflow=rec["id"]))))
        self.assertIn("Complete as of this read", whole)
        self.advance(minutes=6)
        late = "\n".join(companioncli.handoff_text(views.read(dict(operation="handoff", workflow=rec["id"]))))
        self.assertIn("approval expired", late)
        self.assertIn("Next: Review and approve again", late)
        long = companion.save_plan(*(lambda r: (r["id"], r["revision"]))(self.create("ABC-1002", self.repo_b)),
                                   plan_body(text="A long line of the plan\n" * 2600))
        long = self.approve(companion.save_plan(long["id"], long["revision"], plan_body(steps=[
            {"id": "s%d" % i, "text": "Part %d " % i + "x" * 3000, "criteria": ["ac1"]} for i in range(30)])))
        part = "\n".join(companioncli.handoff_text(views.read(dict(operation="handoff", workflow=long["id"]))))
        self.assertIn("PART ONLY: from character 1 of", part)
        self.assertNotIn("Complete as of this read", part)

    def test_an_assumption_of_the_requirements_can_be_revised(self):
        rec = companion.create("ABC-1001", self.repo, "https://jira.acme.test", [{"id": "ac1", "text": "Expected"}],
                               assumptions=["One warehouse"])
        rows = rec["baselines"][rec["baseline"]]["criteria"]
        kept = execution.requirements(rec["id"], rec["revision"], rows, "complete", "Read the ticket again")
        self.assertEqual(kept["baselines"][kept["baseline"]]["assumptions"], ["One warehouse"], "left out: carried forward")
        new = execution.requirements(kept["id"], kept["revision"], rows, "complete", "Two now", ["Two warehouses"])
        self.assertEqual(new["baselines"][new["baseline"]]["assumptions"], ["Two warehouses"])
        self.assertEqual(new["baselines"][rec["baseline"]]["assumptions"], ["One warehouse"], "history stays")
        with self.assertRaisesRegex(ValueError, "must be a list"):
            execution.requirements(new["id"], new["revision"], rows, "complete", "Text", "Two warehouses")


class Pasted(Captured):
    """The copy in your own session: it belongs to the task whose attempt it carries, whatever else its text names."""

    def approved(self, text):
        rec = companion.create("ABC-1001", self.shop, JIRA, criteria(1))
        return self.approve(companion.save_plan(rec["id"], rec["revision"], plan_body(text=text)))

    def test_on_a_branch_of_another_ticket_the_plan_names_too(self):
        """A branch on top of another ticket's: the turn's time goes to that ticket, the attempt is still this one."""
        rec = self.approved("Build on what ABC-1002 added. ABC-1002 itself stays as it is.")
        stacked = "feature/ABC-1002-badge"
        self.turn("s1", companion.packet(rec["id"]), branch=stacked)
        self.turn("s2", "Go on with the badge of ABC-1002", branch=stacked)
        self.turn("s3", companion.packet(rec["id"]), repo=self.other, branch=stacked)
        self.ingest()
        self.assertEqual(self.shown(rec), {"s1": ("matched", "matched")}, "offered, and nothing else is")
        self.refused(rec, "s2", "waiting", "other_ticket")
        self.refused(rec, "s3", "wrong_scope", "other_worktree")
        self.assertEqual(self.starts(rec, "s1")["execution_attempt"]["proof"]["how"], "copy")

    def test_a_long_session_on_the_other_ticket_keeps_the_copy(self):
        """The index keeps 40 turns per ticket and worktree: the one that carries the copy is the last to go."""
        rec = self.approved("Build on what ABC-1002 added.")
        self.turn("s1", companion.packet(rec["id"]), branch="feature/ABC-1002-badge")
        for n in range(45):
            self.turn("s1", "Go on with the badge of ABC-1002, part %d" % n, branch="feature/ABC-1002-badge")
        self.ingest()
        self.assertEqual(self.shown(rec), {"s1": ("matched", "matched")})
        self.assertEqual(self.starts(rec, "s1")["execution_attempt"]["proof"]["how"], "copy")

    def test_the_copy_of_an_earlier_approval_stays_refused_there(self):
        rec = self.approved("Build on what ABC-1002 added.")
        self.turn("s1", companion.packet(rec["id"]), branch="feature/ABC-1002-badge")
        rec = execution.record_dispatch(rec["id"], rec["revision"], rec["approvals"][-1]["attempt"], "cancelled")
        self.advance(minutes=1)
        rec = self.approve(rec)
        self.ingest()
        self.assertEqual(self.shown(rec), {})
        self.assertNotEqual(execution.session_decision(rec, "s1")["result"], "matched")

    def test_from_the_real_hook_to_the_linked_session(self):
        """The hook process itself cuts and masks the prompt; the background run reads what it wrote."""
        self.now = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=2)
        rec = self.approved("Keep the filter. " + "A long line of the plan. " * 400 + "ABC-1002 does the badge.")
        text = companion.packet(rec["id"])
        self.assertGreater(len(text), 9000, "longer than what the hook keeps")
        self.assertTrue(plugin.is_set_up())
        for event, more in (("user-prompt", {"prompt": "Please do this:\n" + text}),
                            ("post-tool", {"tool_name": "Bash", "tool_input": {"command": "ls"}, "tool_response": ""})):
            done = run_hook(event, dict(more, session_id="real-1", cwd=self.shop), dict(os.environ))
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""), event)
        self.now = dt.datetime.now(dt.timezone.utc)
        self.ingest()
        self.assertEqual(self.shown(rec), {"real-1": ("matched", "matched")})
        self.assertEqual(self.starts(rec, "real-1")["execution_attempt"]["proof"]["how"], "copy")
        with open(common.wl("cache", "session-work.jsonl"), encoding="utf-8") as f:
            self.assertNotIn("long line", f.read().lower(), "no word of the prompt is kept in the index")


class Priced(Service):
    """The real caller, with only the Claude Code process replaced."""

    def answers(self, rec, rc=0, **data):
        """One Improve whose process ends with `rc` and, if that is 0, `data` as its JSON answer. -> (job, its reservation)."""
        out = dict({"type": "result", "subtype": "success", "usage": {"input_tokens": 9, "output_tokens": 9}}, **data)
        self.addCleanup(modelbudget._PENDING.clear)
        self.addCleanup(modelbudget.forget, jobfix.jobs.PROMPT)
        job = self.act(companion.get(rec["id"]), "improve_plan")["job"]
        with mock.patch.object(extract, "resolve_claude", return_value=["claude.exe"]), \
                mock.patch.object(commands, "run", return_value=(rc, "" if rc else json.dumps(out), "no such model" if rc else "")):
            done = jobfix.jobs.run(job["id"])
        return done, self.ledger()[done["reservation"]]

    def test_an_answer_without_its_price_stays_reserved(self):
        rec, plan = self.planned(), planfix.output(("ac1", "ac2"))
        done, res = self.answers(rec, structured_output=plan, total_cost_usd=0.07)
        self.assertEqual((done["state"], res["state"], res["actual"]), ("succeeded", "settled", 0.07))
        plan["approach"] += " Then measure it."
        done, res = self.answers(rec, structured_output=plan)
        self.assertEqual((done["state"], res["state"], res["actual"]), ("succeeded", "unknown", None))
        plan["approach"] += " Twice."
        done, res = self.answers(rec, structured_output=plan, total_cost_usd=0)
        self.assertEqual((done["state"], res["state"], res["actual"]), ("succeeded", "settled", 0.0), "said to be free")

    def test_a_bad_answer_without_its_price_stays_reserved_too(self):
        rec = self.planned()
        done, res = self.answers(rec, result="not a plan")
        self.assertEqual((done["state"], res["state"], res["actual"]), ("failed", "unknown", None))
        done, res = self.answers(rec, rc=1)
        self.assertEqual((done["state"], res["state"], res["actual"]), ("failed", "settled", 0.0),
                         "no answer at all, as before: the last call's missing price doesn't stick")
        done, res = self.answers(rec, result="not a plan", total_cost_usd=0.03)
        self.assertEqual((done["state"], res["state"], res["actual"]), ("failed", "settled", 0.03))


class Compared(Service):
    """The review shows what a candidate loses, and the plan page what another call may take."""

    def test_the_review_shows_the_lost_check_and_the_advice(self):
        rec = self.act(self.create(), "save_plan", plan=CASES["uncovered"]["plan"])
        shown = views.read(dict(operation="review", workflow=rec["id"]))
        mode = next(c for c in shown["choices"] if c["action"] == "Improve Plan")["modes"]["claude"]
        self.assertEqual((mode["suggested"], mode["advice"]), (True, ""))
        rec, done = self.improve(rec, planfix.output(("ac1",), steps=[step("one", "Add the filter at once", ["ac1"])],
                                                     tests=[], criteria_mapping=[]))
        shown = views.read(dict(operation="review", workflow=rec["id"]))
        mode = next(c for c in shown["choices"] if c["action"] == "Improve Plan")["modes"]["claude"]
        self.assertFalse(mode["suggested"])
        self.assertIn("same gap open: ac2", mode["advice"])
        found = shown["candidates"][0]["changes"]
        self.assertEqual((found["regression"], found["unhelpful"], found["checks_removed"]), (True, True, ["Check the filter"]))
        self.assertEqual(found["counts"]["checks_removed"], 1)

    def test_a_candidate_of_an_earlier_version_has_no_comparison(self):
        self.assertIsNone(views._comparison(None))

    def test_a_large_comparison_is_dropped_before_the_diff(self):
        rec = self.act(self.create(), "save_plan", plan=CASES["full"]["plan"])
        rec, _ = self.improve(rec, planfix.output(("ac1", "ac2")))
        rec = workflowstore.load(rec["id"])
        cand = next(iter(rec["candidates"].values()))
        cand["changes"].update({k: ["y" * 290] * 20 for k in ("tests_added", "tests_removed", "risks_added", "gaps_closed", "gaps_new",
                                                              "gaps_unchanged", "checks_added", "checks_removed")})
        for n in range(4):
            rec["candidates"]["p_%064d" % n] = dict(cand)
        workflowstore.save(rec, rec["revision"], lambda r: None)
        shown = views.read(dict(operation="review", workflow=rec["id"]))
        self.assertEqual([c["changes"] for c in shown["candidates"]], [None] * 5)
        self.assertTrue(all(c["diff"] for c in shown["candidates"]))

    def test_the_budget_line_says_what_an_improvement_reserves(self):
        rec = self.act(self.create(), "save_plan", plan=body([step("one", "Add the filter", ["ac1"])]))
        with mock.patch.object(jobfix.jobs, "run", side_effect=AssertionError("a read starts nothing")):
            said = views.read(dict(operation="jobs", workflow=rec["id"]))["budget"]["improve_estimate"]
        self.assertEqual(said["price"], "unknown until the call ends")
        self.assertIn("left today", said["text"])


def load_tests(loader, _tests, _pattern):
    """Only the tests written here: Service and Captured bring those of A14 and A16 along."""
    out = unittest.TestSuite()
    for case in (OneTask, Pasted, Priced, Compared):
        out.addTests(case(name) for name in vars(case) if name.startswith("test_"))
    return out


if __name__ == "__main__":
    unittest.main()
