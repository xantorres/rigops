from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from rigops import config, core, state

LINE_RE = re.compile(r"^- \[( |x)\] (\d{4}-\d{2}-\d{2}) ([a-z]+): (.+)$")

OPEN_HEADING = "## Open"


def parse(text: str) -> dict:
    """Walk a backlog file's lines, splitting them into items and malformed candidates.

    A candidate is any line starting with "- [" (checkbox syntax). Non-candidate
    lines (prose, indented text) are ignored entirely -- they're not part of the
    machine grammar.
    """
    items = []
    malformed = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.startswith("- ["):
            continue
        m = LINE_RE.match(line)
        if not m:
            reason = "does not match backlog grammar"
            malformed.append({"line_no": line_no, "line": line, "reason": reason})
            continue
        checkbox, date_str, area, rest = m.groups()
        try:
            datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            malformed.append({"line_no": line_no, "line": line, "reason": "invalid date"})
            continue
        items.append({
            "line_no": line_no, "done": checkbox == "x", "date": date_str,
            "area": area, "rest": rest,
        })
    return {"items": items, "malformed": malformed}


def lint(text: str, areas: list) -> dict:
    parsed = parse(text)
    items = parsed["items"]
    unknown_area = [
        {"line_no": it["line_no"], "area": it["area"]} for it in items if it["area"] not in areas
    ]
    return {
        "open": sum(1 for it in items if not it["done"]),
        "done": sum(1 for it in items if it["done"]),
        "malformed": parsed["malformed"],
        "unknown_area": unknown_area,
        "ok": not parsed["malformed"] and not unknown_area,
    }


def format_line(date: str, area: str, text: str) -> str:
    """Build one open-item line. area format/membership is the caller's job (add_line)."""
    if not text:
        raise ValueError("text must not be empty")
    if any(ord(c) < 0x20 for c in text):
        raise ValueError("text must not contain control characters")
    try:
        datetime.strptime(date, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"invalid date: {date!r}") from exc
    return f"- [ ] {date} {area}: {text}"


def add_line(path, area: str, text: str, date: str, areas: list) -> str:
    """Append (newest-first, under the '## Open' heading) a new open item. Returns the line."""
    if area not in areas:
        raise ValueError(f"unknown area {area!r}; must be one of {areas}")
    line = format_line(date, area, text)
    p = Path(path)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        content = f"# Backlog\n\n{OPEN_HEADING}\n\n{line}\n\n## Done\n"
    else:
        lines = p.read_text(encoding="utf-8").splitlines()
        try:
            heading_idx = lines.index(OPEN_HEADING)
        except ValueError as exc:
            raise ValueError("no '## Open' heading") from exc
        insert_at = heading_idx + 1
        if insert_at < len(lines) and lines[insert_at] == "":
            insert_at += 1
        lines.insert(insert_at, line)
        content = "\n".join(lines) + "\n"
    state.atomic_write(p, content)
    return line


def has_open_line(text: str, needle: str) -> bool:
    """True when an OPEN item's raw line contains needle (dedup hook for janitor watermarks)."""
    for line in text.splitlines():
        if not line.startswith("- ["):
            continue
        m = LINE_RE.match(line)
        if not m:
            continue
        checkbox = m.group(1)
        if checkbox == " " and needle in line:
            return True
    return False


def append_findings(path, findings, areas: list, date: str) -> list:
    """Append each finding's proposed line once; a doctor id already in the file is skipped.

    Returns the ids appended. A line that cannot be written raises, so the caller
    never mistakes an unrecorded breach for a recorded one.
    """
    p = Path(path)
    text = p.read_text(encoding="utf-8") if p.exists() else ""
    appended = []
    for finding in findings:
        if f"[doctor:{finding.id}]" in text:
            continue
        prefix = f"- [ ] {date} {finding.area}: "
        line = finding.line(today=datetime.strptime(date, "%Y-%m-%d").date())
        add_line(p, finding.area, line[len(prefix):], date, areas)
        text += line + "\n"
        appended.append(finding.id)
    return appended


def propose_findings(cfg: dict, findings: list, today: str) -> list:
    """Append each proposed backlog line once; an unwritable line becomes an error finding."""
    proposed = [f for f in findings if f.severity != "error"]
    if not proposed:
        return []
    path = config.expand(config.get(cfg, "backlog.path"))
    areas = config.get(cfg, "backlog.areas")
    try:
        append_findings(path, proposed, areas, today)
    except (OSError, ValueError) as exc:
        return [core.Finding(
            check="backlog", area="doctor", key="append", severity="error",
            symptom=f"proposed backlog line not appended: {exc}",
            evidence=str(path),
            fix="fix the backlog file or its area list; the line stays proposed",
        )]
    return []
