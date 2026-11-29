"""An agent whose prose says it never edits must not be granted an edit tool.

The prose is what the dispatcher reads when picking an agent, the ``tools`` line
is what the runtime enforces; when they disagree, the prose is a promise nothing
keeps. An absent ``tools`` line grants every tool, so it counts as granting edit.
Claims are matched on the agent's own sentences only: parenthetical asides and
fenced code are dropped, and a read-only qualifier on shell, git or similar is a
statement about that tool rather than about the agent.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from rigops import core

AREA = "docs"
CHECK = "agents"

CLAIM_RE = re.compile(
    r"\bread-only\b|\bnever\s+(?:edits?|writes?)(?:\s*/\s*(?:edit|write))?\b|\bno\s+edit\s+tool\b"
    r"|\b(?:does\s+not|doesn't|must\s+not|cannot|can't|do\s+not|don't)\s+(?:edit|write)\b",
    re.IGNORECASE,
)
SCOPE_AFTER_RE = re.compile(r"\s+(?:\S+\s+){0,3}?(?:outside|except|in|under)\b", re.IGNORECASE)
NEGATED_RE = re.compile(r"(?:\bnot|\bisn't|\bnon-?|\bnever|\bno)\s*$", re.IGNORECASE)
SCOPED_RE = re.compile(
    r"\b(?:shell|bash|git|gh|sql|database|db|api|mcp|network|access)\b\W+(?:is\s+)?read-only\b",
    re.IGNORECASE,
)
RIG_ROOT = "~/rig"
RENDERED_RE = re.compile(r"rendered by .*? from (\S+?);")
ASIDE_RE = re.compile(r"\([^()]*\)")
FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+|\n")


def _sentences(text: str):
    text = FENCE_RE.sub(" ", text)
    while True:
        stripped = ASIDE_RE.sub(" ", text)
        if stripped == text:
            break
        text = stripped
    return [s for s in SENTENCE_RE.split(text) if s.strip()]


def _claims_read_only(text: str) -> bool:
    for sentence in _sentences(text):
        if SCOPED_RE.search(sentence):
            continue
        for match in CLAIM_RE.finditer(sentence):
            if NEGATED_RE.search(sentence[:match.start()]):
                continue
            scoped = SCOPE_AFTER_RE.match(sentence, match.end())
            if "read-only" not in match.group().lower() and scoped:
                continue
            return True
    return False


def _grants_edit(fields: dict) -> bool:
    if "tools" not in fields:
        return True
    tools = fields["tools"]
    if isinstance(tools, str):
        tools = tools.split(",")
    return "edit" in (t.strip().lower() for t in tools)


def _grants_bash(fields: dict) -> bool:
    if "tools" not in fields:
        return True
    tools = fields["tools"]
    if isinstance(tools, str):
        tools = tools.split(",")
    return any(str(t).strip().lower().startswith("bash") for t in tools or [])


def _header_source(body: str):
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        if not line.startswith("<!--"):
            return None
        match = RENDERED_RE.search(line)
        if match:
            return match.group(1)
    return None


def _source_reason(raw: str) -> tuple:
    path = Path(os.path.expanduser(raw))
    root = Path(os.path.expanduser(RIG_ROOT)).resolve()
    try:
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            return "", f"source outside {RIG_ROOT}: {path}"
        if resolved.is_dir():
            return "", f"source is a directory: {path}"
        if resolved.exists() and not resolved.is_file():
            return "", f"source is not a regular file: {path}"
        source, _ = core.parse_frontmatter(core.read_text(resolved))
    except FileNotFoundError:
        return "", f"source missing: {path}"
    except (OSError, ValueError):
        return "", f"source unreadable: {path}"
    return str(source.get("bash_reason", "")).strip(), ""


def _bash_reason(fields: dict, body: str) -> tuple:
    """The renderer drops unknown keys, so the reason lives in the source the header names."""
    problem = ""
    raw = _header_source(body)
    if raw:
        reason, problem = _source_reason(raw)
        if reason:
            return reason, ""
    return str(fields.get("bash_reason", "")).strip(), problem


def run(cfg):
    findings = []
    for agent_file in sorted((core.CLAUDE_DIR / "agents").glob("*.md")):
        try:
            fields, body = core.parse_frontmatter(core.read_text(agent_file))
        except OSError:
            continue
        prose = f"{fields.get('description', '')}\n{body}"
        name = fields.get("name", agent_file.stem)
        claims = _claims_read_only(prose)
        tools = fields.get("tools", "(all)")
        reason, problem = ("", "")
        if claims and _grants_bash(fields):
            reason, problem = _bash_reason(fields, body)
        if claims and _grants_bash(fields) and not reason:
            detail = f"; bash_reason {problem}" if problem else ""
            findings.append(core.Finding(
                check=CHECK, area=AREA, key=f"read_only_bash:{name}",
                symptom=f"{name}: claims read-only but grants bash (tools={tools}{detail})",
                evidence=str(agent_file),
                fix="drop `bash` from tools, or state why in a `bash_reason:` frontmatter line",
            ))
        if _grants_edit(fields) and claims:
            findings.append(core.Finding(
                check=CHECK, area=AREA, key=f"read_only_edit:{name}",
                symptom=f"{name}: claims read-only but grants edit (tools={tools})",
                evidence=str(agent_file),
                fix="drop `edit` from tools, or remove the read-only claim from the prose",
            ))
    return findings
