"""Processes rooted in a worktree: none is signalled, each one keeps the tree."""

from __future__ import annotations

from pathlib import Path

from rigops.reap_procs import _filter_killable


def split_owned(rooted: set[int], snap: dict[int, dict]) -> tuple[set[int], set[int]]:
    """(killable, kept): nothing rooted in a worktree is signalled, so it all blocks removal."""
    return set(), _filter_killable(rooted, snap)


def owned_entries(label: str, owned: set[int], snap: dict[int, dict]) -> list[dict]:
    entries = []
    for pid in sorted(owned):
        tokens = snap[pid]["command"].split()
        entries.append({"pid": pid, "comm": Path(tokens[0]).name if tokens else "?",
                        "reason": "owned", "parent": snap[pid]["ppid"], "tree": label})
    return entries
