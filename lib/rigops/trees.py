"""Session trees: a main session together with the subagents it launched."""

from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from typing import NamedTuple

from rigops import linetypes, transcripts

TOP_TREES = 10


class Read(NamedTuple):
    ts: dt.datetime
    path: str
    session: str
    file: str


def _is_subagent(path: str) -> bool:
    return "/subagents/" in path


def _pct(part: float, whole: float) -> float | None:
    return round(part / whole * 100, 1) if whole else None


def _read_calls(obj: dict) -> list[str]:
    content = (obj.get("message") or {}).get("content")
    files = [
        (item.get("input") or {}).get("file_path")
        for item in (content if isinstance(content, list) else [])
        if isinstance(item, dict) and item.get("type") == "tool_use" and item.get("name") == "Read"
    ]
    return [file for file in files if isinstance(file, str)]


def reads_in_file(path: str, since, until, lines: list[str]) -> list[Read]:
    """The Read calls of one transcript inside [since, until).

    File names are compared in memory to find rereads and never reach a ledger row.
    """
    found = []
    for line in lines:
        if '"file_path"' not in line:
            continue
        try:
            obj = json.loads(line)
            ts = transcripts.parse_ts(obj.get("timestamp") or "")
        except (ValueError, AttributeError):
            continue
        if obj.get("type") != "assistant" or not since <= ts < until:
            continue
        if not linetypes.well_typed(obj):
            continue
        session = obj.get("sessionId") or "unknown"
        found.extend(Read(ts, path, session, file) for file in _read_calls(obj))
    return found


def _launches(turns: list[dict], reads: list[Read]) -> list[dict]:
    files: dict[str, set] = defaultdict(set)
    for read in reads:
        if _is_subagent(read.path):
            files[read.path].add(read.file)
    launches: dict[str, dict] = {}
    for turn in turns:
        if not _is_subagent(turn["path"]):
            continue
        known = launches.get(turn["path"])
        launches[turn["path"]] = {
            "session": turn["session"], "agent": turn.get("agent") or "unknown",
            "files": files[turn["path"]],
            "end": max(known["end"], turn["ts"]) if known else turn["ts"],
        }
    return list(launches.values())


def reread_fields(turns: list[dict], reads: list[Read]) -> dict:
    """Share of subagent launches that read files whose parent session read one of them again
    after the launch ended: delegated reading the main thread then paid for a second time."""
    parent_reads: dict[str, list[Read]] = defaultdict(list)
    for read in reads:
        if not _is_subagent(read.path):
            parent_reads[read.session].append(read)
    total: dict[str, int] = defaultdict(int)
    reread: dict[str, int] = defaultdict(int)
    for launch in _launches(turns, reads):
        if not launch["files"]:
            continue
        total[launch["agent"]] += 1
        reread[launch["agent"]] += any(
            read.ts >= launch["end"] and read.file in launch["files"]
            for read in parent_reads.get(launch["session"], ())
        )
    return {
        "subagent_reread_pct": _pct(sum(reread.values()), sum(total.values())),
        "subagent_reread_pct_by_agent": {a: _pct(reread[a], n) for a, n in sorted(total.items())},
    }


def tree_fields(turns: list[dict]) -> dict:
    """How concentrated the window's EIT is in its largest trees, and how wide trees fan out."""
    eit_by_tree: dict[str, float] = defaultdict(float)
    launched: dict[str, set] = defaultdict(set)
    for turn in turns:
        eit_by_tree[turn["session"]] += transcripts.eit(turn)
        if _is_subagent(turn["path"]):
            launched[turn["session"]].add(turn["path"])
    largest = sorted(eit_by_tree.values(), reverse=True)[:TOP_TREES]
    counts = sorted(len(paths) for paths in launched.values())
    return {
        "tree_top10_eit_pct": _pct(sum(largest), sum(eit_by_tree.values())),
        "tree_launches_p90": round(transcripts.percentile(counts, 0.9)) if counts else None,
    }
