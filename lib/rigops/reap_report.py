"""Text report and ignored-file summaries for reap."""

from __future__ import annotations

import subprocess
from datetime import datetime, timezone
from pathlib import Path

from rigops.reap_archive import restore_hint
from rigops.reap_guards import human

REAP = "reap"
PRUNE = "prune"
ARCHIVE = "archive"


IGNORED_LIST_CAP = 10


def age_days(path: Path) -> int | None:
    """Days since the worktree directory was created.

    Taken from the filesystem rather than a creation log: it needs no hook, it
    cannot drift out of sync, and it already covers worktrees that existed
    before this tool did. Purely informational -- age never authorizes a
    removal, so falling back to None costs only a column in the report.
    """
    try:
        st = path.stat()
    except OSError:
        return None
    created = getattr(st, "st_birthtime", st.st_mtime)
    return int((datetime.now(timezone.utc).timestamp() - created) / 86400)



def dir_size(path: Path, timeout: int = 120) -> int:
    """Apparent size on disk. Copy-on-write clones inflate this, so treat the
    total as an upper bound on what a removal actually frees.

    The caller passes a timeout already clamped to the run deadline: `du` on a
    cold or networked tree is as capable of outliving the deadline as any of
    the git calls around it.
    """
    try:
        proc = subprocess.run(
            ["du", "-sk", str(path)], capture_output=True, text=True, timeout=timeout, check=False
        )
        if proc.returncode == 0:
            return int(proc.stdout.split()[0]) * 1024
    except (subprocess.TimeoutExpired, ValueError, IndexError):
        pass
    return 0



def top_level_entries(paths: list[str]) -> list[str]:
    """Ignored paths collapsed to their first segment; a directory keeps a trailing slash."""
    return sorted({p.split("/", 1)[0] + "/" if "/" in p.rstrip("/") else p for p in paths})


def worktrees_left(res: dict, preview: bool) -> int:
    """Linked worktrees left once this run's removals and prunes, made or previewed, land."""
    gone = (PRUNE, REAP, ARCHIVE) if preview else (PRUNE,)
    return sum(1 for w in res["worktrees"]
               if w["verdict"] not in gone and not (w.get("applied") or {}).get("removed"))


def capped(entries: list[str], limit: int = IGNORED_LIST_CAP) -> str:
    shown = ", ".join(entries[:limit])
    return shown if len(entries) <= limit else f"{shown} and {len(entries) - limit} more"


def render(results: list[dict], apply_mode: bool, cap: int = 0) -> str:
    lines: list[str] = []
    counts: dict[str, int] = {}
    reclaim = 0

    for res in results:
        interesting = [w for w in res["worktrees"] if w["verdict"] != "skip: bare"]
        if not interesting and not res["note"]:
            continue
        repo_label = str(Path(res["repo"])).replace(str(Path.home()), "~")
        header = f"\n{repo_label}"
        if res["target"]:
            header += f"  (target: {res['target']})"
        lines.append(header)
        if res["note"]:
            lines.append(f"  ! {res['note']}")
        if res.get("over_cap"):
            lines.append(f"  ! {res['worktrees_left']} linked worktrees, over the cap of {cap}")
        for wt in interesting:
            counts[wt["verdict"]] = counts.get(wt["verdict"], 0) + 1
            gone = (wt.get("applied") or {}).get("removed")
            freed = gone or not (apply_mode or wt.get("blockers"))
            if wt["verdict"] in (REAP, ARCHIVE) and freed:
                reclaim += wt.get("size", 0)
            name = Path(wt["path"]).name
            branch = wt["branch"] or "(detached)"
            age = f"{wt['age_days']}d" if wt.get("age_days") is not None else "-"
            size = f"  {human(wt['size'])}" if wt.get("size") else ""
            lines.append(f"  {wt['verdict']:<18} {age:>5}  {name:<34} {branch}{size}")
            precious = wt.get("precious_file")
            if precious and wt["verdict"] != ARCHIVE:
                lines.append(f"      kept because of {precious}; "
                             "change the reaper.precious config key to release it")
            elif wt["verdict"] == REAP and wt.get("ignored_files") and freed:
                lines.append(f"      {'removed' if apply_mode else 'removes'} ignored: "
                             f"{capped(wt['ignored_files'])}")
            if wt.get("archived"):
                kept = wt["archived"]
                lines.append(f"      kept as {kept['ref']}"
                             f"{' with its uncommitted work' if kept['snapshot'] else ''}; "
                             f"restore: {restore_hint(res['repo'], wt)}")
                lines.extend(f"      backed up {b}" for b in kept["backups"])
            elif wt["verdict"] == ARCHIVE and not apply_mode and precious:
                lines.append(f"      holds {precious}: precious files the primary checkout lacks "
                             "are backed up and HEAD kept under refs/rigops/reaped/, "
                             "then it is removed")
            elif wt["verdict"] == ARCHIVE and not apply_mode:
                lines.append("      idle past grace_days: its work goes to a ref under "
                             "refs/rigops/reaped/, then it is removed")

    lines.append("")
    if counts:
        summary = "  ".join(f"{v}={counts[v]}" for v in sorted(counts))
        lines.append(f"totals: {summary}")
    else:
        lines.append("totals: nothing found")
    if reclaim:
        verb = "reclaimed" if apply_mode else "reclaimable"
        lines.append(
            f"{verb}: {human(reclaim)} (apparent size; copy-on-write means actual is lower)"
        )
    return "\n".join(lines)
