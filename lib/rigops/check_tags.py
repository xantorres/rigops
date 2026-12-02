from __future__ import annotations

import re
from datetime import date, timedelta

TAG_CLASSES = ("decision", "history", "external")
TAG_MAX_DAYS = 30
_FIELDS = ("class", "match", "owner", "until", "reason")


def tag_problem(tag, today: date) -> str | None:
    if not isinstance(tag, dict):
        return "tag is not an object"
    for field in _FIELDS:
        value = tag.get(field)
        if not isinstance(value, str) or not value.strip():
            return f"missing or empty {field}"
    if tag["class"] not in TAG_CLASSES:
        return f"class must be one of {', '.join(TAG_CLASSES)}"
    try:
        until = date.fromisoformat(tag["until"])
    except ValueError:
        return f"until {tag['until']!r} is not YYYY-MM-DD"
    if until > today + timedelta(days=TAG_MAX_DAYS):
        return f"until {tag['until']} is more than {TAG_MAX_DAYS} days out"
    try:
        re.compile(tag["match"])
    except re.error as exc:
        return f"bad match regex: {exc}"
    return None


def classify_line(line: str, tags: list, today: date) -> tuple[str, dict | None, str]:
    """(state, tag, note): state is covered, expired, invalid or none."""
    expired = invalid = None
    for tag in tags if isinstance(tags, list) else []:
        if not isinstance(tag, dict):
            continue
        problem = tag_problem(tag, today)
        if problem is not None:
            if invalid is None and _matches(tag, line):
                invalid = tag
            continue
        if not _matches(tag, line):
            continue
        if today <= date.fromisoformat(tag["until"]):
            return "covered", tag, ""
        expired = expired or tag
    if expired is not None:
        label = f"{expired['class'].upper()} tag (until {expired['until']})"
        return "expired", expired, f"expired {label}: "
    if invalid is not None:
        return "invalid", invalid, "invalid tag: "
    return "none", None, ""


def _matches(tag: dict, line: str) -> bool:
    try:
        return re.fullmatch(tag["match"], line) is not None
    except (re.error, KeyError, TypeError):
        return False


def apply_tags(name: str, status: str, fallback: str, stdout: str, tags: list,
               today: date) -> dict:
    lines = [ln.strip() for ln in (stdout or "").splitlines() if ln.strip()]
    judged = [(ln, *classify_line(ln, tags, today)) for ln in lines]
    uncovered = [j for j in judged if j[1] != "covered"]
    covered = [j for j in judged if j[1] == "covered"]
    if judged and not uncovered:
        tag = covered[0][2]
        head = f"{tag['class'].upper()} owner={tag['owner']} until={tag['until']}"
        detail = f"{head}: {tag['reason']}"
        if len(judged) > 1:
            detail += f" (+{len(judged) - 1} more lines)"
        return {"name": name, "status": "warn", "class": tag["class"], "detail": detail}
    detail = (uncovered[0][3] + uncovered[0][0])[:200] if uncovered else fallback
    if covered:
        detail += f" (+{len(covered)} tagged)"
    return {"name": name, "status": status, "detail": detail}
