"""A04: one decision which ticket a PR is for (chitragupta/prlink.py), and merge advice only from a PR the latest read
returned. Audit cases R09 (two keys in a source branch or a title) and R10 (an approved PR that later lists leave out)
with the acceptance checks A04-AC01 to A04-AC05. Synthetic data: a temp repository, a fake gh, developer@acme.test,
service-api, ABC-…; nothing here reaches a host."""
import datetime as dt
import json
import os
import unittest
from unittest import mock

from tests import test_activity as base

NOW, NODE, HEAD = base.NOW, "MDQ6VXNlcjEwMDE=", "1" * 40
MINUTE, HOUR = dt.timedelta(minutes=1), dt.timedelta(hours=1)
ACCOUNT = {"provider": "github", "instance": "github.com", "id": "", "node_id": NODE, "login": "dev-example"}
PREFIXES = ["ABC"]


def fail_run(*args, **kwargs):
    raise AssertionError("a host call was made")


class Host(base.Case):
    """A repository on GitHub with a fake gh: `rows` answers the author-filtered list, `by_branch` a read by branch."""

    def setUp(self):
        super().setUp()
        base.g(self.repo, "remote", "add", "origin", base.GH_REMOTE)
        self.gh = os.path.join(self.home, "gh.exe")
        with open(self.gh, "w") as f:
            f.write("")
        self.profile = {"timezone": "+00:00", "tracking_start": "2026-10-01", "accounts": [ACCOUNT]}
        self.cfg = self.config(paths={"gh": self.gh}, profile=self.profile)
        self.calls = []

    def pr(self, n, title=None, head="feature/ABC-1001", state="OPEN", review="", oid=HEAD, login="dev-example", node=NODE,
           created="2026-11-02T10:00:00Z", merged=None, draft=False, target="main", bot=False):
        return {"number": n, "title": "ABC-1001 change %d" % n if title is None else title, "state": state, "isDraft": draft,
                "baseRefName": target, "headRefName": head, "headRefOid": oid, "mergedAt": merged, "mergeCommit": None,
                "reviewDecision": review, "url": "https://github.com/acme-test/service-api/pull/%d" % n,
                "createdAt": created, "author": {"id": node, "login": login, "is_bot": bot}}

    def read(self, rows=(), now=NOW, by_branch=(), fail=""):
        """One due PR read. -> the host calls it made."""
        before = len(self.calls)

        def run(argv, timeout=60):
            self.calls.append(argv)
            if fail:
                return 1, "", fail
            return 0, json.dumps(list(by_branch if "--head" in argv else rows)), ""
        self.tick(run=run, now=now)
        return self.calls[before:]

    def prs(self):
        return self.ledger()["prs"]

    def item(self, n):
        return self.prs()["items"][str(n)]

    def actions(self, now=NOW, home=True):
        """The PR steps Home shows, with the host out of reach: building them must not need it."""
        from chitragupta import hosts, progress
        with mock.patch.object(hosts, "_run", side_effect=fail_run), \
                mock.patch.object(progress.Ctx, "tickets", lambda self: []), mock.patch.object(progress, "MAX_ACTIONS", 500):
            acts = progress.next_actions(progress.Ctx(None, now, with_history=not home))["actions"]
        return [a for a in acts if a["kind"] in ("pr", "check")]

    def action(self, n, now=NOW):
        return next((a for a in self.actions(now) if "PR #%d " % n in a["text"]), None)

    def advised(self, now=NOW):
        return [a["text"] for a in self.actions(now) if "merge it" in a["text"]]

    def evidence(self, led=None):
        from chitragupta import activity, common
        return activity.pr_evidence(common.load_config(), led or self.ledger())


# --------------------------------------------------------------------------- A04-AC01 (R09)

class Resolve(unittest.TestCase):
    def one(self, source, title, prefixes=PREFIXES, **kw):
        from chitragupta import prlink
        got = prlink.resolve(source, title, prefixes, **kw)
        self.assertEqual(got["reason"], prlink.REASONS[got["code"]])
        self.assertEqual(got["ticket"] is not None, got["state"] == "unique")
        self.assertEqual(got["candidates"], sorted(set(got["candidates"])))
        return got["state"], got["ticket"], got["candidates"]

    def test_two_keys_or_a_disagreement_choose_nothing(self):
        both = ["ABC-1001", "ABC-1003"]
        for source, title in (("feature/ABC-1001-and-ABC-1003", "ABC-1003 Update order validation"),
                              ("feature/ABC-1003-and-ABC-1001", "Update order validation"),
                              ("fix/retry", "Compare ABC-1001 with ABC-1003"),
                              ("feature/ABC-1001-total", "ABC-1003 Update order validation"),
                              ("feature/abc-1001-total", "ABC-1003 Update order validation"),
                              ("feature/ABC-1001-total", "Update abc-1003")):
            self.assertEqual(self.one(source, title), ("ambiguous", None, both), (source, title))

    def test_one_key_resolves_once_however_it_is_written(self):
        for source, title in (("feature/ABC-1001-total", "ABC-1001 ABC-1001 Order total (ABC-1001)"),
                              ("refs/heads/feature/abc-1001-total", "ABC-01001 Order total"),
                              ("refs/remotes/upstream/ABC-1001", "Order total"), ("fix/retry", "ABC-1001 Order total")):
            self.assertEqual(self.one(source, title), ("unique", "ABC-1001", ["ABC-1001"]), (source, title))

    def test_no_key_unknown_prefix_and_incomplete_evidence(self):
        self.assertEqual(self.one("fix/retry", "Retry the export"), ("unlinked", None, []))
        self.assertEqual(self.one("fix/XYZ-7", "UTF-8 names"), ("unlinked", None, []))
        self.assertEqual(self.one("feature/ABC-1001", "x", prefixes=[]), ("unknown", None, []))
        self.assertEqual(self.one(None, "ABC-1001 Order total"), ("unknown", None, ["ABC-1001"]))
        self.assertEqual(self.one("feature/ABC-1001", "ABC-1001 Order", title_complete=False), ("unknown", None, ["ABC-1001"]))
        self.assertEqual(self.one(None, "ABC-1001, ABC-1003", title_complete=False)[0], "ambiguous")  # already two

    def test_an_unlink_only_takes_away(self):
        self.assertEqual(self.one("feature/ABC-1001", "ABC-1001 x", exclude=["ABC-1001"]), ("unlinked", None, ["ABC-1001"]))
        self.assertEqual(self.one("feature/ABC-1001", "ABC-1003 x", exclude=["ABC-1001"])[:2], ("ambiguous", None))

    def test_the_decision_holds_no_raw_host_data(self):
        from chitragupta import prlink
        got = prlink.stored_link("feature/ABC-1001-private-name", "ABC-1003 Private words", "ABC-1003 Private words", PREFIXES)
        self.assertNotIn("rivate", json.dumps(got))
        self.assertFalse(any("ABC" in text for text in prlink.REASONS.values()))


class Links(Host):
    def test_r09_no_surface_of_the_ledger_credits_a_ticket(self):
        self.read([self.pr(13, "Compare ABC-1001 with ABC-1003", head="fix/retry"),
                   self.pr(17, "ABC-1003 Update order validation", head="feature/ABC-1001-and-ABC-1003")])
        rows = {r["number"]: r for r in self.evidence()["rows"]}
        day = {p["number"]: p for p in self.day("2026-11-02")["evidence"]["prs_raised"]}
        for n in (13, 17):
            self.assertIsNone(self.item(n)["ticket"])
            for link in (self.item(n)["link"], rows[n]["link"], day[n]["link"], self.action(n)["link"]):
                self.assertEqual((link["state"], link["ticket"], link["candidates"]),
                                 ("ambiguous", None, ["ABC-1001", "ABC-1003"]))
            self.assertIsNone(self.action(n)["ticket"])
            self.assertIn("ABC-1001 or ABC-1003", self.action(n)["why"])
        self.assertEqual(self.day("2026-11-02")["prs_raised"]["value"], 2)  # they still count as PRs you opened

    def test_keys_are_read_before_the_title_is_cut(self):
        long = "ABC-1001 " + "x" * 200 + " and ABC-1003"
        self.read([self.pr(21, long)])
        it = self.item(21)
        self.assertEqual((len(it["title"]), it["link"]["state"]), (200, "ambiguous"))
        self.assertEqual(self.action(21)["link"]["candidates"], ["ABC-1001", "ABC-1003"])
        from chitragupta import prlink
        self.assertEqual(prlink.of_item(dict(it, link=None), PREFIXES)["state"], "unknown")  # a legacy cut title
        only = prlink.stored_link("feature/ABC-1001", "ABC-1001 " + "x" * 300, "ABC-1001 " + "x" * 191, PREFIXES)
        row = {"branch": "feature/ABC-1001", "title": "ABC-1001 " + "x" * 191, "link": only}
        self.assertEqual(prlink.of_item(row, PREFIXES)["ticket"], "ABC-1001")
        self.assertEqual(prlink.of_item(row, PREFIXES + ["XYZ"])["state"], "unknown")  # its rest was never read for XYZ

    def test_legacy_rows_are_decided_again(self):
        from chitragupta import activity, common
        self.read([self.pr(17, "ABC-1003 Update order validation", head="feature/ABC-1001-and-ABC-1003")])
        path = activity.ledger_path(activity.ledger_key(self.repo))
        led = common.read_json(path)
        led["prs"]["items"]["17"] = {k: v for k, v in led["prs"]["items"]["17"].items()
                                     if k not in ("link", "last_seen_at", "observed_generation")}
        led["prs"]["items"]["17"]["ticket"] = "ABC-1001"  # what the earlier version chose
        common.write_json(path, led)
        self.assertIsNone(self.action(17)["ticket"])
        self.assertIsNone(self.evidence()["rows"][0]["ticket"])

    def test_an_unlink_counts_in_its_own_repository_only(self):
        from chitragupta import activity, gittrack
        from chitragupta.store import Store
        other = os.path.join(self.home, "other", "service-api")
        os.makedirs(other)
        base.g(other, "init", "-q", "-b", "main")
        self.cfg = self.config(watched_repos=[self.repo, other])
        self.read([self.pr(7)])
        self.assertEqual(self.action(7)["ticket"], "ABC-1001")
        for path, state in ((other, "unique"), (self.repo, "unlinked")):
            ok, why = gittrack.apply_directive({"kind": "branch-unlink", "repo": path, "branch": "feature/ABC-1001",
                                                "ticket": "ABC-1001"}, Store(), self.cfg)
            self.assertTrue(ok, why)
            self.assertEqual(self.action(7)["link"]["state"], state)
            self.assertEqual(self.evidence()["rows"][0]["link"]["state"], state)
        self.assertEqual(activity.unlinked(self.cfg, self.repo), {"feature/ABC-1001": {"ABC-1001"}})


# --------------------------------------------------------------------------- A04-AC02

class Ownership(Host):
    def test_only_your_pr_in_this_repository_qualifies(self):
        from chitragupta import activity
        self.read([self.pr(1), self.pr(2, login="colleague", node="MDQ6VXNlcjIwMDI="), self.pr(3, node="MDQ6VXNlcjMwMDM="),
                   self.pr(4, login="dev-example[bot]", bot=True),
                   self.pr(5, "Promote the build", head="integration/next", target="release/ABC-1001")])
        rows = {r["number"]: r["ticket"] for r in self.evidence()["rows"]}
        self.assertEqual(rows, {1: "ABC-1001", 5: None})  # 5 is yours; its target names a ticket, which proves nothing
        self.assertEqual(self.item(5)["link"]["state"], "unlinked")
        led = self.ledger()
        for change in ({"provider": "gitlab"}, {"instance": "git.acme.test"}):  # the row's account is of another host
            self.assertEqual(self.evidence(dict(led, repo=dict(led["repo"], **change)))["rows"], [], change)
        for by in ([], None, ["github", "github.com", ""], ["github", "github.com", "someone-else"]):
            led["prs"]["items"]["1"]["by"] = by
            self.assertNotIn(1, [r["number"] for r in self.evidence(led)["rows"]], by)
        self.assertIsNone(activity.pr_owned(None, led, {"by": []}))
        self.assertEqual(self.evidence(dict(led, identity_unknown=True))["state"], "identity_unknown")
        self.assertEqual(self.evidence(dict(led, profile_sig="old"))["rows"], [])

    def test_a_namesake_repository_keeps_its_own_prs(self):
        from chitragupta import activity
        other = os.path.join(self.home, "other", "service-api")
        os.makedirs(other)
        base.g(other, "init", "-q", "-b", "main")
        base.g(other, "remote", "add", "origin", "https://github.com/another-org/service-api.git")
        self.cfg = self.config(watched_repos=[self.repo, other])

        def run(argv, timeout=60):
            here = argv[argv.index("--repo") + 1] == "acme-test/service-api"
            return 0, json.dumps([self.pr(7)] if here else [self.pr(7, "ABC-1003 other", head="feature/ABC-1003")]), ""
        self.tick(run=run)
        mine, theirs = self.evidence(), self.evidence(activity.load(other))
        self.assertEqual([r["ticket"] for r in mine["rows"] + theirs["rows"]], ["ABC-1001", "ABC-1003"])
        self.assertNotEqual(mine["revision"], theirs["revision"])
        self.assertEqual(sorted(a["ticket"] for a in self.actions()), ["ABC-1001", "ABC-1003"])

    def test_a_merged_pr_left_out_later_still_proves_its_day(self):
        from chitragupta import common, worklogattr
        self.read([self.pr(7, state="MERGED", merged="2026-11-04T15:00:00Z")], now=NOW - 3 * HOUR)
        self.read([], now=NOW)
        row = self.evidence()["rows"][0]
        self.assertEqual((row["ticket"], common.parse_ts(row["created_at"]).astimezone(base.UTC).date().isoformat()),
                         ("ABC-1001", "2026-11-02"))
        self.assertEqual(self.day("2026-11-02")["prs_raised"]["value"], 1)
        self.assertEqual(self.day("2026-11-04")["prs_merged"]["value"], 1)
        self.assertEqual(self.actions(), [])
        proof = worklogattr.pr_proof(self.cfg, "ABC-1001", common.workday(row["created_at"], self.cfg), [self.ledger()])
        self.assertEqual(proof[0], "verified")


# --------------------------------------------------------------------------- A04-AC03 (R10)

class Omitted(Host):
    def test_r10_an_omitted_approval_is_history_until_seen_again(self):
        yesterday = NOW - dt.timedelta(days=1)
        self.read([self.pr(7, review="APPROVED")], now=yesterday)
        self.assertEqual(len(self.advised(yesterday)), 1)
        page = [self.pr(n) for n in range(200, 400)]
        seen = self.item(7)["last_seen_at"]

        calls = self.read(page, now=NOW)
        self.assertEqual((self.prs()["status"], len(self.prs()["items"]), len(calls)), ("partial", 201, 1))
        self.assertEqual(self.advised(), [])

        now = NOW + 90 * MINUTE
        calls = self.read([], now=now)  # an empty list, and nothing found by branch either
        prs = self.prs()
        self.assertEqual((prs["status"], len(prs["items"]), prs["generation"]), ("ok", 201, 3))
        it = prs["items"]["7"]
        self.assertEqual((it["last_seen_at"], it["observed_generation"], it["state"], it["review"]),
                         (seen, 1, "open", "approved"))
        self.assertEqual(seen, yesterday.isoformat(timespec="seconds"))
        self.assertEqual(self.advised(now), [])
        act = self.action(7, now)
        self.assertEqual((act["kind"], act["stale"]), ("check", True))
        self.assertIn("was approved when last read (2026-11-04 12:00)", act["text"])
        self.assertIn("the latest PR read didn't return it, so verification is pending", act["text"])
        self.assertFalse(any(w in act["text"] for w in ("closed", "merged")))

        now += HOUR
        self.read([self.pr(7, review="APPROVED")], now=now)  # approved, on the commit it was approved on
        self.assertEqual(self.advised(now), ["service-api PR #7 is approved: merge it when you're ready."])
        self.read([self.pr(7, review="APPROVED", state="MERGED", merged=now.isoformat())], now=now + HOUR)
        self.assertIsNone(self.action(7, now + HOUR))

    def test_a_left_out_pr_is_read_by_branch_on_a_later_tick_within_a_bound(self):
        rows = [self.pr(n, head="feature/ABC-%d" % n, review="APPROVED" if n == 1009 else "") for n in range(1001, 1010)]
        self.read(rows, now=NOW)
        self.assertEqual(len(self.read([], now=NOW + HOUR)), 1)  # the read that misses them asks nothing more
        asked = []
        for k in (2, 3, 4):
            calls = self.read([], now=NOW + k * HOUR, by_branch=[self.pr(1009, head="feature/ABC-1009", state="CLOSED"),
                                                                 self.pr(1008, login="colleague", node="MDQ6VXNlcjIwMDI=")])
            self.assertLessEqual(len(calls), 3)
            asked += [c[c.index("--head") + 1] for c in calls if "--head" in c]
        self.assertEqual(asked[0], "feature/ABC-1009")  # the approved one first
        self.assertEqual(len(set(asked)), 6)  # then the least recently asked, never the same twice in a row
        self.assertEqual(self.item(1009)["state"], "closed")
        self.assertIsNone(self.action(1009, NOW + 4 * HOUR))
        self.assertEqual(self.item(1008)["last_seen_at"], NOW.isoformat(timespec="seconds"))  # not its author: not taken
        self.assertEqual(self.prs()["verify"]["asked"], 2)

    def test_attempt_good_list_and_complete_list_are_kept_apart(self):
        from chitragupta import prlink
        self.read([self.pr(7)], now=NOW)
        self.read([self.pr(n) for n in range(200, 400)], now=NOW + HOUR)
        self.read(now=NOW + 2 * HOUR, fail="HTTP 502")
        at = [(NOW + k * HOUR).isoformat(timespec="seconds") for k in range(4)]
        cov = prlink.coverage(self.prs())
        self.assertEqual((cov["state"], cov["attempted_at"], cov["last_ok_at"], cov["last_complete_at"], cov["generation"]),
                         ("failed", at[2], at[1], at[0], 2))
        self.read([self.pr(7)], now=NOW + 3 * HOUR)
        cov = prlink.coverage(self.prs())
        self.assertEqual((cov["state"], cov["last_ok_at"], cov["last_complete_at"], cov["generation"]),
                         ("complete", at[3], at[3], 3))
        self.assertEqual(self.prs()["fetched_at"], at[3])  # a read that worked again is current at once


# --------------------------------------------------------------------------- A04-AC04

class StaleAdvice(Host):
    def approve(self, now=NOW):
        self.read([self.pr(7, review="APPROVED")], now=now)
        self.assertEqual(len(self.advised(now)), 1)

    def test_a_changed_head_needs_a_new_approval(self):
        self.approve()
        now = NOW + HOUR
        self.read([self.pr(7, review="APPROVED", oid="2" * 40)], now=now)
        self.assertEqual(self.advised(now), [])
        self.assertIn("first seen on an earlier commit", self.action(7, now)["text"])
        self.read([self.pr(7, review="APPROVED", oid="2" * 40)], now=now + HOUR)
        self.assertEqual(self.advised(now + HOUR), [])  # the same old approval read again restores nothing
        self.read([self.pr(7, review="REVIEW_REQUIRED", oid="2" * 40)], now=now + 2 * HOUR)
        self.assertEqual(self.advised(now + 2 * HOUR), [])
        self.read([self.pr(7, review="APPROVED", oid="2" * 40)], now=now + 3 * HOUR)
        self.assertEqual(len(self.advised(now + 3 * HOUR)), 1)

    def test_draft_changes_requested_closed_and_an_unknown_head(self):
        for kw in ({"draft": True}, {"review": "CHANGES_REQUESTED"}, {"state": "CLOSED"}, {"oid": ""}):
            self.approve()
            self.read([self.pr(7, **dict({"review": "APPROVED"}, **kw))], now=NOW + HOUR)
            self.assertEqual(self.advised(NOW + HOUR), [], kw)

    def test_a_failed_read_and_an_old_read(self):
        self.approve()
        self.assertEqual(self.advised(NOW + 4 * HOUR), [])  # nothing was read since
        self.assertIn("hasn't been read recently", self.action(7, NOW + 4 * HOUR)["text"])
        self.read(now=NOW + HOUR, fail="HTTP 401")
        self.assertEqual(self.advised(NOW + HOUR), [])
        self.assertIn("the latest PR read failed", self.action(7, NOW + HOUR)["text"])
        self.assertEqual(self.item(7)["last_seen_at"], NOW.isoformat(timespec="seconds"))

    def test_a_removed_account(self):
        self.approve()
        other = dict(ACCOUNT, login="another-account", node_id="MDQ6VXNlcjkwMDk=")
        for accounts in ([], [other]):
            self.cfg = self.config(profile=dict(self.profile, accounts=accounts))
            self.assertEqual(self.actions(), [])  # at once, before any read
            self.assertEqual(self.evidence()["rows"], [])
        self.read([self.pr(7, review="APPROVED")], now=NOW + HOUR)
        self.assertEqual(self.prs()["items"], {})
        self.assertEqual(self.actions(NOW + HOUR), [])

    def test_a_changed_or_unknown_remote(self):
        from chitragupta import hosts
        self.approve()
        base.g(self.repo, "remote", "set-url", "origin", "https://github.com/acme-test/another-repo.git")
        self.read(now=NOW + HOUR, fail="HTTP 404")
        self.assertEqual((self.prs()["items"], self.prs()["status"]), ({}, "error"))
        self.assertEqual(self.actions(NOW + HOUR), [])
        self.approve(NOW + 2 * HOUR)
        with mock.patch.object(hosts, "remote_info", side_effect=OSError):
            self.read([self.pr(7, review="APPROVED")], now=NOW + 3 * HOUR)
        self.assertEqual(self.actions(NOW + 3 * HOUR), [])

    def test_another_folder_of_the_repository_settles_it(self):
        clone = os.path.join(self.home, "clones", "service-api-2")
        os.makedirs(clone)
        base.g(clone, "init", "-q", "-b", "main")
        base.g(clone, "remote", "add", "origin", base.GH_REMOTE)
        self.cfg = self.config(watched_repos=[self.repo, clone])
        self.approve()
        self.assertEqual(len(self.actions()), 1)  # one PR, two folders
        answers = {"open": ["ok", self.pr(7, review="APPROVED")], "gone": ["ok", None],
                   "merged": ["ok", self.pr(7, state="MERGED", merged=NOW.isoformat())]}
        for second, want in (("gone", False), ("merged", None)):
            replies = [answers["open"], answers[second]]

            def run(argv, timeout=60):
                row = replies.pop(0)[1] if replies else None
                return 0, json.dumps([row] if row else []), ""
            self.tick(run=run, now=NOW + HOUR)
            act = self.action(7, NOW + HOUR)
            self.assertEqual(self.advised(NOW + HOUR), [], second)
            self.assertEqual(None if act is None else act["kind"] == "pr", want, second)

    def test_a_cached_review_is_not_an_observation(self):
        """A host read only through its MCP server: branch tracking's cache keeps an approval its last answer dropped."""
        from chitragupta import activity, common, gittrack, hosts, profile
        cfg = common.load_config()
        repo = activity.repo_identity(cfg, self.repo)
        data = gittrack.RepoData(gittrack.storage_key(cfg, self.repo))
        data.meta.update(identity=repo["id"])
        checked = (NOW - 10 * MINUTE).isoformat(timespec="seconds")
        data.prs["7"] = {"number": 7, "title": "ABC-1001 change", "source": "feature/ABC-1001", "state": "open",
                         "review": "approved", "head": HEAD, "created_at": "2026-11-02T10:00:00Z", "checked_at": checked,
                         "author": {"id": "", "node_id": NODE, "login": "dev-example", "is_bot": False}}
        data.touch("prs")
        data.touch("meta")
        data.save()
        prs = activity.new_ledger()["prs"]
        with mock.patch.object(hosts, "source_for", return_value="mcp:github"):
            activity.collect_prs(cfg, profile.Policy(cfg), repo, prs, "2026-10-01", run=fail_run, now=NOW)
        it = prs["items"]["7"]
        self.assertEqual((it["last_seen_at"], it["review_observed"], prs["status"], prs["last_complete_at"]),
                         (checked, False, "partial", ""))
        led = dict(activity.new_ledger(repo), profile_sig=profile.signature(cfg), prs=prs)
        common.write_json(activity.ledger_path(activity.ledger_key(self.repo)), led)
        self.assertEqual(self.advised(), [])
        self.assertIn("cached read", self.action(7)["text"])


# --------------------------------------------------------------------------- A04-AC05

class Quiet(Host):
    def test_a_long_list_is_one_call_and_views_make_none(self):
        from chitragupta import common, hosts, progress, worklogattr
        from chitragupta.safety import commands
        calls = self.read([self.pr(n, review="APPROVED") for n in range(1, 151)])
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(self.read([self.pr(n) for n in range(1, 151)], now=NOW + HOUR)), 1)
        with mock.patch.object(hosts, "_run", side_effect=fail_run), mock.patch.object(commands, "run", side_effect=fail_run):
            self.assertEqual(len(self.actions()), 150)
            self.assertEqual(len(self.evidence()["rows"]), 150)
            worklogattr.PRIndex(common.load_config())
            progress.today(None, NOW)

    def test_the_read_by_branch_passes_the_command_guard(self):
        from chitragupta.safety import commands
        self.read([self.pr(7)])
        self.read([], now=NOW + HOUR)
        call = next(c for c in self.read([], now=NOW + 2 * HOUR) if "--head" in c)
        self.assertIsNone(commands.reason(["gh"] + call[1:], "host"))

    def test_identical_evidence_keeps_its_revision(self):
        self.read([self.pr(7), self.pr(8, "ABC-1003 Other", head="feature/ABC-1003")])
        first = self.evidence()
        seen = self.item(7)["last_seen_at"]
        same = [self.pr(8, "ABC-1003 Other", head="feature/ABC-1003"), self.pr(7)]
        for k, rows in enumerate((same, [], [self.pr(7, review="APPROVED", oid="2" * 40)],
                                  [self.pr(7, "ABC-1001 reworded", state="MERGED", merged="2026-11-05T13:00:00Z")],
                                  [self.pr(7, created="2026-11-02T15:30:00+05:30")])):
            self.read(rows, now=NOW + (k + 1) * HOUR)
            got = self.evidence()
            self.assertEqual(got["revision"], first["revision"], k)
            self.assertGreater(got["coverage"]["generation"], first["coverage"]["generation"])
        self.assertNotEqual(self.item(7)["last_seen_at"], seen)
        self.read(now=NOW + 6 * HOUR, fail="HTTP 502")
        self.assertEqual(self.evidence()["revision"], first["revision"])  # a failed read isn't new evidence either

    def test_a_fact_that_decides_eligibility_changes_the_revision(self):
        self.read([self.pr(7)])
        revisions = [self.evidence()["revision"]]
        for k, rows in enumerate(([self.pr(7, "ABC-1001 with ABC-1003")], [self.pr(7), self.pr(8)],
                                  [self.pr(7, created="2026-11-03T10:00:00Z")])):
            self.read(rows, now=NOW + (k + 1) * HOUR)
            revisions.append(self.evidence()["revision"])
        self.assertEqual(len(set(revisions)), 4)


if __name__ == "__main__":
    unittest.main()
