"""A PBC review uses confirmed activity and explicit outcomes from a synthetic profile."""
import contextlib
import io

from chitragupta import cli, common, mcpserver, pbc
from chitragupta.dashboard import api
from tests import test_dashboard_progress as fx


class Reviews(fx.ProgressBase):
    def setUp(self):
        super().setUp()
        self.today, self.prev = self.days["day"], self.days["yday"]
        self.cfg = common.load_config()
        self.note = dict(op="add", date=self.today, area="Quality", work="Tested rounding",
                         impact="Prevented duplicate discounts", reference="ABC-1001")

    def test_range_counts_and_evidence(self):
        r = pbc.report(start=self.prev)
        self.assertEqual(r["days"], 2)
        self.assertEqual({k: v["value"] for k, v in r["totals"].items()},
                         dict(commits=5, prs_raised=3, prs_merged=1, tickets_completed=1))
        self.assertEqual(r["totals"]["tickets_completed"]["complete_days"], 1)
        self.assertEqual(sum(m["totals"]["commits"]["value"] for m in r["months"]), 5)
        groups = {g["key"]: g for g in r["groups"]}
        commits = groups["ABC-1001"]["commits"]
        self.assertEqual((len(commits), sum(c["shared"] for c in commits)), (3, 1))
        self.assertEqual(groups["ABC-1002"]["commits"][0]["role"], "coauthor")
        self.assertNotIn("050505050", r["appendix"])
        self.assertNotIn("010101010", r["summary"])
        self.assertIn("010101010", r["appendix"])
        for private in (fx.EMAIL, fx.JIRA_ID, fx.GH_ID, fx.REPO, "Paired with QA", "Clock skew"):
            self.assertNotIn(private, self.blob(r))

    def test_a_pr_can_be_opened_and_merged_in_different_periods(self):
        for start, end, raised, merged in ((self.prev, self.today, self.prev, self.today),
                                          (self.prev, self.prev, self.prev, None),
                                          (self.today, self.today, None, self.today)):
            rows = [p for g in pbc.report(start=start, end=end)["groups"] for p in g["prs"] if p["number"] == 12]
            self.assertEqual([(p["raised"], p["merged"]) for p in rows], [(raised, merged)])

    def test_excludes_other_and_unconfirmed_authors_and_ambiguous_links(self):
        path = common.hp("data", "activity", "service-api.json")
        ledger = common.read_json(path)
        prs = ledger["prs"]["items"]
        prs["12"]["by"][2] = "other"
        del prs["14"]["by"]
        prs["15"].update(title="ABC-1001 and ABC-1003", url="https://acme.test/pr?private=1")
        common.write_json(path, ledger)
        r = pbc.report(start=self.prev)
        self.assertEqual(r["totals"]["prs_raised"]["status"], "partial")
        self.assertEqual([(g["key"], p["number"], p["url"]) for g in r["groups"] for p in g["prs"]],
                         [("", 15, "")])

    def test_reopened_ticket_counts_once_across_days(self):
        def path(date):
            return common.hp("data", "jira", "_evening", date + ".json")
        evening = common.read_json(path(self.today))
        evening["day"] = self.prev
        event = evening["facts"]["status_changes"][0]
        event["time"] = self.prev + event["time"][10:]
        common.write_json(path(self.prev), evening)
        r = pbc.report(start=self.prev)
        self.assertEqual(r["totals"]["tickets_completed"]["value"], 1)
        self.assertEqual(r["groups"][0]["completed"], [self.today, self.prev])

    def test_ranges_and_missing_coverage(self):
        self.assertEqual(pbc._range("2024-12-31", None, None, "year"), ("2024-01-01", "2024-12-31"))
        self.assertEqual(pbc._range("2024-12-31", None, None, "quarter")[0], "2024-10-01")
        for start, end in (("2023-12-31", "2024-12-31"), ("2024-02-30", None), ("2024-07-01", "2024-06-30"),
                           ("today", None), (None, "2025-01-01")):
            with self.assertRaises(ValueError):
                pbc._range("2024-12-31", start, end, "year")
        r = pbc.report(start="2000-01-01", end="2000-01-02")
        self.assertIsNone(r["totals"]["commits"]["value"])
        self.assertIn("Authored commits: unknown", r["summary"])
        self.assertFalse(r["groups"])

    def test_local_notes_filter_redact_and_detect_stale_edits(self):
        pbc.change(dict(self.note, work="Paired with " + fx.EMAIL), self.cfg)
        r = pbc.report(start=self.prev)
        self.assertIn("self-reported", r["summary"])
        self.assertNotIn(fx.EMAIL, self.blob(r))
        self.assertNotIn(fx.EMAIL, self.blob(common.read_json(pbc._path(self.today[:7]))))
        self.assertFalse(pbc.report(start=self.prev, end=self.prev)["notes"])
        old = r["notes"][0]
        pbc.change(dict(old, op="edit", impact="Caught one duplicate"), self.cfg)
        for op in ("edit", "remove"):
            with self.assertRaises(pbc.Conflict):
                pbc.change(dict(old, op=op), self.cfg)
        new = pbc.report()["notes"][0]
        self.assertEqual(new["impact"], "Caught one duplicate")
        pbc.change(dict(new, op="remove"), self.cfg)
        self.assertFalse(pbc.report()["notes"])

    def test_rejects_bad_input_and_preserves_damaged_files(self):
        for patch in (dict(work=" "), dict(impact="x" * 501), dict(date="../2020"), dict(area="Other"),
                      dict(date="9999-01-01"), dict(op="remove", id="../oops")):
            with self.assertRaises(ValueError):
                pbc.change(dict(self.note, **patch), self.cfg)
        path = pbc._path(self.today[:7])
        for content in ('{"v":1,"items":{"broken":{}}}', "{"):
            common.write_text(path, content)
            with self.assertRaises(ValueError):
                pbc.change(self.note, self.cfg)
            self.assertEqual(common.read_text(path), content)

    def test_same_review_across_dashboard_cli_and_mcp(self):
        pbc.change(self.note, self.cfg)
        r = api.progress("pbc", self.today, start=self.prev)
        expected = r["summary"] + r["appendix"]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli.main(["progress", "pbc", "--from", self.prev, "--to", self.today, "--evidence"])
        self.assertEqual(buf.getvalue().strip(), expected.strip())
        args = {"period": "pbc", "from": self.prev, "date": self.today, "include_ids": True}
        self.assertEqual(mcpserver.tool_get_progress(args, self.cfg), expected)
