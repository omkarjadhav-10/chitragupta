"""A05: what a target still holds after its merges are reverted, and the reverts reverted.

The files in the target's tree are the independent truth: every step asserts them and the tracker's verdicts separately.
"""
import datetime as dt
import os
import unittest
from unittest import mock

from tests.support import write_config
from tests.test_branch_tracking import NOW, OTHER, T, TrackingCase, pr

FEATURE = "feature/" + T + "-x"


class Reversals(TrackingCase):
    def files(self, ref="origin/qa"):
        names = self.sb.git("ls-tree", "--name-only", ref).splitlines()
        return [n for n in names if n.startswith("part")]

    def deliver(self, squash=False, parts=("part1.txt", "part2.txt"), target="qa", number=5):
        """A feature branch with one file per commit, merged into `target`. -> (merge or squash commit, [commits])."""
        sb = self.sb
        sb.branch(FEATURE, "origin/" + target)
        shas = [sb.commit("%s add %s" % (T, p.split(".")[0]), path=p) for p in parts]
        sb.push(FEATURE)
        merge, head = sb.merge(FEATURE, target, squash=squash, msg=T + " the fix (#%d)" % number)
        self.prs.append(pr(number, FEATURE, target, merge_commit=merge, head=head))
        return merge, shas

    def revert(self, sha, *args, branch="qa"):
        self.sb.git("revert", "--no-edit", *args, sha)
        self.sb.push(branch)
        return self.sb.tip("HEAD")

    def expect(self, files, states, strategy="qa-only", role="qa"):
        x = self.track(strategy)
        self.assertEqual(self.files(), files, "the target's tree")
        self.assertEqual(self.statuses(x, role), states, "the tracker's verdict")
        return x

    def cells(self, x, role="qa"):
        return [row["cells"][role] for row in x["rows"]]


class SixSteps(Reversals):
    """AC01."""
    BOTH = ["part1.txt", "part2.txt"]

    def test_normal_merge_delivered_reverted_restored(self):
        merge, shas = self.deliver()
        x = self.expect(self.BOTH, ["in", "in"])
        self.assertEqual(self.cells(x)[0]["path"], [{"op": "introduced", "sha": shas[0]}, {"op": "merged", "sha": merge}])
        undo = self.revert(merge, "-m", "1")
        x = self.expect([], ["reverted", "reverted"])
        cell = self.cells(x)[1]
        self.assertEqual((cell["via"], cell["why"]), (undo[:9], "reverted by %s (which undoes %s)" % (undo[:9], merge[:9])))
        self.assertEqual(cell["path"][-1], {"op": "reverted", "sha": undo, "of": merge})
        self.assertIn("2 commits not in qa", self.git["summary"])
        back = self.revert(undo)
        x = self.expect(self.BOTH, ["in", "in"])
        cell = self.cells(x)[0]
        self.assertEqual([s["op"] for s in cell["path"]], ["introduced", "merged", "reverted", "restored"])
        self.assertEqual(cell["path"][-1], {"op": "restored", "sha": back, "of": undo})
        self.assertEqual(cell["why"], "reverted by %s, then restored by %s" % (undo[:9], back[:9]))
        self.assertIn("Delivery ✓", self.git["summary"])

    def test_squash_delivered_reverted_restored(self):
        merge, _ = self.deliver(squash=True)
        x = self.expect(self.BOTH, ["squash", "squash"])
        self.assertEqual([(c["pr"], c["via"]) for c in self.cells(x)], [(5, merge[:9])] * 2)
        undo = self.revert(merge)
        x = self.expect([], ["reverted", "reverted"])
        self.assertEqual(self.cells(x)[0]["via"], undo[:9])
        back = self.revert(undo)
        x = self.expect(self.BOTH, ["squash", "squash"])
        self.assertEqual([(c["pr"], c["via"]) for c in self.cells(x)], [(5, merge[:9])] * 2)
        self.assertEqual(self.cells(x)[0]["path"], [{"op": "introduced", "sha": merge},
                                                    {"op": "reverted", "sha": undo, "of": merge},
                                                    {"op": "restored", "sha": back, "of": undo}])


class Independent(Reversals):
    """AC02."""
    def test_one_of_two_changes_reverted_after_a_normal_merge(self):
        _merge, shas = self.deliver()
        self.revert(shas[0])
        self.expect(["part2.txt"], ["reverted", "in"])

    def test_one_of_two_changes_reverted_after_a_squash(self):
        _merge, shas = self.deliver(squash=True)
        self.revert(shas[0])  # names the feature commit, which QA itself doesn't hold
        self.expect(["part2.txt"], ["reverted", "squash"])

    def test_explicit_second_revert_and_later_reintroduction(self):
        both = ["part1.txt", "part2.txt"]
        for squash, there in ((False, "in"), (True, "squash")):
            with self.subTest(squash=squash):
                if squash:
                    self.tearDown()
                    self.doCleanups()  # isolate() must be undone before it runs again
                    self.setUp()
                merge, shas = self.deliver(squash=squash)
                mainline = () if squash else ("-m", "1")
                first = self.revert(merge, *mainline)
                self.revert(first)
                self.expect(both, [there] * 2)
                again = self.revert(merge, *mainline)  # the same merge, reverted a second time
                x = self.expect([], ["reverted"] * 2)
                self.assertEqual(self.cells(x)[0]["via"], again[:9])
                self.sb.git("cherry-pick", shas[0])
                self.sb.push("qa")
                x = self.expect(["part1.txt"], ["same", "reverted"])
                self.assertEqual(self.cells(x)[0]["via"], self.sb.tip("HEAD")[:9], "the cherry-pick, not the old merge")
                back = self.revert(again)  # part1 is there already, so this adds part2 alone: the same patch again
                x = self.expect(both, ["same", "same"])
                self.assertEqual(self.cells(x)[1]["via"], back[:9])

    def test_squash_brought_back_whole_by_a_cherry_pick(self):
        merge, _ = self.deliver(squash=True)
        self.revert(merge)
        self.sb.git("cherry-pick", merge)
        self.sb.push("qa")
        self.expect(["part1.txt", "part2.txt"], ["same", "same"])

    def test_merging_the_branch_again_does_not_bring_reverted_work_back(self):
        """Git's own rule: the merge base already holds the old commits, so only the new one arrives."""
        merge, _ = self.deliver()
        self.expect(["part1.txt", "part2.txt"], ["in", "in"])  # remembers the original fork
        self.revert(merge, "-m", "1")
        sb = self.sb
        sb.git("checkout", "-q", FEATURE)
        sb.commit(T + " add part3", path="part3.txt")
        sb.push(FEATURE)
        sb.merge(FEATURE, "qa")
        self.expect(["part3.txt"], ["reverted", "reverted", "in"])

    def test_unrelated_commit_with_the_same_subject_is_not_this_one(self):
        sb = self.sb
        sb.git("checkout", "-q", "qa")
        theirs = sb.commit(T + " add part1", path="other.txt", who=OTHER)
        sb.push("qa")
        self.deliver()
        sb.git("revert", "--no-edit", theirs)
        sb.push("qa")
        self.expect(["part1.txt", "part2.txt"], ["in", "in"])

    def test_a_revert_that_gives_only_the_subject_needs_a_person(self):
        _merge, shas = self.deliver()
        sb = self.sb
        sb.git("revert", "--no-commit", shas[0])
        sb.git("commit", "-q", "-m", 'Revert "%s add part1"' % T)
        sb.push("qa")
        x = self.track("qa-only")
        self.assertEqual(self.statuses(x, "qa"), ["check", "in"])
        self.assertEqual(self.cells(x)[0]["review"], "subject")
        alert = next(a for a in x["alerts"] if a["kind"] == "check")
        self.assertEqual(alert["text"], "Check 1 commit in qa by hand: a revert there names it only by subject.")

    def test_short_ids(self):
        from chitragupta import deliveryhistory
        merge, _ = self.deliver(squash=True)
        sb = self.sb
        sb.git("revert", "--no-commit", merge)
        sb.git("commit", "-q", "-m", "Take the fix out\n\nThis reverts commit %s." % merge[:7])
        sb.push("qa")
        self.expect([], ["reverted", "reverted"])  # unique in this history
        parse = deliveryhistory._parse

        def twin(so):  # another commit of the target with the same first seven characters
            got = parse(so)
            old = [c for c in got if c["sha"] == merge]
            return got + [dict(c, sha=merge[:7] + "0" * 33, parents=[], subject="other", body="") for c in old]
        with mock.patch.object(deliveryhistory, "_parse", twin):
            x = self.track("qa-only")
        self.assertEqual([(c["s"], c["review"]) for c in self.cells(x)], [("check", "ambiguous")] * 2)

    def test_a_revert_edited_by_hand_needs_a_person(self):
        merge, _ = self.deliver(squash=True)
        sb = self.sb
        sb.git("revert", "--no-commit", merge)
        sb.git("reset", "-q", "HEAD", "part2.txt")
        sb.git("checkout", "-q", "--", "part2.txt")
        sb.git("commit", "-q", "-m", 'Revert "the fix"\n\nThis reverts commit %s.' % merge)
        sb.push("qa")
        x = self.expect(["part2.txt"], ["check", "check"])
        self.assertEqual({c["review"] for c in self.cells(x)}, {"partial"})
        self.revert("HEAD")  # its exact opposite: whatever it took out is back
        self.expect(["part1.txt", "part2.txt"], ["squash", "squash"])

    def test_later_work_next_to_the_change_does_not_blur_an_exact_revert(self):
        sb = self.sb
        sb.git("checkout", "-q", "qa")
        sb.commit("base file", path="part0.txt", content="".join("line %d\n" % i for i in range(30)), who=OTHER)
        sb.push("qa")
        sb.branch(FEATURE, "origin/qa")
        lines = ["line %d\n" % i for i in range(30)]
        sb.commit(T + " change line 10", path="part0.txt", content="".join(lines[:10] + ["mine\n"] + lines[11:]))
        sb.push(FEATURE)
        merge, _ = sb.merge(FEATURE, "qa")
        lines[7] = "theirs\n"  # in the change's context, and one line fewer above it
        sb.commit("nearby work", path="part0.txt", content="".join(lines[1:10] + ["mine\n"] + lines[11:]), who=OTHER)
        self.revert(merge, "-m", "1")
        self.assertNotIn("mine", sb.git("show", "origin/qa:part0.txt"))
        self.assertEqual(self.statuses(self.track("qa-only"), "qa"), ["reverted"])

    def test_force_pushed_target_is_not_called_missing(self):
        merge, _ = self.deliver(squash=True)
        sb = self.sb
        sb.git("reset", "-q", "--hard", merge + "^1")
        sb.git("push", "-q", "--force", "origin", "qa")
        x = self.expect([], ["check", "check"])
        self.assertEqual({c["review"] for c in self.cells(x)}, {"rewritten"})
        self.assertIn("PR #5 merged, but the target no longer holds its merge commit", self.cells(x)[0]["why"])


class SharedRelease(Reversals):
    """AC03: a shared release squash."""
    def test_covers_its_final_head_only_and_grants_no_ownership(self):
        sb = self.sb
        merge, shas = self.deliver(parts=("part1.txt",), target="release/1.0", number=71)
        self.track("release-then-qa-sync")
        sync = "sync/ABC-1002/qa"
        sb.branch(sync, "origin/qa")
        sb.git("merge", "-q", "--no-ff", "-m", "Sync several tickets", "origin/release/1.0")
        sb.push(sync)
        squash, head = sb.merge(sync, "qa", squash=True, msg="Sync the release")
        sb.git("checkout", "-q", FEATURE)
        late = sb.commit(T + " add part2", path="part2.txt")
        sb.push(FEATURE)
        sb.merge(FEATURE, "release/1.0")
        self.prs.append(pr(72, sync, "qa", merge_commit=squash, head=head))
        x = self.expect(["part1.txt"], ["squash", "missing"], "release-then-qa-sync")
        self.assertEqual([p["number"] for p in x["prs"]], [71], "the shared PR is not the ticket's own")
        self.assertEqual([a["commits"] for a in x["alerts"] if a["kind"] == "gap"], [[late[:9]]])
        sb.git("checkout", "-q", "qa")
        undo = self.revert(squash)
        self.expect([], ["reverted", "missing"], "release-then-qa-sync")
        self.revert(undo)
        x = self.expect(["part1.txt"], ["squash", "missing"], "release-then-qa-sync")
        self.assertEqual(self.cells(x)[0]["pr"], 72)
        self.assertEqual([p["number"] for p in x["prs"]], [71])
        self.assertEqual(self.statuses(x, "release"), ["in", "in"])
        self.assertTrue(merge and shas)

    def test_work_reverted_inside_the_sync_branch_is_not_covered(self):
        sb = self.sb
        merge, _ = self.deliver(parts=("part1.txt",), target="release/1.0", number=71)
        self.track("release-then-qa-sync")
        sync = "sync/ABC-1002/qa"
        sb.branch(sync, "origin/qa")
        sb.git("merge", "-q", "--no-ff", "-m", "Sync several tickets", "origin/release/1.0")
        sb.commit("ABC-1002 integration", path="keep.txt")
        self.revert(merge, "-m", "1", branch=sync)
        squash, head = sb.merge(sync, "qa", squash=True, msg="Sync the release")
        self.prs.append(pr(72, sync, "qa", merge_commit=squash, head=head))
        self.expect([], ["missing"], "release-then-qa-sync")


class Freshness(Reversals):
    """AC03 and AC04, through the background refresh."""
    def setUp(self):
        super().setUp()
        self.config = self.cfg("release-then-qa", pr_source="git")
        self.config["profile"] = {"include_tickets": {T: "tracking this release"}}
        write_config(self.home, self.config)
        self.now = NOW + dt.timedelta(days=4)
        sb = self.sb
        sb.branch(FEATURE, "origin/release/1.0")
        sb.commit(T + " add part1", path="part1.txt")
        sb.push(FEATURE)
        sb.merge(FEATURE, "release/1.0")
        self.host = os.path.join(self.tmp, "host")
        sb.run(["clone", "-q", sb.origin, self.host])
        sb.run(["checkout", "-q", "qa"], cwd=self.host)

    def on_host(self, *args):
        """One Git call in another clone, pushed to origin's qa: nothing here knows until a fetch."""
        self.sb.run(list(args), cwd=self.host)
        self.sb.run(["push", "-q", "origin", "qa"], cwd=self.host)
        return self.sb.run(["rev-parse", "HEAD"], cwd=self.host)

    def tick(self, **later):
        from chitragupta import agent, common
        self.now += dt.timedelta(**(later or {"hours": 1}))
        with mock.patch.object(common, "now", return_value=self.now):
            a = agent.Agent()
            a.run_branches()
            a.store.save()
            return a.store.ticket(T)["git"]

    def saved(self):
        from chitragupta import common, store
        return common.read_json(store.ticket_path(T))["git"]

    @staticmethod
    def qa(git):
        x = git["repos"]["shop-api"]
        return x["rows"][0]["cells"]["qa"]["s"], x["evidence"]

    def test_one_refresh_updates_every_view(self):
        from chitragupta.dashboard import api
        merge = self.on_host("merge", "-q", "--no-ff", "-m", "Sync release", "origin/release/1.0")
        self.assertEqual(self.qa(self.tick())[0], "in")
        seen = []
        for step, state, gaps in ((("revert", "--no-edit", "-m", "1", merge), "reverted", ["qa"]),
                                  (("revert", "--no-edit", "HEAD"), "in", [])):
            self.on_host(*step)
            before = api.changes(max_age=0)
            self.assertEqual(self.qa(self.tick())[0], state)
            self.assertEqual(self.files(), ["part1.txt"] if state == "in" else [])
            self.assertNotEqual(before, api.changes(max_age=0))
            page = api.ticket(T)
            self.assertEqual(page["git"]["repos"]["shop-api"]["rows"][0]["cells"]["qa"]["s"], state)
            self.assertEqual(page["delivery"]["gaps"], gaps)
            seen.append(self.saved()["summary"])
        self.assertIn("1 commit not in qa", seen[0])
        self.assertIn("Delivery ✓", seen[1])

    def test_failed_and_unchanged_fetches(self):
        from chitragupta import gitro
        merge = self.on_host("merge", "-q", "--no-ff", "-m", "Sync release", "origin/release/1.0")
        self.tick()
        state, proof = self.qa(self.saved())
        tip = self.sb.tip("origin/qa")
        self.assertEqual((state, proof["targets"]["origin/qa"]), ("in", {"tip": tip, "history": "complete"}))
        self.assertTrue(proof["fetched_at"])
        first = self.saved()
        self.tick()  # a successful fetch that moves nothing
        self.assertEqual(self.saved(), first, "same tips: the saved verdict stands, for that tip and that fetch")
        self.on_host("revert", "--no-edit", "-m", "1", merge)
        with mock.patch.object(gitro, "fetch", return_value=(False, "offline")):
            self.tick()
            self.assertEqual(self.saved(), first, "a failed fetch neither changes nor renews the old answer")
            self.sb.git("checkout", "-q", FEATURE)
            self.sb.commit(T + " add part2", path="part2.txt")  # something local forces a recompute
            self.assertIsNone(self.qa(self.tick())[1]["fetched_at"], "no fetch vouches for this one")
        state, proof = self.qa(self.tick())
        self.assertEqual(state, "reverted")
        self.assertEqual(proof["targets"]["origin/qa"]["tip"], self.sb.tip("origin/qa"))
        self.assertNotEqual(proof["targets"]["origin/qa"]["tip"], tip)

    def test_idle_reverted_ticket_follows_the_target(self):
        merge = self.on_host("merge", "-q", "--no-ff", "-m", "Sync release", "origin/release/1.0")
        self.on_host("revert", "--no-edit", "-m", "1", merge)
        self.assertEqual(self.qa(self.tick())[0], "reverted")
        self.on_host("revert", "--no-edit", "HEAD")
        self.sb.fetch()  # by hand: a reverted verdict alone does not make the repo due for a fetch
        self.assertEqual(self.qa(self.tick(days=60))[0], "in")

    def test_verdicts_of_older_rules_are_redone(self):
        from chitragupta import common, store
        self.on_host("merge", "-q", "--no-ff", "-m", "Sync release", "origin/release/1.0")
        self.tick()
        record = common.read_json(store.ticket_path(T))
        x = record["git"]["repos"]["shop-api"]
        x.pop("evidence")  # as version 0.6.0 saved it
        x["rows"][0]["cells"]["qa"] = {"s": "reverted", "ref": "origin/qa", "via": "0" * 9}
        record["git"]["sigs"]["shop-api"] = "0" * 16
        common.write_json(store.ticket_path(T), record)
        self.assertEqual(self.qa(self.tick(days=60))[0], "in")
        from chitragupta import deliveryhistory
        with mock.patch.object(deliveryhistory, "ALGO", deliveryhistory.ALGO + 1):
            self.assertEqual(self.qa(self.tick(days=60))[1]["algo"], deliveryhistory.ALGO)

    def test_unreadable_history_is_said_and_read_again(self):
        from chitragupta import gitro
        merge = self.on_host("merge", "-q", "--no-ff", "-m", "Sync release", "origin/release/1.0")
        self.on_host("revert", "--no-edit", "-m", "1", merge)
        self.sb.fetch()
        tip, run = self.sb.tip("origin/qa"), gitro.run

        def broken(cfg, repo, args, **kwargs):
            if args[0] == "log" and tip in args:
                return 128, "", "temporarily unavailable"
            return run(cfg, repo, args, **kwargs)
        with mock.patch.object(gitro, "run", side_effect=broken):
            git = self.tick()
        cell = git["repos"]["shop-api"]["rows"][0]["cells"]["qa"]
        self.assertEqual((cell["s"], cell["why"]), ("in", "reverts not checked: git could not read the target's history"))
        self.assertEqual(self.qa(git)[1]["targets"]["origin/qa"]["history"], "unavailable")
        self.assertEqual(self.qa(self.tick())[0], "reverted")  # the same tips, read properly

    def test_shallow_clone_does_not_claim_absence(self):
        sb = self.sb
        self.on_host("merge", "-q", "--no-ff", "-m", "Sync release", "origin/release/1.0")
        sb.run(["commit", "-q", "--allow-empty", "-m", "later work"], cwd=self.host)
        sb.run(["push", "-q", "origin", "qa"], cwd=self.host)
        self.config["git"] = {"allow_fetch": False}
        write_config(self.home, self.config)
        sb.git("fetch", "-q", "--depth", "1", "origin", "+refs/heads/qa:refs/remotes/origin/qa")
        self.assertEqual(sb.git("rev-parse", "--is-shallow-repository"), "true")
        git = self.tick()
        cell = git["repos"]["shop-api"]["rows"][0]["cells"]["qa"]
        self.assertEqual((cell["s"], cell["review"]), ("check", "shallow"))
        self.assertEqual(self.qa(git)[1]["targets"]["origin/qa"]["history"], "shallow")
        self.assertEqual([a["kind"] for a in git["alerts"]], ["check"])
        saved = self.saved()
        self.tick()
        self.assertEqual(self.saved(), saved, "stable while the clone stays shallow")
        sb.git("fetch", "-q", "--unshallow", "origin")
        self.assertEqual(sb.git("rev-parse", "--is-shallow-repository"), "false")
        self.assertEqual(self.qa(self.tick())[0], "in")

    def test_dashboard_reads_run_no_git(self):
        from chitragupta import gitro
        from chitragupta.dashboard import api
        merge = self.on_host("merge", "-q", "--no-ff", "-m", "Sync release", "origin/release/1.0")
        self.on_host("revert", "--no-edit", "-m", "1", merge)
        self.tick()
        with mock.patch.object(gitro, "run", side_effect=AssertionError("git on a dashboard read")):
            api.home(now=self.now)
            self.assertEqual(api.ticket(T)["git"]["repos"]["shop-api"]["rows"][0]["cells"]["qa"]["s"], "reverted")


class Bounded(Reversals):
    """AC05."""
    def reads(self, tickets=(T,)):
        """(target history reads, every git call) of one refresh and the delivery check of `tickets`."""
        from chitragupta import delivery, gitro, gittrack
        from chitragupta.store import Store
        calls, run = [], gitro.run

        def spy(cfg, repo, args, **kwargs):
            calls.append(list(args))
            return run(cfg, repo, args, **kwargs)
        cfg, store, prs = self.cfg("release-then-qa"), Store(), self.prs
        tr = gittrack.Tracker(cfg, {}, store, now=NOW, pr_fetch=lambda r, b: [p for p in prs if p["source"] == b])
        rx = tr.refresh(fetch=False)
        with mock.patch.object(gitro, "run", side_effect=spy):
            for t in tickets:
                delivery.update_ticket(store, t, rx, cfg, now=NOW, force=True)
        self.out = {t: store.ticket(t)["git"]["repos"]["shop-api"] for t in tickets}
        return [a for a in calls if a[0] == "log" and any(x.startswith("--since=") for x in a)], calls

    def test_history_reads_scale_with_targets_not_commits(self):
        sb = self.sb
        counts, everything = [], []
        for n in (1, 9):
            if n > 1:
                sb.git("checkout", "-q", FEATURE)
            else:
                sb.branch(FEATURE, "origin/release/1.0")
            for i in range(n):
                sb.commit("%s add part %d of %d" % (T, i, n), path="part%d-%d.txt" % (n, i))
            sb.push(FEATURE)
            sb.merge(FEATURE, "release/1.0")
            sb.merge("release/1.0", "qa")
            logs, calls = self.reads()
            counts.append(len(logs))
            everything.append(len(calls))
        self.assertEqual(len(self.out[T]["rows"]), 10)
        self.assertEqual(counts, [2, 2], "one read per target: release/1.0 and qa")
        self.assertLessEqual(everything[1], everything[0], "and nothing per commit")
        self.assertTrue(all("-n" in a for a in self.reads()[0]), "every history read is bounded")

    def test_two_tickets_share_one_read(self):
        sb = self.sb
        for key, path in ((T, "part1.txt"), ("ABC-1002", "part2.txt")):
            sb.branch("feature/%s-y" % key, "origin/release/1.0")
            sb.commit(key + " work", path=path)
            sb.push("feature/%s-y" % key)
            sb.merge("feature/%s-y" % key, "release/1.0")
        sb.merge("release/1.0", "qa")
        self.assertEqual(len(self.reads((T, "ABC-1002"))[0]), 2)
        self.assertEqual([self.statuses(x, "qa") for x in self.out.values()], [["in"], ["in"]])

    def test_a_cut_history_reads_reverts_once_and_doubts_only_what_they_may_concern(self):
        from chitragupta import deliveryhistory
        _merge, shas = self.deliver()
        sb = self.sb
        for i in range(4):
            sb.commit("later %d" % i, who=OTHER)
        sb.push("qa")
        with mock.patch.object(deliveryhistory, "MAX_COMMITS", 3):
            logs, _ = self.reads()
            self.assertEqual([c["s"] for c in self.cells(self.out[T])], ["in", "in"], "no revert at all: ancestry stands")
            self.assertEqual(self.out[T]["evidence"]["targets"]["origin/qa"]["history"], "limited")
            self.assertEqual(len([a for a in logs if self.sb.tip("origin/qa") in a]), 2)
            self.revert(shas[0])
            self.reads()
            self.assertEqual([c["s"] for c in self.cells(self.out[T])], ["check", "in"])


# --------------------------------------------------------------------------- the graph rules, without git

def commits(*rows):
    """(id, parents, subject, body) rows -> commits. A one-letter id stands for forty of it."""
    return [{"sha": s if len(s) > 1 else s * 40, "parents": [p if len(p) > 1 else p * 40 for p in ps], "date": "2026-10-01T09:00:00+00:00",
             "subject": subj, "body": body} for s, ps, subj, body in rows]


def undo(x, against=None):
    x = x * 40 if len(x) == 1 else x
    return "This reverts commit %s%s." % (x, ", reversing\nchanges made to %s" % (against * 40) if against else "")


class Graph(unittest.TestCase):
    def state(self, rows, intro="a", tip=None, **kw):
        from chitragupta.deliveryhistory import History
        cs = commits(*rows)
        for order in (cs, cs[::-1]):  # the answer may not depend on the order git printed
            h = History(order, tip=(tip or rows[-1][0]) * 40)
            got = h.trace({x * 40: 1 for x in intro}, **kw)
            yield got[0], [p[0] for p in got[1]]

    def check(self, expected, rows, **kw):
        for got, path in self.state(rows, **kw):
            self.assertIs(got, expected, path)

    def test_dependent_reversals(self):
        rows = [("0", [], "root", ""), ("a", ["0"], "x", ""), ("b", ["a"], "", undo("a")), ("c", ["b"], "", undo("b")),
                ("d", ["c"], "", undo("c")), ("e", ["d"], "", undo("d")), ("f", ["e"], "", undo("a"))]
        for n, want in ((2, True), (3, False), (4, True), (5, False), (6, True), (7, False)):
            self.check(want, rows[:n])

    def test_unrelated_reverts_do_not_toggle_the_change(self):
        self.check(True, [("0", [], "root", ""), ("1", ["0"], "y", ""), ("a", ["1"], "x", ""), ("b", ["a"], "", undo("1")),
                          ("c", ["b"], "", undo("b")), ("d", ["c"], "", undo("1"))])

    def test_merge_revert_kept_side(self):
        rows = [("0", [], "root", ""), ("1", ["0"], "y", ""), ("a", ["0"], "x", ""), ("2", ["1", "a"], "merge", "")]
        self.check(False, rows + [("3", ["2"], "", undo("2", "1"))])
        self.check(True, rows + [("3", ["2"], "", undo("2", "a"))])  # kept the feature side
        self.check(None, rows + [("3", ["2"], "", undo("2"))])       # doesn't say which

    def test_revert_on_one_side_of_a_merge(self):
        """The side that changed since the merge base wins, as in git."""
        rows = [("0", [], "root", ""), ("a", ["0"], "x", ""), ("1", ["a"], "other", ""), ("b", ["a"], "", undo("a"))]
        self.check(False, rows + [("2", ["1", "b"], "merge", "")])
        self.check(False, rows + [("2", ["b", "1"], "merge", "")])
        self.check(True, rows + [("c", ["b"], "", undo("b")), ("2", ["1", "c"], "merge", "")])

    def test_ambiguous_short_id_is_never_a_removal(self):
        twin = "a" * 8 + "0" * 32
        rows = [("0", [], "root", ""), (twin, ["0"], "y", ""), ("a", [twin], "x", ""), ("b", ["a"], "", undo("a" * 8))]
        self.check(None, rows)
        self.check(False, rows[:3] + [("b", ["a"], "", undo("a" * 9))])
        self.check(True, rows[:3] + [("b", ["a"], "", undo(twin[:9]))])

    def test_subject_only_reverts(self):
        rows = [("0", [], "root", ""), ("a", ["0"], "x", ""), ("b", ["a"], 'Revert "x"', "")]
        self.check(None, rows)
        self.check(True, [("0", [], "root", ""), ("b", ["0"], 'Revert "x"', ""), ("a", ["b"], "x", "")])  # before it arrived
        self.check(True, rows + [("c", ["b"], "", undo("b"))])  # the doubtful revert is itself exactly undone
        self.check(None, [("0", [], "root", ""), ("a", ["0"], "x", ""), ("b", ["a"], 'Revert "x"', undo("9"))])  # an unknown id

    def test_a_squash_body_quoting_several_reverts_is_not_one(self):
        self.check(None, [("0", [], "root", ""), ("a", ["0"], "x", ""),
                          ("b", ["a"], "Sync (#9)", "* out\n\n%s\n\n* back in\n\n%s" % (undo("a"), undo("8")))])


if __name__ == "__main__":
    unittest.main()
