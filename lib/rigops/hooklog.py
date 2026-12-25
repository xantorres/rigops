"""Per-guard counts from the hook decision log: one JSON row per hook run, written by the
hook dispatcher, read here and never written."""
from __future__ import annotations

import json
import re
from pathlib import Path

from rigops import transcripts

LOG_NAME = "hooks.jsonl"
ROTATED = re.compile(r"hooks\.jsonl\.\d{4}-\d{2}-\d{2}")
REFUSALS = frozenset({"deny", "block"})
TOOL_GATE = "PreToolUse"
COUNTS = ("fires", "denials", "blocks", "rewrites")
STAMP = "%Y-%m-%dT%H:%M:%SZ"


def log_files(log_dir) -> list:
    log_dir = Path(log_dir)
    try:
        return sorted(p for p in log_dir.iterdir()
                      if p.is_file() and (p.name == LOG_NAME or ROTATED.fullmatch(p.name)))
    except OSError:
        return []


def moment(stamp):
    """The instant a timestamp names; None unless it is ISO text carrying a time zone."""
    try:
        parsed = transcripts.parse_ts(stamp)
    except (AttributeError, TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else None


def rows(path: Path):
    """Yield each line's row, or None for a line that is not a JSON object."""
    try:
        handle = path.open("rb")
    except OSError:
        return
    with handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                row = None
            yield row if isinstance(row, dict) else None


def outcome(row) -> str | None:
    """Which count a row adds to besides `fires`: a refusal stops a tool call (denial)
    or, on any other event, the turn's end (block)."""
    decision = row.get("decision")
    if not isinstance(decision, str):
        return None
    if decision in REFUSALS:
        return "denials" if row.get("event") == TOOL_GATE else "blocks"
    return "rewrites" if decision == "rewrite" else None


def denied_calls(log_dir, since, until):
    """Yield (instant, row) for each tool call a guard refused in the window."""
    for path in log_files(log_dir):
        for row in rows(path):
            when = moment(row.get("ts")) if row else None
            if when is None or not since <= when < until or outcome(row) != "denials":
                continue
            if isinstance(row.get("branch"), str) and row["branch"]:
                yield when, row


def report(log_dir, since, until) -> dict:
    guards: dict = {}
    seen = skipped = 0
    for path in log_files(log_dir):
        for row in rows(path):
            when = moment(row.get("ts")) if row else None
            name = row.get("branch") if row else None
            if when is not None and not since <= when < until:
                continue
            if when is None or not isinstance(name, str) or not name:
                skipped += 1
                continue
            seen += 1
            counts = guards.setdefault(name, dict.fromkeys(COUNTS, 0))
            counts["fires"] += 1
            kind = outcome(row)
            if kind:
                counts[kind] += 1
    totals = {key: sum(c[key] for c in guards.values()) for key in COUNTS[1:]}
    denied = totals["denials"]
    ranked = sorted(guards.items(), key=lambda kv: (-kv[1]["denials"], -kv[1]["fires"], kv[0]))
    return {
        "since": since.strftime(STAMP), "until": until.strftime(STAMP),
        "rows": seen, "skipped": skipped, **totals,
        "guards": [
            {"guard": name, **counts,
             "denial_pct": round(100 * counts["denials"] / denied, 1) if denied else 0.0}
            for name, counts in ranked
        ],
    }
