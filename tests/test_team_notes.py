"""Isolated sharing, retrieval, sync policy, opt-in answers, debugging and personal evidence."""
import json
import os
from pathlib import Path
from unittest import mock

from chitragupta import bugmatch, common, debugging, extract, mcpserver, modelbudget, pbc, share, teamnotes, teamsearch
from chitragupta.dashboard import actions, api
from chitragupta.safety import commands
from tests.test_share import Base, KEY


class Notes(Base):
    def setUp(self):
        super().setUp()
        self.folder_target = {"name": "team", "kind": "folder", "path": self.folder}
        self.git = {"name": "team", "kind": "git", "url": "https://acme.test/notes.git", "branch": "main"}
        self.configure(self.folder_target, author="dev1")

    def bundle(self, key="ABC-1042", author="dev2", text=None):
        folder = Path(self.folder, "shares", key, "20260113-0830-team")
        folder.mkdir(parents=True, exist_ok=True)
        meta = json.dumps({"by": author, "title": "Order processing"})
        body = ("## Findings\n### Errors\nIntegrityError: duplicate key violates unique constraint orders_ref\n"
                "### Root cause\nA callback was retried.\n### Fix\nStore an idempotency key per event.\n")
        path = folder / "README.md"
        path.write_text("<!-- cg-share " + meta + " -->\n" + (text or body), encoding="utf-8")
        return path

    def test_connect_validates_and_never_replaces(self):
        self.configure()
        body = {"target": self.folder_target, "author": "dev1", "debug_hints": True}
        self.assertEqual(actions.team_connect(dict(body, target=dict(self.folder_target, path="relative")))[0], 422)
        self.assertEqual(actions.team_connect(dict(body, target=dict(self.git, url="https://user@acme.test/repo")))[0], 422)
        self.assertEqual(actions.team_connect(body)[0], 200)
        self.assertEqual(actions.team_connect(dict(body, author="dev2"))[0], 409)
        self.assertEqual(api.team_notes()["author"], "dev1")
        self.assertTrue(api.team_notes()["debug_hints"])
        self.assertEqual(os.listdir(self.folder), [])

    def test_rank_across_sections_and_search_assistant(self):
        self.bundle()
        self.bundle("ABC-1043", "dev1", "### Fix\nReceived the same email twice.")
        cfg = common.load_config()
        with mock.patch.object(extract, "call_claude", side_effect=AssertionError), \
                mock.patch.object(commands, "run", side_effect=AssertionError):
            matches = teamsearch.search("How do we stop duplicate webhooks?", cfg)
            self.assertEqual(matches[0]["key"], "ABC-1042")
            self.assertEqual([n["key"] for n in teamsearch.search("twice", cfg, mine=True)], ["ABC-1043"])
            self.assertEqual(len(teamsearch.search("ABC-1042", cfg)), 1)
            self.assertEqual(teamsearch.search("unknown_column", cfg), [])
            answer = mcpserver.tool_search({"type": "team", "q": "webhooks"}, cfg)
            self.assertIn("ABC-1042", answer)
            self.assertIn("idempotency", answer)
            self.assertNotIn(self.folder, answer)
            self.assertEqual(actions.team_search({"q": "  "})[0], 422)
            self.assertEqual(actions.team_search({"q": "a" * 501})[0], 422)

    def test_preview_change_no_spend_and_only_cited_answers(self):
        path = self.bundle()
        q = {"q": "webhook retry"}
        preview = actions.team_search(q)[1]
        self.assertFalse(preview["estimate"]["fits"])
        with mock.patch.object(extract, "call_claude") as caller:
            self.assertEqual(actions.team_answer(dict(q, token=preview["token"]))[0], 422)
            caller.assert_not_called()
        self.configure(self.folder_target, author="dev1", call_usd=0.10)
        preview = actions.team_search(q)[1]
        self.assertTrue(preview["estimate"]["fits"])
        path.write_text(path.read_text(encoding="utf-8") + "### Repro and tests\nRepeat the same event.", encoding="utf-8")
        with mock.patch.object(extract, "resolve_claude", return_value=["claude"]), \
                mock.patch.object(extract, "call_claude") as caller:
            self.assertEqual(actions.team_answer(dict(q, token=preview["token"]))[0], 422)
            caller.assert_not_called()
            fresh = actions.team_search(q)[1]
            caller.return_value = ({"claims": [{"text": "Use an idempotency key.", "source": "S1"},
                                               {"text": "Unsupported answer", "source": "S99"}]}, 0.02)
            code, result = actions.team_answer(dict(q, token=fresh["token"]))
            self.assertEqual(code, 200, result)
            self.assertEqual([c["key"] for c in result["claims"]], ["ABC-1042"])
            self.assertEqual(json.loads(caller.call_args.args[1]), fresh["payload"])
            self.assertNotIn("dev2", caller.call_args.args[1])
            entries = list(modelbudget._ledger()["entries"].values())
            self.assertEqual((entries[-1]["state"], entries[-1]["actual"]), ("settled", 0.02))

    def test_failed_call_does_not_leak_model_error(self):
        self.configure(self.folder_target, call_usd=0.10)
        self.bundle()
        preview = actions.team_search({"q": "duplicate"})[1]
        with mock.patch.object(extract, "resolve_claude", return_value=["claude"]), \
                mock.patch.object(extract, "call_claude", side_effect=extract.ExtractError("private canned reply")):
            code, result = actions.team_answer({"q": "duplicate", "token": preview["token"]})
        self.assertEqual(code, 422)
        self.assertNotIn("private canned", str(result))
        self.assertEqual(next(iter(modelbudget._ledger()["entries"].values()))["state"], "unknown")

    def test_hook_never_visits_a_target_and_today_rechecks(self):
        self.configure(self.folder_target, debug_hints=True)
        path = self.bundle()
        cfg = common.load_config()
        message = "IntegrityError: duplicate key violates unique constraint orders_ref"
        query = bugmatch.diagnostic(message)
        self.assertFalse(teamnotes.matches(query, cfg, KEY))
        teamnotes.tick(cfg)
        self.assertNotIn("orders_ref", common.read_text(teamnotes.hints_path()))
        with mock.patch.object(share, "targets", side_effect=AssertionError), \
                mock.patch.object(commands, "run", side_effect=AssertionError):
            hint = debugging.suggest("tool-failure", {"session_id": "dev", "error": message}, {}, cfg, KEY, None)
            self.assertIn("ABC-1042", str(hint))
            self.assertNotIn("idempotency", str(hint))
        today = debugging.latest(cfg, common.now())
        self.assertIn("idempotency", today["matches"][0]["fix"])
        self.assertIn("callback", today["matches"][0]["cause"])
        self.assertFalse(teamnotes.matches(query, dict(cfg, share={"debug_hints": True, "targets": []}), KEY))
        path.unlink()
        self.assertIsNone(debugging.latest(cfg, common.now()))

    def test_scheduled_sync_opt_in_throttle_and_last_success(self):
        self.configure(self.git)
        cfg = common.load_config()
        with mock.patch.object(teamnotes, "_pull", side_effect=[None, "offline"]) as pull:
            teamnotes.tick(cfg)
            pull.assert_not_called()
            cfg["share"]["auto_sync"] = True
            teamnotes.tick(cfg)
            teamnotes.tick(cfg)
            pull.assert_called_once()
            success = teamnotes.status(self.git)["last"]
            failed = teamnotes.sync(self.git, cfg)
            self.assertEqual((failed["ok"], failed["last"], failed["error"]), (False, success, "offline"))

    def test_sync_fast_forward_only(self):
        calls = []
        def git(args, timeout):
            calls.append(args)
            return 0, "remote" if args[0] == "ls-remote" else "", ""
        self.configure(self.git)
        cfg = common.load_config()
        with mock.patch.object(share, "ensure_clone", return_value=("repo", git)):
            self.assertEqual(actions.team_sync({"target": "team"})[0], 200)
            self.assertEqual(actions.team_sync({"target": "unknown"})[0], 400)
        self.assertEqual(calls, [["status", "--porcelain"], ["ls-remote", "--heads", "origin", "main"],
                                 ["fetch", "-q", "origin", "main"], ["merge", "--ff-only", "-q", "origin/main"]])
        self.assertTrue(all(commands.git_share_reason(a, self.git) is None for a in calls))
        args = ["git", *commands.HARDEN, "clone", "-q", "--branch", "other", "--",
                self.git["url"], commands.share_repo_dir("team")]
        self.assertIsNotNone(commands.reason(args, "git-share", cfg=cfg))

    def test_receipts_only_from_local_publications_not_matching_names(self):
        self.bundle(author="dev1")
        day = self.days["day"]
        self.assertFalse(pbc.report(start=day)["team_shares"])
        for _ in range(2):
            self.assertTrue(share.share(KEY, "summary")["recorded"])
        review = pbc.report(start=day)
        self.assertEqual([s["key"] for s in review["team_shares"]], [KEY])
        self.assertEqual(api.progress("day", day)["team_shares"], review["team_shares"])
        self.assertIn("Shared investigation notes", review["summary"])
        self.assertNotIn("ABC-1042", review["summary"])
        self.assertNotIn(self.folder, review["summary"])
        self.assertNotIn("dev1", review["summary"])
        self.assertFalse(pbc.report(end=self.days["yday"])["team_shares"])
        with mock.patch.object(api, "scope_index", return_value={}):
            self.assertFalse(pbc.report(start=day)["team_shares"])

    def test_malformed_bundle_or_changed_remote_is_not_an_answer(self):
        self.bundle()
        bad = Path(self.folder, "shares", "ABC-1002", "20269999-9999-team")
        bad.mkdir(parents=True)
        (bad / "README.md").write_text("<!-- cg-share [] -->", encoding="utf-8")
        self.assertEqual(len(share.team_notes()), 1)
        self.configure(self.git)
        self.assertFalse(share.team_notes())
        self.assertFalse(api.team_notes()["destinations"][0]["ready"])
