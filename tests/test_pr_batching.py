"""One read-only host list per due repository; branch filtering stays local."""
import datetime as _dt
import json,unittest
from types import SimpleNamespace
from unittest import mock
from tests.support import Isolated,write_config


class RepositoryPRs(Isolated,unittest.TestCase):
    def setUp(self):
        self.isolate();write_config(self.home,{"ticket_prefixes":["ABC"]})

    def test_due_branches_share_one_repository_list(self):
        from chitragupta import common,gittrack,hosts,store
        now=common.now(); data=SimpleNamespace(meta={"host":"azure","org":"acme","project":"shop","repo":"shop-api"},
          branches={b:{"on_remote":True,"remote_tip":b,"ticket":"ABC-1001"} for b in ("feature/a","feature/b")},prs={},touch=lambda x:None)
        r=SimpleNamespace(data=data,conf={},all_base_refs=lambda:{},path="synthetic",sha=lambda ref:"")
        tr=gittrack.Tracker(common.load_config(),{},store.Store(),now=now);tr.active_tickets=lambda:{"ABC-1001"}
        tr._merge_pr=lambda repo,prs,p:prs.update({str(p["number"]):p})
        result=[{"number":n,"source":b,"state":"open"} for n,b in enumerate(("feature/a","feature/b","unrelated"),1)]
        with mock.patch.object(hosts,"source_for",return_value="az"),mock.patch.object(hosts,"prs_for_repo",create=True,return_value=result) as batch, mock.patch.object(hosts,"prs_for_branch",return_value=[]) as branch:
            tr.refresh_prs(r)
            self.assertEqual(batch.call_count,1);self.assertEqual(branch.call_count,0)
            self.assertEqual(set(data.prs),{"1","2"});self.assertEqual(set(data.meta["pr_checked"]),set(data.branches))
            tr.refresh_prs(r);self.assertEqual(batch.call_count,1)
            data.branches["feature/a"]["remote_tip"]="newsha"
            tr.refresh_prs(r);self.assertEqual(batch.call_count,1)  # open PR waits for refresh interval

    LIMIT = 1000

    def clones(self, n, branches, **meta):
        from chitragupta import common, gittrack, hosts, store
        info = {"host": "azure", "org": "acme", "project": "shop", "repo": "shop-api"}
        out = []
        for i in range(n):
            data = SimpleNamespace(meta=dict(info, **json.loads(json.dumps(meta))), prs={}, touch=lambda x: None,
                                   branches={b: {"on_remote": True, "remote_tip": b, "ticket": "ABC-1001"} for b in branches})
            out.append(SimpleNamespace(data=data, conf={}, all_base_refs=lambda: {}, path="synthetic", sha=lambda ref: "", name="c%d" % i))
        self.start = getattr(self, "start", None) or common.now()

        def run(minutes=0, late=None):
            """One background run: a new Tracker over every clone, at start + minutes."""
            now = self.start + _dt.timedelta(minutes=minutes)
            tr = gittrack.Tracker(common.load_config(), {}, store.Store(), now=now, late=late)
            tr.active_tickets = lambda: {"ABC-1001"}
            tr.pre_send_window = lambda: None
            tr._merge_pr = lambda repo, prs, p: prs.update({str(p["number"]): p})
            self.lists, self.reads = 0, []

            def whole(cfg, info, source, run=None):
                self.lists += 1
                if self.fail:
                    raise hosts.SourceError("az: offline")
                return [dict(p) for p in self.recent]

            def one(cfg, info, source, branch, run=None):
                self.reads.append(branch)
                return [dict(p) for p in self.old if p["source"] == branch]
            with mock.patch.object(hosts, "source_for", return_value="az"), mock.patch.object(hosts, "prs_for_repo", whole), \
                    mock.patch.object(hosts, "prs_for_branch", one), mock.patch.object(common, "now", lambda: now):
                for r in out:
                    tr.refresh_prs(r)
        return out, run

    def long_list(self, first, *sources):
        """A full list whose oldest PR was made `first`; its newest PRs come from `sources`."""
        made = first.isoformat()
        rows = [{"number": 5000 + i, "source": b, "state": "open", "created_at": made} for i, b in enumerate(sources)]
        return rows + [{"number": 10000 + i, "source": "other/%d" % i, "state": "merged", "created_at": made}
                       for i in range(self.LIMIT - len(rows))]

    def setUpList(self, *sources):
        from chitragupta import common
        self.start, self.fail, self.old = common.now(), False, []
        self.recent = self.long_list(self.start - _dt.timedelta(days=30), *sources)

    def test_clones_of_one_remote_share_one_list(self):
        self.setUpList()
        self.recent = [{"number": 1, "source": "feature/a", "state": "open"}]
        clones, run = self.clones(3, ["feature/a", "feature/b"])
        run()
        self.assertEqual((self.lists, self.reads), (1, []))
        for r in clones:
            self.assertEqual((set(r.data.prs), set(r.data.meta["pr_checked"])), ({"1"}, {"feature/a", "feature/b"}))
        run(30)
        self.assertEqual(self.lists, 0)
        run(61)  # every clone comes due at the same time
        self.assertEqual(self.lists, 1)

    def test_a_full_list_is_kept_and_the_rest_read_by_branch(self):
        self.setUpList("feature/00")
        names = ["feature/%02d" % i for i in range(25)]
        self.old = [{"number": 7, "source": "feature/24", "state": "open", "created_at": "2020-01-01T00:00:00+00:00"}]
        clones, run = self.clones(2, names)
        run()
        self.assertEqual((self.lists, self.reads), (1, names[:10]))  # bounded, and asked once for both clones
        for r in clones:
            self.assertIn("5000", r.data.prs)  # found in the full list: shown at once
            self.assertNotIn("pr_error", r.data.meta)
            self.assertEqual(len(r.data.meta["pr_waiting"]), 15)
        run(5)
        self.assertEqual((self.lists, self.reads), (0, names[10:20]))  # no second download for the ones still waiting
        run(10)
        self.assertEqual((self.lists, self.reads), (0, names[20:]))
        for r in clones:
            self.assertEqual((r.data.meta["pr_waiting"], set(r.data.meta["pr_checked"])), ({}, set(names)))
            self.assertIn("7", r.data.prs)
        run(15)
        self.assertEqual((self.lists, self.reads), (0, []))
        run(90)  # later the newest PRs are enough, except for the open one that is too old for the list
        self.assertEqual((self.lists, self.reads), (1, ["feature/24"]))

    def test_a_late_run_asks_for_no_more_branches(self):
        self.setUpList()
        names = ["feature/%02d" % i for i in range(5)]
        clones, run = self.clones(2, names)
        run(late=lambda: len(self.reads) >= 2)
        self.assertEqual((self.lists, self.reads), (1, names[:2]))
        for r in clones:  # both got the two that were read, and nothing failed
            self.assertEqual((set(r.data.meta["pr_checked"]), set(r.data.meta["pr_waiting"])), (set(names[:2]), set(names[2:])))
            self.assertNotIn("pr_error", r.data.meta)
        run(5)
        self.assertEqual((self.lists, self.reads), (0, names[2:]))

    def test_a_branch_last_read_before_the_list_begins_is_asked_for(self):
        self.setUpList()
        at = {"feature/a": {"at": (self.start - _dt.timedelta(days=60)).isoformat(), "tip": "feature/a"},
              "feature/b": {"at": (self.start - _dt.timedelta(days=10)).isoformat(), "tip": "feature/b"}}
        _, run = self.clones(1, ["feature/a", "feature/b"], pr_checked=at)
        run()
        self.assertEqual((self.lists, self.reads), (1, ["feature/a"]))

    def test_a_read_that_keeps_failing_waits_longer(self):
        self.setUpList()
        self.fail = True
        clones, run = self.clones(3, ["feature/a"])
        run()
        self.assertEqual(self.lists, 1)  # not once per clone
        for r in clones:
            self.assertIn("az: offline", r.data.meta["pr_error"])
        tried = [0]
        for minutes in range(5, 245, 5):
            run(minutes)
            tried += [minutes] * self.lists
            self.assertIn("pr_error", clones[0].data.meta)  # still said while it waits
        self.assertEqual(tried, [0, 5, 15, 35, 75, 135, 195])  # at once, then after 10, 20, 40 and 60 minutes
        self.fail = False
        run(255)
        self.assertEqual(self.lists, 1)
        self.assertNotIn("pr_error", clones[0].data.meta)
        self.assertNotIn("pr_failed", clones[0].data.meta)

    def test_repo_cli_omits_branch_filter_and_preserves_states(self):
        from chitragupta import hosts
        fixtures={"az":({"org":"acme","project":"shop","repo":"shop-api"},[{"pullRequestId":1,"sourceRefName":"refs/heads/feature/a","status":"completed"}]),
          "gh":({"path":"acme/shop-api"},[{"number":1,"headRefName":"feature/a","state":"MERGED"}]),
          "glab":({"path":"acme/shop-api"},[{"iid":1,"source_branch":"feature/a","state":"merged"}])}
        for source,(info,rows) in fixtures.items():
            calls=[]
            def run(argv,**kw): calls.append(argv);return 0,json.dumps(rows),""
            with mock.patch.object(hosts,"cli_path",side_effect=lambda cfg,name:name):
                got=hosts.prs_for_repo({},info,source,run=run)
            self.assertEqual(len(calls),1);self.assertEqual(got[0]["state"],"merged")
            self.assertNotIn("--source-branch",calls[0]);self.assertNotIn("--head",calls[0])
