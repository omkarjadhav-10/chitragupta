"""The paged Evidence Graph read path (A06): the same answers as the unpaged read, for a bounded amount of work, with
nothing hidden in a row, a count or a cursor. Synthetic data only; no timing is asserted (see test_graph_scale)."""
import copy
import json
import os
import random
import threading
import unittest
from contextlib import ExitStack
from unittest import mock

from chitragupta import (cli, common, extract, gitcmd, graphbuild as gb, graphmodel as gm, graphquery as gq,
                         graphstore as gs, graphviews as gv, hosts, profile, store)
from tests import graphfixture as fx
from tests.support import write_config
from tests.test_graph_store import EXPORT, FILTER, everything
from tests.test_graph_views import ViewBase

A, B = "ABC-1001", "ABC-1002"
ROWS = {"summary": "rows", "trace": "items", "changes": "items"}
LIVES = ("current", "current", "current", "historical", "superseded", "removed", "source_missing")
WIDE = "漢" * 280 + " wide "   # three bytes a character: a full page of these is far over the byte bound


class Paged(ViewBase):
    def unpaged(self):
        return mock.patch.dict(os.environ, {gv.READS_ENV: "full"})

    def same(self, **args):
        """One read through both paths: equal answers or equal refusals; → the answer (None: refused)."""
        def attempt():
            try:
                return self.read(**args)
            except ValueError as exc:
                return str(exc)
        paged = attempt()
        with self.unpaged():
            whole = attempt()
        self.assertEqual(paged, whole, args)
        return None if isinstance(paged, str) else paged

    def every_page(self, **args):
        """All pages of a view through both paths, each within the bounds; → the items, none missing, none twice."""
        rows, items, out = ROWS[args.get("view", "summary")], [], self.same(**args)
        if out is None:
            return None
        while True:
            self.assertLessEqual(gv.cv._size(out), gv.cv.MAX_BYTES)
            self.assertLessEqual(len(out[rows]), gv.PAGE_SIZE)
            self.assertEqual(out["offset"], len(items))
            items += out[rows]
            if not out["next_cursor"]:
                break
            self.assertTrue(out[rows], "a page with a cursor and no item never ends")
            out = self.same(**dict(args, cursor=out["next_cursor"]))
        self.assertEqual(len(items), out["total"])
        ids = [(i.get("id") or (i.get("node") or {}).get("id"), i.get("kind"), i.get("category"), i.get("seq"),
                i.get("workflow")) for i in items]
        self.assertEqual(len(set(ids)), len(ids))
        return items

    def commits(self, n, subject="ABC-1001 change %d", at=1000, repo="scratch"):
        """Add `n` captured commits (one changed file each) to the ticket record."""
        commits = dict(self.tk(A)["commits"])
        for i in range(at, at + n):
            c = fx.commit_rec(i, subject % i, repo=repo, files=["src/orders/m%d.py" % i])
            commits[c["sha"]] = c
        self.put(A, commits=commits)

    def publish(self, graph, coverage=None):
        """Publish hand-made rows as a build would: history first, then the index, from the current inputs."""
        con = gs.open_write()
        try:
            source = gs.source_row(con, A)
            gs.publish(con, A, graph, gs.load_history(A)[1], source["sig"], source["profile_generation"],
                       common.now_iso(), coverage=coverage or source["coverage"])
        finally:
            con.close()

    def tangle(self, seed, count=160):
        """The real ticket plus a random graph over it: every node and edge type, authorized, unknown and unauthorized
        workflows, places inside and outside the profile, cycles, second paths, fan-out, inferred and ambiguous links,
        wide labels. Published in steps, so the journal lists what each step added."""
        rnd = random.Random(seed)
        nodes, edges, statuses, _ = self.rows()
        outside = os.path.join(common.home(), "elsewhere").replace("\\", "/")
        wids = ["", "", self.rec["id"], self.other["id"], "w_" + "0" * 64]
        places = [("", ""), ("repo:a", gb._place(self.repo)), ("repo:b", gb._place(self.repo_b)), ("repo:x", outside),
                  ("repo:x", ""), ("repo:b", ""), ("repo:none", "")]
        kinds = [k for k in gm.NODE_TYPES if k not in ("ticket", "requirement", "requirement_revision")]
        for step in range(3):
            for i in range(count // 3):
                kind = rnd.choice(kinds)
                attrs = {"short": "s%d" % i, "sha": "%040x" % rnd.getrandbits(160), "status": rnd.choice(["passed", "failed"]),
                         "number": i, "state": rnd.choice(["open", "merged"]), "ref": "feature/x", "shared": rnd.random() < .2,
                         "identity_basis": rnd.choice(["repo.json", "folder-name", "ambiguous"]),
                         "applicability": rnd.choice(["current head", {"state": rnd.choice(
                             ["ambiguous", "different commit", "current"]), "text": "why"}])}
                if rnd.random() < .5:
                    attrs.pop("applicability")   # flat attributes: the reader need not decode them to find a weak identity
                repo, place = rnd.choice(places)
                nodes.append(gm.node(kind, ("tangle", seed, step, i), A, rnd.choice([WIDE, "x"]) + str(i), attrs,
                                     lifecycle=rnd.choice(LIVES), workflow=rnd.choice(wids), repo_id=repo, location=place,
                                     source_ref="ref:%d" % i, observed_at="2026-01-%02dT10:00:00+00:00" % (1 + i % 28)))
            have = {e["id"] for e in edges}
            ends = [n["id"] for n in nodes]
            revisions = [n["id"] for n in nodes if n["type"] == "requirement_revision"]
            by = {k: [n["id"] for n in nodes if n["type"] == k] for k in gm.NODE_TYPES}
            for i in range(count):
                kind = rnd.choice(gm.EDGE_TYPES)
                src = [r for r, links in gv.WALK.items() if kind in links and by[r]]
                src = rnd.choice(by[rnd.choice(src)]) if src and rnd.random() < .8 else rnd.choice(ends)
                if kind in gv.LINKS and rnd.random() < .4:
                    src = revisions[0]   # one requirement with a high fan-out
                basis = rnd.choice(gm.BASIS)
                attrs = {"applicability": rnd.choice(["historical", "current"]), "reason": "because %d" % (i % 3)}
                if rnd.random() < .2:
                    attrs["ambiguous"] = rnd.random() < .7
                edge = gm.edge(kind, src, rnd.choice(ends), A, basis, scope="%d.%d" % (step, i),
                               confidence=.5 if basis == "inferred" else None, attrs=attrs,
                               lifecycle=rnd.choice(LIVES), workflow=rnd.choice(wids))
                if edge["id"] not in have:
                    edges.append(edge)
            links = [e["id"] for e in edges if e["type"] == "IMPLEMENTED_BY"]
            for row in statuses:
                if row["workflow"] and links:
                    row["detail"] = copy.deepcopy(row["detail"])
                    row["detail"]["implementation"]["edges"] = rnd.sample(links, min(6, len(links)))
            strip = [{k: v for k, v in e.items() if k != "generation"} for e in edges]
            self.publish({"nodes": sorted(nodes, key=lambda n: n["id"]), "edges": sorted(strip, key=lambda e: e["id"]),
                          "statuses": statuses})


class Parity(Paged):
    """A06-AC02 / AC03: ids, order, statuses, counts, trace paths and cursors equal the unpaged read's."""

    def setUp(self):
        super().setUp()
        self.other = self.second()

    def all_views(self):
        self.every_page()
        self.every_page(privacy=True)
        head = self.read()["graph"]["snapshot"]
        for since in {None, 0, head, max(1, head - 1), max(1, head - 2), max(1, head - 3)}:
            self.every_page(view="changes", **({} if since is None else {"since": since}))
        found = 0
        for req in ("R1", "R2"):
            for extra in ({}, {"history": True}, {"basis": "declared"}, {"basis": "inferred", "history": True},
                          {"history": True, "privacy": True}):
                items = self.every_page(view="trace", requirement=req, **extra)
                found = max(found, len([i for i in items if i["edge"]]))
        for req in ("ac1", "ac2", "gr_" + "0" * 24, "R9"):   # ambiguous, unknown: the same refusal
            self.same(view="trace", requirement=req)
            self.same(view="trace", requirement=req, workflow=self.rec["id"])
        return found

    def test_random_graphs_read_the_same_on_every_page(self):
        for seed in (1, 2, 3):
            with self.subTest(seed=seed):
                self.sync(keys=[A])
                self.tangle(seed)
                self.assertGreater(self.all_views(), 10)   # the walk went somewhere
                self.assertTrue(self.every_page(view="changes", since=self.read()["graph"]["snapshot"] - 2))

    def test_the_same_with_a_repository_or_every_workflow_hidden(self):
        self.sync()
        self.tangle(7)
        everything_ = json.dumps(self.every_page())
        self.assertIn(self.other["id"], everything_)
        for gone in ([self.repo_b], [self.repo], [self.repo, self.repo_b]):
            with self.subTest(gone=gone), ExitStack() as stack:
                for place in gone:
                    stack.enter_context(self.without(place))
                self.all_views()
                texts = json.dumps([self.every_page(), self.every_page(view="trace", requirement="R1", history=True),
                                    self.every_page(view="changes", since=0)])
                if self.repo_b in gone:
                    self.assertNotIn(self.other["id"], texts)

    def test_a_removed_and_reworded_requirement(self):
        self.sync()
        fx.write_card(common.home(), A, [FILTER + " and by date"])
        self.sync()
        self.assertIn("removed", {r["status"] for r in self.every_page()})
        self.every_page(view="trace", requirement="R1", history=True)
        self.every_page(view="changes", since=0)

    def test_no_requirements(self):
        os.remove(os.path.join(common.home(), "data", "jira", A + ".json"))
        key = B
        self.put(B, commits={c["sha"]: c for c in [fx.commit_rec(i, "ABC-1002 change", repo="scratch",
                                                                 files=["a%d.py" % i]) for i in range(1, 9)]},
                 tests=self.tk(A)["tests"])
        self.sync()
        for privacy in (False, True):
            out = self.same(ticket=key, privacy=privacy)
            self.assertEqual((out["total"], out["evidence"]["totals"]["commits"]["total"]), (0, 8))
            self.assertEqual(len(out["evidence"]["recent"]["code_changes"]), gv.INVENTORY_CAP)
            self.assertTrue(all(i["attrs"] for i in out["evidence"]["recent"]["code_changes"]))

    def test_ci_runs_at_an_earlier_head(self):
        common.write_json(common.hp("data", "git", gitcmd.repo_key("shop"), "repo.json"),
                          fx.repo_json(os.path.join(common.home(), "clones", "shop")))
        pr = fx.pull_request(7, head=fx.sha(1))
        for h in (1, 2):
            pr["head"] = fx.sha(h)
            hosts.ci_record(pr, {"path": "acme/shop"},
                            {"runs": [fx.check_run(1000 * h + i, name="check %d" % i) for i in range(70)],
                             "coverage": "complete", "reason": "", "total": 70}, "2026-01-05T1%d:05:00+00:00" % h)
        ci = pr.pop("ci")
        self.put(A, git={"repos": {"shop": {"repo": "shop", "prs": [pr], "rows": [], "branches": [], "ci": {"7": ci}}}})
        self.sync()
        out = self.same()
        self.assertEqual(out["stale_evidence"]["total"], 70)
        self.assertEqual(len(out["stale_evidence"]["ids"]), gv.CAP)
        self.every_page(view="trace", requirement="R1")
        self.every_page(view="trace", requirement="R1", history=True)

    def test_wide_labels_page_by_bytes_and_lose_nothing(self):
        self.sync()
        nodes, edges, statuses, _ = self.rows()
        nodes += [gm.node("commit", ("wide", i), A, WIDE + str(i), {"ref": WIDE}, source_ref=WIDE) for i in range(120)]
        self.publish({"nodes": nodes, "edges": [{k: v for k, v in e.items() if k != "generation"} for e in edges],
                      "statuses": statuses})
        first = self.read(view="trace", requirement="R1")
        self.assertLess(len(first["items"]), gv.PAGE_SIZE)   # the byte bound cut the page, not the item bound
        items = self.every_page(view="trace", requirement="R1")
        self.assertEqual(sum(1 for i in items if i["node"]["type"] == "commit"), 121)

    def test_a_page_is_measured_with_the_cursor_it_carries(self):
        """A page that fits only with a shorter cursor than its own is cut, not refused."""
        self.commits(120)
        self.sync()
        out = self.read(view="trace", requirement="R1")
        size = gv.cv._size(dict(out, snapshot_id=None)) - len(out["next_cursor"]) + 120
        with mock.patch.object(gv.cv, "MAX_BYTES", size + 40):
            cut = self.read(view="trace", requirement="R1")
            self.assertLess(len(cut["items"]), len(out["items"]))
            self.assertEqual(self.read(view="trace", requirement="R1", cursor=cut["next_cursor"])["offset"],
                             len(cut["items"]))


class Bounded(Paged):
    """A06-AC04: a page costs what the page holds, not what the ticket holds."""

    def cost(self, **args):
        """JSON values decoded and texts redacted by one read, and the reader's own counts."""
        seen, readers = {"decoded": 0, "redacted": 0}, []
        loads, redact, reader = json.loads, gv.cv.redact, gq.Reader

        def count(name, real):
            def call(*a, **k):
                seen[name] += 1
                return real(*a, **k)
            return call

        def keep(*a):
            readers.append(reader(*a))
            return readers[-1]
        with mock.patch.object(json, "loads", count("decoded", loads)), \
                mock.patch.object(gv.cv, "redact", count("redacted", redact)), mock.patch.object(gq, "Reader", keep):
            out = self.read(**args)
        return dict(seen, **readers[0].counts, rendered=len(out[ROWS[args.get("view", "summary")]]))

    def test_unrelated_commits_do_not_add_hydration_or_redaction(self):
        views = ({}, {"view": "trace", "requirement": "R1"}, {"view": "changes", "since": 0})
        self.commits(60)
        self.sync()
        few = [self.cost(**v) for v in views]
        self.commits(300, at=2000)
        self.sync()
        many = [self.cost(**v) for v in views]
        for view, a, b in zip(views, few, many):
            with self.subTest(view=view):
                self.assertLessEqual(b["decoded"], a["decoded"] + 5)
                self.assertLessEqual(b["redacted"], a["redacted"] + 5)
                self.assertLessEqual(b["selected"], a["selected"] + 5)
        self.assertEqual(many[1]["rendered"], gv.PAGE_SIZE)
        self.assertLessEqual(many[1]["redacted"], gv.PAGE_SIZE * 8)
        self.assertLessEqual(many[1]["decoded"], gv.PAGE_SIZE + 60)

    def test_every_emitted_text_is_still_redacted(self):
        """Formatting a text once per read never means not at all: with redaction replaced, no raw text is left."""
        self.commits(30)
        self.sync()
        with mock.patch.object(gv.cv, "redact", lambda text, *a, **k: "SAFE"):
            for args in ({}, {"view": "trace", "requirement": "R1"}, {"view": "changes"}):
                text = json.dumps(self.read(**args))
                for raw in (FILTER, EXPORT, "change 1", "src/orders", "python -m unittest"):
                    self.assertNotIn(raw, text)

    def test_the_index_serves_every_statement(self):
        self.sync()
        con, plans = gs.open_read(), []

        class Spy:
            def execute(self, sql, args=()):
                if sql.startswith("SELECT"):
                    plans.append((sql, " / ".join(r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql, args))))
                return con.execute(sql, args)

            def __getattr__(self, name):
                return getattr(con, name)
        with mock.patch.object(gs, "open_read", Spy):
            self.read()
            self.read(view="trace", requirement="R1")
            self.read(view="changes", since=0)
        rows = [(sql, plan) for sql, plan in plans if "FROM meta" not in sql]
        self.assertTrue(rows)
        for sql, plan in rows:
            self.assertNotIn("SCAN", plan, sql)
        used = " ".join(plan for _, plan in rows)
        for index in ("nodes_type", "edges_src", "nodes_flagged", "edges_flagged"):
            self.assertIn(index, used)
        for sql, plan in rows:
            if "+type IN" in sql:
                self.assertIn("edges_src", plan)

    def test_results_are_the_callers_own(self):
        self.commits(60)
        self.sync()

        def spoil(value):
            for k in list(value) if isinstance(value, dict) else range(len(value)):
                if isinstance(value[k], (dict, list)):
                    spoil(value[k])
                else:
                    value[k] = "spoiled"
        for args in ({}, {"view": "trace", "requirement": "R1", "history": True}, {"view": "changes", "since": 0}):
            first = self.read(**args)
            kept = copy.deepcopy(first)
            spoil(first)
            self.assertEqual(self.read(**args), kept)


class Revoked(Paged):
    """A06-AC03: a revocation between pages, or while a page is read, shows nothing and resumes nothing."""

    def setUp(self):
        super().setUp()
        self.other = self.second()
        self.commits(70)
        self.sync()

    def test_a_repository_revoked_between_pages(self):
        full = [self.read(view="trace", requirement="R1"), self.read(view="changes", since=0)]
        for out, args in zip(full, ({"view": "trace", "requirement": "R1"}, {"view": "changes", "since": 0})):
            self.assertTrue(out["next_cursor"])
            with self.without(self.repo_b):
                for path in (mock.patch.dict(os.environ, {}), self.unpaged()):
                    with path, self.assertRaisesRegex(ValueError, "reload"):
                        self.read(cursor=out["next_cursor"], **args)
                again = self.read(**args)
                self.assertNotIn(self.other["id"], json.dumps(again))
                self.read(cursor=again["next_cursor"], **args)   # the narrower view pages on its own cursor
            with self.assertRaisesRegex(ValueError, "reload"):
                self.read(cursor=again["next_cursor"], **args)

    def test_a_workflow_that_no_longer_loads(self):
        out = self.read(view="trace", requirement="R1")
        from chitragupta import workflowstore
        real = workflowstore.load

        def load(wid):
            if wid == self.other["id"]:
                raise ValueError("recovery required")
            return real(wid)
        with mock.patch.object(workflowstore, "load", load):
            with self.assertRaisesRegex(ValueError, "reload"):
                self.read(view="trace", requirement="R1", cursor=out["next_cursor"])
            summary = self.same()
        self.assertNotIn(self.other["id"], json.dumps(summary))
        self.assertEqual(summary["source_coverage"]["workflows"], 1)

    def test_a_profile_change_during_a_read_publishes_nothing(self):
        cfg = json.loads(json.dumps(self.cfg))
        cfg["profile"]["repos"] = [self.repo]
        for args in ({}, {"view": "trace", "requirement": "R1"}, {"view": "changes", "since": 0}):
            write_config(common.home(), self.cfg)
            real = gq.Reader.nodes

            def nodes(reader, ids):
                write_config(common.home(), cfg)   # the repository leaves the profile while the page is read
                return real(reader, ids)
            with self.subTest(args=args), mock.patch.object(gq.Reader, "nodes", nodes):
                with self.assertRaises(PermissionError):
                    self.read(**args)
            after = self.read(**args)
            self.assertEqual(after["graph"]["state"], "rebuilding")
            self.assertNotIn("total", after)

    def test_a_leftover_filter_hides_everything(self):
        with self.without(self.repo_b):
            self.read()
        con = gs.open_read()
        self.assertEqual(con.execute("SELECT COUNT(*) FROM nodes WHERE cg_visible(workflow, repo_id, location)")
                         .fetchone()[0], 0)
        self.assertFalse(con.in_transaction)

    def test_a_row_of_a_workflow_the_build_did_not_record_stays_hidden(self):
        con = gs.open_write()
        try:
            with con:
                con.execute("UPDATE edges SET workflow = ? WHERE ticket = ? AND workflow = ?",
                            ("w_" + "1" * 64, A, self.other["id"]))
        finally:
            con.close()
        self.assertNotIn("w_" + "1" * 64, json.dumps(self.same()))


class Recovery(Paged):
    """A06-AC03 / AC04: rebuilds, a history file ahead of the index, replaced and damaged files, older index files."""

    def test_a_journal_ahead_of_the_index_is_not_shown(self):
        self.sync()
        before = [self.read(view=v, **a) for v, a in (("trace", {"requirement": "R1", "history": True}),
                                                      ("changes", {"since": 0}))]
        fx.write_card(common.home(), A, [FILTER + " and by date", EXPORT])
        with mock.patch.object(gs, "_index", side_effect=RuntimeError("stopped between the two publications")):
            self.sync()
        self.assertEqual(gs.load_history(A)[1]["head"]["seq"], 2)
        trace = self.same(view="trace", requirement="R1", history=True)
        self.assertEqual(trace["requirement"]["occurrences"], before[0]["requirement"]["occurrences"])
        changed = self.same(view="changes", since=0)
        self.assertEqual((changed["to"], changed["items"]), (1, before[1]["items"]))
        self.assertTrue(changed["graph"]["stale"])
        self.sync()   # recovery completes the interrupted publication
        self.assertEqual(self.same(view="changes", since=0)["to"], 2)

    def test_a_rebuild_keeps_the_answers_and_new_content_asks_for_a_reload(self):
        self.commits(60)
        self.sync()
        first = self.read(view="trace", requirement="R1")
        rest = self.read(view="trace", requirement="R1", cursor=first["next_cursor"])
        self.assertEqual(gs.rebuild(self.cfg)["errors"], [])
        again = self.read(view="trace", requirement="R1", cursor=first["next_cursor"])
        self.assertEqual(again["items"], rest["items"])   # the same publication: the cursor still resumes
        self.commits(1, at=5000)
        self.sync()
        with self.assertRaisesRegex(ValueError, "reload"):
            self.read(view="trace", requirement="R1", cursor=first["next_cursor"])

    def replace_same_stat(self, path, old, new):
        self.assertEqual(len(old), len(new))
        stat = os.stat(path)
        with open(path, "rb") as f:
            raw = f.read()
        self.assertIn(old, raw)
        with open(path, "wb") as f:
            f.write(raw.replace(old, new))
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual((os.stat(path).st_size, os.stat(path).st_mtime_ns), (stat.st_size, stat.st_mtime_ns))

    def test_equal_size_equal_time_replacements_are_seen(self):
        self.sync()
        self.assertFalse(self.read()["graph"]["stale"])
        self.assertEqual(self.read(view="trace", requirement="R1")["requirement"]["occurrences"][0]["event"], "added")
        self.replace_same_stat(gs.history_path(A), b'"event": "added"', b'"event": "addee"')   # the parsed copy is dropped
        self.assertEqual(self.read(view="trace", requirement="R1")["requirement"]["occurrences"][0]["event"], "addee")
        self.replace_same_stat(store.ticket_path(A), b"Add the order filter", b"Fix the order filter")
        self.assertTrue(self.read()["graph"]["stale"])

    def test_a_replaced_repo_json_is_seen(self):
        path = common.hp("data", "git", gitcmd.repo_key("scratch"), "repo.json")
        common.write_json(path, fx.repo_json(self.repo))
        self.sync()
        self.assertFalse(self.read()["graph"]["stale"])
        self.replace_same_stat(path, b"acme/shop", b"acme/shoq")
        self.assertTrue(self.read()["graph"]["stale"])

    def test_the_parsed_history_is_bounded(self):
        self.sync()
        gs._HISTORY.clear()
        self.addCleanup(gs._HISTORY.clear)
        for n in range(4):
            common.write_json(gs.history_path("ABC-300%d" % n), gs.new_history("ABC-300%d" % n))
            self.assertEqual(gs.read_history("ABC-300%d" % n), gs.load_history("ABC-300%d" % n))
        self.assertLessEqual(len(gs._HISTORY), gs.HISTORY_FILES)
        with mock.patch.object(gs, "HISTORY_BYTES", 10):
            gs._HISTORY.clear()
            self.assertEqual(gs.read_history(A), gs.load_history(A))
            self.assertEqual(gs._HISTORY, {})
        with open(gs.history_path(A), "w", encoding="utf-8") as f:
            f.write("{")
        self.assertEqual(gs.read_history(A), ("corrupt", None))
        os.remove(gs.history_path(A))
        self.assertEqual(gs.read_history(A), ("missing", None))

    def test_a_damaged_index_reads_as_not_built_and_the_next_sync_restores_it(self):
        self.sync()
        before = self.read()
        gs.reset()
        with open(gs.db_path(), "wb") as f:
            f.write(b"not a database " * 400)
        for path in (mock.patch.dict(os.environ, {}), self.unpaged()):
            with path:
                self.assertEqual(self.read()["graph"]["state"], "not_built")
        self.sync()
        after = self.read()
        self.assertEqual((after["rows"], after["counts"]), (before["rows"], before["counts"]))

    def test_an_index_file_from_before_the_read_indexes(self):
        self.sync()
        want = [self.read(), self.read(view="trace", requirement="R1")]
        con = gs.open_write()
        try:
            for name in gs._INDEXES:
                con.execute("DROP INDEX " + name)
        finally:
            con.close()
        old = everything(common.home())
        self.assertEqual([self.read(), self.read(view="trace", requirement="R1")], want)   # readable, and only read
        self.assertEqual(everything(common.home()), old)
        report = self.sync()
        self.assertEqual((report["built"], report["recovered"], report["purged"]), ([], [], False))   # no rebuild
        con = gs.open_read()
        have = {n for (n,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        self.assertLessEqual(set(gs._INDEXES), have)
        self.assertEqual([self.read(), self.read(view="trace", requirement="R1")], want)
        gs.reset()
        still = everything(common.home())
        self.sync()
        self.assertEqual(everything(common.home()), still)   # and an unchanged sync writes nothing

    def test_readers_during_publications_see_one_whole_publication(self):
        self.commits(60)
        self.sync()
        errors, seen, stop = [], set(), threading.Event()
        first_trace = threading.Event()

        def reader(view):
            try:
                while not stop.is_set():
                    out = self.read(view=view, **({"requirement": "R1"} if view == "trace" else {}))
                    if view == "trace":   # the snapshot and the evidence it counts belong together
                        seen.add((out["graph"]["snapshot"], out["totals"]["ticket evidence"], out["total"]))
                        first_trace.set()
            except Exception as exc:   # noqa: BLE001 - any failure of a reader fails the test
                errors.append(repr(exc))
            finally:
                gs.reset()
        threads = [threading.Thread(target=reader, args=(v,)) for v in ("trace", "trace", "summary")]
        for t in threads:
            t.start()
        try:
            self.assertTrue(first_trace.wait(10), errors)
            for n in range(4):
                self.commits(1, at=6000 + n)
                report = self.sync(keys=[A])
                self.assertEqual((report["errors"], report["busy"]), ([], False),
                                 common.read_text(common.wl("logs", "graphstore.log")) if report["errors"] else None)
        finally:
            stop.set()
            for t in threads:
                t.join(30)
        self.assertEqual(errors, [])
        last = self.read(view="trace", requirement="R1")
        self.assertEqual(last["graph"]["snapshot"], 5)
        for snapshot, loose, total in seen:
            self.assertEqual(last["graph"]["snapshot"] - snapshot, last["totals"]["ticket evidence"] - loose)
            self.assertEqual(last["total"] - total, last["totals"]["ticket evidence"] - loose)


class Quiet(Paged):
    """A06-AC04 / AC05: reads start nothing and write nothing, on both paths; the CLI reads the same answer."""

    def test_reads_change_nothing_and_start_nothing(self):
        self.commits(60)
        self.sync()
        gs.reset()
        before = everything(common.home())

        def refuse(*a, **k):
            raise AssertionError("a read did more than read")
        with ExitStack() as stack:
            for owner, name in ((extract, "call_claude"), (common, "write_json"), (gs, "open_write"), (gs, "sync"),
                                (gs, "rebuild"), (gb, "ticket_graph")):
                stack.enter_context(mock.patch.object(owner, name, refuse))
            for args in ({}, {"view": "trace", "requirement": "R1"}, {"view": "changes", "since": 0}):
                self.assertIsNotNone(self.every_page(**args))
        gs.reset()
        self.assertEqual(everything(common.home()), before)

    def test_the_cli_prints_the_same_envelope_on_both_paths(self):
        import contextlib
        import io
        self.sync()

        def run():
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertIn(cli.main(["graph", "trace", A, "--requirement", "R1", "--json"]), (0, None))
            return json.loads(out.getvalue())
        paged = run()
        with self.unpaged():
            self.assertEqual(run(), paged)
        self.assertEqual(paged, self.read(view="trace", requirement="R1"))

    def test_the_input_signature_is_the_same_with_what_the_read_authorized(self):
        self.second()
        self.sync()
        with gv._reading(A, self.cfg) as scope:
            self.assertEqual(gb.input_signature(A, self.cfg, scope), gb.input_signature(A, self.cfg))
        with self.without(self.repo_b), gv._reading(A, self.cfg) as scope:
            self.assertEqual(gb.input_signature(A, self.cfg, scope), gb.input_signature(A, self.cfg))
        self.assertEqual(profile.signature(self.cfg), scope["generation"])


if __name__ == "__main__":
    unittest.main()
