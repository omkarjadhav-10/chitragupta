"""A02: per-ticket Jira evidence (chitragupta/jiraevidence.py and mcpjobs.jira_worklog_tickets).

Synthetic data only (ABC-…, acme.test). The MCP transport is a stub that answers in the shape the mcp-atlassian server
uses; the drafts go through the real, unchanged reader (worklogattr.Evidence), so these tests also hold the
compatibility view to conservative minutes. No Jira, Slack, Git host or model is called.
"""
import datetime as dt
import json
import os
import unittest
from unittest.mock import patch

from tests.support import write_config
from tests.test_worklog_attribution import A, B, C, D, ME, at, iso
from tests.test_worklog_pipeline import Pipeline

DEV, DONE, TODO = "In Development", "Development Completed", "To Do"
BRANCH = "feature/" + A + "-cache"
OTHER = "jira-other"
CREATED = (8, 0)  # the fixtures' tickets exist before the work day's first turn


def issue(key, status=DEV, owner=ME, created=CREATED, **fields):
    """A row as mcp-atlassian returns it. created: (hh, mm) on the day, a raw value, or None (left out)."""
    row = {"id": key.split("-")[1], "key": key, "status": {"name": status, "category": "In Progress", "color": "blue"},
           "assignee": {"account_id": owner, "display_name": "Dev Example", "name": "Dev Example"}
           if owner else {"display_name": "Unassigned"}}
    if created is not None:
        row["created"] = iso(D, *created) if isinstance(created, tuple) else created
    return dict(row, **fields)


def moved(hh, mm, frm, to, **ids):
    return {"created": iso(D, hh, mm), "items": [dict({"field": "status", "from_string": frm, "to_string": to}, **ids)]}


def given(hh, mm, frm, to):
    return {"created": iso(D, hh, mm), "items": [{"field": "assignee", "from_id": frm, "to_id": to}]}


def history(key, *changes):
    """One entry of jira_batch_get_changelogs: the server names the issue by its id."""
    return {"issue_id": key.split("-")[1], "changelogs": list(changes)}


class Reader(Pipeline):
    def read(self, keys, issues, histories, during=None, search_input=None, history_input=None, extra=(),
             priority=None, server=None, answer=None, **page):
        """mcpjobs.jira_worklog_tickets over a stub transport that records what was asked and answers with `issues`,
        `histories` (None: the changelog call failed) and the page markers in `page` (answer: a whole other body)."""
        from chitragupta import common, mcpjobs
        self.asked = {}

        def stub(job, servers, reads, writes, task, schema, cfg, health, **kw):
            self.asked.update(job=job, servers=servers, task=task, runs=self.asked.get("runs", 0) + 1)
            srv = server or mcpjobs.server_name(cfg, "jira")
            dec = json.JSONDecoder()
            jql, _ = dec.raw_decode(task[task.index("jql=") + 4:])
            inp = {"jql": jql, "fields": task.split('fields="')[1].split('"')[0],
                   "limit": int(task.split("limit=")[1].split(" ")[0])}
            self.asked["jql"], self.asked["fields"] = jql, inp["fields"]
            body = dict({"issues": issues, "total": len(issues), "start_at": 0, "max_results": 50}, **page)
            body = {k: v for k, v in body.items() if v is not Ellipsis} if answer is None else answer
            calls = [{"name": mcpjobs.mcp_tool(srv, "jira_search"), "input": inp if search_input is None else
                      dict(inp, **search_input), "is_error": False, "result": json.dumps(body)}]
            if "issue_ids_or_keys=" in task:
                asked = task.split('issue_ids_or_keys="')[1].split('"')[0]
                self.asked["keys"] = asked.split(",")
                hin = {"issue_ids_or_keys": asked, "fields": "assignee,status"}
                hin = hin if history_input is None else dict(hin, **history_input)
                calls.append({"name": mcpjobs.mcp_tool(srv, "jira_batch_get_changelogs"), "input": hin,
                              "is_error": histories is None,
                              "result": "Error calling tool" if histories is None else json.dumps(histories)})
            calls += list(extra)
            if during:
                during()
            return {"calls": calls, "result": '{"done": true}'}

        self.health = {}
        kw = {} if priority is None else {"priority": priority}
        with patch.object(mcpjobs, "run", side_effect=stub):
            return mcpjobs.jira_worklog_tickets(common.load_config(), self.health, keys, **kw)

    def snapshot(self):
        from chitragupta import common, jiraevidence
        return jiraevidence.load(common.load_config())

    def reconfigure(self, change):
        from chitragupta import common
        cfg = common.read_json(common.wl("config.json"))
        change(cfg)
        write_config(self.home, cfg)

    def minutes(self):
        return self.jira_minutes(self.draft_as_entries())

    def draft_as_entries(self):
        return {"entries": [{"ticket": e["issue_key"], "minutes": e["minutes"]} for e in self.draft()["entries"]]}

    def pending(self):
        return sorted((h["state"], h["code"], h["minutes"]) for h in self.draft()["held"])


class SearchCoverage(Reader):
    """A02-AC01 (R04): what may count as the whole list of your tickets."""

    def coverage(self, issues=None, **page):
        rec = self.read([A], [issue(A)] if issues is None else issues, [history(A)], **page)
        return rec["coverage"]

    def test_answers_that_are_never_complete(self):
        rows50 = [issue("ABC-%d" % (1001 + i)) for i in range(50)]
        cases = {
            "continuation": dict(total=..., nextPageToken="more"),
            "continuation, simplified": dict(total=-1, next_page_token="more"),
            "token beside a matching total": dict(total=1, nextPageToken="more"),
            "isLast false": dict(total=..., isLast=False),
            "isLast false beside a matching total": dict(isLast=False),
            "total larger": dict(total=2),
            "total smaller": dict(total=0),
            "total not a number": dict(total="1"),
            "no completeness marker at all": dict(total=...),
            "capped page": dict(issues=rows50, total=-1),
            "server page smaller than asked": dict(total=-1, max_results=1),
            "errorMessages": dict(errorMessages=["The value is invalid"]),
            "error": dict(error="partial outage"),
            "warnings": dict(warningMessages=["An issue with key 'ABC-9' does not exist"]),
            "truncated": dict(truncated=True),
            "not from the first row": dict(start_at=50),
            "malformed row": dict(issues=[issue(A), "ABC-1002"], total=2),
            "row without a status": dict(issues=[issue(A), {"id": "1002", "key": B}], total=2),
            "same row twice": dict(issues=[issue(A), issue(A)], total=2),
        }
        for name, page in cases.items():
            with self.subTest(name):
                if os.path.exists(self.path()):
                    os.remove(self.path())
                cov = self.coverage(**page)
                self.assertEqual(cov["state"], "partial")
                self.assertTrue(cov["reasons"])
                rec = self.stored()
                self.assertIsNone(rec["last_complete_at"])
                self.assertIsNone(rec["read_at"])  # what the unchanged reader takes as the read's own time
                self.assertFalse(self.snapshot().candidates_complete(at(D, 10, 0))[0])
                self.assertEqual(A in rec["issues"], name != "same row twice")  # verified rows are kept

    def path(self):
        from chitragupta import worklogattr
        return worklogattr.tickets_path()

    def stored(self):
        from chitragupta import common
        return common.read_json(self.path())

    def test_a_proven_complete_single_row(self):
        for name, page in {"total": dict(total=1), "isLast": dict(total=..., isLast=True),
                           "a cloud page without a token": dict(total=-1)}.items():
            with self.subTest(name):
                cov = self.coverage(**page)
                self.assertEqual((cov["state"], cov["reasons"]), ("complete", []))
                self.assertTrue(cov["proof"])
                self.assertEqual(self.stored()["last_complete_at"], iso(D, 19, 30))
                self.assertTrue(self.snapshot().candidates_complete(at(D, 19, 0))[0])
        full = self.coverage(issues=[issue("ABC-%d" % (1001 + i)) for i in range(50)], total=50)
        self.assertEqual(full["state"], "complete")

    def test_a_partial_search_never_makes_the_only_visible_ticket_the_active_one(self):
        self.turn("s1", 10, 0, 30, "main")
        self.read([A], [issue(A)], [history(A)], total=..., nextPageToken="more")
        self.assertEqual(self.minutes(), {})
        self.assertEqual([p[0] for p in self.pending()], ["pending"])
        self.read([A], [issue(A)], [history(A)])
        self.assertEqual(self.minutes(), {A: 30})

    def test_a_partial_search_keeps_the_last_complete_watermark_and_its_rows(self):
        self.clock(D, 12, 0)
        self.read([A], [issue(A)], [history(A)])
        self.clock(D, 18, 0)
        rec = self.read([A, B], [issue(B)], [history(B)], isLast=False)
        self.assertEqual((rec["last_complete_at"], rec["last_attempt_at"]), (iso(D, 12, 0), iso(D, 18, 0)))
        self.assertEqual(rec["read_at"], iso(D, 12, 0))
        self.assertEqual(sorted(rec["issues"]), [A, B])
        self.assertTrue(rec["issues"][A]["match"])  # not seen in a partial page proves nothing: still asked for
        snap = self.snapshot()
        self.assertTrue(snap.candidates_complete(at(D, 12, 0))[0])
        self.assertFalse(snap.candidates_complete(at(D, 12, 1))[0])
        self.assertEqual(snap.facts_at(B, at(D, 17, 0))["state"], "known")  # a verified row of a partial read stays

    def test_a_failed_read_keeps_everything_that_was_verified(self):
        from chitragupta import mcpjobs
        self.clock(D, 12, 0)
        good = self.read([A], [issue(A)], [history(A)])
        self.clock(D, 18, 0)
        for answer in ({"issues": "not a list"}, {"error": "no permission"}, "Error calling tool", []):
            with self.assertRaises(mcpjobs.JobError) as e:
                self.read([A], [], [history(A)], answer=answer)
            self.assertTrue(e.exception.skip)
            rec = self.stored()
            self.assertEqual(rec["coverage"]["state"], "failed")
            self.assertEqual((rec["issues"], rec["last_complete_at"], rec["read_at"]),
                             (good["issues"], iso(D, 12, 0), iso(D, 12, 0)))
            self.assertEqual(rec["last_attempt_at"], iso(D, 18, 0))
            self.assertTrue(rec["error"])

    def test_only_the_exact_search_is_accepted(self):
        from chitragupta import mcpjobs
        for name, kw in {"another query": dict(search_input={"jql": "project = ABC"}),
                         "a narrowed query": dict(search_input={"projects_filter": "ABC"}),
                         "other fields": dict(search_input={"fields": "status"}),
                         "a smaller page": dict(search_input={"limit": 10}),
                         "a later page": dict(search_input={"start_at": 50}),
                         "another server": dict(server="somewhere-else")}.items():
            with self.subTest(name):
                with self.assertRaises(mcpjobs.JobError):
                    self.read([A], [issue(A)], [history(A)], **kw)
                self.assertFalse((self.stored() or {}).get("issues"))

    def test_a_search_error_beside_an_answer_is_partial(self):
        from chitragupta import common, mcpjobs
        srv = mcpjobs.server_name(common.load_config(), "jira")
        rec = self.read([A], [issue(A)], [history(A)], extra=[
            {"name": mcpjobs.mcp_tool(srv, "jira_search"), "input": {}, "is_error": True, "result": "timeout"}])
        self.assertEqual(rec["coverage"]["state"], "partial")

    def test_an_empty_answer(self):
        rec = self.read([], [], None)
        self.assertEqual((rec["coverage"]["state"], rec["issues"]), ("complete", {}))
        rec = self.read([A], [], [])  # the query names ABC-1001: an answer without any row can't be the whole list
        self.assertEqual(rec["coverage"]["state"], "partial")
        self.assertEqual(rec["histories"]["verified"], [])


class HistoryCoverage(Reader):
    """A02-AC02 (R05): each ticket's history stands on its own evidence."""

    def ev(self, key=A):
        from chitragupta import common, worklogattr
        return common.read_json(worklogattr.tickets_path())["issues"][key]["evidence"]

    def test_an_omitted_key_keeps_its_noon_transition_and_coverage(self):
        self.turn("s1", 10, 0, 30, BRANCH)
        self.turn("s2", 15, 0, 30, BRANCH)
        self.clock(D, 16, 0)
        gone = issue(A, "In Review")  # out of development at noon (into it, the turn before would count: test_late_status)
        self.read([A, C], [gone, issue(C)], [history(A, moved(12, 0, DEV, "In Review")), history(C)])
        self.assertEqual(self.minutes(), {A: 30})  # only the turn before noon
        before = self.ev()
        self.clock(D, 20, 0)
        rec = self.read([A, C], [gone, issue(C)], [history(C)])
        ev = self.ev()
        self.assertEqual((ev["history_state"], ev["last_verified_at"]), ("omitted", iso(D, 16, 0)))
        self.assertEqual((ev["status_history"], ev["verified_status"], ev["verified_owner"]),
                         (before["status_history"], before["verified_status"], before["verified_owner"]))
        self.assertEqual(ev["status_history"][0]["at"], iso(D, 12, 0))
        self.assertEqual(rec["histories"]["verified"], [C])
        self.assertEqual(rec["histories"]["missing"], [A])
        self.assertEqual(self.minutes(), {A: 30})
        snap = self.snapshot()
        self.assertEqual(snap.facts_at(A, at(D, 10, 0))["status"], DEV)
        self.assertEqual(snap.facts_at(A, at(D, 12, 0))["status"], "In Review")
        self.assertEqual(snap.facts_at(A, at(D, 16, 1))["state"], "unknown")  # an omission never extends coverage

    def test_verified_empty_then_failed_keeps_the_earlier_work_verifiable(self):
        self.turn("s1", 10, 0, 30, BRANCH)
        self.turn("s2", 18, 0, 30, BRANCH)
        self.clock(D, 12, 0)
        self.read([A], [issue(A)], [history(A)])
        self.assertEqual(self.ev()["history_state"], "verified_empty")
        self.clock(D, 20, 0)
        rec = self.read([A], [issue(A)], None)
        ev = self.ev()
        self.assertEqual((ev["history_state"], ev["last_verified_at"]), ("failed", iso(D, 12, 0)))
        self.assertTrue(rec["changelog_error"])
        self.assertEqual(self.snapshot().facts_at(A, at(D, 10, 0))["status"], DEV)
        self.assertEqual(self.minutes(), {A: 30})
        self.assertEqual(self.pending(), [("pending", "history", 30)])

    def test_todays_status_and_owner_never_replace_the_verified_ones(self):
        """Verified at noon: To Do and a colleague's. Later the search shows it yours and In Development, but no
        history: the morning stays what it was, the afternoon is unknown."""
        self.turn("s1", 10, 0, 30, BRANCH)
        self.turn("s2", 15, 0, 30, BRANCH)
        self.clock(D, 12, 0)
        self.read([A], [issue(A, TODO, OTHER)], [history(A)])
        self.clock(D, 20, 0)
        self.read([A], [issue(A)], [])
        ev = self.ev()
        self.assertEqual((ev["verified_status"]["name"], ev["verified_owner"]["id"]), (TODO, OTHER))
        self.assertEqual((ev["status"]["name"], ev["owner"]["id"]), (DEV, ME))
        f = self.snapshot().facts_at(A, at(D, 10, 0))
        self.assertEqual((f["status"], f["mine"]), (TODO, False))
        self.assertEqual(self.minutes(), {})
        # yours in the morning, a colleague's now: the morning stays yours
        self.clock(D, 12, 0)
        self.read([C], [issue(C)], [history(C)])
        self.clock(D, 20, 0)
        self.read([C], [issue(C, owner=OTHER)], [])
        self.assertIs(self.snapshot().facts_at(C, at(D, 10, 0))["mine"], True)
        from chitragupta import common, worklogattr
        self.assertEqual(worklogattr.Evidence(common.load_config()).state(C, at(D, 10, 0), at(D, 10, 30))[0], "dev")

    def test_an_empty_batch_verifies_no_key(self):
        self.turn("s1", 10, 0, 30, BRANCH)
        rec = self.read([A, C], [issue(A), issue(C)], [])
        self.assertEqual({self.ev(k)["history_state"] for k in (A, C)}, {"omitted"})
        self.assertEqual(rec["histories"]["verified"], [])
        self.assertTrue(rec["changelog_error"])
        self.assertIn("jira-worklog-tickets", self.health["mcp"]["job_errors"])
        self.assertEqual(self.minutes(), {})

    def test_contradictory_and_truncated_histories_are_unknown(self):
        noon = moved(12, 0, TODO, DEV)
        a_as_c = {"issue_id": "1001", "issue_key": C, "changelogs": []}
        cases = {
            "server says changes are missing": ([history(A, noon), {"truncated": True, "message": "cut"}], "truncated"),
            "cut entry": ([dict(history(A, noon), truncated=True)], "truncated"),
            "more pages of the entry": ([dict(history(A, noon), isLast=False)], "truncated"),
            "entry total larger": ([dict(history(A, noon), total=2)], "truncated"),
            "a gap in the chain": ([history(A, moved(9, 0, TODO, "In Review"), moved(12, 0, TODO, DEV))], "truncated"),
            "ends in another status": ([history(A, moved(12, 0, DEV, "In Review"))], "truncated"),
            "ends with another owner": ([history(A, given(12, 0, ME, OTHER))], "truncated"),
            "two different answers": ([history(A, noon), history(A)], "failed"),
            "id and key disagree": ([a_as_c], "failed"),
            "no changelogs list": ([{"issue_id": "1001"}], "failed"),
            "undated change": ([history(A, {"items": noon["items"]})], "failed"),
            "no offset": ([history(A, dict(noon, created=D + "T12:00:00"))], "failed"),
            "future change": ([history(A, dict(noon, created="2027-01-05T12:00:00+00:00"))], "failed"),
            "before creation": ([history(A, moved(7, 0, TODO, DEV))], "failed"),
            "not a list": ({"error": "x"}, "failed"),
        }
        self.turn("s1", 13, 0, 30, BRANCH)
        for name, (answer, state) in cases.items():
            with self.subTest(name):
                self.clear()
                rec = self.read([A], [issue(A)], answer)
                ev = self.ev()
                self.assertEqual((ev["history_state"], ev["last_verified_at"]), (state, None))
                self.assertTrue(ev["history_reason"])
                self.assertIs(rec["issues"][A]["history"], False)
                self.assertEqual(self.snapshot().facts_at(A, at(D, 13, 0))["state"], "unknown")
                self.assertEqual(self.minutes(), {})

    def clear(self):
        from chitragupta import worklogattr
        if os.path.exists(worklogattr.tickets_path()):
            os.remove(worklogattr.tickets_path())

    def test_a_later_answer_that_lost_a_verified_change_is_not_verified(self):
        self.clock(D, 13, 0)
        self.read([A], [issue(A)], [history(A, moved(12, 0, TODO, DEV))])
        self.clock(D, 20, 0)
        self.read([A], [issue(A)], [history(A)])
        ev = self.ev()
        self.assertEqual((ev["history_state"], ev["history_reason"], ev["last_verified_at"]),
                         ("failed", "lost_changes", iso(D, 13, 0)))
        self.assertEqual(len(ev["status_history"]), 1)

    def test_a_change_while_the_job_runs_is_not_a_contradiction(self):
        self.clock(D, 12, 0)
        self.read([A], [issue(A)], [history(A, moved(12, 1, DEV, DONE))], during=lambda: self.clock(D, 12, 2))
        ev = self.ev()
        self.assertEqual((ev["history_state"], ev["last_verified_at"], ev["verified_status"]["name"]),
                         ("verified", iso(D, 12, 0), DEV))

    def test_ids_keys_and_field_wrappers(self):
        row = {"id": "1001", "key": A.lower(), "fields": {
            "status": {"value": {"name": DEV, "id": "3"}}, "assignee": {"value": {"accountId": ME}},
            "created": {"value": iso(D, 8, 0)}}}
        change = {"created": iso(D, 9, 0).replace(":00+", ":00.250+"), "items": [
            {"field": "status", "fromString": TODO, "toString": DEV, "from": "1", "to": "3"}]}
        for ident in ({"issue_id": "1001"}, {"issue_id": 1001}, {"issue_key": A}, {"key": A}, {"issue_id": A},
                      {"issue_id": "1001", "issue_key": A}):
            with self.subTest(ident):
                self.clear()
                self.read([A], [row], [dict(ident, changelogs=[change])])
                ev = self.ev()
                self.assertEqual((ev["history_state"], ev["created_at"]), ("verified", iso(D, 8, 0)))
                self.assertEqual(ev["status_history"], [{"at": iso(D, 9, 0), "from": TODO, "to": DEV, "from_id": "1",
                                                         "to_id": "3"}])
                self.assertIs(self.snapshot().facts_at(A, at(D, 10, 0))["mine"], True)

    def test_a_history_batch_for_other_keys_or_fields_proves_nothing(self):
        for name, inp in {"other keys": {"issue_ids_or_keys": C}, "fewer fields": {"fields": "status"},
                          "a limit": {"limit": 1}}.items():
            with self.subTest(name):
                self.clear()
                rec = self.read([A], [issue(A)], [history(A)], history_input=inp)
                self.assertNotIn(self.ev()["history_state"], ("verified", "verified_empty"))
                self.assertEqual(rec["histories"]["verified"], [])


class Creation(Reader):
    """A02-AC03 (R06): the time a ticket came into being. 10:00 (before), 13:45-14:15 (across), 14:15 (after)."""

    def created(self, value, **kw):
        from chitragupta import common, worklogattr
        if os.path.exists(worklogattr.tickets_path()):
            os.remove(worklogattr.tickets_path())
        self.read([A], [issue(A, created=value, **kw)], [history(A)])
        return common.read_json(worklogattr.tickets_path())["issues"][A]["evidence"]

    def test_creation_at_14_with_an_offset_and_a_wrapped_field(self):
        t = at(D, 14, 0)
        jira = t.astimezone(dt.timezone(dt.timedelta(hours=5, minutes=30))).strftime("%Y-%m-%dT%H:%M:%S.123%z")
        server = t.strftime("%Y-%m-%d %H:%M:%S %Z")  # how mcp-atlassian prints it: its own zone, by name
        utc = t.astimezone(dt.timezone.utc)
        for value in (jira, {"value": jira}, server, {"value": server}, utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                      utc.strftime("%Y-%m-%d %H:%M:%S UTC")):
            with self.subTest(value):
                ev = self.created(value)
                self.assertEqual((ev["created_state"], ev["created_at"]), ("verified", iso(D, 14, 0)))
                snap = self.snapshot()
                self.assertEqual(snap.facts_at(A, at(D, 10, 0))["state"], "before_creation")
                self.assertEqual(snap.facts_at(A, at(D, 13, 59))["state"], "before_creation")
                self.assertEqual(snap.facts_at(A, at(D, 14, 0))["state"], "known")
                self.assertEqual(snap.facts_at(A, at(D, 14, 15))["status"], DEV)
                self.assertIn(at(D, 14, 0), snap.cuts(A))
        self.assertIn("created", self.asked["fields"].split(","))

    def test_the_drafts_minutes_for_the_three_intervals(self):
        for (hh, mm), want in {(10, 0): {}, (13, 45): {A: 15}, (14, 15): {A: 30}}.items():
            for branch in ("main", BRANCH):  # inferred as your only ticket, and named by its own branch
                with self.subTest(at=(hh, mm), branch=branch):
                    from chitragupta import common
                    raw = common.wl("raw", D, "s1.jsonl")
                    if os.path.exists(raw):
                        os.remove(raw)
                    self.turn("s1", hh, mm, 30, branch)
                    self.created((14, 0))
                    self.assertEqual(self.minutes(), want)

    def test_an_unusable_creation_time_is_explicit_and_conservative(self):
        self.turn("s1", 10, 0, 30, BRANCH)
        for name, value, state in (("missing", None, "missing"), ("empty", "", "missing"),
                                   ("a word", "yesterday", "invalid"), ("a number", 1762246800, "invalid"),
                                   ("no offset", D + "T08:00:00", "invalid"),
                                   ("an unknown zone", D + " 08:00:00 Nowhere Standard Time", "invalid"),
                                   ("the future", "2027-01-05T08:00:00+00:00", "future")):
            with self.subTest(name):
                ev = self.created(value)
                self.assertEqual((ev["created_state"], ev["created_at"]), (state, None))
                f = self.snapshot().facts_at(A, at(D, 10, 0))
                self.assertEqual((f["state"], f["reason"]), ("unknown", "created_" + state))
                self.assertEqual(self.minutes(), {})

    def test_an_earlier_dated_change_proves_the_ticket_existed(self):
        self.turn("s1", 10, 0, 30, BRANCH)
        self.read([A], [issue(A, created=None)], [history(A, moved(9, 0, TODO, DEV))])
        self.assertEqual(self.snapshot().facts_at(A, at(D, 10, 0))["status"], DEV)
        self.assertEqual(self.snapshot().facts_at(A, at(D, 8, 59))["state"], "unknown")
        self.assertEqual(self.minutes(), {A: 30})

    def test_a_verified_creation_survives_an_answer_without_it(self):
        self.created((14, 0))
        self.clock(D, 19, 45)
        rec = self.read([A], [issue(A, created=None)], [history(A)])
        ev = rec["issues"][A]["evidence"]
        self.assertEqual((ev["created_state"], ev["created_at"]), ("verified", iso(D, 14, 0)))


class ScopeBinding(Reader):
    """A02-AC04 (R03 support): evidence belongs to the source, accounts and projects it was read for."""

    def late(self, change):
        from chitragupta import mcpjobs
        self.clock(D, 12, 0)
        self.read([A], [issue(A)], [history(A)])
        before = self.stored()
        self.clock(D, 18, 0)
        with self.assertRaises(mcpjobs.JobError) as e:
            self.read([A], [issue(A, DONE)], [history(A, moved(15, 0, DEV, DONE))], during=change)
        self.assertTrue(e.exception.skip)
        return before, self.stored()

    def stored(self):
        from chitragupta import common, worklogattr
        return common.read_json(worklogattr.tickets_path())

    def test_a_result_that_arrives_after_a_change_is_not_published(self):
        def account(cfg):
            cfg["profile"]["accounts"][0]["id"] = "jira-me-2"

        def projects(cfg):
            cfg["profile"]["jira_projects"] = ["XYZ"]

        def statuses(cfg):
            cfg["jira_worklog"]["attribution"]["dev_statuses"] = ["Coding"]
        for change in (account, projects, statuses):
            with self.subTest(change.__name__):
                from chitragupta import common
                saved = common.read_json(common.wl("config.json"))
                before, after = self.late(lambda: self.reconfigure(change))
                self.assertEqual((after["issues"], after["read_at"], after["last_complete_at"]),
                                 (before["issues"], before["read_at"], before["last_complete_at"]))
                self.assertFalse(self.snapshot().eligible)
                self.assertEqual(self.snapshot().issues, {})
                write_config(self.home, saved)

    def source(self, url):
        return {"mcpServers": {"mcp-atlassian": {"command": "uvx", "args": ["mcp-atlassian"], "env": {"JIRA_URL": url}}}}

    def test_a_source_that_changes_mid_read(self):
        from chitragupta import mcpjobs
        mcpjobs.claude_json = lambda: self.source("https://acme.test")

        def change():
            mcpjobs.claude_json = lambda: self.source("https://acme.test/other")
        before, after = self.late(change)
        self.assertEqual(after["issues"], before["issues"])
        self.assertEqual(self.snapshot().issues, {})

    def test_a_run_that_lost_the_agent_lock_writes_nothing(self):
        from chitragupta import agent, mcpjobs
        lock = agent.Lock()
        self.assertTrue(lock.acquire())
        self.addCleanup(lambda: os.path.exists(lock.path) and os.remove(lock.path))
        self.clock(D, 12, 0)
        self.read([A], [issue(A)], [history(A)])  # refreshed, still ours: published
        before = self.stored()
        self.clock(D, 18, 0)

        def taken():
            with open(lock.path, "w", encoding="utf-8") as f:
                f.write("another run")
        with self.assertRaises(mcpjobs.JobError):
            self.read([A], [issue(A)], [history(A)], during=taken)
        self.assertEqual(self.stored(), before)

    def test_only_the_accounts_of_the_resolved_instance_are_used(self):
        from chitragupta import mcpjobs
        mcpjobs.claude_json = lambda: self.source("https://acme.test")
        self.reconfigure(lambda cfg: cfg["profile"]["accounts"].append(
            {"provider": "jira", "instance": "other.test", "id": "jira-elsewhere"}))
        rec = self.read([A], [issue(A, owner="jira-elsewhere")], [history(A)])
        self.assertNotIn("jira-elsewhere", self.asked["jql"])
        self.assertIs(rec["issues"][A]["assignee_me"], False)
        mcpjobs.claude_json = lambda: self.source("https://third.test")
        with self.assertRaises(mcpjobs.JobError) as e:
            self.read([A], [issue(A)], [history(A)])
        self.assertTrue(e.exception.skip)
        self.assertNotIn("runs", self.asked)  # no call is spent on it

    def test_a_removed_project_never_returns_through_retained_history(self):
        self.turn("s1", 10, 0, 30, BRANCH)
        self.clock(D, 12, 0)
        self.read([A], [issue(A)], [history(A)])
        self.reconfigure(lambda cfg: cfg["profile"].update(jira_projects=["XYZ"]))
        for hour in (13, 14):
            self.clock(D, hour, 0)
            rec = self.read([A, "XYZ-1"], [issue("XYZ-1")], [history("XYZ-1")])
            self.assertEqual(self.asked["keys"], ["XYZ-1"])
            self.assertEqual(sorted(rec["issues"]), ["XYZ-1"])
            self.assertEqual(rec["retained"][A]["reason"], "project_out_of_scope")  # kept, for display only
            self.assertEqual(rec["retained"][A]["evidence"]["last_verified_at"], iso(D, 12, 0))
            self.assertNotIn(A, self.snapshot().issues)
            self.assertNotIn(A, self.minutes())
        # back in scope: retained history is still no evidence until Jira is read for it again
        self.reconfigure(lambda cfg: cfg["profile"].update(jira_projects=["ABC", "XYZ"]))
        self.clock(D, 15, 0)
        rec = self.read([A], [issue(A)], None)
        self.assertIsNone(rec["issues"][A]["evidence"]["last_verified_at"])
        self.assertEqual(self.minutes(), {})
        self.read([A], [issue(A)], [history(A)])
        self.assertEqual(self.minutes(), {A: 30})

    def test_another_account_never_inherits_the_history(self):
        self.read([A], [issue(A)], [history(A)])
        self.reconfigure(lambda cfg: cfg["profile"]["accounts"][0].update(id="jira-me-2"))
        rec = self.read([A], [issue(A, owner="jira-me-2")], None)
        self.assertIsNone(rec["issues"][A]["evidence"]["last_verified_at"])


class KeySelection(Reader):
    """A02-AC05 (R12 support): the caller's order survives the 40-key batch."""

    def test_the_41st_sorted_key_first_is_asked_for(self):
        keys = ["ABC-%d" % (1100 + i) for i in range(41)]
        rest = keys[:40]
        rec = self.read(rest, [issue(k) for k in keys], [history(k) for k in [keys[40]] + rest[:39]],
                        priority=[keys[40]])
        self.assertEqual(self.asked["keys"], [keys[40]] + rest[:39])
        self.assertEqual(rec["selected_keys"], [keys[40]] + rest[:39])
        self.assertEqual(rec["histories"]["verified"], [keys[40]] + rest[:39])
        self.assertEqual((rec["histories"]["missing"], rec["histories"]["deferred"]), ([rest[39]], [rest[39]]))
        self.assertEqual(rec["issues"][rest[39]]["evidence"]["history_state"], "not_requested")
        self.assertEqual(self.asked["runs"], 1)
        # a plain ordered list keeps its order too; a set has none, so it is sorted
        self.read([keys[40]] + rest, [], [])
        self.assertEqual(self.asked["keys"][0], keys[40])
        self.read(set(keys), [], [])
        self.assertEqual(self.asked["keys"], keys[:40])

    def test_the_selector(self):
        from chitragupta import jiraevidence
        got = jiraevidence.select_keys(["abc-3", "ABC-1", "ABC-3", "nonsense", None], ["ABC-2", "ABC-1", "XYZ-1"],
                                       limit=2, allowed=lambda k: k.startswith("ABC-"))
        self.assertEqual(got, {"selected": ["ABC-3", "ABC-1"], "deferred": ["ABC-2"]})
        self.assertEqual(len(jiraevidence.select_keys(["ABC-%d" % i for i in range(1, 99)], limit=999)["selected"]), 40)

    def test_a_key_asked_for_later_keeps_its_own_coverage(self):
        self.clock(D, 12, 0)
        self.read([A], [issue(A), issue(C)], [history(A)])
        self.clock(D, 18, 0)
        rec = self.read([C], [issue(A), issue(C)], [history(C)])
        ev = {k: rec["issues"][k]["evidence"] for k in (A, C)}
        self.assertEqual((ev[A]["last_verified_at"], ev[C]["last_verified_at"]), (iso(D, 12, 0), iso(D, 18, 0)))
        self.assertIs(rec["issues"][A]["history"], False)  # known to noon only, though the search is newer
        self.assertEqual(rec["histories"]["missing"], [])

    def test_cards_and_active_assignments_are_untouched(self):
        from chitragupta import common
        card, active = common.hp("data", "jira", A + ".json"), common.wl("cache", "jira-active.json")
        common.write_json(card, {"key": A, "raw": {"key": A}, "completion": {"status": DEV}})
        common.write_json(active, {"binding": "x", "rows": []})
        before = [common.read_text(p) for p in (card, active)]
        self.read([A], [issue(A, DONE)], [history(A, moved(12, 0, DEV, DONE))])
        self.assertEqual([common.read_text(p) for p in (card, active)], before)


# The record of a noon read as versions before A02 wrote it (`history` true on an empty list is what the old reader
# also wrote for a key the batch left out, so it is no proof).
LEGACY = {"v": 1, "read_at": iso(D, 12, 0), "binding": ME, "jql": "…", "error": None,
          "statuses": {"dev": [DEV.lower()], "completed": [DONE.lower()]}, "reads": {}, "issues": {
              A: {"status": DEV, "status_id": "", "assignee_me": True, "match": True, "seen_at": iso(D, 12, 0),
                  "history": True, "history_at": iso(D, 12, 0), "assignee_history": [],
                  "status_history": [{"at": iso(D, 9, 0), "from": TODO, "to": DEV, "from_id": "", "to_id": ""}]},
              C: {"status": DEV, "status_id": "", "assignee_me": True, "match": True, "seen_at": iso(D, 12, 0),
                  "history": True, "history_at": iso(D, 12, 0), "assignee_history": [], "status_history": []}}}


class Scheduled(Reader):
    """The background step, unchanged: what it passes and what it reads back."""

    def test_the_tick_asks_once_and_a_partial_search_is_one_spent_read(self):
        from chitragupta import mcpjobs
        a, real = self.agent(), mcpjobs.jira_worklog_tickets
        self.turn("s1", 10, 0, 30, BRANCH)
        got = []

        def job(cfg, health, keys, priority=()):
            keys = [*priority, *keys]
            got.append(keys)
            with patch.object(mcpjobs, "jira_worklog_tickets", real):
                return self.read(keys, [issue(A)], [history(A)], isLast=False)
        st = {}
        with patch.object(mcpjobs, "jira_worklog_tickets", side_effect=job):
            self.assertEqual(a.jobs.worklog_tickets(D, st), 1)
            self.assertEqual(a.jobs.worklog_tickets(D, st), 0)  # not again before its refresh gap
        self.assertEqual(got, [[A]])
        from chitragupta import common, worklogattr
        self.assertEqual(common.read_json(worklogattr.tickets_path())["reads"], {D: 1})
        self.assertEqual(self.minutes(), {A: 30})  # the branch names it and its own history is complete (A07)
        self.turn("s2", 11, 0, 30, "main", repo="C:/work/other")  # nothing names a ticket there: not "your only one"
        self.assertEqual(self.minutes(), {A: 30})


class LegacyRecord(Reader):
    def seed(self, **kw):
        from chitragupta import common, worklogattr
        common.write_json(worklogattr.tickets_path(), dict(LEGACY, **kw))

    def test_the_decoder_reads_an_old_record_conservatively(self):
        self.seed()
        snap = self.snapshot()
        self.assertTrue(snap.eligible and snap.legacy)
        self.assertFalse(snap.candidates_complete(at(D, 10, 0))[0])  # its search proved nothing about completeness
        self.assertEqual(snap.facts_at(A, at(D, 10, 0))["status"], DEV)
        self.assertEqual(snap.facts_at(A, at(D, 8, 0))["state"], "unknown")
        self.assertEqual(snap.facts_at(C, at(D, 10, 0))["state"], "unknown")
        self.seed(binding="someone")
        self.assertEqual((self.snapshot().eligible, self.snapshot().issues), (False, {}))

    def test_the_first_new_read_backs_the_old_record_up_once(self):
        from chitragupta import common, worklogattr
        self.seed()
        old = common.read_text(worklogattr.tickets_path())
        self.clock(D, 18, 0)
        with patch.object(common, "write_json", side_effect=OSError("interrupted")):  # after the backup
            with self.assertRaises(OSError):
                self.read([A, C], [issue(A), issue(C)], None)
        self.assertEqual(common.read_text(worklogattr.tickets_path()), old)
        for _ in range(2):
            rec = self.read([A, C], [issue(A), issue(C)], None)
        folder = common.wl("backups", "jira-evidence")
        self.assertEqual(len(os.listdir(folder)), 1)
        self.assertEqual(common.read_text(os.path.join(folder, os.listdir(folder)[0])), old)
        ev = rec["issues"][A]["evidence"]
        self.assertEqual((rec["v"], ev["last_verified_at"], ev["verified_from"]), (2, iso(D, 12, 0), "legacy"))
        self.assertIsNone(rec["issues"][C]["evidence"]["last_verified_at"])

    def test_a_damaged_record_proves_nothing_and_does_not_stop_the_read(self):
        from chitragupta import common, worklogattr
        for rec in ([], {"v": "x", "issues": []}, {"v": 2, "issues": {A: {"seen_at": iso(D, 12, 0), "evidence": {}}}},
                    {"v": 2, "issues": {A: 1}, "retained": [], "reads": []}):
            with self.subTest(rec):
                common.write_json(worklogattr.tickets_path(), rec)
                self.assertEqual(self.snapshot().issues, {})
                rec = self.read([A], [issue(A)], [history(A)])
                self.assertEqual(rec["issues"][A]["evidence"]["history_state"], "verified_empty")

    def test_history_of_another_account_or_project_is_not_authorized(self):
        self.seed(binding="someone")
        rec = self.read([A], [issue(A)], None)
        self.assertIsNone(rec["issues"][A]["evidence"]["last_verified_at"])
        self.assertEqual(rec["retained"][C]["reason"], "scope_changed")


class Parity(Reader):
    """The example record handed to A07 and A08: one read, decoded, beside what the unchanged reader answers."""

    def example(self):
        self.read([A, B], [issue(A, created=(14, 0)), issue(B, owner=OTHER)],
                  [history(A, moved(15, 0, TODO, DEV)), history(B)])
        return self.snapshot()

    def test_the_decoder_and_the_unchanged_reader_agree(self):
        from chitragupta import common, worklogattr
        snap = self.example()
        ev = worklogattr.Evidence(common.load_config())
        want = {(10, 0): ("before_creation", "other"), (14, 15): ("known", "other"), (15, 0): ("known", "dev"),
                (19, 0): ("known", "dev"), (19, 31): ("unknown", None)}
        for (hh, mm), (state, kind) in want.items():
            t = at(D, hh, mm)
            self.assertEqual(snap.facts_at(A, t)["state"], state, (hh, mm))
            self.assertEqual(ev.state(A, t, t)[0], kind, (hh, mm))
        self.assertIs(snap.facts_at(B, at(D, 15, 0))["mine"], False)
        self.assertEqual(ev.state(B, at(D, 15, 0), at(D, 15, 0))[0], "not-mine")
        self.assertEqual(snap.cuts(A), [at(D, 14, 0), at(D, 15, 0), at(D, 19, 30)])

    def test_the_published_shape(self):
        self.example()
        from chitragupta import common, jiraevidence, worklogattr
        rec = common.read_json(worklogattr.tickets_path())
        self.assertLessEqual({"v", "read_at", "binding", "jql", "error", "statuses", "issues", "reads",  # as before
                              "scope_key", "source_key", "last_attempt_at", "last_complete_at", "coverage",
                              "selected_keys", "histories", "retained"}, set(rec))
        row = rec["issues"][A]
        self.assertLessEqual({"status", "status_id", "assignee_me", "match", "history", "status_history",
                              "assignee_history", "seen_at", "evidence"}, set(row))
        self.assertEqual(set(row["evidence"]), set(jiraevidence.EVIDENCE))
        self.assertEqual(set(jiraevidence.EVIDENCE), {
            "issue_id", "scope_key", "source_key", "observed_at", "first_observed_at", "status", "owner", "created_at",
            "created_state", "last_verified_at", "verified_from", "verified_status", "verified_owner", "status_history",
            "assignee_history", "history_state", "history_reason", "history_checked_at"})
        self.assertNotIn("Dev Example", json.dumps(rec))  # account ids only
        self.assertNotIn("acme.test", json.dumps(rec))


if __name__ == "__main__":
    unittest.main()
