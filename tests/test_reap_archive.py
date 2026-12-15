from __future__ import annotations

import contextlib
import io
import os
import stat
import subprocess
import time
import types
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from rigops import reap, reap_archive

from tests.test_reap import GitFixtureTestCase, _init_repo, _rev_parse, _run_git

DAY = 86400
NOW = 1_000_000_000.0

IDLE_CASES = [
    ("no stamp is unknown activity", [], False),
    ("only unreadable stamps", [None, None], False),
    ("everything older than grace", [NOW - 9 * DAY, NOW - 5 * DAY], True),
    ("exactly at grace is still active", [NOW - 4 * DAY], False),
    ("one recent edit among old commits", [NOW - 30 * DAY, NOW - DAY], False),
    ("a stamp from the future", [NOW - 30 * DAY, NOW + DAY], False),
]


class IdlePastTests(unittest.TestCase):
    def test_table(self):
        for name, stamps, expected in IDLE_CASES:
            with self.subTest(name):
                self.assertEqual(reap_archive.idle_past(NOW, stamps, 4), expected)


class StatusPathsTests(unittest.TestCase):
    def test_rename_source_and_untracked_paths_are_listed(self):
        status = "R  new.txt\0old.txt\0 M a.txt\0?? dir/b.txt\0"
        self.assertEqual(reap_archive.status_paths(status),
                         ["new.txt", "old.txt", "a.txt", "dir/b.txt"])


class ArchiveFixture(GitFixtureTestCase):
    """Every commit is ten days old; _age_tree makes a tree's files and reflog match."""

    def setUp(self):
        super().setUp()
        old = f"{int(time.time()) - 10 * DAY} +0000"
        os.environ["GIT_AUTHOR_DATE"] = old
        os.environ["GIT_COMMITTER_DATE"] = old
        self.repo = self.tmp / "repo"
        _init_repo(self.repo)
        (self.repo / ".gitignore").write_text(".env\n")
        _run_git(["add", ".gitignore"], self.repo)
        _run_git(["commit", "-m", "ignore"], self.repo)

    def _tree(self, name: str, detach: bool = False) -> tuple[Path, dict]:
        path = self.tmp / name
        if detach:
            _run_git(["worktree", "add", "--detach", str(path), "main"], self.repo)
        else:
            _run_git(["worktree", "add", "-b", name, str(path)], self.repo)
        return path, self._wt(path, None if detach else name)

    def _wt(self, path: Path, branch: str | None) -> dict:
        return {"path": str(path), "branch": branch, "head": _rev_parse(path, "HEAD"),
                "bare": False, "detached": branch is None, "locked": False, "prunable": False}

    def _age_tree(self, path: Path) -> None:
        then = time.time() - 10 * DAY
        reflog = _run_git(["rev-parse", "--git-path", "logs/HEAD"], path).stdout.strip()
        for p in [*path.rglob("*"), path / reflog]:
            os.utime(p, (then, then), follow_symlinks=False)

    def _classify(self, wt: dict, archive: bool = True) -> str:
        return reap.classify(wt, self.repo, "main", [], self.tmp / "outside", "main", 4,
                             ignored_dirs=set(), ignored_prefixes=(), archive=archive)


class ClassifyArchiveTests(ArchiveFixture):
    def test_idle_dirty_tree_is_archive_only_with_archive_on(self):
        path, wt = self._tree("wt-dirty")
        (path / "README.md").write_text("edited\n")
        self._age_tree(path)
        self.assertEqual(self._classify(wt, archive=False), "skip: dirty")
        self.assertEqual(self._classify(wt), reap.ARCHIVE)

    def test_dirty_tree_with_a_recent_edit_is_kept(self):
        path, wt = self._tree("wt-busy")
        self._age_tree(path)
        (path / "README.md").write_text("edited today\n")
        self.assertEqual(self._classify(wt), "skip: dirty")

    def test_idle_tree_with_unpushed_commits_is_archive(self):
        path, wt = self._tree("wt-unpushed")
        (path / "new.txt").write_text("work\n")
        _run_git(["add", "new.txt"], path)
        _run_git(["commit", "-m", "local work"], path)
        wt["head"] = _rev_parse(path, "HEAD")
        self._age_tree(path)
        self.assertEqual(self._classify(wt, archive=False), "needs-push")
        self.assertEqual(self._classify(wt), reap.ARCHIVE)

    def test_a_checkout_inside_grace_keeps_an_unpushed_tree(self):
        path, wt = self._tree("wt-checkout")
        _run_git(["commit", "--allow-empty", "-m", "local work"], path)
        wt["head"] = _rev_parse(path, "HEAD")
        self._age_tree(path)
        _run_git(["checkout", "-q", "-b", "wt-checkout-2"], path)
        wt["branch"] = "wt-checkout-2"
        self.assertEqual(self._classify(wt), "needs-push")

    def test_idle_detached_tree_with_a_local_commit_is_archive(self):
        path, wt = self._tree("wt-detached", detach=True)
        _run_git(["commit", "--allow-empty", "-m", "local only"], path)
        wt["head"] = _rev_parse(path, "HEAD")
        self._age_tree(path)
        self.assertEqual(self._classify(wt, archive=False), "skip: detached")
        self.assertEqual(self._classify(wt), reap.ARCHIVE)

    def test_merged_tree_with_an_env_file_is_archive_without_waiting(self):
        path, wt = self._tree("wt-env")
        (path / ".env").write_text("X=1\n")
        self.assertEqual(self._classify(wt, archive=False), "skip: precious")
        self.assertEqual(self._classify(wt), reap.ARCHIVE)

    def test_idle_dirty_tree_holding_a_nested_repository_is_kept(self):
        path, wt = self._tree("wt-nested")
        (path / ".gitignore").write_text(".env\nvendor/\n")
        _init_repo(path / "vendor" / "lib")
        (path / "README.md").write_text("edited\n")
        self._age_tree(path)
        self.assertEqual(self._classify(wt), "skip: dirty")


class RunArchiveTests(ArchiveFixture):
    def _opts(self, **extra) -> types.SimpleNamespace:
        sessions = self.tmp / "sessions"
        sessions.mkdir(exist_ok=True)
        opts = types.SimpleNamespace(
            selftest=False, apply=True, dry_run=False, json=False,
            repo=[self.repo], roots=[], no_fetch=True, grace_days=4,
            sessions_dir=sessions, deadline_s=120,
            max_kills_per_tree=20, orphan_min_age_s=172800, kill_grace_s=5,
            ignored_untracked_dirs={"node_modules"}, ignored_untracked_prefixes=(),
            archive=True, archive_dir=self.tmp / "state" / "reaped",
        )
        for key, value in extra.items():
            setattr(opts, key, value)
        return opts

    def _run(self, **extra) -> tuple[int, str]:
        self.stub_process_observation()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = reap.run(self._opts(**extra))
        return rc, buf.getvalue()

    def _stale_dirty_tree(self) -> tuple[Path, str]:
        path, _ = self._tree("wt-stale")
        head = _rev_parse(path, "HEAD")
        (path / "README.md").write_text("edited\n")
        (path / "scratch.txt").write_text("untracked\n")
        (path / "node_modules").mkdir()
        (path / "node_modules" / "x.js").write_text("noise\n")
        (path / ".env").write_text("LOCAL=1\n")
        self._age_tree(path)
        return path, head

    def test_apply_keeps_edits_and_env_then_restore_brings_them_back(self):
        path, head = self._stale_dirty_tree()
        rc, out = self._run()
        self.assertEqual(rc, 0, out)
        self.assertFalse(path.exists())
        ref = f"refs/rigops/reaped/{date.today().isoformat()}/wt-stale"
        self.assertEqual(_rev_parse(self.repo, f"{ref}~1"), head)
        listed = _run_git(["ls-tree", "-r", "--name-only", ref], self.repo).stdout.split()
        self.assertEqual(sorted(listed), [".gitignore", "README.md", "scratch.txt"])
        branches = _run_git(["branch", "--list", "wt-stale"], self.repo).stdout
        self.assertEqual(branches, "")  # merged: branch -d took it, the ref holds the edits
        backup = self.tmp / "state" / "reaped" / "repo" / date.today().isoformat() / "wt-stale"
        self.assertEqual((backup / ".env").read_text(), "LOCAL=1\n")
        self.assertEqual(stat.S_IMODE((backup / ".env").stat().st_mode), 0o600)
        self.assertIn(f"kept as {ref} with its uncommitted work", out)

        restore = next(ln for ln in out.splitlines() if "restore: " in ln).split("restore: ")[1]
        subprocess.run(restore, shell=True, check=True, capture_output=True)
        self.assertEqual((path / "README.md").read_text(), "edited\n")
        self.assertEqual((path / "scratch.txt").read_text(), "untracked\n")
        self.assertEqual(_rev_parse(path, "HEAD"), head)
        status = _run_git(["status", "--porcelain"], path).stdout
        self.assertEqual(status, " M README.md\n?? scratch.txt\n")

    def test_env_matching_the_primary_checkout_is_not_backed_up(self):
        path, _ = self._stale_dirty_tree()
        (self.repo / ".env").write_text("LOCAL=1\n")
        rc, out = self._run()
        self.assertEqual(rc, 0, out)
        self.assertFalse(path.exists())
        self.assertFalse((self.tmp / "state" / "reaped").exists())
        self.assertNotIn("backed up", out)

    def test_a_failed_backup_keeps_the_tree_and_writes_no_ref(self):
        path, _ = self._stale_dirty_tree()
        (self.tmp / "state").mkdir(exist_ok=True)
        (self.tmp / "state" / "reaped").write_text("not a directory\n")
        rc, out = self._run()
        self.assertEqual(rc, 2)
        self.assertIn("FAILED: wt-stale -- archive: backup failed", out)
        self.assertTrue((path / "README.md").exists())
        refs = _run_git(["for-each-ref", "refs/rigops"], self.repo).stdout
        self.assertEqual(refs, "")

    def test_report_names_the_precious_file_of_a_merged_tree_not_idleness(self):
        path, _ = self._tree("wt-env")
        (path / ".env").write_text("X=1\n")
        rc, out = self._run(apply=False)
        self.assertEqual(rc, 0, out)
        self.assertIn("holds .env: precious files the primary checkout lacks", out)
        self.assertNotIn("idle past grace_days", out)

    def test_dry_run_names_the_ref_and_changes_nothing(self):
        path, _ = self._stale_dirty_tree()
        rc, out = self._run(dry_run=True)
        self.assertEqual(rc, 0, out)
        self.assertIn(f"would run: wt-stale -- archive to refs/rigops/reaped/"
                      f"{date.today().isoformat()}/wt-stale; git -C", out)
        self.assertTrue(path.exists())
        self.assertEqual(_run_git(["for-each-ref", "refs/rigops"], self.repo).stdout, "")

    def test_a_second_archive_the_same_day_gets_a_fresh_ref(self):
        for _ in range(2):
            path, _ = self._stale_dirty_tree()
            with mock.patch.object(reap_archive, "back_up_precious", return_value=[]):
                rc, out = self._run()
            self.assertEqual(rc, 0, out)
        refs = _run_git(["for-each-ref", "--format=%(refname)", "refs/rigops"], self.repo)
        day = date.today().isoformat()
        self.assertEqual(refs.stdout.split(), [f"refs/rigops/reaped/{day}/wt-stale",
                                               f"refs/rigops/reaped/{day}/wt-stale-2"])


if __name__ == "__main__":
    unittest.main()
