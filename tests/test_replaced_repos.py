"""A folder name that came to be shared by two checkouts: what a ticket kept under it is never updated again, so its
alerts go, while the entry stays for readers that look a repository up by its folder name. Synthetic data only."""
import os
import unittest
from unittest import mock

from tests.support import write_config
from tests.test_branch_tracking import NOW, T, TrackingCase

OTHER = "ABC-1002"


class Replaced(TrackingCase):
    def setUp(self):
        super().setUp()
        from chitragupta import common
        p = mock.patch.object(common, "now", lambda: NOW)
        p.start()
        self.addCleanup(p.stop)
        self.second = os.path.join(self.tmp, "second", "shop-api")
        self.sb.branch("feature/%s-cart" % T, "main")
        self.sb.commit("%s cart" % T)
        self.sb.push("feature/%s-cart" % T)
        self.sb.commit("%s not pushed" % T)
        self.sb.branch("feature/%s-old" % OTHER, "main")
        self.sb.commit("%s old" % OTHER)
        self.sb.push("feature/%s-old" % OTHER)
        self.sb.commit("%s old, not pushed" % OTHER)

    def run_agent(self, *paths, **ticket_last):
        """One branch-tracking run of the agent over these checkouts. -> {ticket: its tk["git"]}"""
        from chitragupta import agent, common, store
        cfg = dict(self.cfg(), watched_repos=[p.replace("\\", "/") for p in paths])
        write_config(self.home, cfg)
        a = agent.Agent()
        a.run_branches()
        a.store.save()
        self.a = a
        return {t: common.read_json(store.ticket_path(t), {}).get("git") or {} for t in (T, OTHER)}

    def add_second(self):
        os.makedirs(os.path.dirname(self.second))
        self.sb.run(["clone", "-q", self.sb.origin, self.second], cwd=self.tmp)

    def keys(self, *paths):
        from chitragupta import common, gittrack
        return [gittrack.storage_key(common.load_config(), p) for p in paths]

    def test_alerts_under_the_old_name_go_and_the_entry_stays(self):
        before = self.run_agent(self.sb.work)[T]
        self.assertEqual({a["repo"] for a in before["alerts"]}, {"shop-api"})
        self.add_second()
        after = self.run_agent(self.sb.work, self.second)[T]
        first, second = self.keys(self.sb.work, self.second)
        self.assertEqual({a["repo"] for a in after["alerts"]}, {first})  # the checkout with the unpushed commit
        self.assertEqual(len(after["alerts"]), len(before["alerts"]))
        self.assertEqual(set(after["repos"]), {"shop-api", first, second})
        old = after["repos"]["shop-api"]
        self.assertEqual((old["replaced"], old["alerts"], old["branches"]), (True, [], before["repos"]["shop-api"]["branches"]))
        self.assertIn("Branches 2 ", after["summary"])  # one per checkout, none for the old name
        self.assertEqual(self.run_agent(self.sb.work, self.second)[T], after)  # settled: nothing more to change

    def test_pages_do_not_list_it(self):
        from chitragupta import cli, render
        from chitragupta.dashboard import api
        self.run_agent(self.sb.work)
        self.add_second()
        self.run_agent(self.sb.work, self.second)
        tk = self.a.store.ticket(T)
        self.assertNotIn("shop-api", api._git(tk)["repos"])
        self.assertEqual(len(api._git(tk)["repos"]), 2)
        from chitragupta import brief, delivery, searchidx
        self.assertEqual(len(tk["git"]["repos"]), 3)
        self.assertEqual(len(api._linked_branches(tk)), 2)
        self.assertNotIn("shop-api", {u["repo"] for u in searchidx.ticket_units(T, tk) if u["type"] in ("branch", "pr")})
        self.assertNotIn("shop-api", {c["repo"] for c in brief._commits(tk)})
        tk["git"]["repos"]["shop-api"]["prs"] = [{"number": 7, "state": "open", "target": "qa"}]  # frozen as it was
        self.assertEqual(brief._prs(tk), [])
        self.assertEqual(delivery.stage(tk["git"])["open"], [])
        tk["git"]["repos"]["shop-api"]["prs"][0]["created_at"] = "2026-10-05T10:00:00+05:30"
        self.a.store.touch_ticket(T)
        self.a.store.save()
        self.assertEqual([e for e in api._day_git("2026-10-05", {}, [T])[0] if e["kind"] == "pr"], [])
        for text in ("\n".join(cli.branches_report(T, tk)), "\n".join(render.git_section(tk))):
            self.assertNotIn(" shop-api ", text)
            self.assertIn(self.keys(self.sb.work)[0], text)

    def quiet(self, ticket):
        from chitragupta import common, store
        p = store.ticket_path(ticket)
        common.write_json(p, dict(common.read_json(p, {}), last="2025-01-01"))

    def test_a_quiet_ticket_moves_to_the_current_name_first(self):
        self.assertTrue(self.run_agent(self.sb.work)[OTHER]["alerts"])
        self.add_second()
        self.quiet(OTHER)
        after = self.run_agent(self.sb.work, self.second)[OTHER]
        first = self.keys(self.sb.work)[0]
        self.assertIn(first, after["repos"])
        self.assertEqual({a["repo"] for a in after["alerts"]}, {first})

    def test_nothing_goes_while_a_checkout_was_not_read(self):
        from chitragupta import gittrack
        self.run_agent(self.sb.work)
        self.add_second()
        real = gittrack.Tracker.refresh_repo

        def refresh(tr, path, **kw):
            if "second" in path:
                raise OSError("busy")
            return real(tr, path, **kw)
        with mock.patch.object(gittrack.Tracker, "refresh_repo", refresh):
            g = self.run_agent(self.sb.work, self.second)[T]
        self.assertIn("shop-api", {a["repo"] for a in g["alerts"]})
        g = self.run_agent(self.sb.work, self.second)[T]
        self.assertNotIn("shop-api", {a["repo"] for a in g["alerts"]})

    def test_a_name_back_in_use_is_worked_out_again(self):
        before = self.run_agent(self.sb.work)[T]
        self.add_second()
        self.run_agent(self.sb.work, self.second)
        again = self.run_agent(self.sb.work)[T]
        self.assertNotIn("replaced", again["repos"]["shop-api"])
        self.assertIn("shop-api", {a["repo"] for a in again["alerts"]})
        self.assertEqual(again["repos"]["shop-api"]["alerts"], before["repos"]["shop-api"]["alerts"])


class OneAlertPerPR(unittest.TestCase):
    def test_a_pr_seen_by_two_clones_is_listed_once(self):
        from chitragupta import delivery

        def entry(url, n=7):
            return {"branches": [], "prs": [{"number": n, "state": "open", "url": url}], "rows": [], "alerts": [
                {"kind": "pr-stale", "text": "PR #7 has been open 40 days.", "pr": n},
                {"kind": "unpushed", "text": "1 commit on b not pushed."}]}
        shop, other = "https://git.acme.test/shop-api/pull/7", "https://git.acme.test/other/pull/7"
        g = delivery._record({"a": entry(shop), "b": entry(shop), "c": entry(other), "d": entry(None)}, {})
        self.assertEqual([(a["repo"], a["kind"]) for a in g["alerts"]], [
            ("a", "pr-stale"), ("a", "unpushed"), ("b", "unpushed"), ("c", "pr-stale"), ("c", "unpushed"),
            ("d", "pr-stale"), ("d", "unpushed")])  # the same number in another repository is another PR


if __name__ == "__main__":
    unittest.main()
