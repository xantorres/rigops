"""Which skills and subagent types a window used, read from session transcripts and the
dispatch log. Reports names and counts, never a call's arguments or a prompt."""
from __future__ import annotations

import json
import os
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from rigops import hooklog, levers, transcripts

DISPATCH_LOG = "dispatch.jsonl"
SKILL_FILE = "SKILL.md"
SKILLS_DIR = "skills"
UNREADABLE = (AttributeError, TypeError, ValueError, RecursionError)


def _skill_use(call: dict) -> tuple | None:
    """(count, skill) for a tool call that invokes a skill or reads its skill file."""
    tool_input = call.get("input")
    if not isinstance(tool_input, dict):
        return None
    if call.get("name") == "Skill":
        named = tool_input.get("skill")
        skill = named.rsplit(":", 1)[-1] if isinstance(named, str) else ""
        return ("invocations", skill) if skill else None
    file = tool_input.get("file_path") if call.get("name") == "Read" else None
    parts = file.split("/")[-3:] if isinstance(file, str) else ()
    # Only skills/<name>/SKILL.md: any other parent directory is a path, not a skill name.
    if len(parts) == 3 and parts[0] == SKILLS_DIR and parts[1] and parts[2] == SKILL_FILE:
        return ("reads", parts[1])
    return None


def _skill_uses(lines, since, until, seen):
    for line in lines:
        if '"Skill"' not in line and SKILL_FILE not in line:
            continue
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(entry, dict) or entry.get("type") != "assistant":
            continue
        when = hooklog.moment(entry.get("timestamp"))
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if when is None or not since <= when < until or not isinstance(content, list):
            continue
        for item in content:
            if not isinstance(item, dict) or item.get("type") != "tool_use":
                continue
            use = _skill_use(item)
            call = item.get("id") if isinstance(item.get("id"), str) else None
            if not use or call in seen:
                continue
            # A resumed session's transcript repeats the calls of the one it continues.
            if call:
                seen.add(call)
            yield use


def _scan(since, until, transcripts_dir) -> tuple:
    """One read of every transcript the window can touch: skill uses per skill, and per
    subagent type the tokens of each launch and of each model family."""
    root = transcripts.default_transcripts_dir() if transcripts_dir is None else transcripts_dir
    skills, launches, families = defaultdict(Counter), defaultdict(list), defaultdict(Counter)
    seen = set()
    for path in transcripts.find_transcripts(root):
        try:
            stale = os.stat(path).st_mtime < since.timestamp()
        except OSError:
            continue
        lines = None if stale else transcripts.read_lines(path)
        if lines is None:
            continue
        for count, skill in _skill_uses(lines, since, until, seen):
            skills[skill][count] += 1
        kind = transcripts.agent_type(path)
        if kind:
            _add_launch(kind, path, root, since, until, lines, launches, families)
    return skills, launches, families


def _add_launch(kind, path, root, since, until, lines, launches, families) -> None:
    try:
        turns = transcripts.turns_in_file(path, root, since, until, lines)
        spent = Counter()
        for turn in turns:
            spent[levers.model_family(turn["model"])] += transcripts.eit(turn)
    except UNREADABLE:
        return
    if turns:
        launches[kind].append(sum(spent.values()))
        families[kind].update(spent)


def _dispatches(log_dir, since, until) -> dict:
    """Rows of the dispatch log in the window, per agent type and tier asked for."""
    tiers = defaultdict(Counter)
    for row in hooklog.rows(Path(log_dir) / DISPATCH_LOG):
        when = hooklog.moment(row.get("ts")) if row else None
        agent = row.get("agent") if row else None
        if when is None or not since <= when < until or not isinstance(agent, str) or not agent:
            continue
        tier = row.get("tier") or row.get("model")
        tiers[agent][tier if isinstance(tier, str) else ""] += 1
    return tiers


def _most(counts) -> str | None:
    named = [name for name in counts or () if name]
    return min(named, key=lambda name: (-counts[name], name)) if named else None


def report(log_dir, since, until, transcripts_dir=None) -> dict:
    skills, launches, families = _scan(since, until, transcripts_dir)
    tiers = _dispatches(log_dir, since, until)
    agents = [
        {"agent": name, "dispatches": sum(tiers.get(name, {}).values()),
         "tier": _most(tiers.get(name)), "launches": len(launches.get(name, ())),
         "model": _most(families.get(name)),
         "launch_eit_p50": round(statistics.median(launches[name])) if name in launches else None}
        for name in set(tiers) | set(launches)
    ]
    return {
        "skills": [
            {"skill": name, "invocations": counts["invocations"], "reads": counts["reads"]}
            for name, counts in sorted(
                skills.items(), key=lambda kv: (-kv[1]["invocations"], -kv[1]["reads"], kv[0]))
        ],
        "agents": sorted(agents, key=lambda a: (-a["launches"], -a["dispatches"], a["agent"])),
    }
