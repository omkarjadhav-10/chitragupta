"""Engineering patterns from isolated, synthetic ticket records."""
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import json
import os
from pathlib import Path
import unittest
from unittest import mock

from tests import support
from chitragupta import common, profile, store
from chitragupta.dashboard import api, insights

DAY = "2026-10-16"
OLD = "2026-10-09"
A, B, C = "ABC-1001", "ABC-1002", "ABC-1003"


def item(title, kind="error", day=DAY, **fields):
    return dict(title=title, kind=kind, date=day, **fields)


def change(path, repo="shop", day=DAY, **fields):
    return dict(path=path, repo=repo, last=day, changed=True, **fields)


def query(text, day=DAY, **fields):
    return dict(text=text, date=day, sent=True, **fields)


class InsightsTest(support.Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        support.write_config(self.home, {"day_starts_at": "04:00", "ticket_prefixes": ["ABC"]})
        self.cfg = common.load_config()
        fixed = dt.datetime.fromisoformat("2026-10-17T02:00:00").astimezone()
        clock = mock.patch.object(common, "now", return_value=fixed)
        clock.start()
        self.addCleanup(clock.stop)

    def save(self, key, **fields):
        tk = store.new_ticket(key)
        tk.update(fields)
        common.write_json(store.ticket_path(key), tk)

    def report(self, days="30"):
        return insights.report(self.cfg, days)

    def test_distinct_tickets_current_evidence_and_workday_cutoff(self):
        self.save(A, items={"a": item("TimeoutError: payment retry 81", day="2026-10-10"),
                            "b": item("ABC-1001 PAYMENT RETRY TimeoutError at line 94", day=OLD)})
        self.assertEqual(self.report()["bugs"]["rows"], [])
        self.save(B, items={"c": item("TimeoutError payment retry 122")})
        self.save(C, items={"c": item("TimeoutError payment retry", day=OLD),
                            "d": item("TimeoutError payment retry", day="2026-10-17")})
        report = self.report("7")
        self.assertEqual((report["from"], report["to"]), ("2026-10-10", DAY))
        row, = report["bugs"]["rows"]
        self.assertEqual((row["count"], row["first"], row["last"]), (2, "2026-10-10", DAY))
        self.assertEqual([r["key"] for r in row["evidence"]], [B, A])
        self.assertEqual(self.report()["bugs"]["rows"][0]["count"], 3)
        with self.assertRaises(ValueError):
            self.report("0")

    def test_retired_noise_and_weak_matches_never_count(self):
        for key in (A, B):
            items = {str(i): item("Prepaid order mismatch", **flags) for i, flags in enumerate([
                {"status": "superseded"}, {"status": "done"}, {"superseded_by": "new"}, {"review": {"why": "wrong"}},
                {"variant_of": "other"}, {"archived": True}, {"relevance": "noise"}])}
            items.update({"weak": item("TypeError"), "code": item("HTTP 500"),
                          "opposite": item("Refund present" if key == A else "Refund not present", "finding"),
                          "change": item("Fix missing order timestamp", "fix"),
                          "todo": item("Trace invoice generation", "todo"),
                          "different": item("KeyError: shipping address" if key == A else "ValueError: shipping address")})
            self.save(key, items=items)
        report = self.report()
        self.assertEqual(report["bugs"]["rows"], [])
        self.assertEqual(report["investigations"]["rows"], [])

    def test_file_and_folder_scope_and_normalization(self):
        self.save(A, files={"a": change(r"C:\src\shop\api\orders.py", repo_root=r"C:\src\shop"),
                            "b": change("api/prices.py"), "c": change("api/unrelated.py", verified=False),
                            "d": change("api/other.py", archived=True), "e": change("/private/tmp/shadow.py"),
                            "f": change("api/cross.py", repo="other")})
        self.save(B, repos=["/local/shop"], files={"a": {"changed": True, "path": "./api/orders.py:55", "last": DAY},
                                                   "b": {"path": "api/prices.py", "claimed_changed": True},
                                                   "c": change("api/unrelated.py"), "d": change("api/other.py"),
                                                   "e": change("/private/tmp/shadow.py"), "f": change("api/cross.py")})
        self.save(C, repos=["other", "shop"], files={"api/orders.py": {"changed": True, "last": DAY}})
        report = self.report()
        self.assertEqual([(r["label"], r["count"]) for r in report["files"]["rows"]], [("shop/api/orders.py", 2)])
        self.assertEqual([(r["label"], r["count"]) for r in report["folders"]["rows"]], [("shop/api/", 2)])
        self.assertNotIn("private", json.dumps(report))

    def test_investigations_group_query_shapes_and_keep_results_private(self):
        for key in (A, B):
            text = ("select status from shop.orders where ref='private-value'" if key == A
                    else "SELECT status FROM shop.orders WHERE ref = 'another-value';")
            self.save(key, items={"q": item("Where is the invoice balance computed?", "question"),
                                  "f": item("Tracing invoice delivery", "finding")},
                      queries={"q": query(text, OLD, days=[OLD, DAY, "2026-11-01"], tables=["shop.orders"],
                                          revealed="private-result"),
                               "dup": query(text, OLD), "other": query("SELECT totals FROM shop.orders", review=True),
                               "none": {"text": "SELECT * FROM shop.legacy", "date": DAY},
                               "unsent": {"text": "SELECT * FROM shop.items", "date": DAY, "sent": False},
                               "diff": query("SELECT " + ("name" if key == A else "email") + " FROM shop.orders")})
        report = self.report("7")
        matches = report["investigations"]["rows"]
        self.assertEqual({r["label"] for r in matches}, {"Query on shop.orders", "Where is the invoice balance computed?",
                                                       "Tracing invoice delivery"})
        self.assertTrue(all(r["count"] == 2 for r in matches))
        for bad in ("private-value", "another-value", "private-result", "select ", "shop.legacy", "shop.items"):
            self.assertNotIn(bad, json.dumps(report).lower())

    def test_profile_change_and_context_parents(self):
        fields = dict(first=DAY, title="Order state lost on retry", jira={"type": "Bug"})
        self.save(A, **fields)
        self.save(B, **fields)
        self.save(C, title="Order state lost on retry", jira={"type": "Bug"}, first=DAY,
                  commits={"a": {"ae": "someone@acme.test"}})
        self.assertEqual(self.report()["bugs"]["rows"][0]["count"], 2)
        active = dict(self.cfg, profile={"include_tickets": {C: "paired on the fix"}})
        with mock.patch.object(common, "load_config", return_value=active):
            self.assertEqual(insights.report(active)["bugs"]["rows"][0]["count"], 3)
            with self.assertRaises(PermissionError):
                self.report()
        self.assertNotIn(C, json.dumps(self.report()))
        with mock.patch.object(profile.Policy, "ticket_scope", return_value={"visible": False}):
            self.save(A, **fields, last=DAY)
            self.assertFalse(self.report()["bugs"]["rows"])

    def test_cache_notices_edits_damage_repair_removal_and_oversized_record(self):
        for key in (A, B):
            self.save(key, items={"a": item("Order payment timeout")})
        with mock.patch.object(api, "_ticket_records", side_effect=AssertionError("loaded full history")):
            first = self.report()
            with mock.patch.object(insights, "_read", side_effect=AssertionError("read an unchanged file")):
                self.assertEqual(first, self.report())
        path = Path(store.ticket_path(B))
        for content in (b"{", b'{"id":"ABC-8888"}', b" " * (insights.MAX_RECORD + 1)):
            path.write_bytes(content)
            report = self.report()
            self.assertTrue(report["partial"])
            self.assertEqual(report["bugs"]["rows"], [])
            self.save(B, items={"a": item("Order payment timeout")})
            self.assertEqual(self.report(), first)
        self.save(B, items={"a": item("Order payment timeout", archived=True)})
        self.assertFalse(self.report()["bugs"]["rows"])
        self.save(B, items={"a": item("Order payment timeout")})
        self.assertEqual(self.report(), first)
        path.unlink()
        self.assertFalse(self.report()["bugs"]["rows"])
        self.assertFalse(self.report()["partial"])

    def test_ranked_results_bounded_deterministic_and_redacted(self):
        for i in range(8):
            items = {letter: item("Missing receipt field_" + letter, day=OLD) for letter in "abcdefghijkl"[:i + 5]}
            items["top"] = item("TimeoutError invoice lookup password=hide-THIS-value https://private.acme.test/users")
            self.save("ABC-%d" % (1001 + i), items=items)
        with ThreadPoolExecutor(max_workers=4) as pool:
            reports = list(pool.map(self.report, ["all"] * 8))
        self.assertTrue(all(r == reports[0] for r in reports))
        rows = reports[0]["bugs"]
        self.assertTrue(rows["more"])
        self.assertEqual(len(rows["rows"]), insights.LIMIT)
        top = rows["rows"][0]
        self.assertEqual((top["count"], top["last"], len(top["evidence"])), (8, DAY, insights.EXAMPLES))
        self.assertEqual([r["key"] for r in top["evidence"]], ["ABC-1008", "ABC-1007", "ABC-1006", "ABC-1005"])
        for bad in ("hide-THIS-value", "private.acme.test", "https://", "ABC-1001"):
            self.assertNotIn(bad, json.dumps(top))

    def test_only_changed_records_and_top_examples_are_reread(self):
        for i in range(40):
            self.save("ABC-%d" % (1001 + i), items={"e": item("Refund total mismatch")})
        report = self.report()
        self.assertEqual(report["bugs"]["rows"][0]["count"], 40)
        index = insights._index
        self.assertNotIn("Refund", " ".join(index.db.iterdump()))
        self.save(A, items={"e": item("Corrected total", archived=True)})
        with mock.patch.object(insights, "_read", wraps=insights._read) as reads:
            report = self.report()
            self.assertEqual(report["bugs"]["rows"][0]["count"], 39)
            self.assertEqual(reads.call_count, 1 + insights.EXAMPLES)
            self.assertIn(A, {call.args[1] for call in reads.call_args_list})
        plan = index.db.execute("EXPLAIN QUERY PLAN SELECT ticket, day FROM facts "
                                "WHERE kind = ? AND sig = ? AND day >= ? ORDER BY day DESC, ticket DESC LIMIT ?",
                                (0, b"example", 1, 4))
        self.assertNotIn("TEMP B-TREE", " ".join(row[3] for row in plan))

    def test_symlinked_ticket_ignored(self):
        self.save(A, items={"a": item("Order payment timeout")})
        target = Path(self.home) / "outside.json"
        target.write_text(json.dumps({"items": {"a": item("Order payment timeout")}}), encoding="utf-8")
        try:
            os.symlink(target, store.ticket_path(B))
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        report = self.report()
        self.assertTrue(report["partial"])
        self.assertFalse(report["bugs"]["rows"])
