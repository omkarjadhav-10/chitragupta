"""Why the personal ticket map was empty, fixed at each source: large Jira results arrive inline (MAX_MCP_OUTPUT_TOKENS)
or are read from the stream, and a lost one is named; a Jira server still connecting is retried later that evening; the
Jira account lookup unwraps its result and falls back to "me"; cards ask for the assignee and resolution date and old
cards are read again once; the map falls back to a done card and explains an empty page. Synthetic data only (ABC-…,
*.acme.test)."""
import json
import os
import types
import unittest
from unittest import mock

from tests.support import Isolated, local_iso, write_config
from tests.test_jira_server_resolve import Base as JiraBase, mcp_atlassian
from tests.test_progress import Case as ProgressCase, JIRA, NOW

SRV = "jira"
NOTICE = ("Error: result (72,435 characters) exceeds maximum allowed tokens. Output has been saved to "
          "C:\\Users\\dev\\.claude\\projects\\sandbox\\s1\\tool-results\\mcp-jira-jira_search-1.txt.\n"
          "Format: JSON with schema: {result: string}")
# what Claude Code shows instead of a result over about 50,000 characters, whatever MAX_MCP_OUTPUT_TOKENS says
MOVED = ("<persisted-output>\nOutput too large (52.6KB). Full output saved to: C:\\Users\\dev\\.claude\\projects\\"
         "sandbox\\s1\\tool-results\\toolu_1.txt\n\nPreview (first 2KB):\n%s\n...\n</persisted-output>")


def transcript(calls, status="connected"):
    """stream-json of `calls` [(tool, input, content[, tool_use_result])] on the Jira server, ending in {"done": true}.
    """
    ev = [{"type": "system", "subtype": "init", "tools": [], "mcp_servers": [{"name": SRV, "status": status}]}]
    for i, (tool, inp, content, *whole) in enumerate(calls):
        ev.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t%d" % i, "name": "mcp__%s__%s" % (SRV, tool), "input": inp}]}})
        ev.append({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t%d" % i, "content": content}]}})
        if whole:
            ev[-1]["tool_use_result"] = whole[0]
    ev.append({"type": "result", "subtype": "success", "usage": {"input_tokens": 5, "output_tokens": 1},
               "total_cost_usd": 0.0, "result": '{"done": true}'})
    return "\n".join(json.dumps(e) for e in ev)


def wrapped(obj):
    """mcp-atlassian's text result as Claude Code passes it: {"result": "<json>"}."""
    return json.dumps({"result": json.dumps(obj)})


SEARCH = {"issues": [{"key": "ABC-1001", "id": "1", "comments": [], "worklog": {"worklogs": []}}]}
CHANGES = [{"issue_id": "1", "changelogs": [{"created": "2026-03-10T10:00:00.000+0000", "author": {},
                                             "items": [{"field": "status", "from_string": "Review",
                                                        "to_string": "Done"}]}]}]


class Jobs(JiraBase):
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
            self.runs.append({"argv": list(argv), "env": dict(env_extra or {}), "purpose": purpose,
                              "reason": commands.reason(argv, purpose, cwd=cwd, cfg=cfg)})
            return 0, self.reply, ""
        commands.run = fake_run

    def cfgx(self, **mcp):
        from chitragupta import common
        cfg = json.loads(json.dumps(common.load_config()))
        cfg.setdefault("mcp", {}).update(mcp)
        cfg.setdefault("profile", {}).update(email="developer@acme.test")
        return cfg

    def evening(self, cfg=None, health=None):
        from chitragupta import mcpjobs
        return mcpjobs.jira_evening("2026-03-10", ["ABC-1001"], cfg or self.cfgx(), health if health is not None else {})

    # ---- 1. large results
    def test_job_env_asks_for_inline_results_through_the_command_guard(self):
        from chitragupta import common
        self.reply = transcript([("jira_search", {}, wrapped(SEARCH)), ("jira_batch_get_changelogs", {}, wrapped(CHANGES))])
        facts = self.evening()
        run = self.runs[-1]
        self.assertEqual(run["purpose"], "claude")
        self.assertIsNone(run["reason"])  # the argv still passes the command guard
        self.assertEqual(run["env"]["MAX_MCP_OUTPUT_TOKENS"], "150000")
        task = run["argv"][run["argv"].index("-p") + 1]
        self.assertIn('fields=\\"status\\"', json.dumps(task))  # changelogs of the status field only
        self.assertEqual([c["to"] for c in facts["status_history"]], ["Done"])
        self.assertIsNotNone(common.read_json(common.hp("data", "jira", "_evening", "2026-03-10.json"))["changelogs"])
        self.evening(self.cfgx(max_output_tokens=60000))
        self.assertEqual(self.runs[-1]["env"]["MAX_MCP_OUTPUT_TOKENS"], "60000")
        self.evening(self.cfgx(max_output_tokens=10))
        self.assertEqual(self.runs[-1]["env"]["MAX_MCP_OUTPUT_TOKENS"], "25000")  # clamped

    def test_lost_oversized_result_is_named(self):
        from chitragupta import mcpjobs
        self.reply = transcript([("jira_search", {}, NOTICE), ("jira_batch_get_changelogs", {}, wrapped(CHANGES))])
        health = {}
        with self.assertRaises(mcpjobs.JobError) as cm:
            self.evening(health=health)
        self.assertEqual(str(cm.exception), "jira_search result too large (72,435 characters) and its saved copy was gone")
        self.assertNotIn("done", str(cm.exception))
        self.assertIn("too large", health["mcp"]["job_errors"]["jira-evening"]["error"])

    def test_lost_changelogs_keep_the_rest_and_say_why(self):
        from chitragupta import common
        self.reply = transcript([("jira_search", {}, wrapped(SEARCH)),
                                 ("jira_batch_get_changelogs", {}, NOTICE.replace("jira_search", "changelogs"))])
        self.evening()
        rec = common.read_json(common.hp("data", "jira", "_evening", "2026-03-10.json"))
        self.assertIsNone(rec["changelogs"])  # the map and progress read no history from this day
        self.assertIn("jira_batch_get_changelogs result too large", rec["changelogs_error"])

    def test_parse_stream_marks_only_the_notice(self):
        from chitragupta import mcpjobs
        res = mcpjobs.parse_stream(transcript([("jira_search", {}, NOTICE), ("jira_get_issue", {}, '"saved"')]))
        self.assertEqual([c["oversized"] for c in res["calls"]], [True, False])
        self.assertEqual(mcpjobs.tool_results(res, "jira_search"), [])

    def test_a_result_moved_to_a_file_is_read_from_the_stream(self):
        """Over about 50,000 characters the model gets a preview and the file is gone with the job, but the stream line
        keeps the whole answer. So the evening's search and history are all there."""
        from chitragupta import common, mcpjobs
        rows = dict(SEARCH, issues=SEARCH["issues"] + [
            {"key": "ABC-%d" % n, "id": str(n), "comments": [], "worklog": {"worklogs": []}, "summary": "case " * 60}
            for n in range(2001, 2201)])
        found, moves = wrapped(rows), wrapped(CHANGES)
        self.assertGreater(len(found), 50000)
        self.reply = transcript([
            ("jira_search", {}, MOVED % found[:2000], {"content": found, "structuredContent": {"result": "…"}}),
            ("jira_batch_get_changelogs", {}, MOVED % moves[:80], {"content": moves})])
        health = {}
        facts = self.evening(health=health)
        self.assertEqual([c["to"] for c in facts["status_history"]], ["Done"])
        rec = common.read_json(common.hp("data", "jira", "_evening", "2026-03-10.json"))
        self.assertIsNotNone(rec["changelogs"])
        self.assertIsNone(rec.get("changelogs_error"))
        self.assertEqual((health["mcp"].get("job_errors") or {}).get("jira-evening"), None)
        res = mcpjobs.parse_stream(self.reply)
        self.assertEqual([(c["result"], c["is_error"], c["oversized"]) for c in res["calls"]],
                         [(found, False, False), (moves, False, False)])

    def test_only_the_whole_answer_stands_in_for_the_notice(self):
        from chitragupta import mcpjobs
        text, notice = wrapped(CHANGES), MOVED % "{"
        for name, whole, got in (
                ("text", text, text), ("text blocks", {"content": [{"type": "text", "text": text}]}, text),
                ("only text blocks", [{"type": "text", "text": text}], text),
                ("only the notice again", {"content": notice}, None), ("the other notice", NOTICE, None),
                ("no content", {"structuredContent": {}}, None), ("empty", {"content": ""}, None), ("null", None, None),
                ("an unknown shape", {"content": {"text": text}}, None), ("a number", 7, None)):
            with self.subTest(name):
                call, = mcpjobs.parse_stream(transcript([("jira_search", {}, notice, whole)]))["calls"]
                self.assertEqual((call["result"], call["oversized"]), (got or notice, got is None))
        both = [json.loads(line) for line in transcript([("jira_search", {}, notice, {"content": text}),
                                                         ("jira_get_issue", {}, notice)]).splitlines()]
        both[2]["message"]["content"] += both.pop(4)["message"]["content"]  # two answers on one line: whose text is it?
        res = mcpjobs.parse_stream("\n".join(json.dumps(e) for e in [both[0], both[1], both[3], both[2]] + both[4:]))
        self.assertEqual([c["oversized"] for c in res["calls"]], [True, True])

    def test_a_large_error_read_from_the_stream_stays_an_error(self):
        from chitragupta import mcpjobs
        said = "Error calling tool: " + "gateway " * 9000
        lines = [json.loads(x) for x in transcript([("jira_search", {}, MOVED % said[:2000], said)]).splitlines()]
        lines[2]["message"]["content"][0]["is_error"] = True
        res = mcpjobs.parse_stream("\n".join(json.dumps(x) for x in lines))
        self.assertEqual([(c["result"], c["is_error"], c["oversized"]) for c in res["calls"]], [(said, True, False)])
        self.assertEqual(mcpjobs.tool_results(res, "jira_search"), [])

    def test_an_answer_in_full_is_taken_as_the_model_saw_it(self):
        from chitragupta import mcpjobs
        seen = wrapped(SEARCH)
        call, = mcpjobs.parse_stream(transcript([("jira_search", {}, seen, {"content": "something else"})]))["calls"]
        self.assertEqual((call["result"], call["oversized"]), (seen, False))

    # ---- 2. a server still connecting
    def test_pending_server_is_transient_and_answered_tools_count_as_connected(self):
        from chitragupta import mcpjobs
        self.reply = transcript([], status="pending")
        with self.assertRaises(mcpjobs.JobError) as cm:
            self.evening()
        self.assertTrue(cm.exception.transient)
        self.reply = transcript([], status="failed")
        with self.assertRaises(mcpjobs.JobError) as cm:
            self.evening()
        self.assertFalse(cm.exception.transient)
        self.reply = transcript([("jira_search", {}, wrapped(SEARCH)), ("jira_batch_get_changelogs", {}, wrapped(CHANGES))],
                                status="pending")
        self.assertEqual(len(self.evening()["status_history"]), 1)

    # ---- 4. the batched completions job
    def test_completions_job_one_search_merged_as_a_block(self):
        from chitragupta import common, mcpjobs
        old = {"raw": wrapped({"key": "ABC-1001", "status": {"name": "Done"}}), "card": {"found": True},
               "fields": "summary,status", "fetched_at": "2026-03-01T09:00:00+00:00"}
        common.write_json(common.hp("data", "jira", "ABC-1001.json"), old)
        found = {"issues": [
            {"key": "ABC-1001", "status": {"name": "Done"}, "assignee": {"account_id": "acct-1001"},
             "resolutiondate": "2026-03-05T10:00:00.000+0000"},
            {"key": "ABC-1002", "status": {"name": "Closed"}, "assignee": None,
             "statuscategorychangedate": {"value": "2026-03-04T08:00:00.000+0000"}},
            {"key": "ABC-9999", "status": {"name": "Done"}}]}  # not asked for: ignored
        self.reply = transcript([("jira_search", {}, wrapped(found))])
        got = mcpjobs.jira_completions(["abc-1002", "ABC-1001"], self.cfgx(), {})
        self.assertEqual(sorted(got), ["ABC-1001", "ABC-1002"])
        self.assertEqual(len(self.runs), 1)  # one job, one search
        task = json.dumps(self.runs[-1]["argv"][self.runs[-1]["argv"].index("-p") + 1])
        self.assertIn("key in (ABC-1001, ABC-1002)", task)
        self.assertIn("status,assignee,resolutiondate,statuscategorychangedate", task)
        rec = common.read_json(common.hp("data", "jira", "ABC-1001.json"))
        self.assertEqual((rec["raw"], rec["fields"]), (old["raw"], old["fields"]))  # additive only
        self.assertEqual(rec["completion"]["resolutiondate"], "2026-03-05T10:00:00.000+0000")
        view = mcpjobs.card_completion(rec)
        self.assertEqual((view["source"], view["assignee_read"], view["date_read"]), ("completion", True, True))
        rec2 = common.read_json(common.hp("data", "jira", "ABC-1002.json"))
        self.assertEqual(mcpjobs.card_completion(rec2)["statuscategorychangedate"], "2026-03-04T08:00:00.000+0000")
        self.assertFalse(os.path.exists(common.hp("data", "jira", "ABC-9999.json")))
        self.reply = transcript([("jira_search", {}, NOTICE)])
        with self.assertRaises(mcpjobs.JobError) as cm:
            mcpjobs.jira_completions(["ABC-1001"], self.cfgx(), {})
        self.assertIn("jira_search result too large", str(cm.exception))

    # ---- 3. the Jira account lookup
    def user(self, aid="acct-1001"):
        return {"success": True, "user": {"account_id": aid, "display_name": "Dev Example",
                                          "email": "developer@acme.test"}}

    def test_account_lookup_unwraps_and_takes_the_server_instance(self):
        from chitragupta import profile
        self.reply = transcript([("jira_get_user_profile", {"user_identifier": "developer@acme.test"},
                                  wrapped(self.user()))])
        got = profile.jira_candidates(self.cfgx(), {})
        self.assertEqual([(c["id"], c["instance"], c["provider"]) for c in got], [("acct-1001", "jira.acme.test", "jira")])
        self.assertIn("primary email", got[0]["source"])
        task = self.runs[-1]["argv"][self.runs[-1]["argv"].index("-p") + 1]
        self.assertIn('user_identifier=\\"me\\"', json.dumps(task))

    def test_account_lookup_falls_back_to_me(self):
        from chitragupta import profile
        self.reply = transcript([
            ("jira_get_user_profile", {"user_identifier": "developer@acme.test"},
             wrapped({"success": False, "error": "no user"})),
            ("jira_get_user_profile", {"user_identifier": "me"}, wrapped(self.user("acct-2002")))])
        got = profile.jira_candidates(self.cfgx(), {})
        self.assertEqual([c["id"] for c in got], ["acct-2002"])
        self.assertIn("signed in as", got[0]["source"])


class Cards(Isolated, unittest.TestCase):
    """4. Cards ask for the assignee and the resolution date; records lacking them are read in one batched
    completions job (one jira_search for many tickets), merged as an additive `completion` block."""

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
                rec["completion"] = {"status": kbjobs.card_status(rec), "assignee": {"account_id": JIRA["id"]},
                                     "resolutiondate": "2026-03-05T10:00:00.000+0000", "statuscategorychangedate": None,
                                     "fetched_at": local_iso("2026-03-10", 10, 0), "fields": mcpjobs.COMPLETION_FIELDS,
                                     "assignee_history": [], "status_history": []}
                common.write_json(path, rec)
                out[k] = rec
            return out
        mcpjobs.jira_completions = fake
        old = "summary,issuetype,status"
        for key, status in (("ABC-1001", "Done"), ("ABC-1002", "In Progress"), ("ABC-1003", "Done")):
            common.write_json(store.ticket_path(key), {"id": key})
            common.write_json(common.hp("data", "jira", key + ".json"), {
                "raw": wrapped({"key": key, "status": {"name": status}}), "fetched_at": local_iso("2026-03-0%s" % key[-1], 9, 0),
                "card": {"found": True, "status": status}, "fields": old})
        common.write_json(common.hp("data", "jira", "ABC-1009.json"), {  # no ticket record of yours: never asked
            "raw": wrapped({"key": "ABC-1009", "status": {"name": "Done"}}), "card": {"found": True}, "fields": old})
        self.st = store.Store()
        self.jobs = kbjobs.KBJobs(types.SimpleNamespace(cfg=self.cfg, store=self.st, health={"mcp": {}}))

    def test_card_fields_ask_for_completion_and_owner(self):
        from chitragupta import mcpjobs
        fields = mcpjobs.card_fields(self.cfg).split(",")
        for f in ("resolutiondate", "statuscategorychangedate", "assignee"):
            self.assertIn(f, fields)

    def test_one_batch_for_all_tickets_then_nothing_more(self):
        from chitragupta import common, kbjobs
        self.assertEqual(self.jobs.jira_completion_wanted(), ["ABC-1001", "ABC-1003", "ABC-1002"])  # done first
        st, left = {}, (lambda: 10)
        self.assertEqual(self.jobs.jira_completion_batch("2026-03-10", st, left), 1)
        self.assertEqual(self.calls, [["ABC-1001", "ABC-1003", "ABC-1002"]])  # one call covers them all
        for key in ("ABC-1001", "ABC-1002", "ABC-1003"):
            self.assertEqual(self.st.ticket(key)["ownership"]["state"], "you")  # ownership from the batch's assignee
            rec = common.read_json(common.hp("data", "jira", key + ".json"))
            self.assertEqual(rec["fields"], "summary,issuetype,status")  # the card itself is untouched
            self.assertEqual(kbjobs.card_needs(rec, self.cfg), [])
        self.assertEqual(self.jobs.jira_completion_wanted(), [])
        self.assertEqual(self.jobs.jira_completion_batch("2026-03-10", st, left), 0)  # nothing left to ask
        self.assertEqual(len(self.calls), 1)

    def test_daily_cap_once_a_day_per_key_and_the_reserve(self):
        from chitragupta import mcpjobs, kbjobs
        mcpjobs.jira_completions = lambda keys, cfg, health: self.calls.append(list(keys)) or {}  # Jira returns none
        st = {}
        self.assertEqual(self.jobs.jira_completion_batch("2026-03-10", st, lambda: kbjobs.EVENING_RESERVE), 0)
        self.assertEqual(self.calls, [])  # never from the 20:00 reserve
        self.assertEqual(self.jobs.jira_completion_batch("2026-03-10", st, lambda: 10), 1)
        self.assertEqual(self.jobs.jira_completion_batch("2026-03-10", st, lambda: 10), 0)  # each key once a day
        self.assertEqual(self.jobs.jira_completion_batch("2026-03-11", st, lambda: 10), 1)  # asked again the next day
        st["completions"]["calls"] = kbjobs.COMPLETION_CALLS_PER_DAY
        st["completions"]["checked"] = []
        self.assertEqual(self.jobs.jira_completion_batch("2026-03-11", st, lambda: 10), 0)  # the day's cap
        self.assertEqual(len(self.calls), 2)


class Map(ProgressCase):
    """5 and 6. The map's card basis, its ownership rule, and an empty page that explains itself."""

    def ticket(self, key, history_at=None, state="you"):
        from chitragupta import common, store
        own = {"state": state, "account": JIRA["id"], "history": [{"at": history_at or "2026-03-01T09:00:00Z",
                                                                   "state": state, "account": JIRA["id"]}]}
        common.write_json(store.ticket_path(key), {"id": key, "title_source": "jira", "title": key + " case",
                                                   "ownership": own})

    def card(self, key, status="Done", resolved="2026-03-05T10:00:00.000+0000", assignee=JIRA["id"], fields=None):
        from chitragupta import common, mcpjobs
        issue = {"key": key, "status": {"name": status}}
        if resolved:
            issue["resolutiondate"] = resolved
        if assignee:
            issue["assignee"] = {"account_id": assignee, "display_name": "x"}
        common.write_json(common.hp("data", "jira", key + ".json"), {
            "raw": wrapped(issue), "card": {"found": True, "status": status}, "fetched_at": "2026-03-09T12:00:00Z",
            "fields": fields if fields is not None else mcpjobs.card_fields(self.cfg)})

    def read(self):
        from chitragupta import common
        from chitragupta.dashboard import api
        from chitragupta.dashboard.ticketmap import ticket_map
        api._cache.clear()   # a same-size rewrite within the mtime tick (Windows) would otherwise read the old card
        with mock.patch.object(common, "now", return_value=NOW):
            return ticket_map(self.cfg)

    def nodes(self):
        return {n["key"]: n for n in self.read()["nodes"]}

    def test_card_fallback_and_ownership_rule(self):
        from chitragupta import common
        self.ticket("ABC-1001")  # yours since March 1st: owned at the resolution date
        self.card("ABC-1001")
        self.ticket("ABC-1002", history_at="2026-03-09T12:00:00Z")  # recorded only after: the assignee decides
        self.card("ABC-1002")
        self.ticket("ABC-1003", history_at="2026-03-09T12:00:00Z")
        self.card("ABC-1003", assignee="acct-other")  # assigned to someone else now: still in your worklog
        self.ticket("ABC-1004")
        self.card("ABC-1004", resolved="2026-02-01T10:00:00.000+0000")  # before the tracking start: shown too
        self.ticket("ABC-1005")
        self.card("ABC-1005", status="In Progress")  # not done: shown, assigned to you now
        self.ticket("ABC-1006")  # evening history wins over the card
        self.card("ABC-1006")
        common.write_json(common.hp("data", "jira", "_evening", "2026-03-10.json"), {"changelogs": [], "facts": {
            "status_history": [{"ticket": "ABC-1006", "time": "2026-03-10T10:00:00Z", "to": "Done"}]}})
        got = {k: (n["day"], n["source"], n["stage"], n["basis"]) for k, n in self.nodes().items()}
        self.assertEqual(got, {"ABC-1001": ("2026-03-05", "Jira card", "done", "assigned at Done"),
                               "ABC-1002": ("2026-03-05", "Jira card", "done", "assigned at Done"),
                               "ABC-1003": ("2026-03-05", "Jira card", "done", "in your worklog"),
                               "ABC-1004": ("2026-02-01", "Jira card", "done", "assigned at Done"),
                               "ABC-1005": ("", "worklog", "in_progress", "assigned now"),
                               "ABC-1006": ("2026-03-10", "evening history", "done", "assigned at Done")})

    def test_completion_block_is_read_and_newest_wins(self):
        from chitragupta import common, mcpjobs
        self.ticket("ABC-1008", history_at="2026-03-09T12:00:00Z")
        self.card("ABC-1008", status="In Progress", resolved=None, assignee=None, fields="summary,status")
        path = common.hp("data", "jira", "ABC-1008.json")
        rec = common.read_json(path)
        rec["completion"] = {"status": "Done", "assignee": {"account_id": JIRA["id"]}, "statuscategorychangedate": None,
                             "resolutiondate": "2026-03-06T10:00:00.000+0000", "fetched_at": "2026-03-10T08:00:00+00:00",
                             "fields": mcpjobs.COMPLETION_FIELDS}
        common.write_json(path, rec)
        self.assertEqual([(n["key"], n["day"], n["stage"]) for n in self.read()["nodes"]],
                         [("ABC-1008", "2026-03-06", "done")])
        rec["completion"]["fetched_at"] = "2026-03-08T08:00:00+00:00"  # older than the card's read: the card wins
        common.write_json(path, rec)
        got = self.read()
        self.assertEqual([(n["key"], n["status"], n["stage"]) for n in got["nodes"]],
                         [("ABC-1008", "In Progress", "in_progress")])
        self.assertEqual(got["counts"]["stages"]["done"], 0)

    def test_custom_field_shape_and_included_ticket(self):
        from chitragupta import common, store
        self.cfg = self.config(profile={"timezone": "+00:00", "tracking_start": "2026-03-01", "accounts": [JIRA],
                                        "include_tickets": {"ABC-1007": "picked up for a colleague"}})
        common.write_json(common.hp("data", "jira", "ABC-1007.json"), {
            "raw": wrapped({"key": "ABC-1007", "status": {"name": "Closed"},
                            "statuscategorychangedate": {"value": "2026-03-04T08:00:00.000+0000"}}),
            "card": {"found": True}, "fields": "status,statuscategorychangedate"})
        common.write_json(store.ticket_path("ABC-1007"), {"id": "ABC-1007"})
        nodes = self.read()["nodes"]
        self.assertEqual([(n["key"], n["day"], n["source"], n["basis"], n["day_kind"]) for n in nodes],
                         [("ABC-1007", "2026-03-04", "Jira card", "included", "completed")])

    def test_done_card_waiting_for_its_date_is_placed_on_its_last_worked_day(self):
        from chitragupta import common, store
        self.ticket("ABC-1001", history_at="2026-03-09T12:00:00Z")
        rec = common.read_json(store.ticket_path("ABC-1001"))
        rec["timeline"] = {"2026-03-03": {"minutes": 5}, "2026-03-07": {"minutes": 5}}
        common.write_json(store.ticket_path("ABC-1001"), rec)
        self.card("ABC-1001", resolved=None, assignee=None, fields="summary,status")  # read before the new fields
        got = self.read()
        n = got["nodes"][0]
        self.assertEqual((n["stage"], n["day"], n["day_kind"], n["source"], n["basis"]),
                         ("done", "2026-03-07", "last worked", "worklog", "in your worklog"))
        self.assertEqual((got["counts"]["waiting_for_reread"], got["counts"]["waiting_for_date"]), (1, 1))
        self.assertNotIn("empty", got)

    def test_empty_map_explains_itself(self):
        from chitragupta import common, store
        common.write_json(common.hp("data", "jira", "_evening", "2026-03-02.json"), {"changelogs": [], "facts": {}})
        common.write_json(common.wl("health.json"), {"jira_worklog": {
            "jira_skipped": "2026-03-09T20:00:05+00:00 jira_search result too large and its saved copy was gone"}})
        got = self.read()
        self.assertEqual(got["nodes"], [])
        e = got["empty"]
        self.assertEqual((e["ticket_records"], e["last_history_day"]), (0, "2026-03-02"))
        self.assertIn("too large", e["evening_failure"]["error"])
        self.assertIn("No ticket in your worklog yet", e["text"])
        self.assertIn("last failed", e["text"])
        common.write_json(store.ticket_path("ABC-1009"), {"id": "ABC-1009"})  # nothing of yours on it: outside
        e = self.read()["empty"]
        self.assertEqual(e["ticket_records"], 1)
        self.assertIn("None of the 1 ticket record carries your own work", e["text"])


class EveningRetry(Isolated, unittest.TestCase):
    """2. A Jira server still connecting at 20:00: the evening facts are retried on a later tick that evening, a few
    times at most; a hard failure is not retried."""

    def setUp(self):
        self.isolate()
        write_config(self.home, {"ticket_prefixes": ["ABC"], "day_starts_at": "04:00", "mcp": {"jira": {"enabled": True}}})
        from chitragupta import common, jiraworklog
        self.j = jiraworklog.JiraWorklog(types.SimpleNamespace(cfg=common.load_config(), health={}, store=None))
        self.j.blocks = lambda day, until=None, jira_comments=None: []
        self.j.manual_for = lambda day, cal: []
        self.j.fact_tickets = lambda bl, manual: ["ABC-1001"]

    def test_pending_retried_then_given_up(self):
        import datetime as dt
        from chitragupta import common, mcpjobs
        now = dt.datetime(2026, 3, 10, 20, 0, tzinfo=dt.timezone.utc).astimezone()
        today = common.workday(now, self.j.cfg)
        self.j._facts_retry_note(today, mcpjobs.JobError("server jira unreachable: pending", skip=True, transient=True), now)
        calls = []

        def pending(day, tickets, cfg, health):
            calls.append(day)
            raise mcpjobs.JobError("server jira unreachable: pending", skip=True, transient=True)
        with mock.patch.object(mcpjobs, "jira_evening", pending), mock.patch.object(common, "now", return_value=now):
            self.assertEqual(self.j.retry_facts(now), 0)  # too soon after the 20:00 attempt
            later = now + dt.timedelta(minutes=11)
            self.assertEqual(self.j.retry_facts(later), 1)
            self.assertEqual(self.j.retry_facts(later + dt.timedelta(minutes=11)), 1)
            self.assertEqual(self.j.retry_facts(later + dt.timedelta(minutes=22)), 0)  # three attempts in all
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.j.a.health["jira_worklog"]["facts_retry"], {})

    def test_success_clears_and_hard_failure_is_not_retried(self):
        import datetime as dt
        from chitragupta import common, mcpjobs
        now = dt.datetime(2026, 3, 10, 20, 30, tzinfo=dt.timezone.utc).astimezone()
        today = common.workday(now, self.j.cfg)
        self.j._facts_retry_note(today, mcpjobs.JobError("pending", transient=True), now)
        with mock.patch.object(mcpjobs, "jira_evening", lambda *a: {"comments": []}):
            self.assertEqual(self.j.retry_facts(now + dt.timedelta(minutes=15)), 1)
        self.assertEqual(self.j.a.health["jira_worklog"]["facts_retry"], {})
        self.assertIn("jira_facts", self.j.a.health["jira_worklog"])
        self.j._facts_retry_note(today, mcpjobs.JobError("pending", transient=True))
        self.j._facts_retry_note(today, mcpjobs.JobError("signed out: env X not set", skip=True))
        self.assertEqual(self.j.a.health["jira_worklog"]["facts_retry"], {})
        self.j._facts_retry_note("2026-03-01", mcpjobs.JobError("pending", transient=True))  # another evening
        self.assertEqual(self.j.retry_facts(now), 0)
        self.assertEqual(self.j.a.health["jira_worklog"]["facts_retry"], {})


class JiraTimestamps(unittest.TestCase):
    """Jira's timestamps parse on every supported Python (3.10's fromisoformat rejects +0000 and odd fractions)."""

    def test_jira_forms(self):
        import datetime as dt
        from chitragupta import common
        utc = dt.timezone.utc
        want = dt.datetime(2026, 3, 5, 10, 0, tzinfo=utc)
        for s in ("2026-03-05T10:00:00.000+0000", "2026-03-05T10:00:00+0000", "2026-03-05T10:00:00.000+00:00",
                  "2026-03-05T10:00:00Z", "2026-03-05T15:30:00.000+0530", "2026-03-05T10:00:00.0+0000"):
            got = common.parse_ts(s)
            self.assertIsNotNone(got, s)
            self.assertEqual(got.astimezone(utc), want, s)
        self.assertEqual(common.parse_ts("2026-03-05T10:00:00.123456+0000").astimezone(utc).microsecond, 123456)
        self.assertEqual(common.parse_ts("2026-03-05").date(), dt.date(2026, 3, 5))
        self.assertIsNone(common.parse_ts("not a time"))
        self.assertIsNone(common.parse_ts(""))


if __name__ == "__main__":
    unittest.main()
