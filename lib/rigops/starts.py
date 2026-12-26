"""What each session start sends: tool schemas and system prompt, read from transcripts.

Transcripts record the request shape the harness sent (``api-request-shape``
entries: the system blocks and the tool definitions). The first one in a file
is that session's start. A tool's size is ``len(json.dumps(tool))``, the same
measure for built-in and server tools, so sizes compare across surfaces.
"""

from __future__ import annotations

import json
import os
import statistics
from collections import Counter, defaultdict

from rigops import calls, linetypes, transcripts

SHAPE_TYPE = "api-request-shape"
BUILTIN = "builtin"
SURFACES = ("desktop", "cli", "headless")
TURN1_COLUMNS = [(f"turn1_p50_{name}", f"{name} turn-1 p50") for name in SURFACES]
TURN1_NOTE = """\
Desktop, cli and headless turn-1 p50 split the typical session start by surface, leaving out
sessions whose first turn carried no context.
"""


surface = transcripts.surface


def tool_group(name: str) -> str:
    parts = name.split("__")
    if len(parts) >= 3 and parts[0] == "mcp":
        return f"mcp__{parts[1]}"
    return BUILTIN


def compose(shape: dict) -> dict:
    tools = [t for t in shape.get("tools") or [] if isinstance(t, dict)]
    sizes = {}
    for tool in tools:
        name = str(tool.get("name") or "?")
        sizes[name] = sizes.get(name, 0) + len(json.dumps(tool))
    groups: dict[str, dict] = defaultdict(lambda: {"tools": 0, "chars": 0})
    for name, size in sizes.items():
        group = groups[tool_group(name)]
        group["tools"] += 1
        group["chars"] += size
    system = shape.get("system") or []
    if isinstance(system, str):
        system_chars = len(system)
    else:
        system_chars = sum(
            len(b.get("text") or "") for b in system if isinstance(b, dict)
        )
    return {
        "tools": len(tools),
        "tool_chars": sum(sizes.values()),
        "system_chars": system_chars,
        "groups": dict(groups),
        "tool_sizes": sizes,
    }


def read_start(path: str, lines=None) -> dict | None:
    """The first request shape in one transcript, with the surface it ran on."""
    shape_obj = None
    entrypoint = None
    if lines is None:
        lines = transcripts.read_lines(path)
        if lines is None:
            return None
    for line in lines:
        if shape_obj is None and SHAPE_TYPE in line:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                obj = None
            if isinstance(obj, dict) and obj.get("type") == SHAPE_TYPE and isinstance(
                obj.get("shape"), dict
            ):
                shape_obj = obj
        if entrypoint is None and '"entrypoint"' in line:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                obj = None
            if isinstance(obj, dict) and isinstance(obj.get("entrypoint"), str):
                entrypoint = obj["entrypoint"]
        if shape_obj is not None and entrypoint is not None:
            break
    if shape_obj is None:
        return None
    try:
        ts = transcripts.parse_ts(shape_obj.get("timestamp") or "")
    except ValueError:
        return None
    return {
        "ts": ts,
        "session": shape_obj.get("sessionId") or "unknown",
        "version": shape_obj.get("version"),
        "surface": surface(entrypoint),
        **compose(shape_obj["shape"]),
    }


def start_in_window(path, root, since, until, subagents=False, session=None,
                    lines=None) -> dict | None:
    """The start of one transcript when it passes the filters and falls in [since, until)."""
    is_sub = "/subagents/" in path
    if is_sub and not subagents:
        return None
    if session and f"{os.sep}{session}" not in path:
        return None
    try:
        if since is not None and os.stat(path).st_mtime < since.timestamp():
            return None
    except OSError:
        return None
    start = read_start(path, lines)
    if start is None:
        return None
    if since is not None and start["ts"] < since:
        return None
    if until is not None and start["ts"] >= until:
        return None
    return {
        **start, "path": path, "project": transcripts.project_label(path, root),
        "subagent": is_sub,
    }


def collect_starts(since, until, transcripts_dir=None, subagents=False, session=None) -> list:
    """One start per transcript whose first request shape falls inside [since, until).

    ``session`` keeps only transcripts whose path names that session id prefix.
    """
    root = transcripts._resolve_dir(transcripts_dir)
    found = []
    for path in transcripts.find_transcripts(root):
        start = start_in_window(path, root, since, until, subagents, session)
        if start is not None:
            found.append(start)
    return sorted(found, key=lambda s: s["ts"])


def summarize(starts: list[dict]) -> dict:
    """Per-surface medians plus the tool groups that cost the most per start."""
    by_surface: dict[str, list[dict]] = defaultdict(list)
    for s in starts:
        by_surface[s["surface"]].append(s)
    surfaces = {}
    for name, group in sorted(by_surface.items()):
        surfaces[name] = {
            "starts": len(group),
            "tools_p50": statistics.median(s["tools"] for s in group),
            "tool_chars_p50": statistics.median(s["tool_chars"] for s in group),
            "system_chars_p50": statistics.median(s["system_chars"] for s in group),
        }
    group_chars: dict[str, list[int]] = defaultdict(list)
    for s in starts:
        for g, v in s["groups"].items():
            group_chars[g].append(v["chars"])
    groups = sorted(
        (
            {"group": g, "starts": len(v), "chars_p50": statistics.median(v)}
            for g, v in group_chars.items()
        ),
        key=lambda g: (-g["chars_p50"] * g["starts"], g["group"]),
    )
    return {"starts": len(starts), "surfaces": surfaces, "groups": groups}


def count_calls(since, until, transcripts_dir=None) -> Counter:
    """tool_use blocks per tool name inside the window, subagent transcripts included."""
    root = transcripts._resolve_dir(transcripts_dir)
    floor = since.timestamp() if since is not None else None
    counted: Counter = Counter()
    claimed: set = set()
    for path in transcripts.find_transcripts(root):
        try:
            if floor is not None and os.stat(path).st_mtime < floor:
                continue
            fh = open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"tool_use"' not in line:
                    continue
                try:
                    obj = json.loads(line)
                    ts = transcripts.parse_ts(obj.get("timestamp") or "")
                except (json.JSONDecodeError, ValueError, AttributeError):
                    continue
                if obj.get("type") != "assistant" or not linetypes.well_typed(obj):
                    continue
                if (since is not None and ts < since) or (until is not None and ts >= until):
                    continue
                message = obj.get("message") or {}
                call = (message.get("id"), obj.get("requestId"))
                for item in message.get("content") or []:
                    if (isinstance(item, dict) and item.get("type") == "tool_use"
                            and calls.claim(claimed, item.get("id") and (*call, item["id"]))):
                        counted[str(item.get("name") or "?")] += 1
    return counted


def _usage(name: str, sizes: list, sessions: int, calls: int, **extra) -> dict:
    return {
        "name": name, **extra, "sessions": sessions, "calls": calls,
        "per_100": round(calls / sessions * 100, 1) if sessions else 0.0,
        "chars_p50": round(statistics.median(sizes)), "carried": sum(sizes),
    }


def dead_weight(starts: list[dict], calls: Counter, max_per_100: float = 1.0) -> dict:
    """Tools and tool groups loaded at start yet called at most max_per_100 times per 100 loads.

    Ranked by carried chars: schema size summed over every start that loaded it.
    """
    tool_sizes: dict[str, list[int]] = defaultdict(list)
    group_sizes: dict[str, list[int]] = defaultdict(list)
    group_tools: dict[str, set] = defaultdict(set)
    for s in starts:
        for name, size in s["tool_sizes"].items():
            tool_sizes[name].append(size)
            group_tools[tool_group(name)].add(name)
        for g, v in s["groups"].items():
            group_sizes[g].append(v["chars"])
    tools = [
        _usage(n, sizes, len(sizes), calls.get(n, 0), group=tool_group(n))
        for n, sizes in tool_sizes.items()
    ]
    groups = [
        _usage(g, sizes, len(sizes), sum(calls.get(n, 0) for n in group_tools[g]),
               tools=len(group_tools[g]))
        for g, sizes in group_sizes.items()
    ]

    def ranked(rows):
        keep = [r for r in rows if r["per_100"] <= max_per_100]
        return sorted(keep, key=lambda r: (-r["carried"], r["name"]))

    return {"starts": len(starts), "max_per_100": max_per_100,
            "tools": ranked(tools), "groups": ranked(groups)}


def group_report(found: list[dict], calls: Counter, calls_recent: Counter) -> list[dict]:
    """Every tool group loaded at a start or called, with lifetime and recent call counts."""
    sizes: dict[str, list[int]] = defaultdict(list)
    group_tools: dict[str, set] = defaultdict(set)
    for s in found:
        for g, v in s["groups"].items():
            sizes[g].append(v["chars"])
        for name in s["tool_sizes"]:
            group_tools[tool_group(name)].add(name)
    life: Counter = Counter()
    recent: Counter = Counter()
    for source, into in ((calls, life), (calls_recent, recent)):
        for name, n in source.items():
            into[tool_group(name)] += n
    rows = [
        {
            "group": g, "tools": len(group_tools[g]), "starts": len(sizes.get(g, [])),
            "chars_p50": round(statistics.median(sizes[g])) if sizes.get(g) else 0,
            "carried": sum(sizes.get(g, [])), "calls": life[g], "calls_recent": recent[g],
        }
        for g in set(sizes) | set(life) | set(recent)
    ]
    return sorted(rows, key=lambda r: (-r["carried"], r["group"]))


def ledger_fields(starts: list[dict]) -> dict:
    """Medians over main-session starts that sent tools; tool-less headless runs swamp them."""
    main = [s for s in starts if not s.get("subagent") and s["tools"]]
    if not main:
        return {"start_tools": None, "start_tool_chars": None, "tool_chars_p50": None}
    tool_chars = round(statistics.median(s["tool_chars"] for s in main))
    return {
        "start_tools": round(statistics.median(s["tools"] for s in main)),
        "start_tool_chars": tool_chars,
        "tool_chars_p50": tool_chars,
    }


def turn1_fields(first_turns: list[dict]) -> dict:
    """Median first-turn context per surface; a start that carried no context is left out."""
    sizes = defaultdict(list)
    for turn in first_turns:
        size = transcripts.ctx(turn)
        if size:
            sizes[turn.get("surface")].append(size)
    fields = {
        f"turn1_p50_{name}": round(statistics.median(sizes[name])) if sizes[name] else None
        for name in SURFACES
    }
    fields["turn1_sessions_by_surface"] = {name: len(sizes[name]) for name in SURFACES}
    return fields
