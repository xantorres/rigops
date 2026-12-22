from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from rigops import launchd, reap_procs

# Real child processes wherever a signal is sent: the guards act on real pids, so
# the only trustworthy check is that a real process does or doesn't die.
GRACE_S = 0.5


def _spawn(cmd: list, **kwargs) -> subprocess.Popen:
    return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)


def _wait_gone(proc: subprocess.Popen, timeout: float) -> bool:
    # proc.poll() reaps our own child via waitpid(WNOHANG); os.kill(pid, 0)
    # can't tell a reaped-but-zombie child from a live one -- the pid stays
    # valid (and signalable) until something waits on it.
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            return True
        time.sleep(0.05)
    return False


class TerminateProcessGroupTests(unittest.TestCase):
    def test_sigterm_kills_own_pgid_child_within_grace(self):
        proc = _spawn(["sleep", "30"], start_new_session=True)
        try:
            self.assertEqual(launchd.terminate_process_group(proc.pid, GRACE_S), [])
            self.assertTrue(_wait_gone(proc, timeout=GRACE_S + 5))
        finally:
            proc.wait(timeout=5)

    def test_sigterm_ignored_child_is_sigkilled_after_grace(self):
        proc = _spawn(["sh", "-c", 'trap "" TERM; sleep 30'], start_new_session=True)
        try:
            start = time.time()
            result = launchd.terminate_process_group(proc.pid, GRACE_S)
            elapsed = time.time() - start
            self.assertEqual(result, [])
            self.assertGreaterEqual(elapsed, GRACE_S)
            self.assertTrue(_wait_gone(proc, timeout=5))
        finally:
            proc.wait(timeout=5)

    def test_group_member_ignoring_term_dies_after_leader_exits(self):
        # The member prints its pid only once TERM is ignored, so the signal
        # cannot land before the disposition is set.
        member_code = ("import os, signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                       "print(os.getpid(), flush=True); time.sleep(30)")
        leader = subprocess.Popen(
            ["sh", "-c", '"$0" -c "$1" & wait', sys.executable, member_code],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            start_new_session=True,
        )
        try:
            member = int(leader.stdout.readline())
            self.assertEqual(launchd.terminate_process_group(leader.pid, GRACE_S), [])
            self.assertFalse(reap_procs.process_alive(member))
        finally:
            # The unreaped leader pins its pid, so this group id cannot be anyone else's.
            try:
                os.killpg(leader.pid, 9)
            except (ProcessLookupError, PermissionError):
                pass
            leader.stdout.close()
            leader.wait(timeout=5)

    def test_pid_1_never_signalled(self):
        self.assertIsNone(launchd.terminate_process_group(1, GRACE_S))

    def test_pid_0_never_signalled(self):
        self.assertIsNone(launchd.terminate_process_group(0, GRACE_S))

    def test_own_pid_never_signalled(self):
        self.assertIsNone(launchd.terminate_process_group(os.getpid(), GRACE_S))

    def test_own_pgid_never_signalled(self):
        # No start_new_session: this child stays in the test runner's own
        # process group, so terminate_process_group must refuse it even
        # though its pid is neither 1, 0, nor our own.
        proc = _spawn(["sleep", "30"])
        try:
            self.assertEqual(os.getpgid(proc.pid), os.getpgid(0))
            self.assertIsNone(launchd.terminate_process_group(proc.pid, GRACE_S))
            self.assertIsNone(proc.poll())  # nothing signalled it
        finally:
            proc.terminate()
            proc.wait(timeout=5)

    def test_child_in_its_own_process_group_dies_with_the_job(self):
        child_code = ("import os, time; os.setpgid(0, 0); "
                      "print(os.getpid(), flush=True); time.sleep(30)")
        job = subprocess.Popen(
            ["sh", "-c", '"$0" -c "$1" & wait', sys.executable, child_code],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            start_new_session=True,
        )
        child = int(job.stdout.readline())
        try:
            self.assertNotEqual(os.getpgid(child), os.getpgid(job.pid))
            self.assertEqual(launchd.terminate_process_group(job.pid, GRACE_S), [])
            self.assertFalse(reap_procs.process_alive(child))
        finally:
            for pid in (child, job.pid):
                try:
                    os.kill(pid, 9)
                except ProcessLookupError:
                    pass
            job.stdout.close()
            job.wait(timeout=5)

    def test_orphan_left_in_the_job_group_dies_with_the_job(self):
        job = subprocess.Popen(
            ["sh", "-c", "(sleep 30 & echo $!); sleep 30"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            start_new_session=True,
        )
        orphan = int(job.stdout.readline())
        try:
            deadline = time.time() + 5
            tree = {orphan}
            while orphan in tree and time.time() < deadline:
                tree = reap_procs._descendants({job.pid}, reap_procs.ps_snapshot())
            self.assertNotIn(orphan, tree)
            self.assertEqual(launchd.terminate_process_group(job.pid, GRACE_S), [])
            self.assertFalse(reap_procs.process_alive(orphan))
        finally:
            try:
                os.killpg(job.pid, 9)
            except (ProcessLookupError, PermissionError):
                pass
            job.stdout.close()
            job.wait(timeout=5)

    def test_sibling_of_a_pid_that_leads_no_group_is_left_alone(self):
        leader = subprocess.Popen(
            ["sh", "-c", "sleep 30 & echo $!; sleep 30 & echo $!; wait"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            start_new_session=True,
        )
        try:
            target, sibling = (int(leader.stdout.readline()) for _ in range(2))
            self.assertEqual(launchd.terminate_process_group(target, GRACE_S), [])
            self.assertTrue(reap_procs.process_alive(sibling))
            self.assertIsNone(leader.poll())
        finally:
            os.killpg(leader.pid, 9)
            leader.stdout.close()
            leader.wait(timeout=5)

    def test_processes_still_alive_after_sigkill_are_returned(self):
        proc = _spawn(["sleep", "30"], start_new_session=True)
        try:
            with (
                mock.patch.object(reap_procs, "process_alive", return_value=True),
                mock.patch.object(launchd, "KILL_CONFIRM_S", 0.1),
            ):
                self.assertEqual(launchd.terminate_process_group(proc.pid, 0.1), [proc.pid])
        finally:
            proc.kill()
            proc.wait(timeout=5)


class TerminateRefusalTests(unittest.TestCase):
    def _refused(self, snap) -> None:
        with (
            mock.patch.object(reap_procs, "ps_snapshot", return_value=snap),
            mock.patch.object(os, "getpgid", return_value=900001),
            mock.patch.object(os, "kill") as kill,
            mock.patch.object(os, "killpg") as killpg,
        ):
            self.assertIsNone(launchd.terminate_process_group(900001, 0))
        kill.assert_not_called()
        killpg.assert_not_called()

    def test_a_job_that_is_running_this_process_is_not_signalled(self):
        self._refused({
            900001: {"ppid": 1, "pgid": 900001},
            os.getpid(): {"ppid": 900001, "pgid": os.getpgrp()},
        })

    def test_an_unreadable_process_table_signals_nothing(self):
        self._refused(None)


class RuntimeHoursTests(unittest.TestCase):
    def _runtime(self, etime: str, awake_h):
        ps = subprocess.CompletedProcess([], 0, stdout=f"{etime}\n", stderr="")
        with (
            mock.patch.object(subprocess, "run", return_value=ps),
            mock.patch.object(launchd, "_awake_hours", return_value=awake_h),
        ):
            return launchd.runtime_hours(4242)

    def test_hours_asleep_do_not_count(self):
        self.assertEqual(self._runtime("10:48:00", 0.4), 0.4)

    def test_wall_clock_age_when_awake_time_is_unknown(self):
        self.assertEqual(self._runtime("01-10:30:00", None), 34.5)

    def test_never_more_than_the_wall_clock_age(self):
        self.assertEqual(self._runtime("02:00:00", 500.0), 2.0)

    def test_none_once_the_process_is_gone(self):
        self.assertIsNone(self._runtime("", None))

    def test_awake_hours_are_unknown_without_the_kernel_call(self):
        with mock.patch.object(ctypes, "CDLL", return_value=object()):
            self.assertIsNone(launchd._awake_hours(os.getpid()))

    @unittest.skipUnless(sys.platform == "darwin", "reads the macOS kernel")
    def test_awake_hours_track_a_fresh_process(self):
        proc = _spawn(["sleep", "30"])
        try:
            time.sleep(1)
            self.assertAlmostEqual(launchd._awake_hours(proc.pid) * 3600, 1, delta=5)
        finally:
            proc.kill()
            proc.wait(timeout=5)
        self.assertIsNone(launchd._awake_hours(proc.pid))


if __name__ == "__main__":
    unittest.main()
