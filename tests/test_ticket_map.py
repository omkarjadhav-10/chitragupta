"""The personal map shows every visible worklog ticket and attributes each connection to its source."""
import json
import unittest
from unittest import mock

from chitragupta import common, store
from chitragupta.dashboard.ticketmap import ticket_map
from tests.test_progress import Case, JIRA, NOW


class TicketMap(Case):
    def seed(self, count=4):
        changes = []
        for i in range(1, count + 1):
            key = "ABC-%d" % (1000 + i)
            common.write_json(store.ticket_path(key), {
                "id": key, "title_source": "jira", "title": "Checkout case %d" % i,
                "ownership": {"state": "you", "account": JIRA["id"],
                              "history": [{"at": "2026-03-01T09:00:00Z", "state": "you", "account": JIRA["id"]}]},
                "items": {"one": {"kind": "fix", "title": "Restored the saved cart"},
                          "old": {"kind": "root_cause", "title": "private old note", "archived": True}},
                "tables": {"cart": {"name": "shop.cart", "db": "warehouse", "review": i == 3}},
                "apis": {"a": {"method": "GET", "path": "/cart", "host": "shop", "archived": i == 3}},
            })
            changes.append({"ticket": key, "time": "2026-03-10T10:00:00Z", "to": "Done"})
        for key, side, other in [("ABC-1001", "outward", "ABC-1002"), ("ABC-1002", "inward", "ABC-1001")]:
            issue = {"issuelinks": [{"type": {"inward": "is blocked by", "outward": "blocks"}, side + "Issue": {"key": other}}]}
            common.write_json(common.hp("data", "jira", key + ".json"), {"raw": {"fields": issue} if side == "inward" else issue})
        common.write_json(common.hp("data", "jira", "_evening", "2026-03-10.json"),
                          {"changelogs": [], "facts": {"status_history": changes + changes}})
        return changes

    def read(self):
        with mock.patch.object(common, "now", return_value=NOW):
            return ticket_map(self.cfg)

    def test_history_counts_distinct_days_and_attributed_completions_without_edges(self):
        from chitragupta.dashboard import ticketmap
        self.seed()
        for key in ("ABC-1001", "ABC-1002"):
            path = store.ticket_path(key)
            tk = common.read_json(path)
            tk["timeline"] = {"2026-03-09": {"minutes": 25}, "2026-03-10": {"minutes": 0}}
            common.write_json(path, tk)
        with mock.patch.object(common, "now", return_value=NOW), \
                mock.patch.object(ticketmap, "_signals", side_effect=AssertionError):
            summary = ticketmap.history(self.cfg)
            self.assertEqual((summary["days"], summary["minutes"], summary["first"]), (1, 50, "2026-03-09"))
            self.assertEqual(summary["months"], {"2026-03": 4})
            self.assertEqual(len(summary["recent"]), 3)
            self.assertNotIn("private old note", json.dumps(summary))
            unconfirmed = ticketmap.history(self.config(profile={"accounts": []}))
            self.assertEqual(unconfirmed["completed"], 0)
            self.assertEqual(unconfirmed["recent"], [])

    def test_links_isolates_repeated_completions_and_profile_change(self):
        self.seed()
        path = store.ticket_path("ABC-1004")
        tk = common.read_json(path)
        tk["ownership"]["state"] = "other"
        tk["ownership"]["history"][0]["state"] = "other"
        common.write_json(path, tk)
        result = self.read()
        got = {n["key"]: (n["stage"], n["day"], n["basis"]) for n in result["nodes"]}
        self.assertEqual(got, {"ABC-1001": ("done", "2026-03-10", "assigned at Done"),
                               "ABC-1002": ("done", "2026-03-10", "assigned at Done"),
                               "ABC-1003": ("done", "2026-03-10", "assigned at Done"),
                               "ABC-1004": ("done", "2026-03-10", "in your worklog")})  # someone else's, in your worklog
        shared = [{"kind": "Shared endpoint", "text": "shop GET /cart"},
                  {"kind": "Shared table", "text": "warehouse / shop.cart"}]
        self.assertEqual(result["edges"], [
            {"a": "ABC-1001", "b": "ABC-1002", "reasons": [{"kind": "Jira link", "text": "ABC-1001 blocks ABC-1002"}]
             + shared},
            {"a": "ABC-1001", "b": "ABC-1004", "reasons": shared},
            {"a": "ABC-1002", "b": "ABC-1004", "reasons": shared}])
        self.assertNotIn("private old note", json.dumps(result))
        self.assertEqual(result["counts"]["stages"]["done"], 4)
        self.assertNotIn("hint", result)
        self.cfg = self.config(profile={"accounts": []})  # no confirmed account: still shown, without ownership labels
        result = self.read()
        self.assertFalse(result["account"])
        self.assertEqual({n["basis"] for n in result["nodes"]}, {"in your worklog"})
        self.assertEqual(len(result["nodes"]), 4)
        self.assertIn("Confirm your Jira account", result["hint"])
        self.assertNotIn("empty", result)

    def test_eight_distinct_tickets_keep_pairwise_links(self):
        self.seed(9)  # The third ticket has only archived or unreviewed evidence.
        path = store.ticket_path("ABC-1001")
        tk = common.read_json(path)
        tk["apis"]["again"] = {"method": "get", "path": "/cart", "host_or_service": "SHOP"}
        tk["tables"]["again"] = {"db": "Warehouse", "name": "SHOP.CART"}
        common.write_json(path, tk)
        result = self.read()
        self.assertEqual(result["groups"], [])
        self.assertEqual(len(result["edges"]), 28)
        for edge in result["edges"]:
            self.assertEqual([r["kind"] for r in edge["reasons"] if r["kind"] != "Jira link"],
                             ["Shared endpoint", "Shared table"])

    def test_common_signals_group_without_cliques_or_inflating_counts(self):
        self.seed(10)
        result = self.read()
        keys = ["ABC-%d" % i for i in range(1001, 1011) if i != 1003]
        self.assertEqual([(g["kind"], g["text"], g["tickets"]) for g in result["groups"]], [
            ("Shared endpoint", "shop GET /cart", keys),
            ("Shared table", "warehouse / shop.cart", keys)])
        self.assertEqual(result["edges"], [{"a": "ABC-1001", "b": "ABC-1002", "reasons": [
            {"kind": "Jira link", "text": "ABC-1001 blocks ABC-1002"}]}])
        self.assertEqual(result["counts"]["total"], 10)
        self.assertEqual(len(result["nodes"]), 10)
        # A changing membership must not change a bookmarked resource's identity.
        self.seed(11)
        ids = [g["key"] for g in result["groups"]]
        self.assertEqual(len(set(ids)), 2)
        self.assertEqual([g["key"] for g in self.read()["groups"]], ids)

    def test_each_resource_has_its_own_threshold(self):
        self.seed(10)
        path = store.ticket_path("ABC-1010")
        tk = common.read_json(path)
        tk["tables"]["cart"]["relevance"] = "noise"
        tk["apis"]["a"]["relevance"] = "supporting"
        common.write_json(path, tk)
        result = self.read()
        self.assertEqual([g["text"] for g in result["groups"]], ["shop GET /cart"])
        self.assertEqual(len(result["edges"]), 28)
        self.assertEqual({r["kind"] for e in result["edges"] for r in e["reasons"]}, {"Shared table", "Jira link"})

    def test_profile_scope_applies_before_grouping(self):
        self.seed(11)
        from chitragupta.dashboard import api
        scope = api.scope_index(self.cfg, api._ticket_records()).copy()
        scope["ABC-1011"] = {"visible": False}
        scope["ABC-1010"] = {"visible": True, "basis": "context"}
        with mock.patch.object(api, "scope_index", return_value=scope):
            result = self.read()
        self.assertEqual(result["groups"], [])
        self.assertEqual(len(result["edges"]), 28)
        self.assertNotIn("ABC-1010", json.dumps(result))
        self.assertNotIn("ABC-1011", json.dumps(result))


class Stages(unittest.TestCase):
    """stage_of: one small, conservative mapping from a Jira status name (generic workflow words) to the map's stage."""

    DONE = {"done", "closed", "resolved"}

    def test_table(self):
        from chitragupta.dashboard.ticketmap import stage_of
        table = [
            ("", "", "unknown"), ("  ", "Done", "unknown"),
            ("Done", "", "done"), ("CLOSED", "", "done"), ("Resolved", "Done", "done"),
            ("Added to release branch", "Done", "in_release"),  # filed under Jira's done category: the name decides
            ("Ready for UAT", "Done", "in_release"), ("In UAT", "", "in_release"), ("QA Completed", "Done", "in_release"),
            ("Ready for QA", "", "in_release"), ("In Testing", "", "in_release"), ("Code Review", "", "in_release"),
            ("Deployed to staging", "", "in_release"), ("Development Complete", "In Progress", "in_release"),
            ("Merged", "", "in_release"),
            ("Ready for Development", "To Do", "not_started"), ("Selected for Development", "", "not_started"),
            ("In Development", "In Progress", "in_progress"), ("In Progress", "", "in_progress"),
            ("In Scoping", "To Do", "in_progress"), ("Refined", "To Do", "in_progress"), ("On Hold", "", "in_progress"),
            ("Blocked", "", "in_progress"),
            ("To Do", "To Do", "not_started"), ("Draft", "", "not_started"), ("Backlog", "", "not_started"),
            ("Open", "", "not_started"), ("New", "", "not_started"),
            ("Shipped", "Done", "done"),  # an unknown name: Jira's category decides
            ("Parked", "To Do", "not_started"), ("Waiting", "In Progress", "in_progress"),
            ("Something else", "", "in_progress"),  # unknown and uncategorised: in progress
            ("Reopened", "", "in_progress"), ("Renewal", "", "in_progress"),
        ]
        for status, category, stage in table:
            with self.subTest(status=status, category=category):
                self.assertEqual(stage_of(status, self.DONE, category), stage)
        self.assertEqual(stage_of("Added to release branch", {"added to release branch"}), "done")  # config wins


class AllTickets(Case):
    """Every visible worklog ticket is a node, whatever its Jira status; outside tickets never are."""

    def ticket(self, key, **extra):
        rec = {"id": key, "title_source": "jira", "title": key + " case", "first": "2026-02-10", "last": "2026-02-12",
               "items": {"i1": {"kind": "note", "title": "looked at it", "date": "2026-02-11"}}}
        rec.update(extra)
        common.write_json(store.ticket_path(key), rec)

    def card(self, key, status, category=None, assignee=None, history=None, status_history=None, fetched=None):
        from chitragupta import mcpjobs
        st = {"name": status}
        if category:
            st["category"] = category
        issue = {"key": key, "status": st}
        if assignee:
            issue["assignee"] = {"account_id": assignee}
        rec = {"raw": json.dumps({"result": json.dumps(issue)}), "card": {"found": True, "status": status},
               "fetched_at": fetched or "2026-03-08T12:00:00Z", "fields": mcpjobs.card_fields(self.cfg)}
        if history is not None or status_history is not None:
            rec["completion"] = {"status": status, "assignee": issue.get("assignee"), "resolutiondate": None,
                                 "statuscategorychangedate": None, "fetched_at": "2026-03-09T12:00:00+00:00",
                                 "fields": mcpjobs.COMPLETION_FIELDS, "assignee_history": history or [],
                                 "status_history": status_history or []}
        common.write_json(common.hp("data", "jira", key + ".json"), rec)

    def read(self):
        with mock.patch.object(common, "now", return_value=NOW):
            return ticket_map(self.cfg)

    def test_map_sizes_use_all_recorded_session_days(self):
        self.ticket("ABC-1101", timeline={"2026-03-04": {"minutes": 45}, "2026-03-09": {"minutes": "70"},
                                         "2026-03-10": {"minutes": -4}, "2026-03-11": {"minutes": "bad"}})
        self.card("ABC-1101", "Done")
        self.ticket("ABC-1102")
        self.assertEqual({n["key"]: n["minutes"] for n in self.read()["nodes"]},
                         {"ABC-1101": 115, "ABC-1102": 0})

    def test_every_stage_its_day_and_basis(self):
        # in release, entered on the 6th (the completions job's changelog), assigned to you now
        self.ticket("ABC-1101")
        self.card("ABC-1101", "Added to release branch", "Done", assignee=JIRA["id"],
                  status_history=[{"at": "2026-03-02T09:00:00+00:00", "to": "In Development"},
                                  {"at": "2026-03-06T09:00:00+00:00", "to": "Added to release branch"}])
        # ready for UAT, entered on the 7th per the evening history; was assigned to you before
        self.ticket("ABC-1102", ownership={"state": "other", "account": JIRA["id"], "history": [
            {"at": "2026-03-02T09:00:00Z", "state": "you", "account": JIRA["id"]},
            {"at": "2026-03-07T09:00:00Z", "state": "other", "account": JIRA["id"]}]})
        self.card("ABC-1102", "Ready for UAT", assignee="acct-qa")
        common.write_json(common.hp("data", "jira", "_evening", "2026-03-07.json"), {"changelogs": [], "facts": {
            "status_history": [{"ticket": "ABC-1102", "time": "2026-03-07T10:00:00Z", "to": "Ready for UAT"}]}})
        # in development, history stale (its newest move is into another status): its last worked day
        self.ticket("ABC-1103", timeline={"2026-03-04": {"minutes": 50}})
        self.card("ABC-1103", "In Development", "In Progress", assignee="acct-qa",
                  status_history=[{"at": "2026-03-02T09:00:00+00:00", "to": "Draft"}])
        # not started; never assigned, no work of yours beyond a note: in your worklog
        self.ticket("ABC-1104")
        self.card("ABC-1104", "To Do", "To Do", assignee="acct-qa")
        # no Jira card at all: unknown, placed on its last worked day
        self.ticket("ABC-1105")
        # nothing of yours on it: outside, never on the map
        common.write_json(store.ticket_path("ABC-1106"), {"id": "ABC-1106"})
        self.card("ABC-1106", "In Development")
        got = self.read()
        nodes = {n["key"]: (n["status"], n["stage"], n["day"], n["day_kind"], n["source"], n["basis"])
                 for n in got["nodes"]}
        self.assertEqual(nodes, {
            "ABC-1101": ("Added to release branch", "in_release", "2026-03-06", "reached status", "Jira card",
                         "assigned now"),
            "ABC-1102": ("Ready for UAT", "in_release", "2026-03-07", "reached status", "evening history",
                         "was assigned"),
            "ABC-1103": ("In Development", "in_progress", "2026-03-04", "last worked", "worklog", "your work"),
            "ABC-1104": ("To Do", "not_started", "2026-02-12", "last worked", "worklog", "in your worklog"),
            "ABC-1105": ("", "unknown", "2026-02-12", "last worked", "worklog", "in your worklog")})
        self.assertEqual({n["key"]: n["evidence"] for n in got["nodes"]}["ABC-1103"], ["50 min in your sessions"])
        c = got["counts"]
        self.assertEqual(c["total"], 5)
        self.assertEqual(c["stages"], {"done": 0, "in_release": 2, "in_progress": 1, "not_started": 1, "unknown": 1})
        self.assertEqual(c["day_kinds"], {"completed": 0, "reached status": 2, "last worked": 3})
        self.assertEqual(c["basis"]["in your worklog"], 2)
        self.assertNotIn("empty", got)

    def test_a_newer_evening_move_overrides_an_older_card_and_edges_join_any_stage(self):
        self.ticket("ABC-1111", tables={"t": {"name": "shop.orders", "db": "warehouse"}})
        self.card("ABC-1111", "In Development", fetched="2026-03-05T12:00:00Z")
        common.write_json(common.hp("data", "jira", "_evening", "2026-03-09.json"), {"changelogs": [], "facts": {
            "status_history": [{"ticket": "ABC-1111", "time": "2026-03-09T10:00:00Z", "to": "Done"}]}})
        self.ticket("ABC-1112", tables={"t": {"name": "shop.orders", "db": "warehouse"}})  # no card: unknown
        got = self.read()
        nodes = {n["key"]: (n["stage"], n["day"], n["day_kind"]) for n in got["nodes"]}
        self.assertEqual(nodes, {"ABC-1111": ("done", "2026-03-09", "completed"),
                                 "ABC-1112": ("unknown", "2026-02-12", "last worked")})
        self.assertEqual(got["edges"], [{"a": "ABC-1111", "b": "ABC-1112", "reasons": [
            {"kind": "Shared table", "text": "warehouse / shop.orders"}]}])
