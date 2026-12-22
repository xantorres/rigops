from __future__ import annotations

import ctypes
import os
import re
import signal
import subprocess
import time

from rigops import reap_procs
from rigops.errors import RigopsError

_ETIME_RE = re.compile(r"^(?:(?:(\d+)-)?(\d+):)?(\d+):(\d+)$")
KILL_CONFIRM_S = 2.0


def _uid() -> str:
    return str(os.getuid())


def _launchctl_list_output(label: str, strict: bool = False):
    """One `launchctl list <label>` call, parsed into (loaded, pid, exit_status).

    loaded is False (pid, exit_status both None) when the label isn't
    loaded, the command errors, or it times out. With strict, a launchctl
    that cannot run or times out raises RigopsError instead.
    """
    try:
        out = subprocess.run(
            ["launchctl", "list", label], capture_output=True, text=True, timeout=10,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        if strict:
            raise RigopsError(f"cannot ask launchd about {label}: {exc}") from exc
        return False, None, None
    if out.returncode != 0:
        return False, None, None
    pid_m = re.search(r'"PID"\s*=\s*(\d+);', out.stdout)
    exit_m = re.search(r'"LastExitStatus"\s*=\s*(-?\d+);', out.stdout)
    pid = int(pid_m.group(1)) if pid_m else None
    exit_status = int(exit_m.group(1)) if exit_m else None
    return True, pid, exit_status


def is_loaded(label: str, strict: bool = False) -> bool:
    """Whether label is currently loaded in launchd, regardless of run state."""
    loaded, _, _ = _launchctl_list_output(label, strict)
    return loaded


def job_pid(label: str):
    """Running PID for a loaded launchd label, or None if not running/not loaded."""
    _, pid, _ = _launchctl_list_output(label)
    return pid


def last_exit_status(label: str):
    """Last exit status for a loaded launchd label, or None if never run/not loaded."""
    _, _, exit_status = _launchctl_list_output(label)
    return exit_status


def job_snapshot(label: str):
    """(loaded, pid, last_exit_status) from a single `launchctl list` call.

    Callers needing more than one of is_loaded/job_pid/last_exit_status for
    the same label: three separate calls are three separate `launchctl
    list` invocations of that label, each its own point in time. This
    reads all three from one snapshot instead.
    """
    return _launchctl_list_output(label)


def kickstart(label: str) -> bool:
    try:
        out = subprocess.run(
            ["launchctl", "kickstart", f"gui/{_uid()}/{label}"],
            capture_output=True, text=True, timeout=15,
        )
        return out.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def _launchctl(*args: str) -> bool:
    try:
        out = subprocess.run(
            ["launchctl", *args], capture_output=True, text=True, timeout=15,
        )
    except (subprocess.TimeoutExpired, OSError):
        return False
    return out.returncode == 0


def bootstrap(label: str, plist_path) -> str:
    """Load a job, replacing any loaded copy; returns the domain that took it.

    A `launchctl disable`d label persists across bootout and bootstrap of a
    disabled label fails silently, so enable runs before the bootstrap too.
    """
    domains = (f"gui/{_uid()}", f"user/{_uid()}")
    for domain in domains:
        _launchctl("bootout", f"{domain}/{label}")
        _launchctl("enable", f"{domain}/{label}")
        if _launchctl("bootstrap", domain, str(plist_path)):
            _launchctl("enable", f"{domain}/{label}")
            return domain
    raise RigopsError(
        f"failed to bootstrap launchd job {label} (tried {domains[0]} and {domains[1]})"
    )


def bootout(label: str) -> None:
    for domain in (f"gui/{_uid()}", f"user/{_uid()}"):
        _launchctl("bootout", f"{domain}/{label}")


def _awake_hours(pid: int):
    """Hours since pid started, time asleep excluded; None where the kernel does not say."""
    timebase, usage = (ctypes.c_uint32 * 2)(), (ctypes.c_uint64 * 12)()
    try:
        libc = ctypes.CDLL(None)
        if libc.mach_timebase_info(timebase) or libc.proc_pid_rusage(pid, 0, usage):
            return None
    except (OSError, AttributeError):
        return None
    # rusage_info_v0 is a 16-byte uuid, then uint64 fields; the ninth is ri_proc_start_abstime.
    started_s = usage[10] * timebase[0] / timebase[1] / 1e9
    return (time.clock_gettime(time.CLOCK_UPTIME_RAW) - started_s) / 3600


def runtime_hours(pid: int):
    """Hours a live process has run with the machine awake; None if gone.

    Falls back to, and never exceeds, its wall-clock age from `ps etime`
    ([[dd-]hh:]mm:ss), so a bad kernel reading cannot make a job look older.
    """
    try:
        out = subprocess.run(
            ["ps", "-o", "etime=", "-p", str(pid)], capture_output=True, text=True, timeout=5,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    m = _ETIME_RE.match(out.stdout.strip())
    if not m:
        return None
    days, hours, minutes, seconds = (int(x) if x else 0 for x in m.groups())
    wall_h = days * 24 + hours + minutes / 60 + seconds / 3600
    awake_h = _awake_hours(pid)
    return wall_h if awake_h is None else min(wall_h, awake_h)


def _job_processes(pids: set[int], snap: dict[int, dict]) -> set[int]:
    """pids, their descendants, and everyone in a process group one of those leads."""
    tree = reap_procs._descendants(pids, snap)
    members = {pid for pid, info in snap.items() if info["pgid"] in tree}
    return reap_procs._descendants(tree | members, snap)


def _signal_each(pids: set[int], sig: int) -> None:
    for pid in sorted(pids):
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            pass  # gone, or not ours: the liveness check that follows tells which


def terminate_process_group(pid: int, grace_s: float):
    """SIGTERM a hung job's processes, SIGKILL whatever outlives grace_s.

    Returns the pids still alive afterwards (empty when all are gone), or None
    when nothing was signalled: the process table is unreadable, pid is gone,
    pid shares this process's group or has a group id of 0 or 1, or the job's
    processes include init, this process or one of its ancestors.

    Signals go to single pids, never `killpg`: a pid that leads no group keeps
    its unrelated siblings, and a child that moved to its own group is reached.
    """
    snap = reap_procs.ps_snapshot()
    if not snap or pid not in snap or snap[pid]["pgid"] in (0, 1, os.getpgrp()):
        return None
    tree = _job_processes({pid}, snap)
    if tree & reap_procs.protected_pids(snap):
        return None

    def running() -> set[int]:
        nonlocal tree
        tree = _job_processes(tree, reap_procs.ps_snapshot() or {})
        return {p for p in tree if reap_procs.process_alive(p)}

    _signal_each(tree, signal.SIGTERM)
    deadline = time.monotonic() + grace_s
    while (alive := running()) and time.monotonic() < deadline:
        time.sleep(0.5)
    deadline = time.monotonic() + KILL_CONFIRM_S
    while alive and time.monotonic() < deadline:
        _signal_each(alive, signal.SIGKILL)
        time.sleep(0.1)
        alive = running()
    return sorted(alive)


def kill_outcome(job_id: str, pid: int, alive) -> str:
    """Heal log line for what terminate_process_group returned."""
    job = f"hung job {job_id} (pid {pid})"
    if alive is None:
        return f"could not signal {job}"
    if alive:
        return f"{job} not fully stopped, still running: {', '.join(map(str, alive))}"
    return f"terminated {job}"
