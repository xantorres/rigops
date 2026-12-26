from __future__ import annotations

import datetime as dt
import functools
import glob
import json
import os
import re
from pathlib import Path

from rigops import calls, linetypes
from rigops import config as rigops_config
from rigops.detector import BUILTIN, first_nonblank_line
from rigops.errors import RigopsError

CTX_BUCKETS = [
    ("<50k", 0, 50_000),
    ("50-100k", 50_000, 100_000),
    ("100-200k", 100_000, 200_000),
    ("200-300k", 200_000, 300_000),
    ("300-500k", 300_000, 500_000),
    (">500k", 500_000, float("inf")),
]


def default_transcripts_dir() -> Path:
    cfg = rigops_config.load()
    return rigops_config.expand(rigops_config.get(cfg, "transcripts_dir"))


def _resolve_dir(transcripts_dir) -> Path:
    if transcripts_dir is not None:
        return Path(transcripts_dir)
    return default_transcripts_dir()


@functools.lru_cache(maxsize=64)
def _is_project_dir(root: str) -> bool:
    """Session files sit directly in a project dir and one level down in a transcripts root."""
    base = glob.escape(root)
    return bool(glob.glob(os.path.join(base, "*.jsonl"))) and not glob.glob(
        os.path.join(base, "*", "*.jsonl"))


def find_transcripts(transcripts_dir=None) -> list[str]:
    root = str(_resolve_dir(transcripts_dir))
    level = "" if _is_project_dir(root) else "*"
    files = set(glob.glob(os.path.join(root, level, "*.jsonl")))
    files |= set(glob.glob(os.path.join(root, level, "**", "*.jsonl"), recursive=True))
    return sorted(files)


def relative_path(path, transcripts_dir=None) -> str:
    """Path from the dir holding project dirs, so a single project dir keeps its own name."""
    root = os.path.normpath(str(_resolve_dir(transcripts_dir)))
    return os.path.relpath(path, os.path.dirname(root) if _is_project_dir(root) else root)


def project_label(path, transcripts_dir=None) -> str:
    top = relative_path(path, transcripts_dir).split(os.sep)[0]
    # Suffix from the coding harness's worktree-session dir naming; not something this rig assigns.
    return re.sub(r"--claude-worktrees-.*$", "", top)


def start_of_day(day: dt.date) -> dt.datetime:
    """Local midnight of a calendar day, with the UTC offset that holds on that day."""
    return dt.datetime.combine(day, dt.time.min).astimezone()


def parse_bound(value, now):
    if value is None:
        return None
    if value == "today":
        return start_of_day(dt.date.today()).astimezone(dt.timezone.utc)
    m = re.match(r"^-(\d+)d$", value)
    if m:
        return now - dt.timedelta(days=int(m.group(1)))
    s = value.replace("Z", "+00:00")
    try:
        parsed = dt.datetime.fromisoformat(s)
    except ValueError as exc:
        raise RigopsError(
            f"cannot read the date {value!r}: use an ISO date, 'today' or '-Nd'") from exc
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed.astimezone(dt.timezone.utc)


def attach_dash_values(argv: list, options=("--since", "--until")) -> list:
    """Rewrite '--since -7d' to '--since=-7d': Python 3.9's argparse reads '-7d' as an option."""
    out = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        nxt = argv[i + 1] if i + 1 < len(argv) else None
        if arg in options and nxt and re.match(r"^-\d+d$", nxt):
            out.append(f"{arg}={nxt}")
            i += 2
            continue
        out.append(arg)
        i += 1
    return out


def parse_ts(value):
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def eit(turn: dict) -> float:
    """EIT = input + 1.25 * cache_creation + 0.1 * cache_read (effective input tokens)."""
    return turn["input"] + 1.25 * turn["cache_creation"] + 0.1 * turn["cache_read"]


def ctx(turn: dict) -> float:
    return turn["input"] + turn["cache_creation"] + turn["cache_read"]


def surface(entrypoint) -> str:
    """desktop, cli or headless from the harness's entrypoint tag; anything else as-is."""
    if not isinstance(entrypoint, str) or not entrypoint:
        return "unknown"
    tag = entrypoint.lower()
    if "desktop" in tag:
        return "desktop"
    if tag.startswith("sdk"):
        return "headless"
    if "cli" in tag:
        return "cli"
    return tag


def agent_type(path) -> str | None:
    """The subagent type named in the transcript's `.meta.json` sidecar; None for main sessions."""
    if "/subagents/" not in str(path):
        return None
    try:
        with open(str(path)[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        return "unknown"
    kind = meta.get("agentType") if isinstance(meta, dict) else None
    return kind if isinstance(kind, str) and kind else "unknown"


def read_lines(path) -> list[str] | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return list(fh)
    except OSError:
        return None


def turns_in_file(path, root, since, until, lines, counts=None) -> list[dict]:
    """The assistant turns of one transcript, given its lines.

    A streamed turn can appear as multiple JSONL lines sharing the same
    message.id within one file, each line carrying one content block
    (text, thinking, or tool_use) rather than the full accumulated content.
    tool_use blocks are unioned across all lines for a given message.id;
    usage and timestamp are taken from the last line seen per message.id.
    Lines with no message.id are each treated as their own turn.
    ``counts`` (a dict with ``seen`` and ``parsed``) accumulates how many non-blank
    lines there were and how many were JSON objects (a wrongly typed one is not).
    """
    turns = []
    proj = project_label(path, root)
    agent = agent_type(path)
    entries = {}
    none_key = 0
    entrypoint = None
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if counts is not None:
            counts["seen"] += 1
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or not linetypes.well_typed(obj):
            continue
        if counts is not None:
            counts["parsed"] += 1
        entrypoint = entrypoint or obj.get("entrypoint")
        if obj.get("type") != "assistant":
            continue
        message = obj.get("message") or {}
        usage = message.get("usage")
        if not usage or linetypes.harness_reply(message):
            continue
        mid = message.get("id") or None
        if mid is None:
            key = ("none", none_key)
            none_key += 1
        else:
            key = mid
        tool_names = [
            item.get("name")
            for item in (message.get("content") or [])
            if isinstance(item, dict) and item.get("type") == "tool_use"
        ]
        text_chars = sum(
            len(item.get("text") or "")
            for item in (message.get("content") or [])
            if isinstance(item, dict) and item.get("type") == "text"
        )
        entry = entries.get(key)
        if entry is None:
            entries[key] = {
                "ts_raw": obj.get("timestamp"),
                "call": (mid, obj.get("requestId")) if mid is not None else None,
                "project": proj,
                "session": obj.get("sessionId") or "unknown",
                "model": message.get("model") or "unknown",
                "usage": usage,
                "tools": tool_names,
                "text_chars": text_chars,
            }
        else:
            entry["ts_raw"] = obj.get("timestamp") or entry["ts_raw"]
            entry["usage"] = usage
            entry["tools"].extend(tool_names)
            entry["text_chars"] += text_chars

    for entry in entries.values():
        ts_raw = entry["ts_raw"]
        if not ts_raw:
            continue
        try:
            ts = parse_ts(ts_raw)
        except ValueError:
            continue
        if since is not None and ts < since:
            continue
        if until is not None and ts >= until:
            continue
        usage = entry["usage"]
        turns.append(
            {
                "ts": ts,
                "path": path,
                "call": entry["call"],
                "project": entry["project"],
                "session": entry["session"],
                "model": entry["model"],
                "surface": surface(entrypoint),
                "input": usage.get("input_tokens") or 0,
                "cache_creation": usage.get("cache_creation_input_tokens") or 0,
                "cache_write_1h": (usage.get("cache_creation") or {})
                .get("ephemeral_1h_input_tokens") or 0,
                "cache_read": usage.get("cache_read_input_tokens") or 0,
                "output": usage.get("output_tokens") or 0,
                "tools": entry["tools"],
                "text_chars": entry["text_chars"],
                "agent": agent,
            }
        )
    return turns


def collect_turns(since, until, transcripts_dir=None) -> list[dict]:
    """Collect one row per assistant turn from every transcript under transcripts_dir."""
    root = _resolve_dir(transcripts_dir)
    turns = []
    for path in find_transcripts(root):
        lines = read_lines(path)
        if lines is not None:
            turns.extend(turns_in_file(path, root, since, until, lines))
    return calls.once(turns)


def _flatten_tool_result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict)
            and part.get("type") == "text"
            and isinstance(part.get("text"), str)
        )
    return ""


DRILL_PROJECT_MARK = "-cache-rig-drill-"

SKIP_PREFIXES = ("<system-reminder", "<command-", "Caveat:", "[Request interrupted")


CORRECTION_LINES = 3


def _is_correction(text: str, detector) -> bool:
    """A correction opening any of the first CORRECTION_LINES non-blank lines of a prompt."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return any(detector.is_correction(line) for line in lines[:CORRECTION_LINES])


def new_friction() -> dict:
    return {"denials": 0, "denials_headless": 0, "corrections": 0, "tool_errors": 0, "prompts": 0}


def friction_in_file(path, root, since, until, lines, acc, headless_projects=(),
                     detector=BUILTIN, claimed=None) -> None:
    """Add one transcript's friction counts to ``acc``; subagent transcripts are excluded
    since subagent tool errors are not user friction.
    """
    if "/subagents/" in path:
        return
    rel_path = os.path.relpath(path, str(root))
    is_headless = DRILL_PROJECT_MARK not in rel_path and any(
        sub and sub in rel_path for sub in headless_projects
    )
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not calls.own_user_row(obj, claimed):
            continue
        ts_raw = obj.get("timestamp")
        if not isinstance(ts_raw, str) or not ts_raw:
            continue
        try:
            ts = parse_ts(ts_raw)
        except ValueError:
            continue
        if since is not None and ts < since:
            continue
        if until is not None and ts >= until:
            continue
        message = obj.get("message")
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, str):
            items = [{"type": "text", "text": content}]
        elif isinstance(content, list):
            items = content
        else:
            items = []
        prompted = False
        for item in items:
            if not isinstance(item, dict):
                continue
            itype = item.get("type")
            if itype == "tool_result":
                if not item.get("is_error"):
                    continue
                acc["tool_errors"] += 1
                text = _flatten_tool_result_text(item.get("content"))
                if detector.is_denial(text):
                    acc["denials"] += 1
                    if is_headless:
                        acc["denials_headless"] += 1
            elif itype == "text":
                text = item.get("text")
                if not isinstance(text, str):
                    continue
                if first_nonblank_line(text).startswith(SKIP_PREFIXES):
                    continue
                if not prompted:
                    acc["prompts"] += 1
                    prompted = True
                if _is_correction(text, detector):
                    acc["corrections"] += 1
                    break


def collect_friction(since, until, transcripts_dir=None, headless_projects=(),
                     detector=BUILTIN) -> dict:
    """Count permission denials, self-corrections, tool errors, and human prompts from user-role
    transcript rows. Same window filter as collect_turns but keeps "user" rows.
    """
    root = _resolve_dir(transcripts_dir)
    headless = tuple(headless_projects)
    acc, claimed = new_friction(), set()
    for path in find_transcripts(root):
        lines = read_lines(path)
        if lines is not None:
            friction_in_file(path, root, since, until, lines, acc, headless, detector, claimed)
    return acc


def percentile(sorted_vals, p) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = p * (len(sorted_vals) - 1)
    f = int(k)
    c = min(f + 1, len(sorted_vals) - 1)
    if f == c:
        return sorted_vals[f]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)
