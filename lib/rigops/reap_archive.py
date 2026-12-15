"""Archive mode for reap: a tree idle past grace_days leaves a ref behind, not a directory.

Without it, uncommitted edits, unpushed commits or a local .env pin a worktree
forever. With `reaper.archive` on, such a tree that has seen no commit,
checkout or edit for grace_days is kept as a ref instead: uncommitted and
untracked files become a snapshot commit on top of HEAD, the ref
refs/rigops/reaped/<date>/<name> points at it, and every precious ignored file
the primary checkout lacks or holds differently is copied to the state
directory. Any failure keeps the tree.
"""

from __future__ import annotations

import filecmp
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterable
from datetime import date
from pathlib import Path
from typing import Any

from rigops.reap_guards import PRECIOUS_PATTERNS, precious_path
from rigops.reap_procs import log

REF_ROOT = "refs/rigops/reaped"
DAY_S = 86400
# The snapshot is the tool's commit, so it needs no identity from git config.
IDENTITY = {f"GIT_{who}_{part}": value for who in ("AUTHOR", "COMMITTER")
            for part, value in (("NAME", "rigops"), ("EMAIL", "rigops@localhost"))}

Git = Callable[..., subprocess.CompletedProcess]


def idle_past(now: float, stamps: Iterable[float | None], grace_days: int) -> bool:
    """True when the newest stamp is more than grace_days old; no stamp keeps the tree."""
    known = [s for s in stamps if s is not None]
    return bool(known) and now - max(known) > grace_days * DAY_S


def _out(git: Git, path: Path, *args: str, timeout: int,
         env: dict[str, str] | None = None) -> str | None:
    try:
        proc = git(path, *args, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return None
    return proc.stdout.rstrip("\n") if proc.returncode == 0 else None


def _mtime(path: Path) -> float | None:
    try:
        return path.lstat().st_mtime
    except OSError:
        return None


def status_paths(status: str) -> list[str]:
    """Every path in `git status --porcelain -z` output, rename sources included."""
    paths: list[str] = []
    entries = iter(status.split("\0"))
    for entry in entries:
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if "R" in entry[:2] or "C" in entry[:2]:
            source = next(entries, None)
            if source:
                paths.append(source)
    return paths


def activity_stamps(path: Path, git: Git, timeout: int) -> list[float | None] | None:
    """When the tree last saw a commit, a checkout or an edit; None when unreadable.
    The index is left out: every `git status`, this scan's own included, rewrites it."""
    status = _out(git, path, "status", "--porcelain", "-z", "-uall", timeout=timeout)
    if status is None:
        return None
    tip = _out(git, path, "log", "-1", "--format=%ct", "HEAD", timeout=timeout)
    reflog = _out(git, path, "rev-parse", "--git-path", "logs/HEAD", timeout=timeout)
    stamps = [float(tip) if tip and tip.isdigit() else None,
              _mtime(path / reflog) if reflog else None]
    for rel in status_paths(status):
        stamps.append(_mtime(path / rel) or _mtime((path / rel).parent))
    return stamps


def ignored_files(path: Path, git: Git, timeout: int) -> list[str] | None:
    out = _out(git, path, "ls-files", "-z", "-oi", "--exclude-standard", timeout=timeout)
    return None if out is None else [f for f in out.split("\0") if f]


def nested_repo(files: list[str], ignored_dirs: set[str],
                ignored_prefixes: tuple[str, ...]) -> bool:
    """An ignored nested repository has no copy anywhere else, so archive never takes it."""
    return precious_path(files, ignored_dirs, ignored_prefixes, ()) is not None


def archivable(path: Path, grace_days: int, git: Git, timeout: int,
               ignored_dirs: set[str], ignored_prefixes: tuple[str, ...]) -> bool:
    stamps = activity_stamps(path, git, timeout)
    if stamps is None or not idle_past(time.time(), stamps, grace_days):
        return False
    files = ignored_files(path, git, timeout)
    return files is not None and not nested_repo(files, ignored_dirs, ignored_prefixes)


def idle_check(archive: bool, path: Path, grace_days: int, git: Git,
               budget: Callable[[], int | None], ignored_dirs: set[str],
               ignored_prefixes: tuple[str, ...]) -> Callable[[], bool]:
    """A once-evaluated "idle past grace_days and archivable" test; False with archive off."""
    memo: list[bool] = []

    def stale() -> bool:
        if archive and not memo:
            timeout = budget()
            memo.append(bool(timeout) and archivable(path, grace_days, git, timeout,
                                                     ignored_dirs, ignored_prefixes))
        return archive and memo[0]
    return stale


def free_ref(repo: Path, name: str, today: str, git: Git, timeout: int) -> str | None:
    """First unused refs/rigops/reaped/<today>/<name>[-N]; None when git rejects the name."""
    base = f"{REF_ROOT}/{today}/{name}"
    if _out(git, repo, "check-ref-format", base, timeout=timeout) is None:
        return None
    for n in range(1, 100):
        ref = base if n == 1 else f"{base}-{n}"
        if _out(git, repo, "rev-parse", "--verify", "--quiet", ref, timeout=timeout) is None:
            return ref
    return None


def snapshot(path: Path, git: Git, timeout: int, excludes: list[str]) -> tuple[str | None, bool]:
    """(commit, whether it is new): the working tree, untracked files included, committed
    on top of HEAD through a scratch index, so the tree's own index is never touched."""
    head = _out(git, path, "rev-parse", "--verify", "HEAD", timeout=timeout)
    if not head:
        return None, False
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index"), **IDENTITY}
        tree = None
        if (_out(git, path, "read-tree", "HEAD", timeout=timeout, env=env) is not None
                and _out(git, path, "add", "-A", "--", ".", *excludes,
                         timeout=timeout, env=env) is not None):
            tree = _out(git, path, "write-tree", timeout=timeout, env=env)
        if not tree:
            return None, False
        if tree == _out(git, path, "rev-parse", "HEAD^{tree}", timeout=timeout):
            return head, False
        commit = _out(git, path, "commit-tree", tree, "-p", head, "-m",
                      f"rigops reap: uncommitted work in {path.name}", timeout=timeout, env=env)
        return commit, bool(commit)


def back_up_precious(repo: Path, path: Path, files: list[str], dest: Path,
                     patterns: Iterable[str], ignored_dirs: set[str],
                     ignored_prefixes: tuple[str, ...]) -> list[str]:
    """Copy each precious file the primary checkout lacks or holds differently. Raises OSError."""
    saved = []
    for rel in files:
        src, twin = path / rel, repo / rel
        if not precious_path([rel], ignored_dirs, ignored_prefixes, tuple(patterns)):
            continue
        if src.is_symlink() or not src.is_file():
            continue
        if twin.is_file() and filecmp.cmp(src, twin, shallow=False):
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with open(src, "rb") as fin, os.fdopen(fd, "wb") as fout:
            shutil.copyfileobj(fin, fout)
        saved.append(str(target))
    return saved


def archive_tree(repo: Path, wt: dict, git: Git, opts: Any,
                 timeout: int | None) -> tuple[bool, str]:
    """Keep a stale tree's work before its removal; False keeps the tree.
    Records the ref, whether it holds a snapshot, and the backups in wt["archived"]."""
    if timeout is None:
        return False, "archive: deadline"
    path = Path(wt["path"])
    today = date.today().isoformat()
    ref = free_ref(repo, wt["branch"] or path.name, today, git, timeout)
    if ref is None:
        return False, "archive: no usable ref name"
    if opts.dry_run:
        return True, f"archive to {ref}"
    ignored_dirs, ignored_prefixes = opts.ignored_untracked_dirs, opts.ignored_untracked_prefixes
    excludes = [f":(exclude,glob)**/{d}/**" for d in sorted(ignored_dirs)]
    excludes += [f":(exclude,glob)**/{p}*/**" for p in ignored_prefixes]
    files = ignored_files(path, git, timeout)
    commit, snapped = snapshot(path, git, timeout, excludes)
    if files is None or commit is None:
        return False, "archive: cannot snapshot the tree"
    dest = Path(opts.archive_dir) / repo.name / ref.removeprefix(f"{REF_ROOT}/")
    try:
        saved = back_up_precious(repo, path, files, dest,
                                 getattr(opts, "precious", PRECIOUS_PATTERNS),
                                 ignored_dirs, ignored_prefixes)
    except OSError as exc:
        return False, f"archive: backup failed: {exc}"
    if _out(git, repo, "update-ref", ref, commit, "", timeout=timeout) is None:
        return False, f"archive: cannot write {ref}"
    wt["archived"] = {"ref": ref, "snapshot": snapped, "backups": saved}
    log(f"ARCHIVE tree={path} ref={ref} sha={commit} snapshot={int(snapped)} "
        f"backups={len(saved)}")
    return True, f"archived to {ref}"


def restore_hint(repo: str, wt: dict) -> str:
    ref, path = wt["archived"]["ref"], wt["path"]
    hint = f"git -C {repo} worktree add --detach {path} {ref}"
    return f"{hint} && git -C {path} reset -q HEAD~1" if wt["archived"]["snapshot"] else hint
