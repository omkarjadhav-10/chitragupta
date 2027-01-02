"""Capture scope: `.worklog-ignore` in a folder above a repo, learning only from captured work, the transcript
safety net under the hook's rules, and artifacts never filed from ignored or Chitragupta-owned folders.

Synthetic temp folders only (tickets ABC-…, DEMO-…).
"""
import json
import os
import tempfile
import unittest

from tests.support import PY, Isolated, rd, rmtree, run_hook, write_config


def _repo(parent, name, branch="feature/DEMO-1-selftest"):
    d = os.path.join(parent, name)
    os.makedirs(os.path.join(d, ".git"))
    with open(os.path.join(d, ".git", "HEAD"), "w") as f:
        f.write("ref: refs/heads/%s\n" % branch)
    return d


def _touch(p):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").close()


class ScopeCase(Isolated, unittest.TestCase):
    def setUp(self):
        h = tempfile.mkdtemp(prefix="cg-test-")
        write_config(h, {"ticket_prefixes": ["DEMO"], "capture_scope": {"include_paths": [], "exclude_paths": []},
                         "paths": {"python": PY}})
        self.isolate(h)
        self.work = tempfile.mkdtemp(prefix="cg-work-")
        self.addCleanup(rmtree, self.work)

    def tearDown(self):
        self.restore()

    def raw_lines(self):
        out = []
        for dp, _, fs in os.walk(os.path.join(self.home, ".worklog", "raw")):
            for f in fs:
                out += rd(os.path.join(dp, f)).splitlines()
        return out


# --------------------------------------------------------------------------- FX-8 (a) ignore marker above the repo

class IgnoreAncestorTests(ScopeCase):
    def test_nested_repo_inside_ignored_checkout_is_ignored(self):
        from chitragupta import common
        checkout = _repo(self.work, "checkout")
        _touch(os.path.join(checkout, ".worklog-ignore"))
        nested = _repo(checkout, ".dev-home")  # its own git repo, inside the ignored checkout
        sub = os.path.join(nested, "a", "b")
        os.makedirs(sub)
        self.assertTrue(common.repo_ignored(checkout))
        self.assertTrue(common.repo_ignored(nested))
        self.assertTrue(common.path_ignored(sub))
        self.assertFalse(common.repo_ignored(_repo(self.work, "other")))

    def test_hook_skips_nested_repo(self):
        checkout = _repo(self.work, "checkout")
        _touch(os.path.join(checkout, ".worklog-ignore"))
        nested = _repo(checkout, ".dev-home")
        env = self.child_env()
        run_hook("user-prompt", {"session_id": "s1", "cwd": nested, "user_prompt": "DEMO-1 private"}, env)
        run_hook("user-prompt", {"session_id": "s1", "cwd": os.path.join(checkout, "docs"), "user_prompt": "x"}, env)
        self.assertEqual(self.raw_lines(), [])
        ok = _repo(self.work, "shop-api")
        run_hook("user-prompt", {"session_id": "s2", "cwd": ok, "user_prompt": "x"}, env)
        self.assertEqual(len(self.raw_lines()), 1)

    def test_walk_stops_at_the_home_folder(self):
        from chitragupta import common
        top = os.path.join(self.work, "top")
        user_home = os.path.join(top, "me")
        repo = _repo(user_home, "shop-api")
        _touch(os.path.join(top, ".worklog-ignore"))  # above the home folder: not honoured
        saved = {k: os.environ.get(k) for k in ("USERPROFILE", "HOME")}
        os.environ["USERPROFILE"] = os.environ["HOME"] = user_home
        try:
            self.assertFalse(common.path_ignored(repo))
            _touch(os.path.join(user_home, ".worklog-ignore"))  # at the home folder: honoured
            self.assertTrue(common.path_ignored(repo))
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


# --------------------------------------------------------------------------- FX-8 (b) learn only from captured work

class LearnTests(ScopeCase):
    def _agent(self):
        from chitragupta import agent
        return agent.Agent()

    def _ev(self, repo, branch="feature/XYZ-1001-demo"):
        return {"event": "user-prompt", "ts": "2026-10-14T10:00:00+05:30", "session_id": "s1",
                "cwd": repo, "repo_root": repo, "branch": branch, "payload": {}}

    def test_never_learns_from_temp_ignored_or_own_folders(self):
        from unittest import mock
        from chitragupta import common
        scratch = os.path.join(self.work, "tmp")  # stands in for the system temp folder
        os.makedirs(scratch)
        checkout = _repo(self.work, "checkout")
        _touch(os.path.join(checkout, ".worklog-ignore"))
        bad = [_repo(scratch, "scratch-repo"),                                 # under the temp folder
               _repo(checkout, ".dev-home"),                                    # inside an ignored folder
               _repo(os.path.join(self.home, ".worklog"), "slack-sender"),     # inside the data home
               _repo(self.user_dir, "runtime-copy")]                            # Chitragupta's own folder
        with mock.patch.object(common, "temp_dirs", lambda: [scratch]):
            a = self._agent()
            for r in bad:
                a._learn(self._ev(r))
            self.assertNotIn("XYZ", a.cfg.get("ticket_prefixes"))
            self.assertEqual(a.cfg.get("watched_repos") or [], [])
            self.assertFalse(a.cfg_dirty)
            good = _repo(self.work, "shop-api")
            a._learn(self._ev(good))
            self.assertIn("XYZ", a.cfg["ticket_prefixes"])
            self.assertEqual([common.norm_path(r) for r in a.cfg["watched_repos"]], [common.norm_path(good)])

    def test_outside_capture_scope_teaches_nothing(self):
        from unittest import mock
        from chitragupta import common
        repo = _repo(self.work, "shop-api")
        with mock.patch.object(common, "temp_dirs", lambda: []):
            a = self._agent()
            a.cfg["capture_scope"] = {"include_paths": [], "exclude_paths": [self.work]}
            a._learn(self._ev(repo))
            self.assertNotIn("XYZ", a.cfg.get("ticket_prefixes"))
            self.assertEqual(a.cfg.get("watched_repos") or [], [])

    def test_temp_dirs_include_the_system_temp_folder(self):
        from chitragupta import common
        self.assertIn(common.norm_path(tempfile.gettempdir()), [common.norm_path(p) for p in common.temp_dirs()])
        self.assertFalse(common.learnable_path(_repo(self.work, "in-temp"), common.load_config()))


# --------------------------------------------------------------------------- FX-8 (c) the transcript safety net

class SafetyNetTests(ScopeCase):
    def setUp(self):
        super().setUp()
        self.tdir = os.path.join(self.work, "transcripts")
        os.environ["CHITRAGUPTA_TRANSCRIPTS_DIR"] = self.tdir
        self.n = 0

    def transcript(self, cwd, prompt="look at DEMO-7 please", branch=None):
        """A Claude Code transcript the hooks never saw, old enough for the safety net to read."""
        import time
        from chitragupta import common
        self.n += 1
        sid = "sess-%d" % self.n
        d = os.path.join(self.tdir, "proj-%d" % self.n)
        os.makedirs(d)
        ts = common.now_iso()
        recs = [{"type": "user", "cwd": cwd, "sessionId": sid, "timestamp": ts, "gitBranch": branch,
                 "message": {"role": "user", "content": prompt}},
                {"type": "assistant", "cwd": cwd, "sessionId": sid, "timestamp": ts, "gitBranch": branch,
                 "message": {"role": "assistant", "content": [{"type": "text", "text": "SECRET_CONTENT answer"}]}}]
        p = os.path.join(d, sid + ".jsonl")
        with open(p, "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in recs))
        old = time.time() - 600
        os.utime(p, (old, old))
        return sid

    def run_net(self):
        from chitragupta import agent
        a = agent.Agent()
        a.state["transcripts_baselined"] = True
        a.safety_net(False)
        return a

    def rows(self):
        return [json.loads(l) for l in self.raw_lines()]

    def test_active_transcript_is_recovered_after_initial_hook_grace(self):
        from unittest import mock
        from chitragupta import agent, common

        checkout = _repo(self.work, "checkout")
        sid = self.transcript(checkout)
        path = os.path.join(self.tdir, "proj-1", sid + ".jsonl")
        start = common.now().timestamp()
        os.utime(path, (start, start))
        with mock.patch.object(agent.time, "time", return_value=start):
            a = self.run_net()
        self.assertEqual(self.rows(), [])

        # The session is still active at the next tick, past the grace deadline.
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "timestamp": common.now_iso(), "cwd": checkout,
                                "message": {"content": "continue"}}) + "\n")
        os.utime(path, (start + 200, start + 200))
        with mock.patch.object(agent.time, "time", return_value=start + 201):
            a.safety_net(False)
            a.safety_net(False)
        self.assertEqual([row["event"] for row in self.rows()], ["user-prompt", "stop", "user-prompt"])

    def test_home_folder_session_is_not_recovered(self):
        user_home = os.path.join(self.work, "me")  # the home folder itself: not a repo, not an included folder
        os.makedirs(user_home)
        self.transcript(user_home)
        self.run_net()
        self.assertEqual(self.rows(), [])

    def test_ignored_excluded_and_own_folders_are_skipped(self):
        checkout = _repo(self.work, "checkout")
        _touch(os.path.join(checkout, ".worklog-ignore"))
        self.transcript(_repo(checkout, ".dev-home"))
        excluded = _repo(self.work, "excluded")
        cfg_path = os.path.join(self.home, ".worklog", "config.json")
        cfg = json.loads(rd(cfg_path))
        cfg["capture_scope"]["exclude_paths"] = [excluded]
        write_config(self.home, cfg)
        self.transcript(excluded)
        self.transcript(_repo(self.user_dir, "runtime-copy"))
        self.run_net()
        self.assertEqual(self.rows(), [])

    def test_data_home_session_is_time_only(self):
        self.transcript(self.home)
        self.run_net()
        rows = self.rows()
        self.assertTrue(rows)
        self.assertTrue(all(r.get("source") == "time-only" and "payload" not in r for r in rows), rows)
        self.assertNotIn("SECRET_CONTENT", "".join(self.raw_lines()))
        self.assertIn("DEMO-7", [r.get("ticket") for r in rows])

    def other_name(self, folder):
        """Another name of `folder`: a link, or its short Windows name where links aren't allowed."""
        link = os.path.join(self.work, "link-%d" % len(os.listdir(self.work)))
        try:
            os.symlink(folder, link, target_is_directory=True)
            return link
        except (OSError, NotImplementedError):
            pass
        if os.name == "nt":
            import ctypes
            buf = ctypes.create_unicode_buffer(1024)
            ctypes.windll.kernel32.GetShortPathNameW(folder, buf, 1024)
            if buf.value and os.path.normcase(buf.value) != os.path.normcase(folder):
                return buf.value
        self.skipTest("no links or short names here")

    def scope(self, **paths):
        cfg_path = os.path.join(self.home, ".worklog", "config.json")
        cfg = json.loads(rd(cfg_path))
        cfg["capture_scope"].update(paths)
        write_config(self.home, cfg)

    def test_data_home_under_another_name_is_time_only(self):
        # Windows runners give the temp folder as a short name, so the data home and its real path differ
        real = os.path.realpath(self.home)
        other = self.other_name(real)
        _repo(real, "notes")
        for home, cwd in ((other, other), (other, real), (real, other)):
            with self.subTest(home=home, cwd=cwd):
                os.environ["CHITRAGUPTA_HOME"] = home
                before = len(self.rows())
                self.transcript(cwd)
                self.transcript(os.path.join(cwd, "notes"))
                self.transcript(os.path.join(cwd, ".worklog", "sandbox"))  # the engine's own calls: never
                self.run_net()
                rows = self.rows()
                self.assertTrue(all(r.get("source") == "time-only" and "payload" not in r for r in rows), rows)
                self.assertNotIn("SECRET_CONTENT", "".join(self.raw_lines()))
                self.assertFalse([r for r in rows if r["session_id"] == "sess-%d" % self.n])
                self.assertGreater(len(rows), before)

    def test_included_folder_under_another_name_is_recovered(self):
        real = os.path.realpath(_repo(self.work, "shop-api-with-a-long-name"))
        other = self.other_name(real)
        self.scope(include_paths=[other])
        self.transcript(other, prompt="look at the login please")
        self.run_net()
        self.assertEqual({r["source"] for r in self.rows()}, {"transcript"})

    def test_excluded_folder_is_skipped_under_every_name(self):
        real = os.path.realpath(_repo(self.work, "excluded-with-a-long-name"))
        other = self.other_name(real)
        for listed, cwd in ((real, other), (other, real), (other, other), (real, real)):
            with self.subTest(listed=listed, cwd=cwd):
                self.scope(exclude_paths=[listed])
                self.transcript(cwd)
                self.run_net()
                self.assertEqual(self.rows(), [])

    def test_hook_recorded_time_only_session_is_not_recorded_twice(self):
        sid = self.transcript(self.home)
        from chitragupta import common
        tdir = os.path.join(self.home, ".worklog", "raw", common.workday(common.now(), common.load_config()), "time")
        os.makedirs(tdir)
        with open(os.path.join(tdir, sid + ".jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"ts": common.now_iso(), "event": "user-prompt", "session_id": sid,
                                "source": "time-only", "ticket": None}) + "\n")
        self.run_net()
        self.assertEqual(len(self.rows()), 1)

    def test_repo_session_is_recovered(self):
        repo = _repo(self.work, "shop-api")
        self.transcript(repo, prompt="look at the login please", branch="feature/DEMO-1-selftest")  # no id: the branch
        self.run_net()
        rows = self.rows()
        self.assertEqual({r["source"] for r in rows}, {"transcript"})
        self.assertEqual({r["ticket"] for r in rows}, {"DEMO-1"})


# --------------------------------------------------------------------------- FX-8 (d) artifacts

class ArtifactScopeTests(ScopeCase):
    def _file(self, path, text="# Notes\n\n" + "analysis line\n" * 10):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_excluded_covers_ignored_and_own_folders(self):
        from chitragupta import artifacts, common
        checkout = _repo(self.work, "checkout")
        _touch(os.path.join(checkout, ".worklog-ignore"))
        cfg = common.load_config()
        for p in (os.path.join(checkout, "src", "deep", "notes.md"),            # in an ignored checkout
                  os.path.join(checkout, ".dev-home", "tickets", "plan.md"),     # nested repo inside it
                  os.path.join(self.home, "knowledge", "plan.md"),               # the data home
                  os.path.join(self.user_dir, "runtime", "x", "notes.md"),       # runtime / settings folder
                  os.path.join(os.path.dirname(common.PACKAGE_DIR), "docs", "notes.md")):  # the plugin itself
            self.assertTrue(artifacts.excluded(p, cfg), p)
        self.assertFalse(artifacts.excluded(os.path.join(self.work, "shop-api", "analysis.md"), cfg))

    def test_session_edits_in_an_ignored_checkout_are_not_filed(self):
        from chitragupta import agent, common
        checkout = _repo(self.work, "checkout")
        _touch(os.path.join(checkout, ".worklog-ignore"))
        bad = self._file(os.path.join(checkout, "chitragupta", "notes.md"))
        good = self._file(os.path.join(self.work, "out", "analysis.md"))
        a = agent.Agent()
        day, ts = common.workday(common.now(), a.cfg), common.now_iso()
        for p in (bad, good):  # as queued by a session tagged DEMO-1 working from another folder
            a.features.queue_artifact(p, "DEMO-1", day, "s1", ts, None, None, ts)
        a.features.process_artifacts()
        srcs = [r.get("source") for r in (a.store.ticket("DEMO-1").get("artifacts") or {}).values()]
        self.assertEqual([common.norm_path(s) for s in srcs], [common.norm_path(good)])


# --------------------------------------------------------------------------- O1 the home folder itself: time only

class HomeEnvCase(ScopeCase):
    def setUp(self):
        super().setUp()
        self.me = os.path.join(self.work, "me")  # stands in for the user's home folder
        os.makedirs(self.me)
        saved = {k: os.environ.get(k) for k in ("USERPROFILE", "HOME")}
        os.environ["USERPROFILE"] = os.environ["HOME"] = self.me

        def back():
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(back)


class HomeFolderTests(HomeEnvCase):
    def test_capture_mode_home_is_time(self):
        from chitragupta import common
        cfg = common.load_config()
        self.assertEqual(common.capture_mode(self.me, cfg), "time")
        self.assertEqual(common.capture_mode(self.me + os.sep, cfg), "time")
        if os.name == "nt":
            self.assertEqual(common.capture_mode(self.me.upper(), cfg), "time")
        self.assertEqual(common.capture_mode(_repo(self.me, "shop-api"), cfg), "full")  # repos under home stay full
        notes = os.path.join(self.me, "notes")
        os.makedirs(notes)
        self.assertEqual(common.capture_mode(notes, cfg), "full")  # only the exact home folder
        _touch(os.path.join(self.me, ".worklog-ignore"))
        self.assertIsNone(common.capture_mode(self.me, cfg))  # the ignore marker still wins

    def test_hook_in_home_writes_time_row_only(self):
        env = self.child_env(USERPROFILE=self.me, HOME=self.me)
        run_hook("user-prompt", {"session_id": "h1", "cwd": self.me, "user_prompt": "PRIVATE_TEXT about DEMO-3"}, env)
        run_hook("post-tool", {"session_id": "h1", "cwd": self.me, "tool_name": "Bash",
                               "tool_input": {"command": "echo PRIVATE_CMD"}, "tool_response": {}}, env)
        files = [os.path.join(dp, f) for dp, _, fs in os.walk(os.path.join(self.home, ".worklog", "raw")) for f in fs]
        self.assertEqual([os.path.basename(os.path.dirname(f)) for f in files], ["time"])
        rows = [json.loads(l) for l in rd(files[0]).splitlines()]
        self.assertEqual([(r["event"], r["ticket"], r.get("where")) for r in rows],
                         [("user-prompt", "DEMO-3", "home"), ("post-tool", None, "home")])
        self.assertNotIn("PRIVATE", rd(files[0]))

    def test_untagged_home_time_counts_as_unassigned(self):
        import datetime as dt
        from chitragupta import agent, common
        a = agent.Agent()
        day = common.workday(common.now(), a.cfg)
        six = common.day_bounds(day, a.cfg)[0] + dt.timedelta(hours=6)
        tdir = os.path.join(self.home, ".worklog", "raw", day, "time")
        os.makedirs(tdir)

        def rows(sid, where, minute0):
            out = []
            for i, ev in enumerate(("user-prompt", "post-tool", "stop")):
                r = {"ts": (six + dt.timedelta(minutes=minute0 + 2 * i)).isoformat(), "event": ev, "session_id": sid,
                     "source": "time-only", "ticket": None}
                if where:
                    r["where"] = where
                out.append(json.dumps(r))
            return "\n".join(out) + "\n"
        with open(os.path.join(tdir, "home1.jsonl"), "w", encoding="utf-8") as f:
            f.write(rows("home1", "home", 0))
        with open(os.path.join(tdir, "data1.jsonl"), "w", encoding="utf-8") as f:
            f.write(rows("data1", None, 60))  # a data-home session without a ticket: still not work
        bl = a.jwl.blocks(day)
        self.assertTrue(bl)
        self.assertEqual({b["ticket"] for b in bl}, {None})
        self.assertTrue(all(b["start"] < six + dt.timedelta(minutes=30) for b in bl), bl)


# --------------------------------------------------------------------------- O5 capture rules re-checked at read time

class ReadTimeCaptureTests(HomeEnvCase):
    def setUp(self):
        super().setUp()
        from unittest import mock
        from chitragupta import extract
        self.model_calls = []

        def fake(kind, stdin_text, cfg, timeout=300):
            self.model_calls.append(stdin_text)
            return {"items": [{"kind": "finding", "title": "LEAKED finding", "ticket": None}]}, 0.0
        p = mock.patch.object(extract, "call_claude", fake)
        p.start()
        self.addCleanup(p.stop)

    def write_raw(self, sid, cwd, repo_root=None, branch=None):
        """Full raw events, as the hook wrote them before the folder's capture rules changed."""
        import datetime as dt
        from chitragupta import common
        cfg = common.load_config()
        t0 = common.now() - dt.timedelta(minutes=40)
        day = common.workday(t0, cfg)
        evs = [("user-prompt", {"prompt": "PRIVATE_PROMPT look at DEMO-4"}),
               ("post-tool", {"tool": "Bash", "input": {"command": "echo PRIVATE_CMD " + "x" * 2000}}),
               ("stop", {"message": "PRIVATE_REPLY " + "y" * 2000})]
        p = os.path.join(self.home, ".worklog", "raw", day, sid + ".jsonl")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            for i, (ev, payload) in enumerate(evs):
                f.write(json.dumps({"ts": (t0 + dt.timedelta(minutes=3 * i)).isoformat(timespec="seconds"), "event": ev,
                                    "session_id": sid, "source": "hook", "cwd": cwd, "repo_root": repo_root,
                                    "branch": branch, "ticket": None, "payload": payload}) + "\n")
        return day

    def run_agent(self):
        from chitragupta import agent
        a = agent.Agent()
        a.ingest()
        a.run_extractions(any_size=True)
        a.refresh_fallbacks()
        return a

    def test_raw_from_a_now_ignored_folder_is_never_extracted(self):
        repo = _repo(self.work, "shop-api", branch="feature/DEMO-9-x")
        day = self.write_raw("ign1", repo, repo, "feature/DEMO-9-x")
        _touch(os.path.join(repo, ".worklog-ignore"))  # added after the events were written
        a = self.run_agent()
        self.assertEqual(self.model_calls, [])
        self.assertEqual(a.state["sessions"]["ign1"].get("pending_chars", 0), 0)
        dd = a.store.day(day)
        self.assertEqual((dd["tickets"], dd["other"], dd["fallback"]), ({}, {}, {}))
        self.assertEqual(a.day_events(day), [])

    def test_old_home_folder_raw_becomes_time_only(self):
        day = self.write_raw("home2", self.me)  # full rows from before the home folder was time-only
        a = self.run_agent()
        self.assertEqual(self.model_calls, [])
        evs = a.day_events(day)
        self.assertEqual(len(evs), 3)
        self.assertNotIn("PRIVATE", json.dumps(evs))
        self.assertEqual(evs[0].get("ticket"), "DEMO-4")  # the ticket mentioned survives, for time
        dd = a.store.day(day)
        self.assertEqual(dd["other"], {})
        self.assertEqual(dd["fallback"], {})
        self.assertGreater(dd["tickets"]["DEMO-4"]["minutes"], 0)

    def test_extraction_still_runs_for_captured_folders(self):
        repo = _repo(self.work, "shop-api", branch="feature/DEMO-9-x")
        self.write_raw("ok1", repo, repo, "feature/DEMO-9-x")
        self.run_agent()
        self.assertEqual(len(self.model_calls), 1)


if __name__ == "__main__":
    unittest.main()
