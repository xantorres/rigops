"""Was a refused tool call followed by one of the same kind that went through? Joins the hook
decision log to session transcripts and reports counts per guard, never the calls themselves."""
from __future__ import annotations

import itertools
import json
import os
import re
from collections import defaultdict, namedtuple
from pathlib import Path

from rigops import hooklog, transcripts

WITHIN_TURNS = 3
# Seconds the decision may sit before or after the transcript line of the call it refused.
EARLY, LATE = 2, 120
SHELL = "Bash"
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=\S*")
COUNTS = ("denials", "matched", "retried", "repeated")

Call = namedtuple("Call", "when tool input id")


def _command(tool_input) -> str:
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return command if isinstance(command, str) else ""


def command_class(tool, tool_input) -> tuple:
    """The tool and, for a shell command, the program it runs: one leading `cd DIR &&` and
    leading `VAR=value` words are skipped."""
    if tool != SHELL:
        return (tool,)
    words = _command(tool_input).split()
    if words[:1] == ["cd"] and "&&" in words:
        words = words[words.index("&&") + 1:]
    words = list(itertools.dropwhile(ASSIGNMENT.fullmatch, words))
    return (tool, os.path.basename(words[0]) if words else "")


def _same_call(one: Call, other: Call) -> bool:
    if one.tool != other.tool:
        return False
    if one.tool == SHELL:
        return _command(one.input).split() == _command(other.input).split()
    return one.input == other.input


def _files_by_session(transcripts_dir) -> dict:
    """A session's own transcript and those of the subagents it launched."""
    root = transcripts.default_transcripts_dir() if transcripts_dir is None else transcripts_dir
    files = defaultdict(list)
    for path in transcripts.find_transcripts(root):
        parts = Path(transcripts.relative_path(path, root)).parts
        files[parts[1] if len(parts) > 2 else Path(path).stem].append(path)
    return files


def _text(value):
    return value if isinstance(value, str) and value else None


def _load(path) -> tuple:
    """One transcript as turns, each the calls it made, and whether each call came back
    as an error."""
    turns, turn_of, errored = [], {}, {}
    try:
        handle = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return turns, errored
    with handle:
        for line in handle:
            if '"assistant"' not in line and '"tool_result"' not in line:
                continue
            try:
                entry = json.loads(line)
            except (ValueError, RecursionError):
                continue
            message = entry.get("message") if isinstance(entry, dict) else None
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, list):
                continue
            items = [item for item in content if isinstance(item, dict)]
            if entry.get("type") == "assistant":
                at = turn_of.setdefault(_text(message.get("id")) or len(turns), len(turns))
                if at == len(turns):
                    turns.append([])
                when = hooklog.moment(entry.get("timestamp"))
                turns[at].extend(
                    Call(when, item.get("name"), item.get("input"), item["id"])
                    for item in items
                    if item.get("type") == "tool_use" and _text(item.get("id")))
            elif entry.get("type") == "user":
                for item in items:
                    if item.get("type") == "tool_result" and _text(item.get("tool_use_id")):
                        errored[item["tool_use_id"]] = bool(item.get("is_error"))
    return turns, errored


def _refused_call(loaded, when, tool, used):
    """The unclaimed errored call of this tool nearest the decision, as (turns, errored,
    turn index, call)."""
    best = None
    for turns, errored in loaded:
        for at, turn in enumerate(turns):
            for call in turn:
                if (call.tool != tool or call.when is None or call.id in used
                        or errored.get(call.id) is not True):
                    continue
                gap = (when - call.when).total_seconds()
                if -EARLY <= gap <= LATE and (best is None or abs(gap) < best[0]):
                    best = (abs(gap), turns, errored, at, call)
    return best and best[1:]


def _follow_up(turns, errored, at, refused: Call) -> tuple:
    kind = command_class(refused.tool, refused.input)
    went_through = [
        call for turn in turns[at + 1:at + 1 + WITHIN_TURNS] for call in turn
        if errored.get(call.id) is False and command_class(call.tool, call.input) == kind
    ]
    return bool(went_through), any(_same_call(refused, call) for call in went_through)


def retries(log_dir, since, until, transcripts_dir=None) -> dict:
    by_session = defaultdict(list)
    for when, row in hooklog.denied_calls(log_dir, since, until):
        session = row.get("session_id")
        by_session[session if isinstance(session, str) else None].append(
            (when, row.get("tool"), row["branch"]))
    files = _files_by_session(transcripts_dir) if by_session else {}
    guards: dict = {}
    for session, denials in by_session.items():
        loaded = [_load(path) for path in files.get(session, ())]
        used = set()
        for when, tool, guard in sorted(denials, key=lambda denial: denial[0]):
            counts = guards.setdefault(guard, dict.fromkeys(COUNTS, 0))
            counts["denials"] += 1
            found = _refused_call(loaded, when, tool, used)
            if not found:
                continue
            used.add(found[-1].id)
            retried, repeated = _follow_up(*found)
            counts["matched"] += 1
            counts["retried"] += retried
            counts["repeated"] += repeated
    matched = sum(counts["matched"] for counts in guards.values())
    ranked = sorted(guards.items(), key=lambda kv: (-kv[1]["denials"], kv[0]))
    return {
        "turns": WITHIN_TURNS,
        "matched": matched,
        "unmatched": sum(counts["denials"] for counts in guards.values()) - matched,
        "guards": [
            {"guard": name, **counts,
             "retried_pct": (round(100 * counts["retried"] / counts["matched"], 1)
                             if counts["matched"] else None)}
            for name, counts in ranked
        ],
    }
