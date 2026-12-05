"""My ticket map labels why a ticket is yours: assigned to you at Done (or now, for one not done), assigned to you at
some time before, or with your own work recorded on it (commits, Jira worklogs, enough session time); a ticket only
viewed in your sessions is still on it, labelled "in your worklog".
The batched completions job also reads Jira's assignee/status changelog, stores it additively and records it into the
ownership history, bound to the confirmed account. Synthetic data only (ABC-…, *.acme.test)."""
import json
import types
import unittest
from unittest import mock

from tests.support import Isolated, local_iso, write_config
from tests.test_jira_server_resolve import Base as JiraBase, mcp_atlassian
from tests.test_profile import ME
from tests.test_progress import Case as ProgressCase, JIRA, NOW
from tests.test_ticket_map_data import NOTICE, SRV, transcript, wrapped

QA = "acct-qa-2002"


def change(at, frm, to):
    return {"at": at, "from_id": frm, "to_id": to}


class Map(ProgressCase):
    """The rule, the basis labels and the empty-state counts."""

    def ticket(self, key, **extra):
        from chitragupta import common, store
        rec = {"id": key, "title_source": "jira", "title": key + " case",
               "items": {"i1": {"kind": "note", "title": "looked at it", "date": "2026-03-03"}}}  # seen in a session
        rec.update(extra)
        common.write_json(store.ticket_path(key), rec)

    def card(self, key, status="Done", resolved="2026-03-05T10:00:00.000+0000", assignee=QA, history=None,
             status_history=None, evening=None):
        """A cached card read by the completions job; `history` None = no changelog read yet."""
        from chitragupta import common, mcpjobs
        issue = {"key": key, "status": {"name": status}, "resolutiondate": resolved}
        if assignee:
            issue["assignee"] = {"account_id": assignee, "display_name": "x"}
        comp = {"status": status, "assignee": issue.get("assignee"), "resolutiondate": resolved,
                "statuscategorychangedate": None, "fetched_at": "2026-03-09T12:00:00+00:00",
                "fields": mcpjobs.COMPLETION_FIELDS}
        if history is not None:
            comp.update(assignee_history=history, status_history=status_history or [])
        rec = {"raw": wrapped(issue), "card": {"found": True, "status": status}, "fetched_at": "2026-03-08T12:00:00Z",
               "fields": mcpjobs.card_fields(self.cfg), "completion": comp}
        if evening:
            rec["evening"] = evening
        common.write_json(common.hp("data", "jira", key + ".json"), rec)

    def read(self):
        from chitragupta import common
        from chitragupta.dashboard.ticketmap import ticket_map
        with mock.patch.object(common, "now", return_value=NOW):
            return ticket_map(self.cfg)

    def nodes(self):
        return {n["key"]: (n["basis"], n["source"], n["day"]) for n in self.read()["nodes"]}

    def test_assigned_before_done_counts(self):
        # assigned to you on the 2nd, handed to QA on the 4th, Done on the 5th: from Jira's assignee history
        self.ticket("ABC-1001")
        self.card("ABC-1001", history=[change("2026-03-02T09:00:00+00:00", None, JIRA["id"]),
                                       change("2026-03-04T09:00:00+00:00", JIRA["id"], QA)])
        # the same, from the recorded ownership history only (no changelog read)
        own = {"state": "other", "account": JIRA["id"], "history": [
            {"at": "2026-03-02T09:00:00Z", "state": "you", "account": JIRA["id"]},
            {"at": "2026-03-04T09:00:00Z", "state": "other", "account": JIRA["id"]}]}
        self.ticket("ABC-1002", ownership=own)
        self.card("ABC-1002", history=[])
        # assigned to you only after it was done: not a contribution, but in your worklog
        self.ticket("ABC-1003")
        self.card("ABC-1003", history=[change("2026-03-07T09:00:00+00:00", QA, JIRA["id"]),
                                       change("2026-03-08T09:00:00+00:00", JIRA["id"], QA)])
        self.assertEqual(self.nodes(), {"ABC-1001": ("was assigned", "Jira card", "2026-03-05"),
                                        "ABC-1002": ("was assigned", "Jira card", "2026-03-05"),
                                        "ABC-1003": ("in your worklog", "Jira card", "2026-03-05")})

    def test_assigned_at_done_from_the_changelog(self):
        self.ticket("ABC-1004")  # reassigned to QA after Done: the current assignee is someone else
        self.card("ABC-1004", history=[change("2026-03-02T09:00:00+00:00", None, JIRA["id"]),
                                       change("2026-03-06T09:00:00+00:00", JIRA["id"], QA)])
        self.ticket("ABC-1005")  # yours from creation until after Done (the first change's from_id)
        self.card("ABC-1005", history=[change("2026-03-07T09:00:00+00:00", JIRA["id"], QA)])
        self.ticket("ABC-1006")  # no changelog, nothing recorded: the card's current assignee still decides
        self.card("ABC-1006", assignee=JIRA["id"], history=[])
        self.assertEqual(self.nodes(), {k: ("assigned at Done", "Jira card", "2026-03-05")
                                        for k in ("ABC-1004", "ABC-1005", "ABC-1006")})

    def test_your_work_each_evidence_kind_and_the_threshold(self):
        from chitragupta import common
        self.ticket("ABC-1011", commits={"a1": {"sha": "a1", "ae": ME, "date": "2026-03-04"}})
        self.card("ABC-1011", history=[])
        self.ticket("ABC-1012", git={"repos": {"service-api": {"branches": [{"branch": "feature/ABC-1012", "own": 3,
                                                                              "mine": 2}]}}})
        self.card("ABC-1012", history=[])
        self.ticket("ABC-1013")  # time you logged in Jira (the evening facts keep only yours)
        self.card("ABC-1013", history=[])
        common.write_json(common.hp("data", "jira", "_evening", "2026-03-04.json"), {"changelogs": None, "facts": {
            "worklogs": [{"ticket": "ABC-1013", "started": "2026-03-04T10:00:00+00:00", "minutes": 45}]}})
        self.ticket("ABC-1014")  # your worklog on the card's evening copy
        self.card("ABC-1014", history=[], evening={"key": "ABC-1014", "worklog": {"worklogs": [
            {"author": {"account_id": JIRA["id"]}, "started": "2026-03-03T10:00:00.000+0000", "timeSpentSeconds": 1800},
            {"author": {"account_id": QA}, "started": "2026-03-03T11:00:00.000+0000", "timeSpentSeconds": 3600}]}})
        self.ticket("ABC-1015", timeline={"2026-03-03": {"minutes": 20}, "2026-03-04": {"minutes": 15}})
        self.card("ABC-1015", history=[])
        self.ticket("ABC-1016", timeline={"2026-03-04": {"minutes": 20}, "2026-03-08": {"minutes": 40}})  # 40 after Done
        self.card("ABC-1016", history=[])
        self.ticket("ABC-1017", commits={"b1": {"sha": "b1", "ae": "colleague@acme.test"}})  # someone else's commit
        self.card("ABC-1017", history=[])
        self.ticket("ABC-1018", git={"repos": {"service-api": {"branches": [  # a range cut off at the listing limit
            {"branch": "feature/ABC-1018", "own": 200, "mine": 5}]}}})
        self.card("ABC-1018", history=[])
        got = {n["key"]: n for n in self.read()["nodes"]}
        self.assertEqual({k: n["basis"] for k, n in got.items()},
                         dict({k: "your work" for k in ("ABC-1011", "ABC-1012", "ABC-1013", "ABC-1014", "ABC-1015")},
                              **{k: "in your worklog" for k in ("ABC-1016", "ABC-1017", "ABC-1018")}))
        self.assertEqual(got["ABC-1016"]["evidence"], [])
        self.assertEqual(got["ABC-1011"]["evidence"], ["your commits"])
        self.assertEqual(got["ABC-1012"]["evidence"], ["your commits on a ticket branch"])
        self.assertEqual(got["ABC-1013"]["evidence"], ["45 min logged in Jira"])
        self.assertEqual(got["ABC-1014"]["evidence"], ["30 min logged in Jira"])
        self.assertEqual(got["ABC-1015"]["evidence"], ["35 min in your sessions"])
        self.cfg = self.config(progress={"contribution_minutes": 20})  # the setting lowers the bar
        self.assertEqual({n["key"]: n["basis"] for n in self.read()["nodes"]}["ABC-1016"], "your work")

    def test_viewed_only_is_in_your_worklog_and_counted_as_no_contribution(self):
        self.ticket("ABC-1021", timeline={"2026-03-03": {"minutes": 10}})
        self.card("ABC-1021", history=[change("2026-03-01T09:00:00+00:00", None, QA)])
        got = self.read()
        self.assertEqual([(n["key"], n["basis"], n["evidence"], n["stage"]) for n in got["nodes"]],
                         [("ABC-1021", "in your worklog", [], "done")])
        c = got["counts"]
        self.assertEqual((c["stages"]["done"], c["no_contribution"], c["waiting_for_reread"]), (1, 1, 0))
        self.assertNotIn("empty", got)

    def test_a_done_card_without_history_waits_for_it(self):
        self.ticket("ABC-1022")
        self.card("ABC-1022")  # no changelog read yet: it may still show the ticket was yours
        got = self.read()
        self.assertEqual(got["nodes"][0]["basis"], "in your worklog")
        c = got["counts"]
        self.assertEqual((c["no_contribution"], c["waiting_for_reread"], c["waiting_for_history"]), (0, 1, 1))

    def test_included_still_counts_and_before_tracking_start_is_shown(self):
        self.cfg = self.config(profile={"timezone": "+00:00", "tracking_start": "2026-03-01", "accounts": [JIRA],
                                        "include_tickets": {"ABC-1031": "picked up for a colleague"}})
        self.ticket("ABC-1031")
        self.card("ABC-1031", history=[])
        self.ticket("ABC-1032", commits={"a1": {"sha": "a1", "ae": ME}})
        self.card("ABC-1032", resolved="2026-02-01T10:00:00.000+0000", history=[])
        got = self.read()
        self.assertEqual([(n["key"], n["basis"], n["day"]) for n in got["nodes"]],
                         [("ABC-1031", "included", "2026-03-05"), ("ABC-1032", "your work", "2026-02-01")])

    def test_evening_history_with_your_work_and_the_changelog_refines_the_date(self):
        from chitragupta import common
        self.ticket("ABC-1041", commits={"a1": {"sha": "a1", "ae": ME}})
        self.card("ABC-1041", history=[])
        common.write_json(common.hp("data", "jira", "_evening", "2026-03-10.json"), {"changelogs": [], "facts": {
            "status_history": [{"ticket": "ABC-1041", "time": "2026-03-10T10:00:00Z", "to": "Done"}]}})
        self.ticket("ABC-1042", commits={"a1": {"sha": "a1", "ae": ME}})  # resolution date 5th, Done move on the 3rd
        self.card("ABC-1042", history=[], status_history=[{"at": "2026-03-02T09:00:00+00:00", "to": "In Review"},
                                                          {"at": "2026-03-03T09:00:00+00:00", "to": "Done"}])
        self.assertEqual(self.nodes(), {"ABC-1041": ("your work", "evening history", "2026-03-10"),
                                        "ABC-1042": ("your work", "Jira card", "2026-03-03")})


class Helpers(ProgressCase):
    """progress.assigned_at / was_assigned on Jira's assignee changelog."""

    def test_assigned_at_and_was_assigned(self):
        from chitragupta import profile, progress
        pol = profile.Policy(self.cfg)
        hist = [change("2026-03-02T09:00:00+00:00", None, JIRA["id"]), change("2026-03-04T09:00:00+00:00", JIRA["id"], QA)]
        self.assertIsNone(progress.assigned_at(pol, [], "2026-03-05T10:00:00.000+0000"))
        self.assertFalse(progress.assigned_at(pol, hist, "2026-03-01T10:00:00.000+0000"))  # unassigned before
        self.assertTrue(progress.assigned_at(pol, hist, "2026-03-03T10:00:00.000+0000"))
        self.assertFalse(progress.assigned_at(pol, hist, "2026-03-05T10:00:00.000+0000"))
        self.assertTrue(progress.was_assigned(pol, "ABC-1001", {}, "2026-03-05T10:00:00.000+0000", hist))
        self.assertFalse(progress.was_assigned(pol, "ABC-1001", {}, "2026-03-01T10:00:00.000+0000", hist))


class Jobs(JiraBase):
    """The completions job's second call: jira_batch_get_changelogs with fields assignee,status."""

    def setUp(self):
        super().setUp()
        from chitragupta import mcpjobs
        from chitragupta.safety import commands
        mcpjobs.run = self._real_mcp[0]
        self.claude({SRV: mcp_atlassian()})
        self.runs, self.reply = [], ""
        real_exe, real_run = mcpjobs.claude_exe, commands.run
        self.addCleanup(setattr, mcpjobs, "claude_exe", real_exe)
        self.addCleanup(setattr, commands, "run", real_run)
        mcpjobs.claude_exe = lambda cfg: ["claude"]

        def fake_run(argv, purpose, cwd=None, input_text=None, timeout=120, env_extra=None, cfg=None):
            self.runs.append({"argv": list(argv), "reason": commands.reason(argv, purpose, cwd=cwd, cfg=cfg)})
            return 0, self.reply, ""
        commands.run = fake_run

    def cfgx(self):
        from chitragupta import common
        cfg = json.loads(json.dumps(common.load_config()))
        cfg.setdefault("profile", {}).update(email="developer@acme.test")
        return cfg

    SEARCH = {"issues": [{"key": "ABC-1001", "id": "11", "status": {"name": "Done"}, "assignee": {"account_id": QA},
                          "resolutiondate": "2026-03-05T10:00:00.000+0000"},
                         {"key": "ABC-1002", "id": "12", "status": {"name": "Done"}, "assignee": None,
                          "resolutiondate": "2026-03-06T10:00:00.000+0000"}]}
    CHANGES = [{"issue_id": "11", "changelogs": [
        {"created": "2026-03-04T09:00:00.000+0000", "author": {"display_name": "Dev Example", "email": "developer@acme.test"},
         "items": [{"field": "assignee", "from_id": "acct-1001", "from_string": "Dev Example", "to_id": QA,
                    "to_string": "QA Person"},
                   {"field": "status", "from_string": "In Progress", "to_string": "In Review"}]},
        {"created": "2026-03-02T09:00:00.000+0000", "author": {},
         "items": [{"field": "assignee", "from_id": None, "to_id": "acct-1001", "to_string": "Dev Example"}]},
        {"created": "2026-03-05T10:00:00.000+0000", "author": {},
         "items": [{"field": "status", "from_string": "In Review", "to_string": "Done"}]}]},
        {"issue_id": "12", "changelogs": []}]

    def test_changelog_call_parsed_and_stored(self):
        from chitragupta import common, mcpjobs
        self.reply = transcript([("jira_search", {}, wrapped(self.SEARCH)),
                                 ("jira_batch_get_changelogs", {}, wrapped(self.CHANGES))])
        got = mcpjobs.jira_completions(["ABC-1001", "ABC-1002"], self.cfgx(), {})
        self.assertEqual(sorted(got), ["ABC-1001", "ABC-1002"])
        run = self.runs[-1]
        self.assertIsNone(run["reason"])  # still passes the command guard
        task = json.dumps(run["argv"][run["argv"].index("-p") + 1])
        self.assertIn("jira_batch_get_changelogs exactly once", task)
        self.assertIn('issue_ids_or_keys=\\"ABC-1001,ABC-1002\\"', task)
        self.assertIn('fields=\\"assignee,status\\"', task)
        comp = common.read_json(common.hp("data", "jira", "ABC-1001.json"))["completion"]
        self.assertEqual([sorted(c) for c in comp["assignee_history"]], [["at", "from_id", "to_id"]] * 2)
        self.assertEqual([(c["from_id"], c["to_id"]) for c in comp["assignee_history"]],
                         [(None, "acct-1001"), ("acct-1001", QA)])  # oldest first
        self.assertEqual([s["to"] for s in comp["status_history"]], ["In Review", "Done"])
        self.assertEqual(common.parse_ts(comp["status_history"][-1]["at"]), common.parse_ts("2026-03-05T10:00:00Z"))
        self.assertEqual(comp["history_fields"], "assignee,status")
        text = json.dumps(comp)
        for name in ("Dev Example", "QA Person", "developer@acme.test"):
            self.assertNotIn(name, text)  # account ids only
        comp2 = common.read_json(common.hp("data", "jira", "ABC-1002.json"))["completion"]
        self.assertEqual(comp2["assignee_history"], [])  # read, no assignee changes

    def test_failed_changelog_keeps_the_search_and_says_why(self):
        from chitragupta import common, kbjobs, mcpjobs
        health = {}
        self.reply = transcript([("jira_search", {}, wrapped(self.SEARCH)),
                                 ("jira_batch_get_changelogs", {}, NOTICE.replace("jira_search", "changelogs"))])
        got = mcpjobs.jira_completions(["ABC-1001"], self.cfgx(), health)
        comp = got["ABC-1001"]["completion"]
        self.assertEqual((comp["status"], comp["resolutiondate"]), ("Done", "2026-03-05T10:00:00.000+0000"))
        self.assertNotIn("assignee_history", comp)
        self.assertIn("jira_batch_get_changelogs result too large", comp["changelog_error"])
        self.assertEqual(comp["history_tries"], 1)
        self.assertIn("jira_batch_get_changelogs", health["mcp"]["job_errors"]["jira-completions"]["error"])
        self.reply = transcript([("jira_search", {}, wrapped(self.SEARCH))])  # the call not made at all
        mcpjobs.jira_completions(["ABC-1001"], self.cfgx(), health)
        rec = common.read_json(common.hp("data", "jira", "ABC-1001.json"))
        self.assertEqual(rec["completion"]["history_tries"], 2)
        cfg = self.cfgx()
        cfg["profile"]["accounts"] = [{"provider": "jira", "instance": "jira.acme.test", "id": "acct-1001", "login": ""}]
        self.assertNotIn("assignee_history", kbjobs.card_needs(rec, cfg))  # asked at most HISTORY_TRIES times
        # a history read before is kept when a later changelog fails
        self.reply = transcript([("jira_search", {}, wrapped(self.SEARCH)),
                                 ("jira_batch_get_changelogs", {}, wrapped(self.CHANGES))])
        mcpjobs.jira_completions(["ABC-1001"], self.cfgx(), health)
        self.reply = transcript([("jira_search", {}, wrapped(self.SEARCH))])
        comp = mcpjobs.jira_completions(["ABC-1001"], self.cfgx(), health)["ABC-1001"]["completion"]
        self.assertEqual(len(comp["assignee_history"]), 2)
        self.assertNotIn("changelog_error", comp)


class Selection(Isolated, unittest.TestCase):
    """Done tickets whose completion block lacks the assignee history are asked once more; ownership is recorded from
    the changelog, bound to the confirmed account."""

    def setUp(self):
        self.isolate()
        write_config(self.home, {"ticket_prefixes": ["ABC"], "day_starts_at": "04:00",
                                 "profile": {"accounts": [JIRA], "timezone": "+00:00"}})
        from chitragupta import common, kbjobs, mcpjobs, store
        self.cfg = common.load_config()
        self.calls = []
        real = mcpjobs.jira_completions
        self.addCleanup(setattr, mcpjobs, "jira_completions", real)

        def fake(keys, cfg, health):
            self.calls.append(list(keys))
            out = {}
            for k in keys:
                path = common.hp("data", "jira", k + ".json")
                rec = common.read_json(path, {})
                comp = dict(rec["completion"], fetched_at=local_iso("2026-03-10", 10, 0),
                            assignee_history=[change("2026-03-02T09:00:00+00:00", None, JIRA["id"]),
                                              change("2026-03-04T09:00:00+00:00", JIRA["id"], QA)],
                            status_history=[{"at": "2026-03-05T10:00:00+00:00", "to": "Done"}])
                rec["completion"] = comp
                common.write_json(path, rec)
                out[k] = rec
            return out
        mcpjobs.jira_completions = fake
        for key, status in (("ABC-1001", "Done"), ("ABC-1002", "In Progress")):
            common.write_json(store.ticket_path(key), {"id": key})
            common.write_json(common.hp("data", "jira", key + ".json"), {"completion": {
                "status": status, "assignee": {"account_id": QA}, "resolutiondate": "2026-03-05T10:00:00.000+0000",
                "statuscategorychangedate": None, "fetched_at": local_iso("2026-03-09", 9, 0),
                "fields": mcpjobs.COMPLETION_FIELDS}})  # read by the batch before it asked for history
        self.st = store.Store()
        self.jobs = kbjobs.KBJobs(types.SimpleNamespace(cfg=self.cfg, store=self.st, health={"mcp": {}}))

    def test_done_without_history_asked_once_and_ownership_recorded(self):
        from chitragupta import common, kbjobs, profile, progress
        self.assertEqual(self.jobs.jira_completion_wanted(), ["ABC-1001"])  # the done one only
        st = {}
        self.assertEqual(self.jobs.jira_completion_batch("2026-03-10", st, lambda: 10), 1)
        self.assertEqual(self.calls, [["ABC-1001"]])
        self.assertEqual(self.jobs.jira_completion_wanted(), [])  # history read: not asked again
        self.assertEqual(self.jobs.jira_completion_batch("2026-03-11", st, lambda: 10), 0)
        self.assertEqual(self.jobs.jira_completion_batch("2026-03-10", {}, lambda: kbjobs.EVENING_RESERVE), 0)
        tk = self.st.ticket("ABC-1001")
        rows = [(h["at"][:10], h["state"], h["account"]) for h in tk["ownership"]["history"]]
        self.assertIn(("2026-03-02", "you", JIRA["id"]), rows)
        self.assertIn(("2026-03-04", "other", JIRA["id"]), rows)
        self.assertEqual(tk["ownership"]["state"], "other")  # the current state still comes from the assignee
        pol = profile.Policy(self.cfg)
        self.assertEqual(len(pol.ownership_of(tk)[1]), len(rows))  # all bound to the confirmed account
        self.assertTrue(progress.ticket_owned_at(pol, "ABC-1001", tk, "2026-03-03T10:00:00.000+0000"))
        self.assertFalse(progress.ticket_owned_at(pol, "ABC-1001", tk, "2026-03-05T10:00:00.000+0000"))
        self.assertEqual(profile.ownership_from_changelog(pol, tk, common.read_json(common.hp(
            "data", "jira", "ABC-1001.json"))["completion"]["assignee_history"]), 0)  # never added twice
        other = profile.Policy(dict(self.cfg, profile=dict(self.cfg["profile"], accounts=[dict(JIRA, id="acct-new")])))
        self.assertEqual(other.ownership_of(tk)[1], [])  # another confirmed account: none of it says anything


    def test_visible_not_done_tickets_are_read_for_status_history_after_the_done_ones(self):
        from chitragupta import common, kbjobs, mcpjobs, store
        common.write_json(store.ticket_path("ABC-1003"), {"id": "ABC-1003", "timeline": {"2026-03-04": {"minutes": 40}}})
        path = common.hp("data", "jira", "ABC-1003.json")
        common.write_json(path, {"completion": {
            "status": "Added to release branch", "assignee": {"account_id": QA}, "resolutiondate": None,
            "statuscategorychangedate": None, "fetched_at": local_iso("2026-03-08", 9, 0),
            "fields": mcpjobs.COMPLETION_FIELDS}})  # older than ABC-1001's read: done still comes first
        self.st = store.Store()
        self.jobs = kbjobs.KBJobs(types.SimpleNamespace(cfg=self.cfg, store=self.st, health={"mcp": {}}))
        # ABC-1002 (in progress, nothing of yours on it: outside) is never asked for its history
        self.assertEqual(self.jobs.jira_completion_wanted(), ["ABC-1001", "ABC-1003"])
        self.assertEqual(kbjobs.card_needs(common.read_json(path), self.cfg), ["status_history"])
        self.assertEqual(self.jobs.jira_completion_batch("2026-03-10", {}, lambda: 10), 1)
        self.assertEqual(self.calls, [["ABC-1001", "ABC-1003"]])  # the same batched job, the same caps
        self.assertEqual(self.jobs.jira_completion_wanted(), [])
        rec = common.read_json(path)
        rec.update(raw=wrapped({"key": "ABC-1003", "status": {"name": "Ready for UAT"}, "assignee": None}),
                   card={"found": True}, fields=mcpjobs.card_fields(self.cfg), fetched_at=local_iso("2026-03-11", 9, 0))
        common.write_json(path, rec)  # a newer card read shows another status: its history is read again
        self.assertEqual(self.jobs.jira_completion_wanted(), ["ABC-1003"])
        rec["completion"]["history_tries"] = mcpjobs.HISTORY_TRIES  # within the tries cap
        common.write_json(path, rec)
        self.assertEqual(self.jobs.jira_completion_wanted(), [])


if __name__ == "__main__":
    unittest.main()
