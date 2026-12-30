"""Closing a task (A17), the next step (A18) and what lies between them, on the real path: the page's own controls, the dashboard's
POST, the saved summaries, the Evidence Graph and the drafts of one and the same task."""
import json
import os
import re
import unittest
from unittest import mock

from tests.support import write_config
from tests.test_a18_next_action import EXPECT, PageBase, States
from chitragupta import (common, companion, companionviews as views, configstore, graphbuild, sessionproof,
                         workflowmodel as model, workflowstore)
from chitragupta.dashboard import api, ticketlist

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

    def test_the_handover_draft_names_the_stage_and_the_next_step_of_the_task(self):
        """In every state of the matrix, also after the approval ran out, and never a button that doesn't exist."""
        for state, (_action, label, *_rest) in EXPECT.items():
            if state in ("nothing_selected", "ticket_without_a_task", "two_attempts"):
                continue
            with self.subTest(state):
                wid = getattr(self, "s_" + state)()["workflow"]
                text = next(a for a in self.read("drafts", workflow=wid)["audiences"] if a["id"] == "session")["preview"]["text"]
                part = {k: v.strip() for k, v in (x.split("\n", 1) for x in text.split("\n## ")[1:])}
                self.assertRegex(part["Next action"], "^- %s[.:]" % re.escape(label))
                page = self.read("detail", workflow=wid)
                self.assertEqual(page["next_action"]["label"], label)
                self.assertEqual(part["Where it stands"].split("\n")[0], "- Stage: " + page["stage_label"])
                self.assertNotRegex(text, "Execute Plan|Copy approved plan|could not be worked out")
            self.tearDown()
            self.doCleanups()
            self.setUp()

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


class TicketSteps(States):
    """The paged table must choose as the planner does, including across page boundaries."""

    def page(self, **params):
        return ticketlist.read(common.load_config(), params)["tickets"]

    def test_sort_uses_the_shown_step_and_only_resolves_matching_tasks_once(self):
        wid = self.s_copied()["workflow"]
        self.planned("ABC-1002", self.repo_b)
        with mock.patch.object(views, "_listed", wraps=views._listed) as resolve:
            self.assertEqual(self.page(page_size="1")[0]["key"], "ABC-1002")
            self.assertEqual(resolve.call_count, 1)
            resolve.reset_mock()
            row = self.page(page_size="1", sort="next:asc")[0]
            self.assertEqual(resolve.call_count, 2)
            self.assertEqual((row["key"], row["task"]["action"]), ("ABC-1001", "Check last handoff"))
            self.assertEqual(row["task"]["link"], "#/tickets/ABC-1001?tab=plan&w=%s&view=handoff&section=sessions" % wid)
            resolve.reset_mock()
            self.assertEqual(self.page(sort="next:desc", q="ABC-1002")[0]["task"]["action"], "Review plan")
            self.assertEqual(resolve.call_count, 1)

    def test_two_attempts_open_the_choice_and_no_attempt_is_assumed(self):
        self.s_two_attempts()
        task = self.page(q="ABC-1001")[0]["task"]
        self.assertEqual((task["attempt_count"], task["action"], task["link"]),
                         (2, "Choose an attempt", "#/tickets/ABC-1001?tab=plan"))
        self.assertNotIn("w_", json.dumps(task))

    def test_expiry_and_changed_requirements_are_checked_again_on_a_warm_list(self):
        self.s_approved()
        task = self.page(q="ABC-1001")[0]["task"]
        self.assertEqual(task["opens"], "Open approved handoff")
        self.assertTrue(task["link"].endswith("&view=handoff&section=copy"))
        self.advance(minutes=6)
        self.assertEqual(self.page(q="ABC-1001")[0]["task"]["action"], "Review handoff")
        self.jira()
        self.assertEqual(self.page(q="ABC-1001")[0]["task"]["action"], "Review changed requirements")


class Scope(States):
    """Whether a ticket is yours is asked about ten times for one page of a task (every access check), so asking must be cheap."""

    def counted(self, fn):
        """(answer, ticket files asked about one by one, listings of their folder)"""
        folder, stat, scan = os.path.normcase(common.hp("data", "tickets")), os.stat, os.scandir
        asked, listed = [], []

        def one(path, *args, **kwargs):
            if isinstance(path, (str, os.PathLike)) and os.path.normcase(os.path.dirname(os.fspath(path))) == folder:
                asked.append(path)
            return stat(path, *args, **kwargs)
        with mock.patch.object(api.os, "stat", one), mock.patch.object(api.os, "scandir", lambda p: listed.append(os.path.normcase(p)) or scan(p)):
            got = fn()
        return got, len(asked), listed.count(folder)

    def fill_folder(self, numbers):
        for n in numbers:
            common.write_json(os.path.join(common.hp("data", "tickets"), "ABC-%d.json" % n), dict(self.tk(), key="ABC-%d" % n, title="Task %d" % n))

    def test_one_listing_answers_for_every_ticket_file(self):
        self.fill_folder(range(3001, 3031))
        want = api._ticket_records()
        got, asked, listed = self.counted(api._ticket_records)
        self.assertGreaterEqual(len(got), 30)
        self.assertEqual((got, asked, listed), (want, 0, 1))
        self.assertEqual(list(got), sorted(got), "in the order the lists rely on")

    def test_open_handoffs_share_one_scope_and_session_index_but_keep_separate_citations(self):
        self.s_copied()
        self.approve(self.planned("ABC-1002", self.repo_b))
        self.session()
        for read in (lambda: self.read("planner"), lambda: ticketlist.read(common.load_config(), {})):
            with mock.patch.object(sessionproof.Index, "load", wraps=sessionproof.Index.load) as loads, \
                    mock.patch.object(workflowstore, "_checkpoint", side_effect=AssertionError("opened a checkpoint")):
                result, _, scans = self.counted(read)
                self.assertEqual((scans, loads.call_count), (1, 1))
                if "tickets" in result:
                    actions = {r["key"]: r["task"]["action"] for r in result["tickets"]}
                else:
                    actions = {r["ticket"]: r["action"] for r in result["items"]}
                self.assertEqual(actions, {"ABC-1001": "Associate session", "ABC-1002": "Copy approved handoff"})

    def test_what_changed_is_read_and_what_is_gone_is_forgotten(self):
        self.fill_folder((3001, 3002, 3003))
        first = api._ticket_records()
        self.fill_folder((3009,))
        common.write_json(os.path.join(common.hp("data", "tickets"), "ABC-3002.json"), dict(self.tk(), title="Another title of another length"))
        os.unlink(os.path.join(common.hp("data", "tickets"), "ABC-3003.json"))
        with open(os.path.join(common.hp("data", "tickets"), "notes.json"), "w", encoding="utf-8") as f:
            f.write("{}")  # not a ticket
        now = api._ticket_records()
        self.assertEqual(set(now) - set(first), {"ABC-3009"})
        self.assertEqual(set(first) - set(now), {"ABC-3003"})
        self.assertEqual(now["ABC-3002"]["title"], "Another title of another length")
        self.assertIs(now["ABC-3001"], first["ABC-3001"], "an unchanged file isn't read again")
        self.assertEqual({os.path.basename(p)[:-5] for p in api._records}, set(now))

    def test_a_changed_scope_takes_effect_on_the_next_question(self):
        self.fill_folder((3001,))
        self.assertFalse(api.scope_of("ABC-3001")["visible"])
        cfg = json.loads(json.dumps(self.cfg))
        cfg["profile"]["include_tickets"] = dict(cfg["profile"].get("include_tickets") or {}, **{"ABC-3001": "Added by hand"})
        write_config(common.home(), cfg)
        self.assertTrue(api.scope_of("ABC-3001")["visible"])
        write_config(common.home(), self.cfg)
        self.assertFalse(api.scope_of("ABC-3001")["visible"])


if __name__ == "__main__":
    unittest.main()
