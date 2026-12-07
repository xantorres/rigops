"""Whether a worktree's work is already on the repository's merge target.

Ancestry is the exact answer, but a rebase or squash merge leaves the branch
off the target's history, and once its remote branch is deleted the work looks
unpushed. `git cherry` matches commits by patch-id instead: one by one for a
rebase merge, and as one synthetic squash of the branch onto its merge base for
a squash merge. That still matches after the target rewrote the same lines,
where a trial merge would conflict, and it needs no forge, network or auth.

Patch-ids ignore whitespace, so a match is not byte-exact. That is safe because
the branch ref outlives its worktree: reap deletes it only with `branch -d`,
which accepts ancestry alone. A detached HEAD has no such ref, so it counts
only when the target or a remote-tracking ref contains it.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

# Fixed ident and date: a rerun rebuilds the same object, and no user.email is needed.
SQUASH_ENV = {
    f"GIT_{role}_{key}": value
    for role in ("AUTHOR", "COMMITTER")
    for key, value in (("NAME", "rigops"), ("EMAIL", ""), ("DATE", "@0 +0000"))
}


def work_on_target(repo: Path, wt: dict, target: str,
                   budget: Callable[[], int | None],
                   git: Callable[..., subprocess.CompletedProcess]) -> bool:
    """True when the tree's branch, or its detached HEAD, is on target.

    Every git call is clamped by budget(); a spent budget answers False, and a
    git timeout propagates to the caller.
    """
    def out(*args: str, **kwargs: dict[str, str]) -> str | None:
        timeout = budget()
        if timeout is None:
            return None
        proc = git(repo, *args, timeout=timeout, **kwargs)
        return proc.stdout.strip() if proc.returncode == 0 else None

    def cherry_picked(head: str) -> bool:
        # No lines, as for a branch of merge commits only, proves nothing.
        lines = (out("cherry", target, head) or "").splitlines()
        return bool(lines) and all(line.startswith("-") for line in lines)

    rev = f"refs/heads/{wt['branch']}" if wt["branch"] else wt["head"]
    if out("merge-base", "--is-ancestor", rev, target) is not None:
        return True
    if not wt["branch"]:
        return bool(out("for-each-ref", "--count=1", "--contains", rev, "refs/remotes"))
    if cherry_picked(rev):
        return True
    base = out("merge-base", target, rev)
    squash = base and out("commit-tree", "--no-gpg-sign", "-p", base, "-m", "squash",
                          f"{rev}^{{tree}}", env=SQUASH_ENV)
    return bool(squash) and cherry_picked(squash)
