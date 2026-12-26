"""Shared primitives for the modular rigops packages.

Every module inside a package such as ``rigops.doctor`` imports this package and
nothing else from ``rigops``; ``tests/test_module_rules.py`` enforces that. ``core`` itself is
the one place allowed to wrap the flat legacy modules, so the rule stays a single
hop rather than a web.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from rigops import config as _config
from rigops import frontmatter as _frontmatter
from rigops import jobs as _jobs
from rigops import ledger_row as _ledger_row
from rigops import state as _state
from rigops import transcripts as _transcripts
from rigops.errors import RigopsError  # noqa: F401

HOME = Path(os.path.expanduser("~"))
CLAUDE_DIR = HOME / ".claude"

# The doctor writes this record and stamp; the session-start hook reads both.
GATES_STATE_NAME = "doctor/gates.json"
UTC_STAMP = "%Y-%m-%dT%H:%M:%SZ"

# A rule loads in every session unless its leading frontmatter has a top-level
# `paths:` key: no rendered surface honours `globs:`.
_FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---", re.DOTALL)
_PATHS_RE = re.compile(r"^paths:", re.MULTILINE)


def expand(value) -> Path:
    """Expand ``~`` and environment variables into an absolute path."""
    return Path(os.path.expandvars(os.path.expanduser(str(value)))).resolve(strict=False)


def short(path) -> str:
    """Collapse a leading home directory to ``~``, for display."""
    home = str(HOME)
    text = str(path)
    return "~" + text[len(home):] if text == home or text.startswith(home + os.sep) else text


def parse_utc_stamp(ts):
    """A ``UTC_STAMP`` string as an aware datetime, or None for anything else."""
    try:
        return datetime.strptime(ts, UTC_STAMP).replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def load_config() -> dict:
    return _config.load()


def cfg_get(cfg: dict, dotted: str, default=None):
    return _config.get(cfg, dotted, default)


def state_dir() -> Path:
    return _state.state_dir()


def read_rows(path, valid=None):
    return _state.read_rows(path, valid)


def unparsed_lines(row):
    return _ledger_row.unparsed(row)


def unparsed_text(lost, seen) -> str:
    return _ledger_row.unparsed_text(lost, seen)


def comparable(metric: str, old: dict, new: dict) -> bool:
    return _ledger_row.comparable(metric, old, new)


def local_state_path(name: str) -> Path:
    """XDG state path for `name`, outside `~/.claude` even when RIGOPS_STATE_DIR
    points inside it: the doctor's gate record and the hook's nudge state need state
    that never lands under a directory a shared-state override might sync.
    Resolution only -- a caller that writes here creates its own parent dir,
    so a reader is never at the mercy of a writer's mkdir failing."""
    base = os.environ.get("XDG_STATE_HOME") or "~/.local/state"
    return Path(os.path.expanduser(str(Path(base) / "rigops" / name)))


def percentile(sorted_vals, p) -> float:
    return _transcripts.percentile(sorted_vals, p)


def find_transcripts(transcripts_dir=None) -> list:
    return _transcripts.find_transcripts(transcripts_dir)


def parse_ts(value):
    return _transcripts.parse_ts(value)


def job_problems() -> list:
    return _jobs.installed_problems()


def parse_frontmatter(text: str) -> tuple:
    return _frontmatter.parse(text)


def run(argv, timeout: int = 10) -> str:
    """Run a command and return stdout, or an empty string on any failure."""
    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout


_OVERLAY: dict = {}


def set_overlay(files) -> None:
    """Serve this content instead of what is on disk, keyed by path.

    The staged gate judges the index rather than the working tree, so the checks
    read every file through ``read_text``/``read_bytes`` and none of them has to
    know which of the two it was handed.
    """
    global _OVERLAY
    _OVERLAY = {str(expand(path)): data for path, data in (files or {}).items()}


def read_bytes(path) -> bytes:
    """Contents of a file, from the overlay when it covers that path."""
    resolved = expand(path)
    data = _OVERLAY.get(str(resolved))
    return resolved.read_bytes() if data is None else data


def read_text(path) -> str:
    return read_bytes(path).decode("utf-8", errors="replace")


def is_always_on(path) -> bool:
    try:
        head = read_text(path)[:2000]
    except OSError:
        return False
    match = _FRONTMATTER_RE.match(head)
    return not (match and _PATHS_RE.search(match.group(1)))

def size(path) -> int:
    resolved = expand(path)
    data = _OVERLAY.get(str(resolved))
    return len(data) if data is not None else resolved.stat().st_size


def git(cwd, *argv) -> str:
    return run(["git", "-C", str(cwd), *argv])


def staged_index(cwd=None):
    """Return (repository root, {path: staged bytes}) for what a commit would add.

    Deletions carry no content and are left out: the file is already gone from
    the working tree the checks resolve their pointers against.
    """
    root = git(cwd or Path.cwd(), "rev-parse", "--show-toplevel").strip()
    if not root:
        return None, {}
    names = git(root, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR")
    files = {}
    for name in (n for n in names.split("\0") if n):
        try:
            blob = subprocess.run(
                ["git", "-C", root, "show", f":{name}"],
                capture_output=True, timeout=10, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if blob.returncode == 0:
            files[str(expand(Path(root) / name))] = blob.stdout
    return expand(root), files


def finding_id(check: str, key: str) -> str:
    return hashlib.sha1(f"{check}\x00{key}".encode()).hexdigest()[:8]


@dataclass(frozen=True)
class Finding:
    """One defect, rendered as a backlog.md line.

    ``key`` is what makes the id stable across runs: it must identify the defect
    itself, never the run that found it, so a line can be deduplicated against an
    existing backlog entry. A ``warn`` finding is reported but never fails the run; an
    ``error`` finding is a check that could not measure, and ends the run with 2.
    """

    check: str
    area: str
    symptom: str
    evidence: str
    fix: str
    key: str = ""
    severity: str = "fail"
    extra: dict = field(default_factory=dict, compare=False)

    @property
    def id(self) -> str:
        return finding_id(self.check, self.key or f"{self.symptom}|{self.evidence}")

    def line(self, today=None) -> str:
        stamp = (today or date.today()).isoformat()
        return (
            f"- [ ] {stamp} {self.area}: {self.symptom}. "
            f"Evidence: {self.evidence}. Fix: {self.fix}. [doctor:{self.id}]"
        )
