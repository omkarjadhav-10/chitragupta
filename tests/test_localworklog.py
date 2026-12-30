"""Local-first attribution regression tests, entirely synthetic and offline."""
import contextlib
import datetime as dt
import io
import json
import unittest
from pathlib import Path
from unittest import mock

from tests.test_a08_background_work import Background
from tests.test_worklog_attribution import A, B, D, REPO, WT2, Base, at, iso


class Hybrid(Base):
    def local(self):
        from chitragupta import jiraworklog
        return jiraworklog.local_days([D])[D]

    def minutes(self, log):
        return {e["ticket"]: e["minutes"] for e in log["entries"]}

    def test_offline_two_branches_and_reconnect(self):
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        self.turn("a", 11, 0, 380, "fix/abc-1002-retry")
        first = self.local()
        self.assertEqual(self.minutes(first), {A: 60, B: 380})
        self.assertEqual(first["minutes"], 440)
        self.assertTrue(all(e["sync_state"] == "pending" for e in first["entries"]))
        self.assertEqual(self.jira_minutes(self.build()), {})
        self.assertEqual(self.local(), first)  # restart, no duplicate
        self.jira({A: ("In Development", True, []), B: ("In Development", True, [])})
        next_log = self.local()
        self.assertEqual(self.minutes(next_log), self.minutes(first))
        self.assertTrue(all(e["sync_state"] == "verified" for e in next_log["entries"]))
        self.assertEqual(self.jira_minutes(self.build()), {A: 60, B: 380})

    def test_assignment_conflict_never_erases_local_time(self):
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        self.jira({A: ("In Development", False, [])})
        log = self.local()
        self.assertEqual(self.minutes(log), {A: 60})
        self.assertEqual(log["entries"][0]["sync_state"], "conflict")
        self.assertEqual(self.jira_minutes(self.build()), {})

    def test_repeated_overlaps_count_wall_clock_once(self):
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        self.turn("b", 10, 0, 60, "feature/ABC-1001-cache")
        self.turn("c", 10, 0, 60, "feature/ABC-1002-retry", repo=WT2)
        log = self.local()
        self.assertEqual(self.minutes(log), {A: 30, B: 30})
        self.assertEqual(log["minutes"], 60)

    def test_ambiguous_branch_and_manual_selection(self):
        from chitragupta import common, timesheet as T
        self.turn("a", 10, 0, 60, "feature/ABC-1001-ABC-1002")
        log = self.local()
        self.assertEqual(log["entries"][0]["attribution_state"], "review")
        self.assertEqual(log["entries"][0]["candidates"], [A, B])
        cal = {}
        T.apply_directive(cal, T.parse_directive("active: %s 10:00 %s in %s" % (D, B, REPO), D))
        common.write_json(common.hp("data", "calendar.json"), cal)
        self.assertEqual(self.minutes(self.local()), {B: 60})

    def test_no_ticket_and_no_current_branch_guess(self):
        self.turn("a", 10, 0, 60, "main")
        log = self.local()
        self.assertEqual(log["entries"][0]["attribution_state"], "unassigned")
        self.assertEqual(log["minutes"], 60)

    def test_disabled_jira_still_has_local_minutes(self):
        from chitragupta import common
        cfg = common.load_config()
        cfg["mcp"]["jira"]["enabled"] = False
        common.write_json(common.wl("config.json"), cfg)
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        log = self.local()
        self.assertEqual(self.minutes(log), {A: 60})
        self.assertEqual(log["entries"][0]["sync_state"], "unavailable")

    def checkout(self, path=REPO):
        from chitragupta import gittrack, common
        data = gittrack.RepoData(gittrack.storage_key(common.load_config(), REPO))
        data.meta["path"] = path
        data.touch("meta")
        data.save()
        data.append_events([{"kind": "checkout", "ts": iso(D, 10, 30), "src": "reflog", "ref": "HEAD",
                             "from": "feature/ABC-1001-cache", "branch": "feature/ABC-1002-retry"}])

    def switched(self):
        from chitragupta import common
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        p = Path(common.wl("raw", D, "a.jsonl"))
        events = [json.loads(x) for x in p.read_text().splitlines()]
        for e in events[6:]:
            e["branch"] = "feature/ABC-1002-retry" if e["ts"] >= iso(D, 10, 35) else ""
        p.write_text("".join(json.dumps(e) + "\n" for e in events))

    def test_reflog_checkout_splits_existing_turn(self):
        from chitragupta import worklogrefresh
        self.switched()
        self.assertEqual(self.minutes(self.local()), {A: 35, B: 25})
        self.checkout()
        self.assertEqual(self.minutes(self.local()), {A: 30, B: 30})
        self.assertEqual(set(worklogrefresh.day_work(self.agent().jwl, D)["tickets"]), {A, B})
        self.jira({A: ("In Development", True, []), B: ("In Development", True, [])})
        self.assertEqual(self.jira_minutes(self.build()), {A: 30, B: 30})

    def test_other_checkout_and_unmeasured_events_do_not_create_time(self):
        self.checkout("/elsewhere/shop-api")
        self.assertEqual(self.local()["minutes"], 0)
        self.switched()
        self.assertEqual(self.minutes(self.local()), {A: 35, B: 25})

    def test_inbox_contains_only_unresolved_local_work(self):
        from chitragupta.dashboard import api
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        self.turn("b", 13, 0, 30, "main", repo=WT2)
        view = api.day(D)
        self.assertEqual(view["total_minutes"], 90)
        self.assertEqual(view["unassigned_minutes"], 30)
        self.assertEqual(view["worklog_preview"]["entries"], [])

    def test_manual_window_replaces_only_the_overlap(self):
        from chitragupta import common, timesheet as T
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        cal = {}
        T.apply_directive(cal, T.parse_directive("time: %s 10:45 30m %s Verify." % (D, B), D))
        common.write_json(common.hp("data", "calendar.json"), cal)
        log = self.local()
        self.assertEqual(self.minutes(log), {A: 45, B: 15})
        self.assertEqual(log["manual"], [{"ticket": B, "minutes": 30, "start": "10:45"}])
        self.assertEqual(log["minutes"], 60)

    def test_ambiguous_branch_stays_out_of_draft_after_refresh(self):
        self.turn("a", 10, 0, 60, "feature/ABC-1001-ABC-1002")
        self.jira({A: ("In Development", True, []), B: ("In Development", True, [])})
        self.assertEqual(self.jira_minutes(self.build()), {})
        self.assertEqual(self.local()["entries"][0]["candidates"], [A, B])

    def test_commit_window_is_bounded_and_deduplicated(self):
        from chitragupta.store import Store
        st = Store()
        for sha in ["a", "b"]:
            st.day(D)["commits"].append({"sha": sha * 40, "date": iso(D, 11, 0), "ticket": B})
        st.touch_day(D)
        st.save()
        log = self.local()
        self.assertEqual(self.minutes(log), {B: 15})
        self.assertEqual((log["turn_minutes"], log["point_minutes"]), (0, 15))
        self.turn("a", 10, 0, 60, "feature/ABC-1002-fix")
        self.assertEqual(self.minutes(self.local()), {B: 60})

    def test_multi_ticket_commit_never_chooses_the_first_key(self):
        from chitragupta.store import Store
        st = Store()
        st.day(D)["commits"].append({"sha": "a" * 40, "date": iso(D, 11, 0), "ticket": A,
                                      "subject": "ABC-1001 and ABC-1002 share retry logic"})
        st.touch_day(D)
        st.save()
        self.jira({A: ("In Development", True, []), B: ("In Development", True, [])})
        entry = self.local()["entries"][0]
        self.assertEqual((entry["minutes"], entry["ticket"], entry["candidates"]), (15, None, [A, B]))
        self.assertEqual(self.jira_minutes(self.build()), {})

    def test_stale_or_missing_history_never_marks_work_verified(self):
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        self.jira({A: ("In Development", True, [])}, read_at=iso(D, 9, 0))
        self.assertEqual(self.local()["entries"][0]["sync_state"], "pending")
        self.put_jira({"read_at": iso(D, 19, 0), "issues": {A: {"status": "In Development",
                                                               "assignee_me": True, "history": False}}})
        self.assertEqual(self.local()["entries"][0]["sync_state"], "pending")

    def test_held_time_conserved_across_repeated_identifiers(self):
        from chitragupta import worklogattr as W
        def held(offset, length, ident, key=None):
            start = at(D, 10, 0) + dt.timedelta(minutes=offset)
            return {"start": start, "end": start + dt.timedelta(minutes=length), "id": ident,
                    "state": "pending", "reason": "waiting", "ticket": key, "code": "jira_missing"}
        r = held(65, 218, "same")
        blocks, pending = W.summarize([held(0, 65, "first", A), r, dict(r), held(283, 157, "end")], 15)
        self.assertEqual(blocks, [])
        self.assertEqual(sum(h["minutes"] for h in pending), 440)

    def test_checkout_contradicted_by_the_same_worktree_does_not_rewrite_history(self):
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        self.checkout()
        self.assertEqual(self.minutes(self.local()), {A: 60})

    def test_cli_replay_is_read_only_and_does_not_build_a_draft(self):
        from chitragupta import cli, common, jirapost, mcpjobs
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        def files():
            return {p: p.stat().st_mtime_ns for p in Path(common.home()).rglob("*") if p.is_file()}
        before = files()
        stream = io.StringIO()
        with mock.patch.object(jirapost, "ensure_range", side_effect=AssertionError), \
                mock.patch.object(mcpjobs, "run", side_effect=AssertionError), contextlib.redirect_stdout(stream):
            self.assertEqual(cli.main(["worklog", "local", D, "--json"]), 0)
            self.assertEqual(json.loads(stream.getvalue())[D], self.local())
        self.assertEqual(files(), before)

    def test_broken_jira_inputs_do_not_hide_the_log(self):
        from chitragupta import jiraworklog
        from chitragupta.dashboard import api
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        with mock.patch.object(jiraworklog.JiraWorklog, "_attr_inputs", side_effect=ValueError):
            view = api.day(D)["worklog_preview"]
            self.assertEqual(view["kind"], "error")
            self.assertEqual(self.minutes(view["local_worklog"]), {A: 60})
            self.assertEqual(view["local_worklog"]["entries"][0]["sync_state"], "pending")

    def test_scoped_manual_pick_carries_until_the_next_checkout(self):
        from chitragupta import common, timesheet as T
        yesterday = "2026-11-03"
        self.turn("a", 10, 0, 20, "feature/ABC-1001-cache", day=yesterday)
        self.turn("a", 10, 0, 30, "feature/ABC-1001-cache")
        self.turn("a", 14, 0, 20, "feature/ABC-1001-next")
        cal = {}
        T.apply_directive(cal, T.parse_directive("active: %s 10:00 %s in %s" % (yesterday, B, REPO), D))
        common.write_json(common.hp("data", "calendar.json"), cal)
        self.assertEqual(self.minutes(self.local()), {B: 30, A: 20})
        self.jira({A: ("In Development", True, []), B: ("In Development", True, [])})
        self.assertEqual(self.minutes(self.local()), {B: 30, A: 20})
        self.assertEqual(self.jira_minutes(self.build()), {B: 30, A: 20})

    def test_explicit_unlink_prevents_automatic_branch_credit(self):
        from chitragupta import gittrack, common
        branch = "feature/ABC-1001-cache"
        self.turn("a", 10, 0, 30, branch)
        data = gittrack.RepoData(gittrack.storage_key(common.load_config(), REPO))
        data.meta.update(path=REPO, manual={"unlinks": {branch: [A]}})
        data.touch("meta")
        data.save()
        self.assertEqual(self.minutes(self.local()), {None: 30})
        data.meta["manual"]["links"] = {branch: B}
        data.touch("meta")
        data.save()
        self.assertEqual(self.minutes(self.local()), {B: 30})

    def test_clock_cutoff_and_nonwork_branches(self):
        self.turn("a", 10, 0, 30, "release/ABC-1001-fix")
        self.turn("b", 10, 30, 30, "detached@ABC-1002", repo=WT2)
        self.clock(D, 10, 40)
        self.assertEqual(self.minutes(self.local()), {None: 40})

    def test_conflicting_time_windows_keep_a_single_unresolved_share(self):
        from chitragupta import common, timesheet as T
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        cal = {}
        for key in [A, B]:
            T.apply_directive(cal, T.parse_directive("time: %s 10:00 30m %s Work." % (D, key), D))
        common.write_json(common.hp("data", "calendar.json"), cal)
        log = self.local()
        self.assertEqual(self.minutes(log), {A: 30, None: 30})
        self.assertEqual(next(e for e in log["entries"] if not e["ticket"])["candidates"], [A, B])

    def test_replayed_cache_observes_late_checkout_in_a_new_snapshot(self):
        from chitragupta import jiraworklog
        self.switched()
        jwl = self.agent().jwl
        with jwl.snapshot(keep=True):
            self.assertEqual(self.minutes(jwl.local_worklog(D, None)), {A: 35, B: 25})
        self.checkout()
        with jwl.snapshot():
            updated = jwl.local_worklog(D, None)
        self.assertEqual(self.minutes(updated), {A: 30, B: 30})
        self.assertIn("Git checkout", next(e for e in updated["entries"] if e["ticket"] == B)["sources"])
        self.assertEqual(updated, jiraworklog.local_days([D])[D])

    def test_no_automatic_credit_for_ignored_or_placeholder_branch_keys(self):
        from chitragupta import localworklog as H
        cfg = {"ticket_prefixes": ["ABC"], "branching": {"ignore_tickets": [A]}, "placeholder_tickets": [B]}
        for branch in ["feature/abc-1001", "hotfix/ABC-1002", "fix/BUG-70", "main", "HEAD"]:
            self.assertEqual(H.branch_keys(branch, REPO, cfg), [], branch)
        self.assertEqual(H.branch_keys("feature/abc-01003-ABC-1003", REPO, cfg), ["ABC-1003"])

    def test_a_read_inside_a_turn_cannot_move_local_time(self):
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        self.jira({A: ("In Development", True, [])}, read_at=iso(D, 10, 20))
        log = self.local()
        self.assertEqual(log["entries"][0]["sync_state"], "mixed")
        self.assertEqual(self.minutes(log), {A: 60})
        self.assertEqual(self.jira_minutes(self.build()), {A: 20})

    def test_old_day_never_uses_a_later_branch_to_fill_missing_time(self):
        from chitragupta import jiraworklog
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        self.checkout()
        past = "2026-11-03"
        logs = jiraworklog.local_days([past, D])
        self.assertEqual(logs[past]["entries"], [])
        self.assertEqual(logs[past]["minutes"], 0)

    def test_duplicate_pending_point_does_not_inflate_summary(self):
        from chitragupta import worklogattr as W
        row = {"start": at(D, 10, 0), "end": at(D, 11, 0), "id": "repeat", "state": "pending",
               "reason": "waiting", "ticket": None, "code": "jira_missing"}
        blocks, held = W.summarize([row, dict(row)], 15)
        self.assertEqual(blocks, [])
        self.assertEqual(sum(h["minutes"] for h in held), 60)
        blocks, held = W.summarize([row, dict(row), dict(row, state="allocated", ticket=A)], 15)
        self.assertEqual(sum(h["minutes"] for h in held), 30)
        self.assertEqual(sum(b["minutes"] for b in blocks), 30)


class StrictPolicy(Base):
    PR_POLICY = "authored_same_workday"

    def test_valid_local_branch_does_not_bypass_the_authored_pr_rule(self):
        from chitragupta import jiraworklog
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        self.jira({A: ("In Development", True, [])})
        entry = jiraworklog.local_days([D])[D]["entries"][0]
        self.assertEqual((entry["ticket"], entry["minutes"], entry["sync_state"]), (A, 60, "linked"))
        self.assertEqual(self.jira_minutes(self.build()), {})
        self.assertEqual(self.draft_minutes(self.draft()), {})


class Reconcile(Background):
    def test_outage_then_read_only_recovery_is_idempotent(self):
        from chitragupta import jiraworklog
        self.turn("a", 10, 0, 60, "feature/ABC-1001-cache")
        self.jira_server.add(A)
        self.jira_server.down = True
        self.read(D, 11, 10)
        log = jiraworklog.local_days([D])[D]
        self.assertEqual(log["minutes"], 60)
        self.assertEqual(log["entries"][0]["sync_state"], "pending")
        self.jira_server.down = False
        self.assertEqual(self.read(D, 12, 30)[0], 1)
        ready = jiraworklog.local_days([D])[D]
        self.assertEqual(ready["entries"][0]["sync_state"], "verified")
        self.assertEqual(self.read(D, 12, 31)[0], 0)
        self.assertEqual(jiraworklog.local_days([D])[D], ready)
        self.assertEqual(ready["minutes"], 60)
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
