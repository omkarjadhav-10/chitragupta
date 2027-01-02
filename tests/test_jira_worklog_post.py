"""The one Jira write (safety rule 6): worklog drafts, the typed /cg:worklog-post gate, the pinned
jira-worklog-post guard profile, duplicate detection and the posted ledger.

Synthetic data only (ABC-…, acme.test). The internal `claude -p` call is never started: mcpjobs.run, or the process
behind the command guard, is replaced by a fake; no network, no model."""
import io
import json
import os
import sys
import time
import unittest

from tests.support import RUN_PY, Isolated, write_config

DAY = "2026-11-02"
SERVER = "mcp-atlassian"
ADD = "mcp__%s__jira_add_worklog" % SERVER
GET = "mcp__%s__jira_get_worklog" % SERVER
ROWS = [  # the composed evening message of DAY (data/timesheets/<day>.json "entries")
    {"ticket": "ABC-1001", "minutes": 90, "start_hhmm": "10:30", "desc": "Retested the upload fix on QA."},
    {"ticket": "ABC-1002", "minutes": 120, "start_hhmm": "12:00", "desc": "Checked src/app/main.py for the crash."},
    {"ticket": "ABC-1001", "minutes": 60, "start_hhmm": "15:00", "desc": "Wrote the RCA comment."},
    {"ticket": None, "minutes": 30, "start_hhmm": "17:00", "desc": "Team sync."},
]


class Base(Isolated, unittest.TestCase):
    post_on = True

    def setUp(self):
        self.isolate()
        self.write_cfg(self.post_on)
        from chitragupta import common
        common.write_json(common.hp("data", "timesheets", DAY + ".json"), {"day": DAY, "status": "sent", "entries": ROWS})

    def write_cfg(self, post=True, jira=True):
        # these tests drive the draft/post machinery from a composed evening sheet: Jira-aware attribution is turned
        # off explicitly (with it on and no confirmed Jira account, the draft would be blocked: test_worklog_pipeline)
        write_config(self.home, {"ticket_prefixes": ["ABC"],
                                 "jira_worklog": {"attribution": {"enabled": False}},
                                 "mcp": {"jira": {"enabled": jira, "worklog_post": post}}})

    def cfg(self):
        from chitragupta import common
        return common.load_config()

    def draft(self):
        from chitragupta import jirapost
        return jirapost.ensure(DAY, self.cfg())

    # the typed command, as Claude Code runs the hooks ------------------------------------------------------------
    def expand(self, args, pid="P1", sid="s-1", name="cg:worklog-post", **extra):
        from chitragupta.safety import hook
        d = {"session_id": sid, "prompt_id": pid, "hook_event_name": "UserPromptExpansion",
             "expansion_type": "slash_command", "command_name": name, "command_args": args,
             "command_source": "plugin", "prompt": "/%s %s" % (name, args)}
        d.update(extra)
        hook.expand(d)

    def session_hook(self, command, pid="P1", sid="s-1", tool="Bash"):
        from chitragupta.safety import hook
        data = {"session_id": sid, "prompt_id": pid, "hook_event_name": "PreToolUse", "tool_name": tool,
                "tool_input": {"command": command} if tool in ("Bash", "PowerShell") else command}
        old_in, old_out = sys.stdin, sys.stdout
        sys.stdin = io.TextIOWrapper(io.BytesIO(json.dumps(data).encode()), encoding="utf-8")
        sys.stdout = io.StringIO()
        try:
            rc = hook.session()
            out = sys.stdout.getvalue()
        finally:
            sys.stdin, sys.stdout = old_in, old_out
        return rc, (json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"] if out.strip() else None)

    def helper(self, rest):
        return 'py -3 "%s" cli worklog post %s' % (RUN_PY, rest)


# --------------------------------------------------------------------------- drafts

class DraftTests(Base):
    def test_one_entry_per_ticket_with_hashes(self):
        from chitragupta import jirapost
        d = self.draft()
        self.assertEqual(d["source"], "evening message")
        self.assertEqual([e["issue_key"] for e in d["entries"]], ["ABC-1001", "ABC-1002"])
        a, b = d["entries"]
        self.assertEqual((a["minutes"], a["time_spent"], a["start"]), (150, "2h 30m", "10:30"))
        self.assertEqual(a["comment"], "Retested the upload fix on QA.\nWrote the RCA comment.")
        self.assertEqual(b["comment"], "Worked on ABC-1002.")  # the line with a file path is held back
        self.assertEqual(d["lines_held_back"], 1)
        self.assertRegex(a["started"], r"^2026-11-02T10:30:00\.000[+-]\d{4}$")
        for e in d["entries"]:
            self.assertRegex(e["hash"], r"^[0-9a-f]{12}$")
        self.assertRegex(d["hash"], r"^[0-9a-f]{12}$")
        # deterministic: building again gives the same hashes; the saved file is what is shown
        again = jirapost.build(DAY, self.cfg())
        self.assertEqual(again["hash"], d["hash"])
        self.assertEqual(jirapost.load(DAY)["hash"], d["hash"])
        self.assertEqual(jirapost.range_hash([d]), d["hash"])
        self.assertEqual(self.forbidden, [])  # drafting called no Jira job

    def test_edit_changes_the_hash(self):
        from chitragupta import jirapost
        d0 = self.draft()
        d1 = jirapost.edit(DAY, "ABC-1001", self.cfg(), time_spent="1h 30m")
        self.assertNotEqual(d1["hash"], d0["hash"])
        self.assertEqual(d1["entries"][0]["time_spent"], "1h 30m")
        self.assertEqual(d1["entries"][0]["edited"], ["time"])
        d2 = jirapost.edit(DAY, "ABC-1001", self.cfg(), comment="Reviewed the fix and wrote the RCA.")
        self.assertNotEqual(d2["hash"], d1["hash"])
        d3 = jirapost.edit(DAY, "ABC-1001", self.cfg(), start="09:45")
        self.assertNotEqual(d3["hash"], d2["hash"])
        self.assertTrue(d3["entries"][0]["started"].startswith("2026-11-02T09:45"))
        d4 = jirapost.edit(DAY, "ABC-1002", self.cfg(), drop=True)
        self.assertEqual([e["issue_key"] for e in d4["entries"]], ["ABC-1001"])
        self.assertEqual(d4["dropped"], ["ABC-1002"])
        self.assertNotEqual(d4["hash"], d3["hash"])
        # a hand edit of the file changes the hash too (hashes are recomputed, never read back)
        from chitragupta import common
        raw = common.read_json(jirapost.draft_path(DAY))
        raw["entries"][0]["comment"] = "Something else."
        common.write_json(jirapost.draft_path(DAY), raw)
        self.assertNotEqual(jirapost.load(DAY)["hash"], d4["hash"])

    def test_bad_edits_are_refused(self):
        from chitragupta import jirapost
        self.draft()
        for kw in ({"time_spent": "90"}, {"time_spent": "17h"}, {"time_spent": "0m"}, {"start": "25:00"},
                   {"comment": "Fixed C:/src/app/main.py"}, {"comment": "SELECT * FROM shop.orders"},
                   {"comment": "Also looked at ABC-1002."}, {"comment": "  "}):
            with self.subTest(kw=kw):
                with self.assertRaises(jirapost.DraftError):
                    jirapost.edit(DAY, "ABC-1001", self.cfg(), **kw)
        with self.assertRaises(jirapost.DraftError):
            jirapost.edit(DAY, "ABC-1999", self.cfg(), time_spent="1h")

    def test_table_and_cli(self):
        import contextlib
        from chitragupta import cli
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(cli.main(["worklog", "show", DAY]), 0)
        text = buf.getvalue()
        h = self.draft()["hash"]
        self.assertIn("/cg:worklog-post %s %s" % (DAY, h), text)
        self.assertIn("ABC-1001", text)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["worklog", "edit", DAY, "ABC-1001", "--time", "2h"]), 0)
        self.assertNotIn(h, buf.getvalue().splitlines()[-2])  # the command now carries the new hash

    def test_range_hash_covers_every_day(self):
        from chitragupta import common, jirapost
        day2 = "2026-11-03"
        common.write_json(common.hp("data", "timesheets", day2 + ".json"),
                          {"day": day2, "entries": [{"ticket": "ABC-1003", "minutes": 60, "start_hhmm": "11:00",
                                                     "desc": "Paired on the refund fix."}]})
        ds = [jirapost.ensure(d, self.cfg()) for d in jirapost.days_of(DAY, day2, self.cfg())]
        h = jirapost.range_hash(ds)
        jirapost.edit(day2, "ABC-1003", self.cfg(), time_spent="45m")
        ds2 = [jirapost.load(d) for d in (DAY, day2)]
        self.assertNotEqual(jirapost.range_hash(ds2), h)
        with self.assertRaises(jirapost.DraftError):
            jirapost.days_of("2026-11-01", "2026-11-30", self.cfg())  # more than 14 days


# --------------------------------------------------------------------------- the typed-command gate

class GateTests(Base):
    def test_typed_post_command_arms_and_is_consumed_once(self):
        from chitragupta.safety import approval
        h = self.draft()["hash"]
        self.expand("%s %s" % (DAY, h))
        rc, why = self.session_hook(self.helper("%s %s" % (DAY, h)))
        self.assertEqual((rc, why), (0, None))
        args = {"from": DAY, "to": DAY, "hash": h}
        self.assertEqual(approval.consume(args, session_id="s-1")[0], None)
        self.assertIsNotNone(approval.consume(args, session_id="s-1")[0])  # one post per typed command
        rc, why = self.session_hook(self.helper("%s %s" % (DAY, h)))  # the same turn can't arm it again
        self.assertEqual(rc, 2)
        self.assertIn("already", why)

    def test_chat_ok_in_another_turn_is_refused(self):
        from chitragupta.safety import approval
        h = self.draft()["hash"]
        self.expand("%s %s" % (DAY, h))
        # the next prompt ("ok, post it"): a different prompt_id, the session guard doesn't act, so nothing is armed
        self.assertEqual(self.session_hook(self.helper("%s %s" % (DAY, h)), pid="P2"), (0, None))
        why, _ = approval.consume({"from": DAY, "to": DAY, "hash": h}, session_id="s-1")
        self.assertEqual(why, approval.NOT_TYPED)

    def test_other_cg_commands_and_other_arguments_are_denied(self):
        h = self.draft()["hash"]
        self.expand("%s" % DAY, name="cg:worklog")
        rc, why = self.session_hook(self.helper("%s %s" % (DAY, h)))
        self.assertEqual(rc, 2)
        self.assertIn("type yourself", why)
        self.expand("%s %s" % (DAY, h), pid="P3")
        for rest in ("%s 0123456789ab" % DAY, "2026-11-03 %s" % h, "--from %s --to 2026-11-03 %s" % (DAY, h)):
            with self.subTest(rest=rest):
                rc, why = self.session_hook(self.helper(rest), pid="P3")
                self.assertEqual(rc, 2)
                self.assertIn("differ", why)
        rc, why = self.session_hook(self.helper("%s %s; git push" % (DAY, h)), pid="P3")  # chained: not the helper
        self.assertEqual(rc, 2)

    def test_not_a_typed_slash_command(self):
        from chitragupta.safety import approval
        h = self.draft()["hash"]
        self.expand("%s %s" % (DAY, h), expansion_type="mcp_prompt")
        rc, why = self.session_hook(self.helper("%s %s" % (DAY, h)))
        self.assertEqual(rc, 2)
        self.assertEqual(why.split(": ", 1)[1], approval.NOT_TYPED)

    def test_expired_go_ticket_is_refused(self):
        from chitragupta.safety import approval
        h = self.draft()["hash"]
        self.expand("%s %s" % (DAY, h))
        self.assertEqual(self.session_hook(self.helper("%s %s" % (DAY, h))), (0, None))
        why, _ = approval.consume({"from": DAY, "to": DAY, "hash": h}, session_id="s-1",
                                  now=time.time() + approval.GO_TTL_S + 5)
        self.assertIn("expired", why)

    def test_a_later_cg_command_replaces_the_approval(self):
        from chitragupta.safety import approval
        h = self.draft()["hash"]
        self.expand("%s %s" % (DAY, h))
        self.assertEqual(self.session_hook(self.helper("%s %s" % (DAY, h))), (0, None))
        self.expand("", pid="P9", name="cg:today")  # the user typed another /cg: command before the post ran
        why, _ = approval.consume({"from": DAY, "to": DAY, "hash": h}, session_id="s-1")
        self.assertEqual(why, approval.NOT_TYPED)

    def test_parse_post_args(self):
        from chitragupta.safety import approval
        ok = {"from": DAY, "to": DAY, "hash": "0123456789ab"}
        self.assertEqual(approval.parse_post_args([DAY, "0123456789AB"]), ok)
        self.assertEqual(approval.parse_post_args(["--to", "2026-11-03", "0123456789ab", "--from", DAY]),
                         dict(ok, to="2026-11-03"))
        for bad in ([], [DAY], ["Monday", "0123456789ab"], [DAY, "0123"], [DAY, "0123456789ab", "x"],
                    ["--from", DAY, "0123456789ab"], [DAY, "--json", "0123456789ab"]):
            self.assertIsNone(approval.parse_post_args(bad), bad)

    def test_session_guard_still_blocks_direct_jira_writes(self):
        h = self.draft()["hash"]
        self.expand("%s %s" % (DAY, h))
        for tool, inp in ((ADD, {"issue_key": "ABC-1001", "time_spent": "1h", "started": "x", "comment": "y"}),
                          ("mcp__%s__jira_update_issue" % SERVER, {"issue_key": "ABC-1001"}),
                          ("Skill", {"skill": "cg:worklog-post"})):
            with self.subTest(tool=tool):
                rc, _ = self.session_hook(inp, tool=tool)
                self.assertEqual(rc, 2)


class PostRefusalTests(Base):
    def test_refused_when_off(self):
        from chitragupta import jirapost
        h = self.draft()["hash"]
        armed = []
        for post, jira, word in ((False, True, "mcp.jira.worklog_post"), (None, True, "mcp.jira.worklog_post"),
                                 (True, False, "mcp.jira.enabled")):
            with self.subTest(post=post, jira=jira):
                self.write_cfg(post, jira)
                res = jirapost.post({"from": DAY, "to": DAY, "hash": h}, gate=lambda a: armed.append(a) or (None, {}))
                self.assertFalse(res["ok"])
                self.assertIn(word, res["error"])
        self.assertEqual(armed, [])

    def test_refused_without_the_typed_command(self):
        from chitragupta import jirapost
        h = self.draft()["hash"]
        res = jirapost.post({"from": DAY, "to": DAY, "hash": h})  # the real gate: no go ticket
        self.assertFalse(res["ok"])
        self.assertIn("/cg:worklog-post command you type", res["error"])

    def test_refused_when_the_hash_does_not_match(self):
        from chitragupta import jirapost
        h = self.draft()["hash"]
        jirapost.edit(DAY, "ABC-1001", self.cfg(), time_spent="1h")  # changed after the review
        res = jirapost.post({"from": DAY, "to": DAY, "hash": h}, gate=lambda a: (None, {}))
        self.assertFalse(res["ok"])
        self.assertIn("changed since you reviewed it", res["error"])
        res = jirapost.post({"from": "2026-11-05", "to": "2026-11-05", "hash": h}, gate=lambda a: (None, {}))
        self.assertIn("no draft", res["error"])


# --------------------------------------------------------------------------- posting: duplicates and the ledger

class PostFlowTests(Base):
    def fake_jobs(self, existing, fail_read=False, post_error=None):
        from chitragupta import common, mcpjobs
        self.jobs = []
        ids = iter(range(50001, 50100))

        def fake(job, servers, reads, writes, task, schema, cfg, health, day=None, max_turns=5, **kw):
            pin = kw.get("post_pin")
            self.jobs.append({"job": job, "servers": servers, "reads": reads, "writes": writes, "pin": pin})
            if job == "jira-worklog-check":
                if fail_read:
                    raise mcpjobs.JobError("server mcp-atlassian unreachable", skip=True)
                calls = [{"name": GET, "input": {"issue_key": k}, "is_error": False,
                          "result": json.dumps({"worklogs": existing.get(k, [])})} for k in existing]
                return {"calls": calls, "result": '{"done": true}'}
            p = common.read_json(pin)
            if post_error:
                return {"calls": [{"name": ADD, "input": p["args"], "is_error": True, "result": post_error}], "result": ""}
            wid = str(next(ids))
            return {"calls": [{"name": ADD, "input": p["args"], "is_error": False,
                               "result": json.dumps({"message": "Worklog added successfully",
                                                     "worklog": {"id": wid, "timeSpent": p["args"]["time_spent"]}})}],
                    "result": '{"done": true}'}
        mcpjobs.run = fake

    def post(self, h):
        from chitragupta import jirapost
        return jirapost.post({"from": DAY, "to": DAY, "hash": h}, gate=lambda a: (None, {}))

    def test_receipt_empty_object_is_not_posted(self):
        from chitragupta import common, jirapost, mcpjobs
        from unittest.mock import patch
        d = self.draft()
        d = jirapost.edit(DAY, "ABC-1002", self.cfg(), drop=True)
        self.fake_jobs({"ABC-1001": []})
        fake = mcpjobs.run
        def run(*a, **kw):
            res = fake(*a, **kw)
            if kw.get("post_pin"):
                res["calls"][0]["result"] = "{}"
            return res
        with patch.object(mcpjobs, "run", run), patch.object(common, "now", return_value=common.parse_ts("2026-11-05T12:00:00Z")):
            res = self.post(d["hash"])
        self.assertEqual(res["results"][0]["status"], "unknown")
        self.assertEqual(jirapost.load_ledger()[d["entries"][0]["hash"]]["status"], "unknown")

    def test_unknown_receipt_requires_fresh_approval_and_complete_read(self):
        from chitragupta import jirapost, mcpjobs
        from unittest.mock import patch
        self.draft()
        d = jirapost.edit(DAY, "ABC-1002", self.cfg(), drop=True)
        self.fake_jobs({"ABC-1001": []})
        fake = mcpjobs.run
        def lost(*a, **kw):
            res = fake(*a, **kw)
            if kw.get("post_pin"):
                res["calls"][0]["result"] = None
            return res
        with patch.object(mcpjobs, "run", lost):
            self.assertEqual(self.post(d["hash"])["results"][0]["status"], "unknown")
        self.assertEqual(len([j for j in self.jobs if j["pin"]]), 1)
        self.fake_jobs({}, fail_read=True)
        self.assertEqual(self.post(d["hash"])["results"][0]["status"], "unknown")
        self.assertFalse(any(j["pin"] for j in self.jobs))
        self.fake_jobs({"ABC-1001": []})
        self.assertEqual(self.post(d["hash"])["results"][0]["status"], "posted")
        self.assertEqual(len([j for j in self.jobs if j["pin"]]), 1)
        self.assertEqual(self.post(d["hash"])["results"][0]["status"], "skipped-already-posted")
        self.assertEqual(len([j for j in self.jobs if j["pin"]]), 1)

    def test_mixed_receipts_and_health(self):
        from chitragupta import common, jirapost, mcpjobs
        from unittest.mock import patch
        d = self.draft()
        d["entries"] += [dict(d["entries"][0], issue_key="ABC-1003"),
                         dict(d["entries"][1], issue_key="ABC-1004")]
        d = jirapost.save(jirapost.rehash(d))
        self.fake_jobs({e["issue_key"]: [] for e in d["entries"]})
        fake = mcpjobs.run
        def mixed(*a, **kw):
            res = fake(*a, **kw)
            if kw.get("post_pin"):
                c = res["calls"][0]
                k = c["input"]["issue_key"]
                if k == "ABC-1002":
                    c["result"] = '{"statusCode":403,"error":"private synthetic value"}'
                elif k == "ABC-1003":
                    c["result"] = '{"error":"private synthetic value"}'
                elif k == "ABC-1004":
                    c.update(is_error=True, result="Chitragupta safety guard (read-only): private synthetic value")
            return res
        with patch.object(mcpjobs, "run", mixed):
            res = self.post(d["hash"])
        self.assertFalse(res["ok"])
        self.assertEqual([x["status"] for x in res["results"]], ["posted", "failed", "unknown", "failed"])
        self.assertNotIn("private synthetic value", jirapost.report(res))
        self.assertNotIn("private synthetic value", json.dumps(jirapost.load_ledger()))
        counts = common.read_json(common.wl("health.json"))["jira_worklog"]["last_post"]
        self.assertEqual((counts["posted"], counts["failed"]), (1, 3))

    def test_receipt_shapes_and_conflicts(self):
        from chitragupta import jirapost
        e = self.draft()["entries"][0]
        args = {k: e[k] for k in ("issue_key", "time_spent", "started", "comment")}
        good = {"worklog": {"id": "0501"}}
        for raw in (good, json.dumps(good), {"result": json.dumps(good)},
                    [{"type": "text", "text": json.dumps(good)}],
                    {"id": 501, "started": args["started"], "timeSpent": args["time_spent"]}):
            with self.subTest(raw=raw):
                self.assertEqual(jirapost.receipt_outcome(raw, args), ("posted", "501", ""))
        bad = [{}, None, "", "success", "{broken", {"author": {"id": 501}},
               {"id": 501}, {"worklog": {"id": 501}, "error": "private synthetic value"},
               {"worklog": {"id": 501, "issueKey": "ABC-9999"}},
               {"worklog": {"id": 501, "timeSpentSeconds": 1}},
               {"worklog": {"id": 501}, "success": False}]
        bad += [{"worklog": {"id": x}} for x in (True, 1.0, 0, -1, "", " ", [], {}, None)]
        for raw in bad:
            with self.subTest(raw=raw):
                status, wid, why = jirapost.receipt_outcome(raw, args)
                self.assertEqual((status, wid), ("unknown", ""))
                self.assertNotIn("private synthetic value", why)
        self.assertEqual(jirapost.receipt_outcome({"statusCode": 403}, args)[0], "failed")

    def test_a_receipt_that_says_a_day_confirms_an_eight_hour_post(self):
        from chitragupta import jirapost
        args = {"issue_key": "ABC-1001", "time_spent": "8h", "started": "2026-11-02T10:30:00.000+0530", "comment": "x"}
        ok = {"id": 501, "started": args["started"], "time_spent": "1d", "time_spent_seconds": 28800}
        for raw in ({"worklog": ok}, ok, {"worklog": dict(ok, time_spent="8h")}):
            self.assertEqual(jirapost.receipt_outcome(raw, args), ("posted", "501", ""), raw)
        for bad in (dict(ok, time_spent="2d"), dict(ok, time_spent_seconds=27000), dict(ok, time_spent="1d 1m"),
                    {k: v for k, v in ok.items() if k != "time_spent_seconds"}):
            self.assertEqual(jirapost.receipt_outcome({"worklog": bad}, args)[0], "unknown", bad)

    def test_refusal_after_unknown_preserves_original_attempt(self):
        from chitragupta import jirapost, mcpjobs
        from unittest.mock import patch
        self.draft()
        d = jirapost.edit(DAY, "ABC-1002", self.cfg(), drop=True)
        e = d["entries"][0]
        self.fake_jobs({"ABC-1001": []})
        fake = mcpjobs.run
        def lost(*a, **kw):
            res = fake(*a, **kw)
            if kw.get("post_pin"):
                res["calls"][0]["result"] = None
            return res
        with patch.object(mcpjobs, "run", lost):
            self.assertEqual(self.post(d["hash"])["results"][0]["status"], "unknown")
        self.fake_jobs({"ABC-1001": []}, post_error="Chitragupta safety guard (read-only): pin refused")
        r = self.post(d["hash"])["results"][0]
        self.assertEqual(r["status"], "unknown")
        self.assertNotIn("nothing reached Jira", r["why"])
        g = jirapost.ledger_groups(DAY)[("ABC-1001", 1)]
        self.assertEqual((g["state"], g["minutes"]), ("unresolved", e["minutes"]))
        self.assertGreaterEqual(len(g["recs"]), 2)

    def test_receipt_dispatch_conflicts(self):
        from chitragupta import common, jirapost, mcpjobs
        from unittest.mock import patch
        e = self.draft()["entries"][0]
        for mode in ("server", "args", "multiple", "oversized"):
            def run(*a, **kw):
                args = common.read_json(kw["post_pin"])["args"]
                call = {"name": ADD, "input": args, "is_error": False,
                        "result": '{"worklog":{"id":"501"}}'}
                if mode == "server":
                    call["name"] = "mcp__other__jira_add_worklog"
                if mode == "args":
                    call["input"] = dict(args, comment="other")
                if mode == "oversized":
                    call["oversized"] = True
                return {"calls": [call, call] if mode == "multiple" else [call]}
            with self.subTest(mode=mode), patch.object(mcpjobs, "run", run):
                self.assertEqual(jirapost.post_one(e, self.cfg(), {})[0], "unknown")

    def test_receipt_legacy_and_duplicate_records(self):
        from chitragupta import jirapost
        base = {"day": DAY, "issue_key": "ABC-1001", "time_spent": "1h", "status": "posted"}
        jirapost._ledger_put("old", dict(base, worklog_id=""))
        g = jirapost.ledger_groups(DAY)[("ABC-1001", 1)]
        self.assertEqual((g["state"], g["minutes"]), ("unresolved", 60))
        jirapost._ledger_put("old", dict(base, status="pending"))
        self.assertEqual(jirapost.load_ledger()["old:legacy"]["status"], "posted")
        jirapost._ledger_put("old", dict(base, worklog_id="501"))
        jirapost._ledger_put("other", dict(base, status="skipped-duplicate", worklog_id="501"))
        g = jirapost.ledger_groups(DAY)[("ABC-1001", 1)]
        self.assertEqual((g["state"], g["minutes"]), ("posted", 60))

    def test_receipt_final_save_failure_and_reconciliation(self):
        from chitragupta import jirapost
        from unittest.mock import patch
        self.draft()
        d = jirapost.edit(DAY, "ABC-1002", self.cfg(), drop=True)
        e = d["entries"][0]
        self.fake_jobs({"ABC-1001": []})
        put = jirapost._ledger_put
        def fail_final(h, rec):
            if rec["status"] == "posted":
                raise OSError("synthetic failure")
            return put(h, rec)
        with patch.object(jirapost, "_ledger_put", fail_final):
            res = self.post(d["hash"])
        self.assertFalse(res["ok"])
        self.assertEqual(res["results"][0]["status"], "unknown")
        self.assertEqual(jirapost.load_ledger()[e["hash"]]["status"], "pending")
        self.fake_jobs({"ABC-1001": [{"id": "50001", "started": e["started"],
                                      "time_spent": e["time_spent"]}]})
        res = self.post(d["hash"])
        self.assertEqual(res["results"][0]["status"], "skipped-duplicate")
        self.assertEqual(len([j for j in self.jobs if j["pin"]]), 0)

    def test_posts_skips_duplicates_and_never_twice(self):
        from chitragupta import common, jirapost
        d = self.draft()
        a, b = d["entries"]
        # ABC-1002 is already in Jira at the same start with the same time; ABC-1001 has an unrelated worklog
        self.fake_jobs({"ABC-1001": [{"id": "40001", "started": "2026-11-01T10:30:00.000+0000",
                                      "time_spent_seconds": 9000}],
                        "ABC-1002": [{"id": "40002", "started": b["started"], "time_spent": "2h"}]})
        res = self.post(d["hash"])
        self.assertTrue(res["ok"], res)
        st = {r["issue_key"]: (r["status"], r["worklog_id"]) for r in res["results"]}
        self.assertEqual(st, {"ABC-1001": ("posted", "50001"), "ABC-1002": ("skipped-duplicate", "40002")})
        posts = [j for j in self.jobs if j["pin"]]
        self.assertEqual(len(posts), 1)  # one entry = one job
        pin = common.read_json(posts[0]["pin"])
        self.assertEqual(pin["args"], {k: a[k] for k in ("issue_key", "time_spent", "started", "comment")})
        self.assertEqual(posts[0]["reads"], [ADD])
        self.assertNotIn(ADD, posts[0]["writes"])
        led = jirapost.load_ledger()
        self.assertEqual(led[a["hash"]]["worklog_id"], "50001")
        self.assertEqual(led[b["hash"]]["status"], "skipped-duplicate")
        # a second run (a new typed command) posts nothing again: no read, no post job
        self.jobs.clear()
        res = self.post(d["hash"])
        self.assertEqual([r["status"] for r in res["results"]], ["skipped-already-posted"] * 2)
        self.assertEqual(self.jobs, [])
        with self.assertRaises(jirapost.DraftError):  # a posted entry is changed in Jira, not here
            jirapost.edit(DAY, "ABC-1001", self.cfg(), time_spent="1h")

    def test_uncertain_entry_keeps_its_start_and_time(self):
        from chitragupta import jirapost
        d = self.draft()
        a = d["entries"][0]
        for status in ("pending", "failed"):
            jirapost._ledger_put(a["hash"], {"day": DAY, "issue_key": a["issue_key"], "status": status})
            with self.assertRaises(jirapost.DraftError):
                jirapost.edit(DAY, a["issue_key"], self.cfg(), time_spent="1h")
            with self.assertRaises(jirapost.DraftError):
                jirapost.edit(DAY, a["issue_key"], self.cfg(), start="09:00")
        jirapost.edit(DAY, a["issue_key"], self.cfg(), comment="Retested the fix on QA.")  # comment only: fine
        jirapost.edit(DAY, a["issue_key"], self.cfg(), drop=True)  # dropping posts nothing: fine

    def test_unreadable_worklogs_mean_no_post(self):
        d = self.draft()
        self.fake_jobs({}, fail_read=True)
        res = self.post(d["hash"])
        self.assertFalse(res["ok"])
        self.assertEqual({r["status"] for r in res["results"]}, {"failed"})
        self.assertEqual([j for j in self.jobs if j["pin"]], [])

    def test_a_refused_call_is_reported_and_can_be_retried(self):
        from chitragupta import jirapost
        d = self.draft()
        self.fake_jobs({"ABC-1001": [], "ABC-1002": []},
                       post_error="Chitragupta safety guard (read-only): jira_add_worklog comment differs")
        res = self.post(d["hash"])
        self.assertFalse(res["ok"])
        self.assertTrue(all(r["status"] == "failed" and "differs" in r["why"] for r in res["results"]))
        self.assertEqual({v["status"] for v in jirapost.load_ledger().values()}, {"failed"})
        self.fake_jobs({"ABC-1001": [], "ABC-1002": []})
        res = self.post(d["hash"])
        self.assertEqual([r["status"] for r in res["results"]], ["posted", "posted"])

    def test_end_to_end_from_the_typed_command(self):
        """expand → session guard arms → `cli worklog post` consumes → jobs run → ledger."""
        import contextlib
        from chitragupta import cli
        d = self.draft()
        self.fake_jobs({"ABC-1001": [], "ABC-1002": []})
        self.expand("%s %s" % (DAY, d["hash"]), sid="s-7")
        self.assertEqual(self.session_hook(self.helper("%s %s" % (DAY, d["hash"])), sid="s-7"), (0, None))
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s-7"
        self.addCleanup(os.environ.pop, "CLAUDE_CODE_SESSION_ID", None)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(cli.main(["worklog", "post", DAY, d["hash"]]), 0)
        self.assertIn("ABC-1001", buf.getvalue())
        self.assertIn("posted (worklog 5000", buf.getvalue())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):  # the same typed command can't post again
            self.assertEqual(cli.main(["worklog", "post", DAY, d["hash"]]), 1)
        self.assertIn("Not posted", buf.getvalue())


# --------------------------------------------------------------------------- the pre-flight read

ME = "jira-me"  # a confirmed Jira account of yours (profile.accounts)
MATE = "jira-colleague"
ROW = {"id": "400", "started": "2026-10-29T10:00:00.000+0000", "timeSpentSeconds": 600}


class ReadOutcomeTests(Base):
    """jirapost.read_outcome: what one jira_get_worklog answer proves. Only `complete` may authorize an add."""

    def check(self, cases):
        from chitragupta import jirapost
        for name, (raw, want) in cases.items():
            with self.subTest(case=name):
                got = jirapost.read_outcome(raw if isinstance(raw, str) else json.dumps(raw), self.cfg())
                self.assertEqual(got["coverage"], want, "%s -> %s (%s)" % (name, got["coverage"], got["reason"]))
                self.assertTrue(got["reason"] or want == jirapost.COMPLETE, name)
                self.assertLessEqual(len(got["reason"]), jirapost.MAX_REASON, name)

    def test_a_whole_list_is_complete(self):
        """AC-03: the shapes the installed tool contract returns for a complete, unpaged answer."""
        from chitragupta import jirapost
        self.check({
            "the server's own empty answer": ({"worklogs": []}, jirapost.COMPLETE),
            "the server's own answer": ({"worklogs": [ROW]}, jirapost.COMPLETE),
            "a plain list": ([ROW], jirapost.COMPLETE),
            "a plain empty list": ([], jirapost.COMPLETE),
            "page counts that agree": ({"startAt": 0, "maxResults": 20, "total": 1, "worklogs": [ROW]},
                                       jirapost.COMPLETE),
            "a valid zero total": ({"startAt": 0, "maxResults": 50, "total": 0, "worklogs": []}, jirapost.COMPLETE),
            "capacity above the count": ({"maxResults": 1048576, "total": 1, "worklogs": [ROW]}, jirapost.COMPLETE),
            "the last page, said plainly": ({"isLast": True, "worklogs": [ROW]}, jirapost.COMPLETE),
            "a falsy continuation": ({"nextPageToken": "", "worklogs": [ROW]}, jirapost.COMPLETE),
            "a wrapped answer": ({"result": json.dumps({"worklogs": []})}, jirapost.COMPLETE),
            "a text block of JSON": ([{"type": "text", "text": json.dumps({"worklogs": []})}], jirapost.COMPLETE),
            "the server's space-separated start": ({"worklogs": [{"id": "1", "time_spent_seconds": 600,
                                                                 "started": "2026-10-29 10:00:00+05:30",
                                                                 "author": "Some Person"}]}, jirapost.COMPLETE),
        })

    def test_an_answer_that_is_not_a_worklog_list_is_unreadable(self):
        """AC-02 / AC-10: a successful transport proves nothing about the content."""
        from chitragupta import jirapost
        self.check({
            "a message, no list": ({"message": "unavailable"}, jirapost.UNREADABLE),
            "page counts, no list": ({"startAt": 0, "maxResults": 50, "total": 0}, jirapost.UNREADABLE),
            "a null list": ({"worklogs": None}, jirapost.UNREADABLE),
            "a list that is an object": ({"worklogs": {}}, jirapost.UNREADABLE),
            "a list that is a string": ({"worklogs": "none"}, jirapost.UNREADABLE),
            "a list that is a number": ({"worklogs": 0}, jirapost.UNREADABLE),
            "an error beside a list": ({"error": "no permission", "worklogs": []}, jirapost.UNREADABLE),
            "an error flag beside a list": ({"isError": True, "worklogs": []}, jirapost.UNREADABLE),
            "errorMessages beside a list": ({"errorMessages": ["gone"], "worklogs": []}, jirapost.UNREADABLE),
            "success said to be false": ({"success": False, "worklogs": []}, jirapost.UNREADABLE),
            "an HTTP status code": ({"statusCode": 503, "worklogs": []}, jirapost.UNREADABLE),
            "an empty answer": ("", jirapost.UNREADABLE),
            "text, not JSON": ("Error calling tool 'jira_get_worklog': ABC-1001 not found.", jirapost.UNREADABLE),
            "a text block that is not JSON": ([{"type": "text", "text": "Error: not found."}], jirapost.UNREADABLE),
            "two text blocks": ([{"type": "text", "text": json.dumps({"worklogs": [ROW]})},
                                 {"type": "text", "text": json.dumps({"worklogs": []})}], jirapost.UNREADABLE),
            "an unsupported wrapper": ({"content": [{"type": "text", "text": json.dumps({"worklogs": []})}],
                                        "isError": False}, jirapost.UNREADABLE),
            "nesting past unwrapping": (json.dumps(json.dumps(json.dumps(json.dumps(json.dumps(
                {"worklogs": []}))))), jirapost.UNREADABLE),
            "a number": ("7", jirapost.UNREADABLE),
            "a boolean total": ({"total": True, "worklogs": []}, jirapost.UNREADABLE),
            "a negative total": ({"total": -1, "worklogs": []}, jirapost.UNREADABLE),
            "a total in words": ({"total": "2", "worklogs": [ROW]}, jirapost.UNREADABLE),
            "a negative offset": ({"startAt": -5, "worklogs": []}, jirapost.UNREADABLE),
            "a boolean offset": ({"startAt": False, "worklogs": []}, jirapost.UNREADABLE),
            "more rows than the total": ({"total": 0, "worklogs": [ROW]}, jirapost.UNREADABLE),
            "a terminal flag in words": ({"isLast": "yes", "worklogs": []}, jirapost.UNREADABLE),
        })

    def test_an_answer_that_may_not_be_all_of_it_is_partial(self):
        """AC-04 / AC-05: nothing that leaves room for an unseen worklog can prove absence."""
        from chitragupta import jirapost
        self.check({
            "the ticket's first page": ({"startAt": 0, "maxResults": 1, "total": 2, "worklogs": [ROW]},
                                        jirapost.PARTIAL),
            "a later page": ({"startAt": 50, "maxResults": 50, "total": 60, "worklogs": []}, jirapost.PARTIAL),
            "a later page, offset only": ({"startAt": 1, "worklogs": []}, jirapost.PARTIAL),
            "a bigger total": ({"total": 3, "worklogs": [ROW]}, jirapost.PARTIAL),
            "a filled page limit": ({"maxResults": 1, "worklogs": [ROW]}, jirapost.PARTIAL),
            "a page limit of none": ({"maxResults": 0, "worklogs": []}, jirapost.PARTIAL),
            "not the last page": ({"isLast": False, "worklogs": [ROW]}, jirapost.PARTIAL),
            "a next page token": ({"nextPageToken": "CAESB", "worklogs": [ROW]}, jirapost.PARTIAL),
            "a next page link": ({"nextPage": "https://acme.test/worklog?startAt=50", "worklogs": []},
                                 jirapost.PARTIAL),
            "a next link in _links": ({"_links": {"next": "/worklog?startAt=50"}, "worklogs": []}, jirapost.PARTIAL),
            "a cursor": ({"cursor": "abc", "worklogs": []}, jirapost.PARTIAL),
            # the installed mcp-atlassian server marks a cut-short list itself
            "the server says it cut the list": ({"worklogs": [ROW], "truncated": True,
                                                 "hint": "the issue has more worklogs"}, jirapost.PARTIAL),
        })

    def test_a_row_that_cannot_be_compared_blocks_the_whole_list(self):
        """AC-07: completeness is never counted from the rows that happened to parse."""
        from chitragupta import jirapost
        good = dict(ROW)
        self.check({
            "a row that is not a record": ({"worklogs": ["x"]}, jirapost.PARTIAL),
            "a boolean duration": ({"worklogs": [dict(good, timeSpentSeconds=True)]}, jirapost.PARTIAL),
            "a negative duration": ({"worklogs": [dict(good, timeSpentSeconds=-600)]}, jirapost.PARTIAL),
            "no duration at all": ({"worklogs": [{"id": "400", "started": ROW["started"]}]}, jirapost.PARTIAL),
            "a zero duration": ({"worklogs": [dict(good, timeSpentSeconds=0)]}, jirapost.PARTIAL),
            "a duration in prose": ({"worklogs": [{"id": "400", "started": ROW["started"],
                                                   "time_spent": "about an hour"}]}, jirapost.PARTIAL),
            "two durations that disagree": ({"worklogs": [dict(good, time_spent="2h")]}, jirapost.PARTIAL),
            "no start": ({"worklogs": [{"id": "400", "timeSpentSeconds": 600}]}, jirapost.PARTIAL),
            "a null start": ({"worklogs": [dict(good, started=None)]}, jirapost.PARTIAL),
            "the server's literal None": ({"worklogs": [dict(good, started="None")]}, jirapost.PARTIAL),
            "a start in words": ({"worklogs": [dict(good, started="yesterday")]}, jirapost.PARTIAL),
            "a start with no time zone": ({"worklogs": [dict(good, started="2026-10-29T04:30:00")]},
                                          jirapost.PARTIAL),
            "a date with no time": ({"worklogs": [dict(good, started="2026-10-29")]}, jirapost.PARTIAL),
            "one id, two different worklogs": ({"worklogs": [good, dict(good, timeSpentSeconds=1800)]},
                                               jirapost.PARTIAL),
            "a bad row beside a good one": ({"worklogs": [good, "x"], "total": 2}, jirapost.PARTIAL),
        })

    def test_jiras_days_and_weeks_are_read_when_the_seconds_agree(self):
        """Jira shows 8 hours as "1d" and 5 days as "1w". The seconds stay the length; the text only has to agree."""
        from chitragupta import jirapost
        rows = {"1d": 28800, "1d 2h 30m": 37800, "2d 45m": 60300, "1w": 144000, "1w 2d 4h": 216000}
        for text, seconds in rows.items():
            for name in ("time_spent", "timeSpent"):
                with self.subTest(text=text, name=name):
                    got = jirapost.read_outcome({"worklogs": [dict(ROW, timeSpentSeconds=seconds, **{name: text})]}, self.cfg())
                    self.assertEqual((got["coverage"], got["rows"][0]["seconds"]), (jirapost.COMPLETE, seconds))
        day = {"id": "400", "started": ROW["started"]}
        self.check({
            "a day that is not 8 hours": ({"worklogs": [dict(ROW, timeSpentSeconds=27000, time_spent="1d")]}, jirapost.PARTIAL),
            "a week that is not 5 days": ({"worklogs": [dict(ROW, timeSpentSeconds=604800, time_spent="1w")]}, jirapost.PARTIAL),
            "a day without its seconds": ({"worklogs": [dict(day, time_spent="1d")]}, jirapost.PARTIAL),
            "a day whose seconds are no number": ({"worklogs": [dict(day, timeSpentSeconds="28800", time_spent="1d")]},
                                                  jirapost.PARTIAL),
            "units out of order": ({"worklogs": [dict(ROW, timeSpentSeconds=36000, time_spent="2h 1d")]}, jirapost.PARTIAL),
        })
        for text in ("1d", "1w", "1d 2h"):  # what you type for an entry stays hours and minutes
            self.assertIsNone(jirapost.parse_minutes(text))

    def test_a_row_without_an_id_is_still_a_row(self):
        """AC-08: an absent id never hides a valid worklog; it only has no receipt to show."""
        from chitragupta import jirapost
        got = jirapost.read_outcome(json.dumps({"worklogs": [{"started": ROW["started"], "timeSpentSeconds": 600}]}),
                                    self.cfg())
        self.assertEqual(got["coverage"], jirapost.COMPLETE)
        self.assertEqual([r["id"] for r in got["rows"]], [""])

    def test_the_rows_that_can_be_compared_survive_a_partial_answer(self):
        """A duplicate visible on a page that is not whole is still visible to duplicate_of()."""
        from chitragupta import jirapost
        got = jirapost.read_outcome(json.dumps({"total": 9, "worklogs": [ROW]}), self.cfg())
        self.assertEqual(got["coverage"], jirapost.PARTIAL)
        self.assertEqual([r["id"] for r in got["rows"]], ["400"])

    def test_parse_existing_still_decodes_rows_for_its_other_callers(self):
        """The lenient row parser the evening facts use keeps its shape: decoding a row and proving a list is
        whole are now separate jobs, and only the second one gates a post."""
        from chitragupta import jirapost
        rows = jirapost.parse_existing({"worklogs": [ROW, {"id": "9", "time_spent": "1h"}, "x"]}, self.cfg())
        self.assertEqual([r["id"] for r in rows], ["400", "9"])
        self.assertEqual([r["seconds"] for r in rows], [600, 3600])
        self.assertEqual(jirapost.parse_existing({"message": "unavailable"}, self.cfg()), [])
        self.assertEqual(jirapost.parse_existing([ROW], self.cfg())[0]["seconds"], 600)


class PreflightTests(PostFlowTests):
    """A worklog reaches Jira only after a validated, complete read of that issue's worklogs (AC-01 ... AC-14).

    `raw_jobs` hands the check job the exact raw envelopes a Jira MCP server can return, and every post job is
    counted with its real pin arguments, so a test asserts on add counts and not only on the final status."""

    def setUp(self):
        super().setUp()
        from chitragupta import common
        t = common.parse_ts("2026-11-05T12:00:00+0000")
        self.addCleanup(setattr, common, "now", common.now)
        common.now = lambda: t

    # ------------------------------------------------------------------ fixtures
    def one(self):
        """The day's draft reduced to its single ABC-1001 entry (ABC-1002 dropped); its hash is the one to type."""
        from chitragupta import jirapost
        self.draft()
        d = jirapost.load(DAY)
        if any(e["issue_key"] == "ABC-1002" for e in d["entries"]):  # idempotent: a loop reuses the same draft
            d = jirapost.edit(DAY, "ABC-1002", self.cfg(), drop=True)
        return d

    def raw_jobs(self, answers=None, calls=None, fail_read=False, post_error=None, during=None):
        """mcpjobs.run for both Jira jobs. `answers` {issue_key: raw result}: one jira_get_worklog call per key with
        that exact result (a string is passed through character for character). `calls` [(issue_key, raw, extra)]:
        the call list verbatim, for repeated, missing-input, mismatched, errored or oversized calls. `fail_read`
        True, or a message, makes the check job raise JobError with it. `during` runs once the check job has
        answered, the way another run writing meanwhile would. Every post job appends its pinned arguments to
        self.posts and answers with a valid synthetic receipt."""
        from chitragupta import common, mcpjobs
        self.jobs, self.posts = [], []
        ids = iter(range(50001, 50100))
        spec = list(calls) if calls is not None else [(k, v, {}) for k, v in (answers or {}).items()]

        def fake(job, servers, reads, writes, task, schema, cfg, health, day=None, max_turns=5, **kw):
            pin = kw.get("post_pin")
            self.jobs.append({"job": job, "servers": servers, "reads": reads, "writes": writes, "pin": pin,
                              "max_turns": max_turns, "task": task})
            if job == "jira-worklog-check":
                if fail_read:
                    raise mcpjobs.JobError(
                        fail_read if isinstance(fail_read, str) else "server mcp-atlassian unreachable", skip=True)
                out = []
                for item in spec:
                    key, raw = item[0], item[1]
                    c = {"name": GET, "input": None if key is None else {"issue_key": key}, "is_error": False,
                         "result": raw if isinstance(raw, str) or raw is None else json.dumps(raw)}
                    c.update(item[2] if len(item) > 2 else {})
                    out.append(c)
                if during:
                    during()
                return {"calls": out, "result": '{"done": true}'}
            args = common.read_json(pin)["args"]
            self.posts.append(dict(args))
            if post_error:
                return {"calls": [{"name": ADD, "input": args, "is_error": True, "result": post_error}], "result": ""}
            wid = str(next(ids))
            return {"calls": [{"name": ADD, "input": args, "is_error": False,
                               "result": json.dumps({"message": "Worklog added successfully",
                                                     "worklog": {"id": wid, "timeSpent": args["time_spent"]}})}],
                    "result": '{"done": true}'}
        mcpjobs.run = fake

    def only(self, res):
        self.assertEqual(len(res["results"]), 1, res)
        return res["results"][0]

    def shifted(self, started, seconds=0, offset_hours=None):
        """`started` moved by `seconds`, written the way Jira writes it, optionally at another UTC offset (the same
        instant, a different wall clock: Asia/Kolkata is +5:30, UTC is 0)."""
        import datetime as dt
        from chitragupta import common
        t = common.parse_ts(started) + dt.timedelta(seconds=seconds)
        if offset_hours is not None:
            t = t.astimezone(dt.timezone(dt.timedelta(hours=offset_hours)))
        return t.strftime("%Y-%m-%dT%H:%M:%S.000%z")

    def clear_ledger(self):
        """A fresh start for the next case: no receipts, and no earlier case's read kept for the next review."""
        from chitragupta import common, jirapost
        common.write_json(jirapost.ledger_path(), {})
        common.write_json(jirapost.observed_path(DAY), {})

    def held(self, res):
        """The entry was held: nothing sent, no post job, and the report names the issue."""
        from chitragupta import jirapost
        self.assertEqual(self.posts, [], self.posts)
        self.assertEqual([j for j in self.jobs if j["pin"]], [])
        r = self.only(res)
        self.assertEqual(r["status"], "failed", r)
        self.assertIn("not sent", r["why"])
        self.assertIn("ABC-1001", jirapost.report(res))
        self.assertFalse(res["ok"])
        # Every reason the read check produces is short enough that the MAX_REASON cap never eats the advice that
        # closes it. This runs for each case the whole class drives, so a phrase too long to fit is caught where it
        # is added. A run-level stop (the time budget) is not one of these: it has its own wording and no advice.
        if "could not check" in r["why"] or "already looks like this entry" in r["why"]:
            self.assertIn("review the issue in Jira", r["why"])
        return r

    def test_ambiguous_pages_and_mismatched_answers_never_authorize_an_add(self):
        from chitragupta import jirapost
        d = self.one()
        cases = {
            "continuation": {"hasMore": True, "worklogs": []},
            "capacity": {"maxResults": 1, "total": 2, "worklogs": [ROW, dict(ROW, id="401")]},
            "overlap": {"total": 2, "worklogs": [ROW, dict(ROW, id=400)]},
            "conflicting offsets": {"startAt": 0, "start_at": 1, "worklogs": []},
            "wrong key": {"issue_key": "ABC-9999", "worklogs": []},
            "wrong row key": {"worklogs": [dict(ROW, issueKey="ABC-9999")]},
            "status": {"status": "error", "worklogs": []},
            "error block": [{"type": "error", "text": "[]"}],
            "nested flag": {"result": json.dumps([{"type": "text", "isError": True, "text": "[]"}])},
        }
        for name, value in cases.items():
            with self.subTest(name=name):
                self.clear_ledger()
                self.raw_jobs({"ABC-1001": value})
                self.held(self.post(d["hash"]))
                self.assertEqual(jirapost.load_ledger(), {})

    def test_conflicting_durations_invalid_start_and_invalid_ids_are_held(self):
        from chitragupta import jirapost
        d = self.one()
        e = d["entries"][0]
        match = {"started": e["started"], "timeSpentSeconds": e["minutes"] * 60}
        for extra in ({"time_spent_seconds": 60}, {"time_spent_seconds": True},
                      {"time_spent": "2h 30m", "timeSpent": "1m"}, {"started": "2026-11-02+05:30"},
                      {"id": {"details": "private-payload"}}, {"id": "private-payload"}, {"id": True}):
            with self.subTest(extra=extra):
                self.clear_ledger()
                self.raw_jobs({"ABC-1001": [dict(match, **extra)]})
                res = self.post(d["hash"])
                self.held(res)
                self.assertNotIn("private-payload", jirapost.report(res) + json.dumps(res))
                self.assertEqual(jirapost.load_ledger(), {})
        self.clear_ledger()
        self.raw_jobs({"ABC-1001": {"issueKey": "abc-01001", "statusCode": 200, "worklogs": [
            dict(match, id=400, time_spent_seconds=match["timeSpentSeconds"], timeSpent="2h 30m")]}})
        r = self.only(self.post(d["hash"]))
        self.assertEqual((r["status"], r["worklog_id"]), ("skipped-duplicate", "400"))
        self.assertEqual(self.posts, [])

    def test_an_earlier_full_day_worklog_no_longer_blocks_the_ticket(self):
        """A "1d" row of another day is read like any other, so the entry is added; a length that disagrees holds it."""
        d = self.one()
        row = {"id": "399", "started": "2026-10-01T10:00:00.000+0000", "time_spent": "1d", "time_spent_seconds": 28800}
        self.raw_jobs({"ABC-1001": [row]})
        self.assertEqual(self.only(self.post(d["hash"]))["status"], "posted")
        self.assertEqual(len(self.posts), 1)
        self.clear_ledger()
        self.raw_jobs({"ABC-1001": [dict(row, time_spent_seconds=27000)]})
        self.held(self.post(self.one()["hash"]))

    def test_check_stream_keeps_only_valid_inline_text(self):
        from unittest.mock import patch
        from chitragupta import mcpjobs
        use = {"type": "tool_use", "id": "read", "name": GET, "input": {"issue_key": "ABC-1001"}}
        good = {"type": "text", "text": "[]"}
        for blocks, expected in (([good], "[]"), ([], None), ([dict(good, type="error")], None),
                                 ([dict(good, text=None)], None), ([good, dict(good, text="")], None)):
            with self.subTest(blocks=blocks):
                answer = {"type": "tool_result", "tool_use_id": "read", "content": blocks}
                stream = "\n".join(json.dumps({"type": role, "message": {"content": [item]}})
                                   for role, item in (("assistant", use), ("user", answer)))
                with patch.object(mcpjobs, "_persisted") as saved:
                    call = mcpjobs.parse_stream(stream, worklog_check=True)["calls"][0]
                saved.assert_not_called()
                self.assertEqual(call["result"], expected)
        moved = {"type": "tool_result", "tool_use_id": "read", "content": "Full output saved to: C:\\t\\r.txt"}
        stream = "\n".join(json.dumps(line) for line in (
            {"type": "assistant", "message": {"content": [use]}},
            {"type": "user", "message": {"content": [moved]}, "tool_use_result": {"content": "[]"}}))
        call = mcpjobs.parse_stream(stream, worklog_check=True)["calls"][0]
        self.assertTrue(call["oversized"])  # the check before a post takes inline text only: this issue is held

    def test_broken_block_is_local_to_its_issue(self):
        from chitragupta import jirapost
        d = self.draft()
        for bad in ([{"type": "text", "text": None}], [dict(ROW, started="0001-01-01T00:00:00+23:59")]):
            with self.subTest(bad=bad):
                self.clear_ledger()
                self.raw_jobs({"ABC-1001": bad, "ABC-1002": []})
                res = self.post(d["hash"])
                self.assertFalse(res["ok"])
                self.assertEqual([r["status"] for r in res["results"]], ["failed", "posted"])
                self.assertEqual([p["issue_key"] for p in self.posts], ["ABC-1002"])
                self.assertEqual([r["issue_key"] for r in jirapost.load_ledger().values()], ["ABC-1002"])

    def test_failed_attempt_is_unknown_unless_definitely_unsent(self):
        from chitragupta import jirapost
        d = self.one()
        self.raw_jobs({"ABC-1001": []}, post_error="server failed")
        self.assertEqual(self.only(self.post(d["hash"]))["status"], "failed")
        before = jirapost.load_ledger()
        self.raw_jobs({"ABC-1001": {"message": "unavailable"}})
        r = self.only(self.post(d["hash"]))
        self.assertEqual(r["status"], "unknown")
        self.assertNotIn("nothing reached Jira", r["why"])
        self.assertEqual(jirapost.load_ledger(), before)
        self.assertEqual(self.posts, [])
        h = d["entries"][0]["hash"]
        jirapost._ledger_put(h, dict(before[h], sent=False))
        self.held(self.post(d["hash"]))

    # ------------------------------------------------------------------ AC-01, AC-04: the two verified failures
    def test_ac01_a_successful_read_without_a_list_adds_nothing(self):
        """AC-01: transport succeeded, the answer carries no worklog list: zero adds, no pin, no ledger record."""
        from chitragupta import jirapost
        d = self.one()
        self.raw_jobs({"ABC-1001": '{"message":"unavailable"}'})
        res = self.post(d["hash"])
        self.held(res)
        self.assertEqual(jirapost.load_ledger(), {})

    def test_ac04_a_partial_first_page_adds_nothing(self):
        """AC-04: one of two records on the page; the second is unseen, so absence cannot be proved."""
        from chitragupta import jirapost
        d = self.one()
        self.raw_jobs({"ABC-1001": '{"startAt":0,"maxResults":1,"total":2,"worklogs":[{"id":"400",'
                                   '"started":"2026-10-29T10:00:00Z","timeSpentSeconds":600}]}'})
        res = self.post(d["hash"])
        self.held(res)
        self.assertEqual(jirapost.load_ledger(), {})

    # ------------------------------------------------------------------ AC-02
    def test_ac02_broken_answers_never_crash_and_never_write_blind(self):
        """AC-02: a null list, a wrong type, unexpected text, an error envelope and a broken MCP wrapper are each
        handled, and none of them authorizes an add."""
        from chitragupta import jirapost
        d = self.one()
        for name, raw in (("a null list", '{"worklogs":null}'),
                          ("a wrong type", '{"worklogs":"none"}'),
                          ("a list that is an object", '{"worklogs":{}}'),
                          ("unexpected text", "Error calling tool: ABC-1001 not found."),
                          ("an empty answer", ""),
                          ("an error envelope with a list", '{"error":"no permission","worklogs":[]}'),
                          ("an error flag with a list", '{"isError":true,"worklogs":[]}'),
                          ("a broken MCP wrapper",
                           json.dumps({"content": [{"type": "text", "text": '{"worklogs": []}'}], "isError": False})),
                          ("two text blocks",
                           json.dumps([{"type": "text", "text": '{"worklogs": []}'},
                                       {"type": "text", "text": '{"worklogs": []}'}]))):
            with self.subTest(case=name):
                self.raw_jobs({"ABC-1001": raw})
                res = self.post(d["hash"])
                self.held(res)
                self.assertEqual(jirapost.load_ledger(), {}, name)
                self.assertEqual(jirapost.load(DAY)["hash"], d["hash"], name)  # the draft is untouched

    # ------------------------------------------------------------------ AC-03
    def test_ac03_a_complete_answer_posts_once_and_a_confirmed_retry_is_skipped(self):
        """AC-03: a complete plain list and a supported empty envelope each add the entry exactly once; the next
        typed command, with the posted worklog now in the answer, skips it."""
        from chitragupta import jirapost
        for name, raw in (("an empty envelope", '{"worklogs":[]}'),
                          ("a plain empty list", "[]"),
                          ("counts that agree", '{"startAt":0,"maxResults":20,"total":0,"worklogs":[]}')):
            with self.subTest(case=name):
                self.clear_ledger()
                d = self.one()
                e = d["entries"][0]
                self.raw_jobs({"ABC-1001": raw})
                res = self.post(d["hash"])
                self.assertEqual(len(self.posts), 1, name)
                r = self.only(res)
                self.assertEqual(r["status"], "posted", r)
                self.assertTrue(res["ok"], res)
                self.assertEqual(jirapost.load_ledger()[e["hash"]]["worklog_id"], r["worklog_id"])
                # A fresh approval, the posted worklog now in Jira: nothing is added again. The ledger settles this
                # before any read, so the guard holds even if the answer is useless - assert that no job ran at all,
                # which is the real invariant here; the read-driven duplicate skip is AC-06's and AC-08's.
                self.raw_jobs({"ABC-1001": "a torn answer that proves nothing"})
                again = self.post(d["hash"])
                self.assertEqual(self.posts, [], name)
                self.assertEqual(self.jobs, [], name)  # short-circuited on the ledger: no read, no add
                self.assertEqual(self.only(again)["status"], "skipped-already-posted")

    # ------------------------------------------------------------------ AC-05
    def test_ac05_anything_that_contradicts_completion_holds_the_issue(self):
        """AC-05: an offset, a total, a limit, a repeated cursor, a next link or a terminal flag each hold the
        entry, and no follow-up call is made: the installed tool contract has no page argument to make one with."""
        from chitragupta import jirapost
        d = self.one()
        row = {"id": "400", "started": "2026-10-29T10:00:00.000+0000", "timeSpentSeconds": 600}
        for name, raw in (("an offset", {"startAt": 5, "maxResults": 50, "total": 60, "worklogs": []}),
                          ("a bigger total", {"total": 3, "worklogs": [row]}),
                          ("a filled limit", {"maxResults": 1, "worklogs": [row]}),
                          ("a repeated cursor", {"cursor": "CAESB", "nextPageToken": "CAESB", "worklogs": [row]}),
                          ("a next link", {"_links": {"next": "/worklog?startAt=50"}, "worklogs": []}),
                          ("a terminal flag", {"isLast": False, "worklogs": [row]}),
                          ("the server's own cut-short marker",
                           {"worklogs": [row], "truncated": True, "hint": "the issue has more worklogs"})):
            with self.subTest(case=name):
                self.raw_jobs({"ABC-1001": raw})
                res = self.post(d["hash"])
                self.held(res)
                self.assertEqual([j["job"] for j in self.jobs], ["jira-worklog-check"], name)  # one read, no more
                self.assertEqual(jirapost.load_ledger(), {}, name)
                # "No unbounded follow-up calls" as something the answer could actually break: a partial page
                # must not buy the agent extra turns to go chasing it, and the task must not ask it to page.
                job = self.jobs[0]
                self.assertLessEqual(job["max_turns"], 2 * len(["ABC-1001"]) + 3, name)
                self.assertNotIn("startAt", job["task"], name)
                for word in ("next page", "paginate", "until there are no more", "all pages"):
                    self.assertNotIn(word, job["task"].lower(), name)
        self.assertFalse(jirapost.PAGEABLE)  # the contract takes issue_key and nothing else

    # ------------------------------------------------------------------ AC-06
    def test_lost_receipt_partial_then_complete_match(self):
        from chitragupta import jirapost, mcpjobs
        from unittest.mock import patch
        d = self.one()
        e = d["entries"][0]
        self.raw_jobs({"ABC-1001": []})
        fake = mcpjobs.run
        def lost(*a, **kw):
            res = fake(*a, **kw)
            if kw.get("post_pin"):
                res["calls"][0]["result"] = None
            return res
        with patch.object(mcpjobs, "run", lost):
            self.assertEqual(self.only(self.post(d["hash"]))["status"], "unknown")
        count = len(self.posts)
        other = {"id": "500", "started": "2026-10-29T10:00:00.000+0000", "timeSpentSeconds": 600}
        mine = {"id": "501", "started": e["started"], "timeSpentSeconds": e["minutes"] * 60}
        self.raw_jobs({"ABC-1001": {"total": 2, "maxResults": 1, "worklogs": [other]}})
        self.assertEqual(self.only(self.post(d["hash"]))["status"], "unknown")
        count += len(self.posts)
        self.raw_jobs({"ABC-1001": {"total": 2, "worklogs": [other, mine]}})
        r = self.only(self.post(d["hash"]))
        self.assertEqual((r["status"], r["worklog_id"]), ("skipped-duplicate", "501"))
        self.assertEqual(count + len(self.posts), 1)
        self.assertEqual(jirapost.ledger_groups(DAY)[("ABC-1001", 1)]["minutes"], e["minutes"])

    def test_ac06_a_duplicate_beyond_the_page_blocks_until_the_read_is_complete(self):
        """AC-06: paging is not supported, so the first partial page blocks the post whether or not the duplicate
        is on it; a later complete answer skips the entry instead."""
        from chitragupta import jirapost
        d = self.one()
        e = d["entries"][0]
        mine = {"id": "40007", "started": e["started"], "timeSpentSeconds": e["minutes"] * 60}
        other = {"id": "400", "started": "2026-10-29T10:00:00.000+0000", "timeSpentSeconds": 600}
        # the duplicate is on a page we never see
        self.raw_jobs({"ABC-1001": {"startAt": 0, "maxResults": 1, "total": 2, "worklogs": [other]}})
        self.held(self.post(d["hash"]))
        self.assertEqual(jirapost.load_ledger(), {})
        # the duplicate is visible but the page is still not whole: held, and the reason says a match was seen
        self.raw_jobs({"ABC-1001": {"total": 5, "worklogs": [mine]}})
        r = self.held(self.post(d["hash"]))
        self.assertIn("already looks like this entry", r["why"])
        self.assertEqual(jirapost.load_ledger(), {})
        # the complete answer arrives: the entry is skipped, with the Jira id
        self.raw_jobs({"ABC-1001": {"total": 1, "worklogs": [mine]}})
        res = self.post(d["hash"])
        self.assertEqual(self.posts, [])
        r = self.only(res)
        self.assertEqual((r["status"], r["worklog_id"]), ("skipped-duplicate", "40007"))
        self.assertTrue(res["ok"], res)

    # ------------------------------------------------------------------ AC-07
    def test_ac07_an_unusable_row_means_the_list_is_neither_empty_nor_complete(self):
        """AC-07: an invalid start, a boolean duration, unusable seconds or an id that repeats inconsistently each
        stop the answer from standing as a valid empty or complete list."""
        from chitragupta import jirapost
        d = self.one()
        good = {"id": "400", "started": "2026-10-29T10:00:00.000+0000", "timeSpentSeconds": 600}
        for name, rows in (("an invalid start", [dict(good, started="yesterday")]),
                           ("a start with no time zone", [dict(good, started="2026-10-29T04:30:00")]),
                           ("a boolean duration", [dict(good, timeSpentSeconds=True)]),
                           ("unusable seconds", [dict(good, timeSpentSeconds=-600)]),
                           ("no duration at all", [{"id": "400", "started": good["started"]}]),
                           ("an id that repeats inconsistently", [good, dict(good, timeSpentSeconds=1800)]),
                           ("a row that is not a record", [good, "x"])):
            with self.subTest(case=name):
                self.raw_jobs({"ABC-1001": {"worklogs": rows}})
                self.held(self.post(d["hash"]))
                self.assertEqual(jirapost.load_ledger(), {}, name)

    # ------------------------------------------------------------------ AC-08
    def test_ac08_who_the_matching_worklog_belongs_to_decides(self):
        """AC-08: yours and an unknown author both block the add; a confirmed colleague's worklog is not your
        duplicate. A matching worklog without an id still blocks, with the existing placeholder."""
        from chitragupta import jirapost
        from tests.support import write_config
        write_config(self.home, {"ticket_prefixes": ["ABC"],
                                 "jira_worklog": {"attribution": {"enabled": False}},
                                 "profile": {"accounts": [{"provider": "jira", "instance": "acme.test", "id": ME}],
                                             "jira_projects": ["ABC"]},
                                 "mcp": {"jira": {"enabled": True, "worklog_post": True}}})
        # The last case is the shape the installed mcp-atlassian build really sends: `author` as a display name,
        # not an object. That never confirms anyone, so it counts as unknown and blocks - the safe way round.
        for name, author, want in (("mine", {"accountId": ME}, "skipped-duplicate"),
                                   ("an unknown author", None, "skipped-duplicate"),
                                   ("a confirmed colleague", {"accountId": MATE}, "posted"),
                                   ("an author sent as a plain name", "A Colleague", "skipped-duplicate")):
            with self.subTest(case=name):
                self.clear_ledger()
                d = self.one()
                e = d["entries"][0]
                row = {"id": "40007", "started": e["started"], "timeSpentSeconds": e["minutes"] * 60}
                if author:
                    row["author"] = author
                self.raw_jobs({"ABC-1001": {"worklogs": [row], "total": 1}})
                r = self.only(self.post(d["hash"]))
                self.assertEqual(r["status"], want, "%s -> %s" % (name, r))
                self.assertEqual(len(self.posts), 1 if want == "posted" else 0, name)
        # a duplicate with no id keeps the existing placeholder rather than becoming a post
        self.clear_ledger()
        d = self.one()
        e = d["entries"][0]
        self.raw_jobs({"ABC-1001": {"worklogs": [{"started": e["started"], "timeSpentSeconds": e["minutes"] * 60}],
                                    "total": 1}})
        r = self.only(self.post(d["hash"]))
        self.assertEqual((r["status"], r["worklog_id"]), ("skipped-duplicate", "?"))
        self.assertEqual(self.posts, [])
        self.assertEqual(jirapost.load_ledger()[e["hash"]]["worklog_id"], "?")

    # ------------------------------------------------------------------ AC-09
    def test_ac09_the_minute_boundary_and_equivalent_time_zones_are_unchanged(self):
        """AC-09: 59 seconds apart is the same worklog and 60 is not; the same instant written at another UTC
        offset still matches, and a length that differs never does. A worklog that is not the entry is time the review
        did not count, so the entry is held (A01: it used to be posted on top of it)."""
        for name, secs, offset, dur, want in (
                ("59 seconds earlier", -59, None, 0, "skipped-duplicate"),
                ("59 seconds later", 59, None, 0, "skipped-duplicate"),
                ("60 seconds later", 60, None, 0, "failed"),
                ("60 seconds earlier", -60, None, 0, "failed"),
                ("the same instant in UTC", 0, 0, 0, "skipped-duplicate"),
                ("the same instant at +05:30", 0, 5.5, 0, "skipped-duplicate"),
                ("the same instant at -04:00", 0, -4, 0, "skipped-duplicate"),
                ("one second longer", 0, None, 1, "failed")):
            with self.subTest(case=name):
                self.clear_ledger()
                d = self.one()
                e = d["entries"][0]
                self.raw_jobs({"ABC-1001": {"total": 1, "worklogs": [
                    {"id": "40007", "started": self.shifted(e["started"], secs, offset),
                     "timeSpentSeconds": e["minutes"] * 60 + dur}]}})
                r = self.only(self.post(d["hash"]))
                self.assertEqual(r["status"], want, "%s -> %s" % (name, r))
                self.assertEqual(self.posts, [], name)
                self.assertEqual("not sent" in r["why"], want == "failed", r)

    # ------------------------------------------------------------------ AC-10
    def test_ac10_no_unrelated_or_unreliable_answer_can_authorize_a_write(self):
        """AC-10: a missing answer, an oversized one, one for another issue, one repeated inconsistently and one
        the tool marked as an error are each unable to show that the entry is not in Jira."""
        from chitragupta import jirapost
        d = self.one()
        empty = '{"worklogs":[]}'
        one = json.dumps({"worklogs": [{"id": "9", "started": "2026-10-29T10:00:00.000+0000",
                                        "timeSpentSeconds": 600}]})
        for name, calls in (
                ("no answer at all", []),
                ("an answer with no input", [(None, empty, {})]),
                ("an input that is not a record", [("ABC-1001", empty, {"input": "ABC-1001"})]),
                ("an oversized answer", [("ABC-1001", empty, {"oversized": True})]),
                ("a lost answer", [("ABC-1001", None, {})]),
                ("an answer for another issue", [("ABC-9999", empty, {})]),
                ("another tool's answer", [("ABC-1001", empty, {"name": "mcp__%s__jira_get_issue" % SERVER})]),
                ("another server's answer", [("ABC-1001", empty, {"name": "mcp__other__jira_get_worklog"})]),
                ("read twice, answers differ", [("ABC-1001", one, {}), ("ABC-1001", empty, {})]),
                ("read twice, the other way round", [("ABC-1001", empty, {}), ("ABC-1001", one, {})]),
                ("marked as a tool error", [("ABC-1001", empty, {"is_error": True})])):
            with self.subTest(case=name):
                self.raw_jobs(calls=calls)
                self.held(self.post(d["hash"]))
                self.assertEqual(jirapost.load_ledger(), {}, name)
        # the same answer twice proves no less than once: a repeat alone must not hold a good read
        self.raw_jobs(calls=[("ABC-1001", empty, {}), ("ABC-1001", empty, {})])
        self.assertEqual(self.only(self.post(d["hash"]))["status"], "posted")
        self.assertEqual(len(self.posts), 1)

    # ------------------------------------------------------------------ AC-11
    def test_ac11_one_unreadable_issue_does_not_hold_a_verified_one(self):
        """AC-11: a batch of two issues over two days, with a follow-up part on the first. Only the eligible
        entries of the issue that read completely are sent; the run's result reflects the held ones."""
        from chitragupta import common, jirapost
        day2 = "2026-11-03"
        common.write_json(common.hp("data", "timesheets", day2 + ".json"),
                          {"day": day2, "status": "sent", "entries": [
                              {"ticket": "ABC-1001", "minutes": 45, "start_hhmm": "09:30",
                               "desc": "Finished the retry change."},
                              {"ticket": "ABC-1002", "minutes": 30, "start_hhmm": "14:00",
                               "desc": "Reviewed the fix with the team."}]})
        self.draft()
        jirapost.ensure(day2, self.cfg())
        # a second part of ABC-1001 on the first day, shaped the way a follow-up entry is
        raw = common.read_json(jirapost.draft_path(DAY))
        first = dict(raw["entries"][0])
        raw["entries"].append(dict(first, part=2, start="16:00", time_spent="30m", minutes=30,
                                   started=jirapost.started(DAY, "16:00", self.cfg()),
                                   comment="Added the follow-up note."))
        common.write_json(jirapost.draft_path(DAY), raw)
        drafts = [jirapost.load(DAY), jirapost.load(day2)]
        self.assertEqual([jirapost.entry_id(e) for e in drafts[0]["entries"]],
                         ["ABC-1001", "ABC-1002", "ABC-1001#2"])
        h = jirapost.range_hash(drafts)
        self.raw_jobs({"ABC-1001": '{"worklogs":[]}', "ABC-1002": '{"message":"unavailable"}'})
        res = jirapost.post({"from": DAY, "to": day2, "hash": h}, gate=lambda a: (None, {}))
        got = {(r["day"], r["entry"]): r["status"] for r in res["results"]}
        self.assertEqual(got, {(DAY, "ABC-1001"): "posted", (DAY, "ABC-1001#2"): "posted",
                               (DAY, "ABC-1002"): "failed", (day2, "ABC-1001"): "posted",
                               (day2, "ABC-1002"): "failed"})
        self.assertEqual([p["issue_key"] for p in self.posts], ["ABC-1001"] * 3)
        self.assertFalse(res["ok"])  # the held entries are not a success
        self.assertEqual({v["status"] for v in jirapost.load_ledger().values()}, {"posted"})

    # ------------------------------------------------------------------ AC-12
    def test_ac12_an_unresolved_entry_stays_frozen_and_is_not_tried_again(self):
        """AC-12: an entry whose earlier attempt may be in Jira keeps its time and start, is reported unknown
        rather than as a failure or a success, and no new attempt is made."""
        from chitragupta import jirapost
        d = self.one()
        e = d["entries"][0]
        for status in ("pending", "unknown"):
            with self.subTest(status=status):
                self.clear_ledger()
                jirapost._ledger_put(e["hash"], {"day": DAY, "issue_key": e["issue_key"], "status": status,
                                                 "time_spent": e["time_spent"], "started": e["started"]})
                before = jirapost.load_ledger()
                self.raw_jobs({"ABC-1001": '{"message":"unavailable"}'})
                res = self.post(d["hash"])
                r = self.only(res)
                self.assertEqual(r["status"], "unknown", r)
                self.assertNotIn("not sent", r["why"])  # it may already be in Jira: never reported as nothing sent
                self.assertEqual(self.posts, [])
                self.assertEqual(jirapost.load_ledger(), before)  # no new record, no overwrite
                self.assertFalse(res["ok"])
                with self.assertRaises(jirapost.DraftError):  # its time and start stay locked
                    jirapost.edit(DAY, e["issue_key"], self.cfg(), time_spent="1h")
                with self.assertRaises(jirapost.DraftError):
                    jirapost.edit(DAY, e["issue_key"], self.cfg(), start="09:00")

    # ------------------------------------------------------------------ AC-13
    def test_ac13_the_budget_and_ledger_guards_still_prevent_a_second_write(self):
        """AC-13: the eight-minute start budget stops the run before any read, and a ledger record another run
        wrote between the read and the call leaves the entry to that run."""
        from chitragupta import jirapost
        d = self.one()
        e = d["entries"][0]
        real = jirapost._clock
        self.addCleanup(setattr, jirapost, "_clock", real)
        ticks = iter([0.0] + [jirapost.POST_BUDGET_S + 1.0] * 50)
        jirapost._clock = lambda: next(ticks)
        self.raw_jobs({"ABC-1001": '{"worklogs":[]}'})
        r = self.held(self.post(d["hash"]))
        self.assertIn("time ran out", r["why"])
        self.assertEqual(self.jobs, [])  # not even the read job started
        self.assertEqual(jirapost.load_ledger(), {})
        jirapost._clock = real

        def meanwhile():  # another run writes a try for this entry while the read job is running
            jirapost._ledger_put(e["hash"], {"day": DAY, "issue_key": e["issue_key"], "status": "pending"})
        self.raw_jobs({"ABC-1001": '{"worklogs":[]}'}, during=meanwhile)
        r = self.only(self.post(d["hash"]))
        self.assertEqual(r["status"], "unknown", r)
        self.assertIn("another post of this entry ran meanwhile", r["why"])
        self.assertEqual(self.posts, [])

    def test_ac13_a_changed_hash_and_the_typed_command_still_refuse(self):
        """AC-13: the reviewed-hash check and the typed-command gate are untouched by the stricter read."""
        from chitragupta import jirapost
        d = self.one()
        self.raw_jobs({"ABC-1001": '{"worklogs":[]}'})
        res = jirapost.post({"from": DAY, "to": DAY, "hash": "0123456789ab"}, gate=lambda a: (None, {}))
        self.assertFalse(res["ok"])
        self.assertIn("changed since you reviewed it", res["error"])
        self.assertEqual(self.jobs, [])
        # the real gate: without the typed command nothing runs, whatever the read would have said
        self.assertIn("/cg:worklog-post command you type",
                      jirapost.post({"from": DAY, "to": DAY, "hash": d["hash"]})["error"])
        self.assertEqual(self.posts, [])

    # ------------------------------------------------------------------ AC-14
    def test_ac14_a_held_entry_never_repeats_what_jira_said(self):
        """AC-14: the reason a post was held is a short fixed phrase; no part of the answer reaches the report,
        the result or the ledger."""
        from chitragupta import jirapost
        d = self.one()
        secret = "s3cr3t-token-ABCDEF ticket XYZ-42 https://internal.example/boom"
        for raw in ('{"message":"%s"}' % secret, '{"error":"%s","worklogs":[]}' % secret, secret,
                    json.dumps({"worklogs": [{"id": secret, "started": "nope", "timeSpentSeconds": 1}]})):
            with self.subTest(raw=raw[:40]):
                self.raw_jobs({"ABC-1001": raw})
                res = self.post(d["hash"])
                r = self.held(res)
                blob = json.dumps(res) + jirapost.report(res) + json.dumps(jirapost.load_ledger())
                for piece in ("s3cr3t", "XYZ-42", "internal.example", "boom"):
                    self.assertNotIn(piece, blob)
                self.assertIn("review the issue in Jira", r["why"])
        # The job's own failure message is the other way foreign text can reach the report: mcpjobs raises
        # JobError carrying the tail of the MCP subprocess's output, which can hold a token or an address.
        with self.subTest(raw="the read job's own error"):
            self.raw_jobs({}, fail_read="claude rc=1: %s" % secret)
            res = self.post(d["hash"])
            r = self.held(res)
            blob = json.dumps(res) + jirapost.report(res) + json.dumps(jirapost.load_ledger())
            for piece in ("s3cr3t", "XYZ-42", "internal.example", "boom", "rc=1"):
                self.assertNotIn(piece, blob)
            self.assertIn("review the issue in Jira", r["why"])  # and the advice survives the length cap

    def test_ac14_the_evening_facts_keep_their_own_completeness_rule(self):
        """AC-14: the shared row parser is used by the evening facts too. Their own rule - Jira's `total`, and no
        more rows than it - is unchanged by this fix: the pre-flight's stricter page and row checks decide whether
        an *add* is safe, and must not leak into what reconciliation may conclude about a worklog being gone."""
        from chitragupta import jirapost

        def facts(worklogs, total):
            rec = {"fetched_at": "2026-11-05T20:00:00+0000",
                   "raw": {"issues": [{"key": "ABC-1001", "worklog": {"worklogs": worklogs, "total": total}}]}}
            return jirapost._jira_now(rec, self.cfg())["issues"].get("ABC-1001")

        good = {"id": "1", "started": "2026-11-02T10:00:00.000+0530", "timeSpentSeconds": 1800}
        short = {"id": "2", "started": "2026-11-02T11:00:00.000+0530", "timeSpentSeconds": 0}
        whole = facts([good], 1)
        self.assertTrue(whole["complete"])
        self.assertEqual([r["minutes"] for r in whole["rows"]], [30])
        self.assertEqual([r["id"] for r in whole["rows"]], ["1"])
        # A row the pre-flight would refuse to compare is still a row Jira sent: it keeps the list whole here, so
        # reconciliation can still say a posted worklog is gone. Tightening this would silently stop it saying so.
        self.assertTrue(facts([good, short], 2)["complete"])
        self.assertEqual(len(facts([good, short], 2)["rows"]), 2)
        for name, worklogs, total in (("a bigger total", [good], 2), ("no total", [good], None),
                                      ("a total that is a flag", [good], True)):
            with self.subTest(case=name):
                self.assertFalse(facts(worklogs, total)["complete"], name)
        self.assertIsNotNone(whole["rows"][0]["started"].tzinfo, "a row's start stays an aware datetime")


# --------------------------------------------------------------------------- the pinned guard profile

class PinnedProfileTests(Base):
    def pin(self, deadline=None, server=SERVER, name="p_0123456789abcdef"):
        from chitragupta import common
        self.args = {"issue_key": "ABC-1001", "time_spent": "2h 30m", "started": "2026-11-02T10:30:00.000+0530",
                     "comment": "Retested the upload fix on QA."}
        p = common.wl("cache", "jira-post", name + ".pin.json")
        common.write_json(p, {"job": name, "server": server, "args": self.args,
                              "deadline_epoch": time.time() + 600 if deadline is None else deadline})
        os.environ[common.JIRA_POST_PIN_ENV] = p
        return p

    def reason(self, tool, inp):
        from chitragupta.safety import mcp
        return mcp.reason("jira-worklog-post", tool, inp, cfg={})

    def test_exact_args_once(self):
        self.pin()
        self.assertIsNone(self.reason(ADD, dict(self.args)))
        self.assertIn("already", self.reason(ADD, dict(self.args)))  # claimed once

    def test_altered_or_extra_args_refused(self):
        self.pin()
        for k, v in (("issue_key", "ABC-1002"), ("time_spent", "8h"), ("started", "2026-11-01T10:30:00.000+0530"),
                     ("comment", "Retested the upload fix on QA. "), ("comment", None)):
            with self.subTest(k=k, v=v):
                inp = dict(self.args)
                if v is None:
                    del inp[k]
                else:
                    inp[k] = v
                self.assertIn("differs", self.reason(ADD, inp))
        self.assertIn("remaining_estimate", self.reason(ADD, dict(self.args, remaining_estimate="0m")))
        self.assertIsNone(self.reason(ADD, dict(self.args)))  # refusals didn't use it up

    def test_other_tools_servers_and_no_pin_refused(self):
        from chitragupta import common
        self.pin()
        for tool in ("mcp__%s__jira_update_issue" % SERVER, "mcp__%s__jira_add_comment" % SERVER,
                     "mcp__%s__jira_delete_worklog" % SERVER, "mcp__%s__jira_transition_issue" % SERVER,
                     "mcp__%s__jira_create_issue" % SERVER, "mcp__other__jira_add_worklog", "Bash", "Write",
                     "mcp__slack__slack_send_message"):
            with self.subTest(tool=tool):
                self.assertIsNotNone(self.reason(tool, dict(self.args)))
        self.assertIsNone(self.reason(GET, {"issue_key": "ABC-1001"}))
        self.assertIsNotNone(self.reason(GET, {"issue_key": "ABC-1002"}))
        self.assertIsNone(self.reason("StructuredOutput", {}))
        os.environ[common.JIRA_POST_PIN_ENV] = ""
        self.assertIn("no approved", self.reason(ADD, dict(self.args)))

    def test_late_or_misplaced_pin_refused(self):
        from chitragupta import common
        self.pin(deadline=time.time() - 1)
        self.assertIn("deadline", self.reason(ADD, dict(self.args)))
        p = os.path.join(self.home, "p_0123456789abcdef.pin.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"job": "p_0123456789abcdef", "server": SERVER, "args": self.args, "deadline_epoch": 9e9}, f)
        os.environ[common.JIRA_POST_PIN_ENV] = p
        self.assertIn("outside", self.reason(ADD, dict(self.args)))

    def test_through_the_internal_hook(self):
        from chitragupta.safety import hook
        self.pin()

        def run(tool, inp):
            old_in, old_out = sys.stdin, sys.stdout
            sys.stdin = io.TextIOWrapper(io.BytesIO(json.dumps({"tool_name": tool, "tool_input": inp}).encode()),
                                         encoding="utf-8")
            sys.stdout = io.StringIO()
            try:
                return hook.internal("jira-worklog-post")
            finally:
                sys.stdin, sys.stdout = old_in, old_out
        self.assertEqual(run(ADD, dict(self.args, comment="Changed.")), 2)
        self.assertEqual(run(ADD, dict(self.args)), 0)


class PostJobShapeTests(Base):
    """mcpjobs.run(post_pin=…) against a resolved Jira server: the process behind the command guard is faked."""

    def setUp(self):
        super().setUp()
        from chitragupta import mcpjobs, plugin
        from tests.test_jira_server_resolve import mcp_atlassian
        mcpjobs.claude_json = self._real_mcp[1]
        mcpjobs.run = self._real_mcp[0]
        cj = plugin.claude_json_path()
        os.makedirs(os.path.dirname(cj), exist_ok=True)
        with open(cj, "w", encoding="utf-8") as f:
            json.dump({"mcpServers": {"jira": mcp_atlassian()}, "projects": {}}, f)

    def test_write_job_loads_only_the_add_tool_under_the_pinned_profile(self):
        from chitragupta import common, jirapost, mcpjobs
        from chitragupta.safety import commands
        calls = []
        real_exe, real_run = mcpjobs.claude_exe, commands.run
        self.addCleanup(setattr, mcpjobs, "claude_exe", real_exe)
        self.addCleanup(setattr, commands, "run", real_run)
        mcpjobs.claude_exe = lambda cfg: ["claude"]

        def fake_run(argv, purpose, cwd=None, input_text=None, timeout=120, env_extra=None, cfg=None):
            conf = common.read_json(argv[argv.index("--mcp-config") + 1])
            calls.append({"argv": list(argv), "env": dict(env_extra or {}), "conf": conf,
                          "reason": commands.reason(argv, purpose, cwd=cwd, cfg=cfg)})
            pin = common.read_json(env_extra[common.JIRA_POST_PIN_ENV])
            ev = [{"type": "system", "subtype": "init", "tools": [], "mcp_servers": [{"name": "jira", "status": "connected"}]},
                  {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t0",
                                                                 "name": "mcp__jira__jira_add_worklog", "input": pin["args"]}]}},
                  {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t0",
                                                            "content": json.dumps({"worklog": {"id": "50077"}})}]}},
                  {"type": "result", "subtype": "success", "usage": {}, "total_cost_usd": 0, "result": '{"done": true}'}]
            return 0, "\n".join(json.dumps(e) for e in ev), ""
        commands.run = fake_run
        e = self.draft()["entries"][0]
        health = {}
        status, wid, why = jirapost.post_one(e, self.cfg(), health)
        self.assertEqual((status, wid, why), ("posted", "50077", ""))
        c = calls[0]
        self.assertIsNone(c["reason"])  # the command guard accepts the internal call
        env = c["conf"]["mcpServers"]["jira"]["env"]
        self.assertEqual((env["READ_ONLY_MODE"], env["ENABLED_TOOLS"]), ("false", "jira_add_worklog"))
        self.assertIn('"jira-worklog-post"', c["argv"][c["argv"].index("--settings") + 1])
        self.assertEqual(c["argv"][c["argv"].index("--allowedTools") + 1], "mcp__jira__jira_add_worklog")
        self.assertTrue(c["env"][common.JIRA_POST_PIN_ENV].endswith(".pin.json"))
        self.assertEqual(sum((health["mcp"].get("calls") or {}).values()), 1)  # counted against the daily budget
        # the write mode is only for exactly jira_add_worklog on the resolved server; every other job stays read-only
        with self.assertRaises(mcpjobs.JobError):
            mcpjobs.job_config("jira", ["jira_add_worklog", "jira_update_issue"], "x", self.cfg(), write=True)
        with self.assertRaises(mcpjobs.JobError):
            mcpjobs.job_config("other", ["jira_add_worklog"], "x", self.cfg(), write=True)
        path, _ = mcpjobs.job_config("jira", ["jira_get_issue"], "x", self.cfg())
        self.assertEqual(common.read_json(path)["mcpServers"]["jira"]["env"]["READ_ONLY_MODE"], "true")


if __name__ == "__main__":
    unittest.main()
