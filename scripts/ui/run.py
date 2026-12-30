"""Dashboard UI checks in a real browser, on a synthetic data home (never a real one).

    python scripts/ui/run.py [--shots DIR] [--db-only | --no-db]

Builds the synthetic home the unit tests use (tests/test_dashboard.py + tests/test_dashboard_v2.py fixtures, plus the
release records of tests/test_dashboard_releases.py and the profile and progress records of
tests/test_dashboard_progress.py) in a temp folder, serves the dashboard from this checkout on a
free port, and runs scripts/ui/check.js: every page in light and dark (axe, console errors, requests leaving
127.0.0.1, first-view time), 1440/1280/900 px layouts, the command palette, shortcuts, tabs and a keyboard-only walk.
The Evidence Graph scenario (scripts/ui/graphhome.py) builds the graph of the synthetic tickets and check.js walks the
graph page (390 and 900 px, light and dark, keyboard, every state).
The database scenario (scripts/ui/dbhome.py, from tests/dbfixture.py) is merged into the same home and
scripts/ui/dbcheck.js runs the eight database walkthroughs at 390/768/900/1280/1440 px in light and dark plus a
keyboard pass; its trace runs through the fake database MCP in this process (mcpjobs.run is a tripwire). --db-only
runs only those; --no-db leaves the scenario out.
Needs Node and, once, `npm ci` in scripts/ui (playwright-core, which drives the installed Chrome or Edge; nothing is
downloaded at run time). axe-core is vendored in vendor/.
Dev only: nothing here ships in the runtime.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HERE = os.path.dirname(os.path.abspath(__file__))


def insights_fixture(days):
    """Existing synthetic tickets with shared symptoms, files and query shapes."""
    import datetime as dt
    from chitragupta import common, store
    earlier = (dt.date.fromisoformat(days["day"]) - dt.timedelta(days=12)).isoformat()
    for i, day in enumerate((days["day"], days["yday"], earlier), 2):
        path = store.ticket_path("ABC-100%d" % i)
        tk = common.read_json(path)
        items = tk.setdefault("items", {})
        retry = common.stable_id(tk["id"], "error", "TimeoutError on payment retry")
        items[retry] = {"id": retry, "kind": "error", "title": "TimeoutError on payment retry", "date": day}
        if i == 4:
            items["double"] = {"id": "double", "kind": "root_cause", "title": "Discount applied twice", "date": day}
        if i != 2:
            items["balance"] = {"id": "balance", "kind": "question", "title": "Where is the refund balance calculated?", "date": day}
        files = tk.setdefault("files", {})
        for file in (["src/PaymentClient.java", "src/OrderService.java"] if i == 2 else ["src/PaymentClient.java"]):
            files[file] = {"repo": "shop-api", "path": file, "changed": True, "verified": True, "last": day}
        text = "SELECT state FROM shop.payments WHERE order_id = %d" % i
        qid = store.query_id(tk["id"], text)
        tk.setdefault("queries", {})[qid] = {"id": qid, "sent": True, "date": day, "kind": "read", "text": text,
                                          "tables": ["shop.payments"], "purpose": "Check payment state after a retry"}
        common.write_json(path, tk)


def budget_fixture(days, clock):
    from chitragupta import common, contextbudget, modelbudget
    health = common.read_json(common.wl("health.json"))
    for index, (when, op, first, second) in enumerate([
        ("yday", "extract", 14300, 2100), ("yday", "consolidate", 4650, 812),
        ("yday", "ticket_recall", 586, 9520), ("yday", "search", 804, 4560),
        ("day", "session_start", 694, 9520), ("day", "extract", 10200, 1620),
        ("day", "jira-card", 3120, 410), ("day", "get_ticket", 426, 4740),
        ("day", "brief", 6820, 980), ("day", "get_graph", 264, None),
    ]):
        day = days[when]
        at = day + clock.replace(hour=9 + index // 4, minute=12 * (index % 4)).isoformat(timespec="seconds")[10:]
        common.append_line(contextbudget.path(day), json.dumps([at, op, first, second]))
        if op in contextbudget.MODEL:
            modelbudget.record(health, day, "mcp" if op in contextbudget.MCP_JOBS else op, first, second, 0.02)
    common.write_json(common.wl("health.json"), health)


def main(argv):
    shots = os.path.abspath(argv[argv.index("--shots") + 1]) if "--shots" in argv else ""
    home = tempfile.mkdtemp(prefix="cg-ui-home-")
    user = tempfile.mkdtemp(prefix="cg-ui-user-")
    for k in [k for k in os.environ if k.startswith(("CHITRAGUPTA_", "WORKLOG_"))]:
        del os.environ[k]
    os.environ.update(CHITRAGUPTA_HOME=home, CHITRAGUPTA_USER_DIR=user, CHITRAGUPTA_CLAUDE_DIR=os.path.join(user, "claude"),
                      CHITRAGUPTA_NO_TASK="1")
    sys.path.insert(0, ROOT)
    from tests.test_dashboard import build_home
    from tests.test_dashboard_v2 import add_v2_fixtures
    from tests.test_dashboard_releases import add_release_fixtures
    from tests.test_dashboard_progress import add_progress_fixtures
    from chitragupta.dashboard import server
    from chitragupta import common
    fixed = common.now().replace(hour=12, minute=0, second=0, microsecond=0)
    clock = mock.patch.object(common, "now", return_value=fixed)
    clock.start()
    days = build_home(home, fixed)
    add_v2_fixtures(home, days)
    add_release_fixtures(home, days)
    add_progress_fixtures(home, days)
    if os.environ.get("CG_UI_FOCUS") == "releases":
        from tests.test_personal_releases import snapshot
        snapshot(demo=True)
    budget_fixture(days, fixed)
    insights_fixture(days)
    sys.path.insert(0, HERE)
    import graphhome  # the Evidence Graph scenario: cached cards, then one graphstore.sync
    graph = graphhome.add(home)
    print("evidence graph built for %s" % ", ".join(graph["built"]))
    # the database scenario (scripts/ui/dbhome.py): the fake database MCP replaces mcpjobs.run in this process
    db = None
    env = dict(os.environ)
    env["CG_UI_GRAPH"] = "1"
    if "--no-db" not in argv:
        import dbhome
        db = dbhome.patch(dbhome.add(home))
        # The database fixture updates the synthetic profile after graphhome
        # built its index. Bring that derived index onto the final profile.
        from chitragupta import graphstore
        report = graphstore.sync(common.load_config(), keys=graph["built"], limit=100, budget_s=60.0)
        if report["errors"] or report["more"]:
            raise RuntimeError("synthetic Evidence Graph did not catch up after database fixtures: %s" % report)
        info = os.path.join(home, "ui-db-info.json")
        common.write_json(info, db["info"])
        env["CG_UI_DB"] = info
        if "--db-only" in argv:
            env["CG_UI_DB_ONLY"] = "1"
    srv, _t = server.start_in_thread(0)
    try:
        base = "http://127.0.0.1:%d/" % srv.port
        print("serving the synthetic home at %s" % base)
        cmd = ["node", os.path.join(HERE, "check.js"), base, days["day"]] + ([shots] if shots else [])
        return subprocess.call(cmd, cwd=HERE, env=env)
    finally:
        if db:
            dbhome.unpatch(db)
        srv.shutdown()
        srv.server_close()
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(user, ignore_errors=True)
        clock.stop()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
