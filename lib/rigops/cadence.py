"""Cadence words the doctor reads: interval kinds, per-kind slack, and passed deadlines."""

from __future__ import annotations

import re
from datetime import date

from rigops import core

CADENCE_DAILY_HHMM_RE = re.compile(r"daily\s+(\d{1,2}):(\d{2})")
CADENCE_WEEKLY_RE = re.compile(r"weekly", re.IGNORECASE)
CADENCE_MONTHLY_RE = re.compile(r"monthly", re.IGNORECASE)
CADENCE_QUARTERLY_RE = re.compile(r"quarterly", re.IGNORECASE)
CADENCE_DEADLINE_RE = re.compile(r"deadline\s+(\d{4}-\d{2}-\d{2})", re.IGNORECASE)
DEFAULT_SLACK = 1.5


def slack_for(cadence: str, table) -> float:
    """Interval multiplier for a cadence: its kind's entry, else "default", else 1.5."""
    table = table or {}
    kind = "default"
    if CADENCE_WEEKLY_RE.search(cadence or ""):
        kind = "weekly"
    elif CADENCE_MONTHLY_RE.search(cadence or ""):
        kind = "monthly"
    elif CADENCE_QUARTERLY_RE.search(cadence or ""):
        kind = "quarterly"
    elif CADENCE_DAILY_HHMM_RE.search(cadence or ""):
        kind = "daily"
    return table.get(kind, table.get("default", DEFAULT_SLACK))


def deadline_findings(items: list, today: date) -> list:
    """A warning per registry row whose `deadline YYYY-MM-DD` cadence is already behind us."""
    found = []
    for item in items:
        m = CADENCE_DEADLINE_RE.search(item.get("cadence", ""))
        if not m:
            continue
        try:
            due = date.fromisoformat(m.group(1))
        except ValueError:
            continue
        if due < today:
            job_id = item.get("id", "unknown")
            found.append(core.Finding(
                check="deadline", area="jobs", key=f"{job_id}:{due.isoformat()}",
                symptom=f"{job_id}: deadline passed ({due.isoformat()})",
                evidence=f"registry row {job_id} cadence {item.get('cadence', '')}",
                fix="close the row or re-date it", severity="warn",
            ))
    return found
