"""Stable runtime: copy, launcher, `current`, pruning, never-downgrade. Temp user folder only."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.support import PY, ROOT, Isolated, rd, rmtree, wr


def fake_plugin(root, version, extra=None):
    """<root>/chitragupta (version), <root>/hooks/run.py, <root>/user-skill/chitragupta/SKILL.md, a __pycache__."""
    pkg = os.path.join(root, "chitragupta")
    os.makedirs(os.path.join(pkg, "__pycache__"))
    os.makedirs(os.path.join(root, "hooks"))
    os.makedirs(os.path.join(root, "user-skill", "chitragupta"))
    wr(os.path.join(pkg, "__init__.py"), '__version__ = "%s"\n' % version)
    wr(os.path.join(pkg, "mod.py"), extra or "X = 1\n")
    wr(os.path.join(pkg, "__pycache__", "mod.cpython-313.pyc"), "junk")
    wr(os.path.join(root, "hooks", "run.py"), "# launcher %s\n" % version)
    wr(os.path.join(root, "user-skill", "chitragupta", "SKILL.md"), "---\nname: chitragupta\n---\n")
    return pkg


class RuntimeTests(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        from chitragupta import runtime
        self.rt = runtime
        self.src = tempfile.mkdtemp(prefix="cg-plugin-")
        self.addCleanup(rmtree, self.src)

    def tearDown(self):
        self.restore()

    def rtp(self, *p):
        return os.path.join(self.user_dir, "runtime", *p)

    def test_install_copies_package_launcher_skill_and_current(self):
        pkg = fake_plugin(self.src, "0.2.0")
        res = self.rt.install(pkg)
        self.assertTrue(res["changed"])
        self.assertEqual(rd(self.rtp("current")).strip(), "0.2.0")
        self.assertEqual(rd(self.rtp("run.py")), "# launcher 0.2.0\n")
        self.assertTrue(os.path.isfile(self.rtp("0.2.0", "chitragupta", "mod.py")))
        self.assertTrue(os.path.isfile(self.rtp("0.2.0", "user-skill", "chitragupta", "SKILL.md")))
        self.assertFalse(os.path.exists(self.rtp("0.2.0", "chitragupta", "__pycache__")))
        again = self.rt.install(pkg)  # idempotent
        self.assertFalse(again["changed"])
        wr(os.path.join(pkg, "mod.py"), "X = 2\n")  # same version, new content -> recopied
        third = self.rt.install(pkg)
        self.assertTrue(third["copied"])
        self.assertEqual(rd(os.path.join(third["path"], "chitragupta", "mod.py")), "X = 2\n")
        self.assertEqual([d for d in os.listdir(self.rtp()) if d.startswith(".")], [])  # no temp leftovers

    def test_keeps_newest_two(self):
        for v in ("0.0.1", "0.0.3", "0.0.2", "test"):
            os.makedirs(self.rtp(v, "chitragupta"))
            wr(self.rtp(v, "chitragupta", "__init__.py"), "")
        wr(self.rtp("current"), "0.0.3\n")
        self.rt.install(fake_plugin(self.src, "0.2.0"))
        self.assertEqual(sorted(self.rt.versions()), ["0.0.3", "0.2.0"])

    def test_never_downgrades_unless_forced(self):
        newer = tempfile.mkdtemp(prefix="cg-plugin-")
        self.addCleanup(rmtree, newer)
        self.rt.install(fake_plugin(newer, "9.0.0"))
        res = self.rt.install(fake_plugin(self.src, "0.2.0"))
        self.assertTrue(res.get("kept_newer"))
        self.assertEqual(rd(self.rtp("current")).strip(), "9.0.0")
        self.rt.install(os.path.join(self.src, "chitragupta"), force=True)
        self.assertEqual(rd(self.rtp("current")).strip(), "0.2.0")

    def test_needs_refresh(self):
        self.assertTrue(self.rt.needs_refresh())  # nothing installed
        self.rt.install()
        self.assertFalse(self.rt.needs_refresh())
        wr(self.rtp("current"), "test\n")  # a test / dev copy is older than any release
        self.assertTrue(self.rt.needs_refresh())
        wr(self.rtp("current"), "99.0.0\n")
        os.makedirs(self.rtp("99.0.0", "chitragupta"))
        self.assertFalse(self.rt.needs_refresh())

    def test_differs_same_version_other_files(self):
        """A checkout can change without a version bump. The worker and doctor must agree on the difference."""
        pkg = fake_plugin(self.src, "0.2.0")
        self.assertFalse(self.rt.differs(pkg))  # nothing installed yet: the ordinary runtime row covers it
        self.rt.install(pkg)
        self.assertFalse(self.rt.differs(pkg))
        self.assertFalse(self.rt.differs(self.rtp("0.2.0", "chitragupta")))  # the runtime copy itself
        wr(os.path.join(pkg, "mod.py"), "X = 2\n")
        self.assertTrue(self.rt.differs(pkg))
        wr(os.path.join(pkg, "__init__.py"), '__version__ = "0.3.0"\n')  # a new version: needs_refresh's job
        self.assertFalse(self.rt.differs(pkg))
        wr(os.path.join(pkg, "__init__.py"), '__version__ = "0.2.0"\n')
        self.rt.install(pkg)
        self.assertFalse(self.rt.differs(pkg))

    def test_install_from_a_runtime_copy_keeps_its_launcher(self):
        self.rt.install(fake_plugin(self.src, "0.2.0"))
        res = self.rt.install(self.rtp("0.2.0", "chitragupta"))
        self.assertFalse(res["changed"])
        self.assertEqual(rd(self.rtp("run.py")), "# launcher 0.2.0\n")

    def test_manifest_inputs_and_no_churn(self):
        pkg = fake_plugin(self.src, "0.6.0")
        base = Path(self.src)
        for name in ("chitragupta/dashboard/app/pages/page.js", "chitragupta/prompts/test.md",
                     "third_party/test/index.js"):
            path = base / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"aa")
        result = self.rt.install(pkg)
        for name in ("hooks/run.py", "chitragupta/dashboard/app/pages/page.js", "chitragupta/prompts/test.md",
                     "user-skill/chitragupta/SKILL.md", "third_party/test/index.js"):
            with self.subTest(name=name):
                path = base / name
                stamp = path.stat()
                path.write_bytes(b"b" * stamp.st_size)
                os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                self.assertTrue(self.rt.differs(pkg))
                before = result
                result = self.rt.install(pkg, automatic=True)
                self.assertNotEqual(result["build_id"], before["build_id"])
                dest = Path(self.rtp("run.py")) if name == "hooks/run.py" else Path(result["path"]) / name
                self.assertEqual(dest.read_bytes(), path.read_bytes())
                self.assertEqual(result["copied"], name != "hooks/run.py")
                self.assertEqual(result["launcher_updated"], name == "hooks/run.py")
        new = base / "third_party/test/new.js"
        renamed = new.with_name("renamed.js")
        for change in (lambda: new.write_bytes(b"aa"), lambda: new.rename(renamed), renamed.unlink):
            change()
            result = self.rt.install(pkg, automatic=True)
            self.assertTrue(result["changed"])
            self.assertFalse(self.rt.differs(pkg))
        for name in ("__pycache__/x", "cached.pyc", "cached.pyo", "cached.tmp"):
            (Path(pkg) / name).write_bytes(b"ignore")
        def snapshot():
            return {p: p.stat().st_mtime_ns for p in Path(self.rtp()).rglob("*") if p.is_file()}
        before = snapshot()
        with mock.patch.object(self.rt.paths, "copytree", side_effect=AssertionError("recopy")):
            for _ in range(2):
                self.assertFalse(self.rt.install(pkg, automatic=True)["changed"])
        self.assertEqual(before, snapshot())

    def test_disk_damage_and_conflicting_sources(self):
        pkg = fake_plugin(self.src, "0.6.0")
        other = tempfile.mkdtemp(prefix="cg-other-")
        self.addCleanup(rmtree, other)
        second = fake_plugin(other, "0.6.0", "X = 9\n")
        result = self.rt.install(pkg)
        for name in ("chitragupta/mod.py", "user-skill/chitragupta/SKILL.md", "run.py"):
            target = Path(self.rtp("run.py")) if name == "run.py" else Path(result["path"]) / name
            target.unlink()
            self.assertTrue(self.rt.differs(pkg))
            result = self.rt.install(pkg, automatic=True)
            self.assertTrue(result["changed"])
            self.assertFalse(self.rt.differs(pkg))
        Path(result["path"], "in-use").unlink()
        self.assertEqual(self.rt.status(pkg)["component"], "generation marker")
        self.assertTrue(self.rt.install(pkg, automatic=True)["changed"])
        self.assertEqual(self.rt.status(second)["state"], "conflict")
        self.assertTrue(self.rt.install(second, automatic=True)["conflict"])
        self.assertFalse(self.rt.differs(pkg))
        self.rt.install(second)
        self.assertTrue(self.rt.install(pkg, automatic=True)["conflict"])
        self.assertFalse(self.rt.differs(second))

    def test_legacy_adoption_and_self_comparison(self):
        pkg = fake_plugin(self.src, "0.6.0")
        self.rt.install(pkg)
        os.remove(self.rtp("0.6.0", "build.json"))
        wr(os.path.join(pkg, "mod.py"), "X = 2\n")
        result = self.rt.install(pkg, automatic=True)
        self.assertTrue(result["changed"])
        own = os.path.join(result["path"], "chitragupta")
        self.assertFalse(self.rt.install(own, automatic=True)["changed"])
        self.assertEqual(self.rt.status(own)["state"], "installed")
        self.assertIn("checkout", self.rt.status(own)["detail"])
        wr(os.path.join(own, "mod.py"), "X = 3\n")
        self.assertEqual(self.rt.status(own)["state"], "mismatch")
        self.assertFalse(self.rt.install(own, automatic=True)["changed"])
        self.assertTrue(self.rt.differs(pkg))

    def test_newer_with_missing_launcher_is_never_downgraded(self):
        pkg = fake_plugin(self.src, "9.0.0")
        self.rt.install(pkg)
        os.remove(self.rtp("run.py"))
        self.assertTrue(self.rt.install().get("kept_newer"))
        self.assertEqual(self.rt.current_version(), "9.0.0")
        self.assertEqual(self.rt.status()["state"], "newer")
        self.assertIn("launcher", self.rt.status()["detail"])
        self.assertFalse(os.path.exists(self.rtp("run.py")))
        self.assertTrue(self.rt.install(force=True)["changed"])

    def test_unreadable_or_incomplete_source_preserves_previous(self):
        pkg = fake_plugin(self.src, "0.6.0")
        result = self.rt.install(pkg)
        with mock.patch("os.scandir", side_effect=PermissionError):
            self.assertRaises(OSError, self.rt.install, pkg)
            self.assertEqual(self.rt.status(pkg)["state"], "unavailable")
        os.remove(os.path.join(self.src, "hooks", "run.py"))
        wr(os.path.join(pkg, "mod.py"), "B")
        with self.assertRaises((OSError, RuntimeError)):
            self.rt.install(pkg)
        self.assertEqual(rd(os.path.join(result["path"], "chitragupta", "mod.py")), "X = 1\n")

    def test_bad_descriptor_needs_explicit_selection(self):
        pkg = fake_plugin(self.src, "0.6.0")
        self.rt.install(pkg)
        descriptor = self.rtp("0.6.0", "build.json")
        wr(descriptor, "{")
        self.assertEqual(self.rt.status(pkg)["state"], "unavailable")
        self.assertRaises(ValueError, self.rt.install, pkg, automatic=True)
        self.assertEqual(rd(descriptor), "{")
        self.assertTrue(self.rt.install(pkg)["verified"])
        self.assertEqual(self.rt.status(pkg)["state"], "verified")

    def test_busy_tick_and_lost_publisher(self):
        from chitragupta import agent
        pkg = fake_plugin(self.src, "0.6.0")
        self.rt.install(pkg)
        wr(os.path.join(pkg, "mod.py"), "B")
        tick = agent.Lock()
        self.assertTrue(tick.acquire())
        try:
            with self.assertRaises(RuntimeError):
                self.rt.install(pkg)
            self.assertTrue(tick.held())
        finally:
            tick.release()
        with self.rt.publication_lock():
            with self.assertRaises(TimeoutError):
                self.rt.install(pkg)
        self.assertTrue(self.rt.differs(pkg))
        self.assertTrue(self.rt.install(pkg)["changed"])

    def test_the_lock_of_a_killed_tick_does_not_hold_up_an_install(self):
        from chitragupta import agent
        pkg = fake_plugin(self.src, "0.6.0")
        self.rt.install(pkg)
        wr(os.path.join(pkg, "mod.py"), "B")
        left = "import os; from chitragupta.agent import Lock; os._exit(0 if Lock().acquire() else 1)"
        subprocess.run([PY, "-c", left], cwd=ROOT, check=True)
        path = agent.Lock().path
        self.assertTrue(os.path.exists(path))
        self.assertTrue(self.rt.install(pkg)["changed"])
        self.assertTrue(os.path.exists(path))  # the next run takes it over; an install never touches it

    def test_staging_failures_retry(self):
        pkg = fake_plugin(self.src, "0.6.0")
        result = self.rt.install(pkg)
        old = rd(self.rtp("run.py"))
        wr(os.path.join(pkg, "mod.py"), "B")
        wr(os.path.join(self.src, "hooks", "run.py"), "# B\n")
        copytree = self.rt.paths.copytree
        write = self.rt.paths.write_bytes

        def mutate(*a, **kw):
            copytree(*a, **kw)
            wr(os.path.join(pkg, "mod.py"), "C")

        def fail_launcher(path, *a, **kw):
            if path == self.rtp("run.py"):
                raise PermissionError("locked")
            return write(path, *a, **kw)

        for operation, fail in (("copytree", OSError("disk")), ("copytree", mutate),
                                ("write_bytes", fail_launcher), ("replace", PermissionError("sharing violation"))):
            with self.subTest(operation=operation), mock.patch.object(self.rt.paths, operation, side_effect=fail):
                wr(os.path.join(pkg, "mod.py"), "B")
                with self.assertRaises((OSError, RuntimeError)):
                    self.rt.install(pkg)
                self.assertEqual(rd(self.rtp("run.py")), old)
                self.assertEqual(rd(self.rtp("current")).strip(), "0.6.0")
                self.assertEqual(rd(os.path.join(result["path"], "chitragupta", "mod.py")), "X = 1\n")
        self.assertTrue(self.rt.install(pkg)["changed"])
        self.assertFalse(self.rt.differs(pkg))

    def test_transient_sharing_violation_and_failed_switch(self):
        pkg = fake_plugin(self.src, "0.6.0")
        self.rt.install(pkg)
        wr(os.path.join(pkg, "mod.py"), "B")
        replace = os.replace
        retries = []

        def locked(src, dst):
            if os.path.basename(src).startswith("stage-") and len(retries) < 2:
                retries.append(dst)
                exc = OSError("brief sharing violation")
                exc.winerror = 32
                raise exc
            replace(src, dst)

        with mock.patch("os.replace", side_effect=locked), mock.patch("time.sleep"):
            self.assertTrue(self.rt.install(pkg)["changed"])
        self.assertEqual(len(retries), 2)
        old = rd(self.rtp("run.py"))
        wr(os.path.join(pkg, "__init__.py"), '__version__ = "0.7.0"\n')
        wr(os.path.join(self.src, "hooks", "run.py"), "# new launcher\n")
        write = self.rt.paths.write_bytes

        def fail_current(path, data):
            if path == self.rtp("current"):
                raise PermissionError
            write(path, data)

        with mock.patch.object(self.rt.paths, "write_bytes", side_effect=fail_current):
            self.assertRaises(PermissionError, self.rt.install, pkg)
        self.assertEqual(rd(self.rtp("run.py")), old)
        self.assertEqual(self.rt.current_version(), "0.6.0")
        self.assertEqual(self.rt.versions(), ["0.6.0"])
        self.assertEqual(self.rt.install(pkg)["version"], "0.7.0")

    def test_optional_tree_absent_and_one_scan_when_unchanged(self):
        pkg = fake_plugin(self.src, "0.6.0")
        shutil.rmtree(os.path.join(self.src, "user-skill"))
        self.rt.install(pkg)
        builds = self.rt.runtimebuild
        with mock.patch.object(builds, "scan", wraps=builds.scan) as scans:
            self.assertFalse(self.rt.install(pkg, automatic=True)["changed"])
            self.assertEqual(scans.call_count, 2)  # source and disk
        wr(os.path.join(pkg, "mod.py"), "B")
        with mock.patch.object(builds, "scan", wraps=builds.scan) as scans:
            self.rt.install(pkg, automatic=True)
            self.assertEqual(scans.call_count, 4)  # source, disk, independent stage and final source

    def test_real_package_runs_from_the_runtime(self):
        res = self.rt.install()
        self.assertTrue(os.path.isfile(self.rtp(res["version"], "chitragupta", "__main__.py")))
        p = subprocess.run([PY, "-B", self.rtp("run.py"), "migrate", "--dry-run"], capture_output=True, text=True,
                           env=self.child_env(), timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('"dry_run": true', p.stdout)


class RuntimeLifecycle(Isolated, unittest.TestCase):
    """Run the shipped launchers out of tree. Only the disposable plugin has a marker or a stub tick."""

    def setUp(self):
        from tests import support
        from tests.test_dashboard import free_port
        from chitragupta import dashboard
        self.isolate()
        self.dashboard = dashboard
        self.port = free_port()
        self.src = tempfile.mkdtemp(prefix="cg plugin ")
        self.addCleanup(rmtree, self.src)
        for tree in ("chitragupta", "hooks", "third_party", "user-skill"):
            shutil.copytree(os.path.join(support.ROOT, tree), os.path.join(self.src, tree),
                            ignore=shutil.ignore_patterns("__pycache__"))
        self.plugin = os.path.join(self.src, "hooks", "run.py")
        self.stable = os.path.join(self.user_dir, "runtime", "run.py")
        self.env = self.child_env(CHITRAGUPTA_DASHBOARD_PORT=str(self.port), CHITRAGUPTA_DASHBOARD="1",
                                  CHITRAGUPTA_CLAUDE_DIR=self.claude_dir)
        self.env.pop("PYTHONPATH", None)
        self.env.pop("CHITRAGUPTA_NO_MAINTENANCE")
        support.write_config(self.home, {"dashboard": {"autostart": True}, "paths": {"pythonw": PY}})
        for path, anchor in (("plugin.py", 'return {"version": __version__, "set_up"'),
                             ("dashboard/server.py", 'return {"app": APP, "version"')):
            file = os.path.join(self.src, "chitragupta", path)
            contents = rd(file)
            self.assertIn(anchor, contents)
            wr(file, contents.replace(anchor, anchor.replace('return {', 'from chitragupta import MARKER\n'
                                      + ('        ' if path.startswith('dashboard') else '    ')
                                      + 'return {"marker": MARKER, '), 1))
        agent = os.path.join(self.src, "chitragupta", "agent.py")
        wr(agent, rd(agent).replace('def cmd_tick(force=False):', '''def cmd_tick(force=False):
    from chitragupta import MARKER
    common.append_line(common.wl("ticks.txt"), MARKER)
    return 0'''))
        self.marker = os.path.join(self.src, "chitragupta", "__init__.py")
        self.original = rd(self.marker)
        self.edit("A")
        self.a = self.cli(self.plugin, "runtime", "install")
        self.proc = subprocess.Popen([PY, "-B", self.stable, "dashboard", "serve"], cwd=self.home,
                                     env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.stop_owned)
        self.dashboard._wait_state(self.port, ("ours",), 10)
        self.assertEqual(self.observed(), ("A", "A", "A"))
        self.before = self.health()
        self.assertEqual(self.before["pid"], self.proc.pid)
        self.edit("B")

    def edit(self, value):
        st = os.stat(self.marker)
        wr(self.marker, self.original + '\nMARKER = "%s"\n' % value)
        os.utime(self.marker, ns=(st.st_atime_ns, st.st_mtime_ns))

    def cli(self, launcher, *args):
        p = subprocess.run([PY, "-B", launcher, *args], cwd=self.home, env=self.env,
                           capture_output=True, text=True, encoding="utf-8", timeout=40)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        return json.loads(p.stdout) if p.stdout.strip() else None

    def stop_owned(self):
        try:
            h = self.dashboard.probe(self.port, 1.5).get("health", {})
            if h.get("home") == self.home and h.get("marker") in ("A", "B"):
                self.assertTrue(self.dashboard.stop(self.port)["stopped"])
        finally:
            if self.proc.poll() is None:
                self.proc.terminate()
            self.proc.wait(10)
        self.assertEqual(self.dashboard.probe(self.port)["state"], "down")

    def health(self):
        return self.dashboard.probe(self.port, 1.5)["health"]

    def observed(self):
        statuses = [self.cli(launcher, "plugin", "status", "--json") for launcher in (self.plugin, self.stable)]
        self.assertEqual({s["version"] for s in statuses}, {self.a["version"]})
        return statuses[0]["marker"], statuses[1]["marker"], self.health()["marker"]

    def verify_b(self):
        self.assertEqual(self.observed(), ("B", "B", "B"))
        self.proc.wait(10)
        h = self.health()
        self.assertNotEqual(h["pid"], self.before["pid"])
        self.assertNotEqual(h["build_id"], self.before["build_id"])
        self.assertEqual(h["version"], self.before["version"])
        self.assertEqual(h["build_id"], self.cli(self.stable, "runtime", "status", "--json")["build_id"])
        self.cli(self.plugin, "plugin", "maintain")
        self.assertEqual(self.cli(self.stable, "dashboard", "ensure", "--json")["status"], "running")
        self.assertEqual(self.health(), h)

    def test_plugin_worker_updates_stable_and_live_dashboard(self):
        self.cli(self.plugin, "plugin", "maintain")
        self.verify_b()

    def test_crash_after_promotion_and_process_contention(self):
        from chitragupta import runtime
        with runtime.publication_lock() as held:
            loser = subprocess.run([PY, "-B", self.plugin, "runtime", "install"], cwd=self.home,
                                   env=self.env, capture_output=True, text=True, timeout=30)
            self.assertEqual(loser.returncode, 1, loser.stderr)
            self.assertIn("publication", loser.stdout)
            self.assertTrue(held())
        # Simulate process death after the staged candidate has moved, before switching the descriptor.
        crash = """
import os, sys
sys.path.insert(0, sys.argv[1])
from chitragupta import runtime
original = runtime.paths.replace
def interrupt(*args, **kwargs):
    original(*args, **kwargs)
    os._exit(77)
runtime.paths.replace = interrupt
runtime.install()
"""
        p = subprocess.run([PY, "-B", "-c", crash, self.src], cwd=self.home, env=self.env,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 77, p.stderr)
        self.assertEqual(self.observed(), ("B", "A", "A"))
        self.assertEqual(runtime.status()["state"], "interrupted")
        self.cli(self.plugin, "plugin", "maintain")
        self.verify_b()
        dirs = list(Path(self.stable).parent.joinpath(self.a["version"]).glob("g-*"))
        self.assertEqual(len(dirs), 1)

    def test_live_generation_survives_pruning_until_exit(self):
        from chitragupta import runtime
        pkg = os.path.join(self.src, "chitragupta")
        first = runtime.install(pkg)
        # Start B, then install another revision while B is serving. It must retain its own static files.
        self.cli(self.stable, "dashboard", "ensure", "--json")
        self.proc.wait(10)
        self.assertEqual(self.health()["marker"], "B")
        self.edit("A")
        runtime.install(pkg)
        self.assertTrue(Path(first["path"], "chitragupta", "dashboard", "server.py").is_file())
        self.assertEqual(self.observed(), ("A", "A", "B"))
        self.cli(self.stable, "dashboard", "ensure", "--json")
        self.assertEqual(self.observed(), ("A", "A", "A"))
        # On Windows the server can release its port just before Python closes the read handle.
        for _ in range(20):
            self.assertFalse(runtime.install(pkg)["copied"])
            if not Path(first["path"]).exists():
                break
            time.sleep(0.05)
        self.assertFalse(Path(first["path"]).exists())

    def test_scheduled_and_loop_children_cross_update(self):
        from chitragupta import agent, common, scheduler
        self.env["CHITRAGUPTA_DASHBOARD"] = "0"
        argv = scheduler.job_argv()
        self.assertEqual(argv[1:], [self.stable, "agent", "tick", "--from-task"])
        self.cli(*argv[1:])
        self.assertEqual(rd(common.wl("ticks.txt")).splitlines(), ["A"])

        def between(interval):
            self.assertEqual(interval, 7)
            self.assertEqual(rd(common.wl("ticks.txt")).splitlines(), ["A", "A"])
            self.cli(self.plugin, "plugin", "maintain")

        with mock.patch.dict(os.environ, self.env), mock.patch.object(scheduler, "register") as register:
            self.assertEqual(agent.cmd_loop(max_ticks=2, interval=7, sleep=between), 0)
            register.assert_not_called()
        self.cli(*argv[1:])
        self.assertEqual(rd(common.wl("ticks.txt")).splitlines(), ["A", "A", "B", "B"])

    def test_activation_failure_and_concurrent_launcher(self):
        from chitragupta import runtime
        original = runtime.paths.write_bytes
        launcher = Path(self.stable).read_bytes()
        Path(self.plugin).write_bytes(launcher + b"\n# launcher change\n")
        observed = []

        def fail_at_switch(path, data, **kwargs):
            if os.path.basename(path) == "build.json":
                observed.append(self.observed())
                raise PermissionError("descriptor locked")
            return original(path, data, **kwargs)

        with mock.patch.object(runtime.paths, "write_bytes", side_effect=fail_at_switch):
            with self.assertRaises(PermissionError):
                runtime.install(os.path.join(self.src, "chitragupta"))
        self.assertEqual(observed, [("B", "A", "A")])
        self.assertEqual(Path(self.stable).read_bytes(), launcher)
        self.assertEqual(self.observed(), ("B", "A", "A"))
        self.cli(self.plugin, "plugin", "maintain")
        self.verify_b()

    def test_explicit_install_then_ensure(self):
        self.cli(self.plugin, "runtime", "install")
        self.assertEqual(self.observed(), ("B", "B", "A"))
        self.assertEqual(self.health(), self.before)
        result = self.cli(self.stable, "dashboard", "ensure", "--json")
        self.assertEqual((result["status"], self.observed()), ("replaced", ("B", "B", "B")))
        self.verify_b()


if __name__ == "__main__":
    unittest.main()
