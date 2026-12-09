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
