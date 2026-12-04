"""The personal map only joins visible completions and attributes each connection to its source."""
import json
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

    def test_links_isolates_repeated_completions_and_profile_change(self):
        self.seed()
        path = store.ticket_path("ABC-1004")
        tk = common.read_json(path)
        tk["ownership"]["state"] = "other"
        tk["ownership"]["history"][0]["state"] = "other"
        common.write_json(path, tk)
        result = self.read()
        self.assertEqual([n["key"] for n in result["nodes"]], ["ABC-1001", "ABC-1002", "ABC-1003"])
        self.assertEqual(result["edges"], [{"a": "ABC-1001", "b": "ABC-1002", "reasons": [
            {"kind": "Jira link", "text": "ABC-1001 blocks ABC-1002"},
            {"kind": "Shared endpoint", "text": "shop GET /cart"},
            {"kind": "Shared table", "text": "warehouse / shop.cart"}]}])
        self.assertNotIn("private old note", json.dumps(result))
        self.cfg = self.config(profile={"accounts": []})
        self.assertEqual(self.read(), {"nodes": [], "edges": [], "account": False})

    def test_common_signals_do_not_generate_cliques(self):
        self.seed(10)
        self.assertEqual(len(self.read()["edges"]), 1)
