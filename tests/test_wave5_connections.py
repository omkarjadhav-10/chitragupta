"""Closing a task (A17), the next step (A18) and what lies between them, on the real path: the page's own controls, the dashboard's
POST, the saved summaries, the Evidence Graph and the drafts of one and the same task."""
import os
import re
import unittest
from unittest import mock

from tests.test_a18_next_action import PageBase, States
from chitragupta import companion, companionviews as views, configstore, graphbuild, workflowmodel as model, workflowstore

HIDDEN = "hunter2hunter2"


class Refused(PageBase, States):
    """A refusal says what is wrong where the person typed, and never repeats what has to stay out."""

    def test_a_refused_closure_lists_each_gap_beside_the_form(self):
        wid = self.s_everything_proven()["workflow"]
        self.task(wid, "verify", "closure")
        self.fill(cmp__done__verified="The filter stays", cmp__nopr__verified="Local training task")
        self.pr()  # opened meanwhile on the Git host and seen by the branch check
        self.hold = lambda path: path.startswith("/api/companion?")  # the page's next read is still on its way
        self.click("Complete as verified")
        self.assertEqual(companion.get(wid)["stage"], "awaiting_verification")
        form = self.look('[data-close="verified"]')
        self.assertIn("Not closed", form["text"])
        self.assertRegex(form["text"], r"Pull request #7 is still open\. .*Merge or close it on the Git host", "each gap with its repair")
        self.assertEqual({c["id"]: c["value"] for c in form["controls"]}["cmp-done-verified"], "The filter stays")
        self.hold = lambda path: False
        self.deliver("/api/companion?")
        seen = self.look('[data-close="verified"]')["text"]
        self.assertIn("Not possible now", seen)
        self.assertIn("Pull request #7 is still open", seen)

    def test_a_refused_step_names_its_field_and_never_the_value(self):
        wid = self.s_plan_saved()["workflow"]
        before = companion.get(wid)
        self.task(wid, "plan", "steps")
        self.fill(cmp__step__one="Add the filter\npassword = " + HIDDEN)
        self.click("Save new plan version")
        self.assertEqual(self.posts[-1]["action"], "save_plan")
        said = self.look('[data-section="steps"]')["text"]
        self.assertIn('Step one contains something that looks like a secret or personal data: "password = ****". Remove it, then save again', said)
        self.assertNotIn(HIDDEN, said, "the field keeps it, the message doesn't")
        self.assertEqual({c["id"]: c["value"] for c in self.look()["controls"]}["cmp-step-one"], "Add the filter\npassword = " + HIDDEN)
        self.assertEqual(companion.get(wid)["revision"], before["revision"], "nothing was saved")
        if os.path.exists(configstore.history_path()):
            with open(configstore.history_path(), encoding="utf-8") as f:
                self.assertNotIn("password", f.read(), "a refused action isn't written down with its text")

    def test_every_field_of_a_plan_is_named(self):
        rec = companion.get(self.s_plan_saved()["workflow"])
        base, plan = rec["baselines"][rec["baseline"]], rec["plans"][rec["selected_plan"]]
        body = dict(plan["sections"], text=plan["text"], steps=plan["steps"], assumptions=plan["assumptions"])
        bad, said = "Use it like this\npassword = %s\nthen go on" % HIDDEN, {}
        for name, change in (("text", {"text": bad}), ("risks", {"risks": bad}), ("assumption", {"assumptions": ["Fine", bad]}),
                             ("details", {"details": {"note": bad}}), ("step", {"steps": [dict(body["steps"][0], text=bad)]}),
                             ("why", {"steps": body["steps"] + [{"id": "help", "text": "Help", "criteria": [], "supporting": bad}]})):
            with self.subTest(name):
                with self.assertRaises(ValueError) as caught:
                    model.plan(dict(body, **change), base)
                said[name] = str(caught.exception)
                self.assertNotIn(HIDDEN, said[name])
                self.assertIn("password = ****", said[name])
        self.assertEqual({k: v.split(" contains ")[0] for k, v in said.items()}, {
            "text": "The plan text", "risks": "The plan section Risks", "assumption": "Assumption 2", "details": "A detail of the plan",
            "step": "Step one", "why": "Why step help is needed"})
        with self.assertRaisesRegex(ValueError, "^The plan text contains a control character in line 2. Remove it"):
            model.plan(dict(body, text="One\nTwo \x1b[31m red"), base)
        with self.assertRaisesRegex(ValueError, "^Criterion ac7 contains something"):
            model.baseline([{"id": "ac7", "text": bad}])


class OneTask(States):
    """What was proven, taken back and closed reads the same wherever the task is looked at."""

    def told(self, wid):
        rec, detail = companion.get(wid), self.read("detail", workflow=wid)
        draft = next(a for a in self.read("drafts", workflow=wid)["audiences"] if a["id"] == "session")["preview"]["text"]
        return {"ledger": detail["verification"]["rows"][0]["status"], "closure": detail["closure"]["criteria"][0]["state"],
                "graph": graphbuild.verification_rows(rec, {}, tk=self.tk())["ledger"]["ac1"],
                "draft": re.search(r"What is verified: (\d of \d|\d)", draft).group(1), "step": detail["next_action"]["id"]}

    def test_a_run_that_is_taken_back_is_taken_back_everywhere(self):
        rec = self.checked(prove=False)
        self.captured_test(rec, "t1")
        rec = self.map(rec, evidence="test:t1", criteria=["ac1"], coverage="complete",
                       checks=[c["id"] for c in companion.resume(rec["id"])["closure"]["checks"]])
        self.assertEqual(self.told(rec["id"]), {"ledger": "Verified", "closure": "verified", "graph": "Verified", "draft": "1", "step": "complete_task"})
        self.captured_test(rec, "t1", status="failed")
        self.assertEqual(self.told(rec["id"]), {"ledger": "Missing", "closure": "failing", "graph": "Missing", "draft": "0 of 1", "step": "review_checks"})

    def test_a_summary_of_an_earlier_version_and_a_new_one_name_the_same_step(self):
        """After an update the lists read the tasks themselves until the background run has written the new summaries."""
        wid = self.s_in_development()["workflow"]
        want = self.read("detail", workflow=wid)["next_action"]["id"]
        os.unlink(workflowstore._shard(wid))
        with mock.patch.object(workflowstore, "SUMMARY", workflowstore.SUMMARY - 1):
            workflowstore.write_summaries()
        read, real = [], workflowstore._checkpoint
        for when, opened in (("before the background run", True), ("after it", False)):
            views._SLIM.clear()
            read.clear()
            with mock.patch.object(workflowstore, "_checkpoint", lambda *a, **k: read.append(1) or real(*a, **k)):
                card = next(c for c in self.read("planner")["items"] if c["workflow"] == wid)
            self.assertEqual((card["next"]["id"], card["next"]["text"], bool(read)),
                             (want, "Next unfinished step: one. 2 more after it.", opened), when)  # a list holds no wording of the plan
            workflowstore.write_summaries()


if __name__ == "__main__":
    unittest.main()
