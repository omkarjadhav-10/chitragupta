"""A merge on the host must clear the saved delivery warning on the next eligible check."""
import datetime as dt
import os
from unittest import mock

from tests.support import write_config
from tests.test_branch_tracking import NOW, T, TrackingCase, pr


class HomeDelivery(TrackingCase):
    def setUp(self):
        super().setUp()
        self.config = self.cfg("release-then-qa", pr_source="git")
        self.config["profile"] = {"include_tickets": {T: "tracking this release"}}
        write_config(self.home, self.config)
        sb = self.sb
        sb.branch("feature/" + T, "origin/release/1.0")
        sb.commit(T + " add totals")
        sb.push("feature/" + T)
        sb.merge("feature/" + T, "release/1.0")
        self.first = NOW + dt.timedelta(days=4)  # midweek, including in other time zones
        self.tick(self.first)
        self.assertIn("1 commit in release/1.0 but not in qa.", self.message(self.first))

    def tick(self, now):
        from chitragupta import agent, common
        with mock.patch.object(common, "now", return_value=now):
            a = agent.Agent()
            a.run_branches()
            a.store.save()
            return a.store.ticket(T)["git"]

    def message(self, now):
        from chitragupta.dashboard import api
        rows = api.home(now=now)["next_actions"]["actions"]
        return rows[0]["text"] if rows else ""

    def merge_on_host(self):
        sb = self.sb
        other = os.path.join(self.tmp, "other")
        sb.run(["clone", "-q", sb.origin, other])
        sb.run(["checkout", "-q", "qa"], cwd=other)
        sb.run(["merge", "-q", "--no-ff", "-m", "Sync release", "origin/release/1.0"], cwd=other)
        sb.run(["push", "-q", "origin", "qa"], cwd=other)
        return sb.run(["rev-parse", "HEAD"], cwd=other)

    def test_idle_ticket_clears_in_same_fetch_and_home_updates(self):
        from chitragupta.dashboard import api
        old = api.changes(max_age=0)
        merged = self.merge_on_host()
        now = self.first + dt.timedelta(days=42)
        git = self.tick(now)
        self.assertEqual(self.sb.tip("origin/qa"), merged)
        self.assertEqual(self.statuses(git["repos"]["shop-api"], "qa"), ["in"])
        self.assertFalse(git["alerts"])
        self.assertNotEqual(old, api.changes(max_age=0))
        self.assertNotIn("not in qa", self.message(now))
        self.assertFalse(api.home("actions", now=now)["tickets"])
        self.assertFalse(api.home("tickets", now=now)["current"])

    def test_recent_ticket_uses_new_ref_in_same_pass(self):
        self.merge_on_host()
        now = self.first + dt.timedelta(hours=1)
        git = self.tick(now)
        self.assertEqual(self.statuses(git["repos"]["shop-api"], "qa"), ["in"])
        self.assertFalse(git["alerts"])

    def test_fetch_off_respects_manual_fetch_and_does_not_clear_early(self):
        from chitragupta import gitro
        self.merge_on_host()
        self.config["git"] = {"allow_fetch": False}
        write_config(self.home, self.config)
        now = self.first + dt.timedelta(days=42)
        with mock.patch.object(gitro, "fetch", side_effect=AssertionError):
            self.assertTrue(self.tick(now)["alerts"])
            self.assertNotIn("not in qa", self.message(now))
            self.assertIn("/cg:check " + T, self.message(now))
            self.sb.fetch()
            self.assertFalse(self.tick(now + dt.timedelta(minutes=5))["alerts"])

    def test_fresh_fetch_rechecks_a_saved_gap_even_when_the_tips_match(self):
        from chitragupta import common, store
        path = store.ticket_path(T)
        older = common.read_json(path)
        self.merge_on_host()
        now = self.first + dt.timedelta(hours=1)
        current = self.tick(now)
        self.assertFalse(current["alerts"])
        # Simulate an earlier failed ancestry read cached against today's refs.
        older["git"]["sigs"] = current["sigs"]
        common.write_json(path, older)
        later = now + dt.timedelta(hours=1)
        self.assertFalse(self.tick(later)["alerts"])
        self.assertNotIn("not in qa", self.message(later))

    def test_failed_fetch_does_not_present_old_gap_as_current(self):
        from chitragupta import gitro
        from chitragupta.dashboard import api
        self.merge_on_host()
        now = self.first + dt.timedelta(hours=1)
        with mock.patch.object(gitro, "fetch", return_value=(False, "offline")):
            self.assertTrue(self.tick(now)["alerts"])
        self.assertIn("/cg:check " + T, self.message(now))
        self.assertNotIn("not in qa", str(api.home("actions", now=now)))
        self.assertFalse(self.tick(now + dt.timedelta(hours=1))["alerts"])

    def test_expiry_and_successful_recheck_of_real_gap(self):
        later = self.first + dt.timedelta(days=7)
        self.assertNotIn("not in qa", self.message(later))
        self.assertTrue(self.tick(later)["alerts"])
        self.assertIn("not in qa", self.message(later))

    def test_failed_contains_falls_back_to_exact_qa_tip(self):
        from chitragupta import gitro
        self.merge_on_host()
        run = gitro.run

        def flaky(cfg, repo, args, **kwargs):
            if "--contains" in args or (args[0] == "log" and "origin/qa" in args):
                return 128, "", "temporarily unavailable"
            return run(cfg, repo, args, **kwargs)

        with mock.patch.object(gitro, "run", side_effect=flaky):
            git = self.tick(self.first + dt.timedelta(hours=1))
        self.assertEqual(self.statuses(git["repos"]["shop-api"], "qa"), ["in"])
        self.assertFalse(git["alerts"])

    def test_unknown_ancestry_is_not_reported_as_absence(self):
        from chitragupta import common, gitro
        run = gitro.run
        qa = self.sb.tip("origin/qa")

        def unavailable(cfg, repo, args, **kwargs):
            if "--contains" in args or ("--is-ancestor" in args and args[-1] == qa):
                return 128, "", "temporarily unavailable"
            return run(cfg, repo, args, **kwargs)

        now = self.first + dt.timedelta(hours=1)
        with mock.patch.object(gitro, "run", side_effect=unavailable):
            self.tick(now)
        self.assertIn("not in qa", self.message(now))  # git said so before, about this very tip
        os.remove(common.wl("cache", "git-facts.json"))  # now it never answered
        now += dt.timedelta(hours=1)
        with mock.patch.object(gitro, "run", side_effect=unavailable):
            self.tick(now)
        self.assertIn("/cg:check " + T, self.message(now))
        self.tick(now + dt.timedelta(hours=1))
        self.assertIn("not in qa", self.message(now + dt.timedelta(hours=1)))

    def test_old_saved_warning_is_unverified_until_next_check(self):
        from chitragupta import common, store
        path = store.ticket_path(T)
        ticket = common.read_json(path)
        ticket["git"]["repos"]["shop-api"].pop("gap_fetch", None)
        for alert in ticket["git"]["alerts"]:
            alert.pop("verified_at", None)
        common.write_json(path, ticket)
        self.assertIn("/cg:check " + T, self.message(self.first))
        self.merge_on_host()
        self.sb.fetch()
        self.assertFalse(self.tick(self.first + dt.timedelta(minutes=5))["alerts"])

    def test_check_without_a_key_revisits_an_idle_gap(self):
        from chitragupta import agent, common
        self.merge_on_host()
        now = self.first + dt.timedelta(days=42)
        with mock.patch.object(common, "now", return_value=now):
            result = agent.cmd_branch_check(wait_s=0)
        self.assertIn(T, result["tickets"])
        self.assertNotIn("not in qa", self.message(now))

    def test_pending_gap_respects_schedule_and_stops_after_resolution(self):
        from chitragupta import gitro
        self.merge_on_host()
        with mock.patch.object(gitro, "fetch", wraps=gitro.fetch) as fetch:
            self.assertTrue(self.tick(self.first + dt.timedelta(minutes=5))["alerts"])
            fetch.assert_not_called()
            now = self.first + dt.timedelta(days=42)
            self.assertFalse(self.tick(now)["alerts"])
            self.tick(now + dt.timedelta(hours=1))
            fetch.assert_called_once()


class ForwardedRelease(TrackingCase):
    def test_shared_qa_squash_only_covers_commits_in_its_final_head(self):
        sb = self.sb
        feature, shared = "refactor/" + T + "/totals", "sync/ABC-1002/qa"
        sb.branch(feature, "origin/release/1.0")
        first = sb.commit(T + " add totals")
        sb.push(feature)
        release_merge, head = sb.merge(feature, "release/1.0")
        self.track("release-then-qa-sync")  # remember the original fork before the follow-up
        sb.branch(shared, "origin/qa")
        sb.git("merge", "-q", "--no-ff", "-m", "Sync several tickets", "origin/release/1.0")
        sb.commit("ABC-1002 integration fix")
        sb.push(shared)
        squash, sync_head = sb.merge(shared, "qa", squash=True, msg="Sync the release")
        sb.git("checkout", "-q", feature)
        later = sb.commit(T + " late fix")
        sb.push(feature)
        sb.merge(feature, "release/1.0")
        self.prs = [pr(71, feature, "release/1.0", merge_commit=release_merge, head=head),
                    pr(72, shared, "qa", merge_commit=squash, head=sync_head)]
        x = self.track("release-then-qa-sync")
        self.assertEqual([p["number"] for p in x["prs"]], [71])
        cells = {row["shas"][0]: row["cells"]["qa"] for row in x["rows"]}
        self.assertEqual(cells[first[:9]]["s"], "squash")
        self.assertEqual(cells[later[:9]]["s"], "missing")
        self.assertEqual([a["commits"] for a in x["alerts"] if a["kind"] == "gap"], [[later[:9]]])
        sb.git("checkout", "-q", "qa")
        sb.git("revert", "--no-edit", squash)
        sb.push("qa")
        self.assertIn("reverted", self.statuses(self.track("release-then-qa-sync"), "qa"))

    def test_squashed_release_reaches_qa_and_can_be_reverted(self):
        sb = self.sb
        branch = "feature/" + T
        sb.branch(branch, "origin/release/1.0")
        sb.commit(T + " add totals")
        sb.commit(T + " test totals")
        sb.push(branch)
        squash, head = sb.merge(branch, "release/1.0", squash=True)
        self.prs = [pr(71, branch, "release/1.0", merge_commit=squash, head=head)]
        self.assertIn("gap", self.kinds(self.track("release-then-qa")))
        sb.merge("release/1.0", "qa")
        delivered = self.track("release-then-qa")
        self.assertEqual(self.statuses(delivered, "qa"), ["squash", "squash"])
        self.assertNotIn("gap", self.kinds(delivered))
        sb.git("revert", "--no-edit", squash)
        sb.push("qa")
        self.assertEqual(self.statuses(self.track("release-then-qa"), "qa"), ["reverted", "reverted"])
