"""A lock left behind by a process that was killed is free at once; every other lock waits as before (stdlib unittest,
synthetic data only; the holders are real processes of this Python that the test itself starts and stops).
"""
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from tests.support import Isolated, write_config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOLDER = r"""
import sys, time
from chitragupta.agent import Lock
lock = Lock(*sys.argv[1:])
print("held" if lock.acquire() else "busy", flush=True)
time.sleep(120)
"""
KNOWS_START = os.name == "nt" or sys.platform.startswith("linux")


class LockHolder(Isolated, unittest.TestCase):
    def setUp(self):
        self.isolate()
        write_config(self.home, {"ticket_prefixes": ["ABC"], "github_remote": "", "push_enabled": False})

    def holder(self, *name):
        """A running process that holds the lock."""
        p = subprocess.Popen([sys.executable, "-c", HOLDER, *name], cwd=ROOT, stdout=subprocess.PIPE, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(self.stop, p)
        self.assertEqual(p.stdout.readline().strip(), "held")
        return p

    def stop(self, p):
        """Killed, as the scheduler stops a run at its time limit: nothing in it gets to release the lock."""
        p.kill()
        p.wait()

    def lock(self, *args):
        from chitragupta import agent
        lock = agent.Lock(*args)
        self.addCleanup(lock.release)
        return lock

    def token(self, **over):
        """The agent lock, taken by this process, with fields of its token replaced."""
        lock = self.lock()
        self.assertTrue(lock.acquire())
        names = ("pid", "at", "rand", "space", "start")
        parts = dict(zip(names, lock.token.split(" ")))
        self.assertEqual(len(parts), 5, lock.token)
        text = " ".join(str(dict(parts, **over)[n]) for n in names)
        self.write(lock.path, text)
        return lock.path

    def write(self, path, text):
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def ended_pid(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        return p.pid

    # ---- the run that was killed
    def test_the_lock_of_a_killed_run_is_free_at_once(self):
        p = self.holder()
        self.assertFalse(self.lock().acquire())  # it still runs
        self.stop(p)
        lock = self.lock()
        self.assertTrue(lock.acquire())
        self.assertTrue(lock.held())
        self.assertFalse(self.lock().acquire())  # and is an ordinary lock again

    def test_the_next_background_run_does_the_work_and_says_why(self):
        from chitragupta import agent, common, ticklog
        p = self.holder()
        with mock.patch.object(agent.Agent, "tick") as tick:
            self.assertEqual(agent.cmd_tick(), 0)
            tick.assert_not_called()
            self.stop(p)
            self.assertEqual(agent.cmd_tick(), 0)
            tick.assert_called_once_with()
        self.assertEqual([r["outcome"] for r in ticklog.recent()], ["skipped-busy", "ok"])
        self.assertIn("ended without finishing", common.read_text(common.wl("logs", "agent.log")))
        self.assertFalse(os.path.exists(common.wl("locks", "agent.lock")))

    def test_the_other_locks_are_free_too(self):
        from chitragupta import dbstore
        self.stop(self.holder(dbstore.LOCK_NAME))
        with dbstore.lock(wait_s=0):
            pass

    @unittest.skipUnless(KNOWS_START, "this system doesn't say when a process started")
    def test_a_later_process_with_the_same_number_is_not_the_holder(self):
        self.token(start="1")
        self.assertTrue(self.lock().acquire())

    # ---- when it isn't certain, the stale limit decides as before
    def waits(self, path):
        from chitragupta import agent
        self.assertFalse(self.lock().acquire())
        old = time.time() - agent.LOCK_STALE_S - 60
        os.utime(path, (old, old))
        self.assertTrue(self.lock().acquire())

    def test_another_machines_lock_waits(self):
        """Windows and WSL, or two computers on one folder: the number says nothing about a process here."""
        self.waits(self.token(pid=self.ended_pid(), space="0" * 12))

    def test_a_lock_that_does_not_name_its_machine_waits(self):
        self.waits(self.token(pid=self.ended_pid(), space="-"))

    def test_an_earlier_versions_lock_waits(self):
        path = self.token()
        self.write(path, "%d 2026-01-05T10:00:00+00:00 00c0ffee" % self.ended_pid())
        self.waits(path)

    def test_a_running_process_that_does_not_say_when_it_started_keeps_its_lock(self):
        self.waits(self.token(start="-"))

    def test_a_lock_taken_over_meanwhile_is_left_alone(self):
        from chitragupta.safety import commands
        path = self.token(pid=self.ended_pid())

        def taken(pid):  # while this run looks at the old holder, another one takes the lock
            self.write(path, "another run")
            return None
        with mock.patch.object(commands, "process_start", side_effect=taken):
            self.assertFalse(self.lock().acquire())
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "another run")

    # ---- the process check itself
    def test_process_start(self):
        from chitragupta.safety import commands
        mine = commands.process_start(os.getpid())
        self.assertIsInstance(mine, str)
        self.assertEqual(commands.process_start(os.getpid()), mine)
        self.assertEqual(bool(mine), KNOWS_START)
        p = self.holder()
        self.assertIsNotNone(commands.process_start(p.pid))
        self.assertIsNone(p.poll())  # looking never disturbs it
        self.stop(p)
        self.assertIsNone(commands.process_start(p.pid))  # also on Windows, where `p` still has it open
        for pid in (0, -1):
            self.assertEqual(commands.process_start(pid), "")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux keeps an ended child until its parent asks")
    def test_an_ended_child_nobody_waited_for_has_ended(self):
        from chitragupta.safety import commands
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        self.addCleanup(p.wait)
        os.waitid(os.P_PID, p.pid, os.WEXITED | os.WNOWAIT)
        self.assertIsNone(commands.process_start(p.pid))


if __name__ == "__main__":
    unittest.main()
