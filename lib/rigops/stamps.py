"""Stamp files for scheduled tasks that leave no evidence file of their own.

A desktop-scheduled task records each run as a session file carrying the task id
and a creation time. The doctor judges evidence by file mtime, so the newest
matching session's creation time is written onto a stamp file's mtime.
"""

from __future__ import annotations

import glob
import json
import os

from rigops import config, state


def _newest_created(task_id: str, pattern: str):
    newest = None
    for name in glob.glob(str(config.expand(pattern))):
        try:
            with open(name, encoding="utf-8") as handle:
                row = json.load(handle)
            created = row["createdAt"] / 1000
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if isinstance(row, dict) and row.get("scheduledTaskId") == task_id:
            newest = created if newest is None else max(newest, created)
    return newest


def write_task_stamps(entries: list) -> list:
    """Touch each entry's stamp file to its task's newest run; return the stamps written."""
    written = []
    for entry in entries:
        newest = _newest_created(entry["task_id"], entry["sessions"])
        if newest is None:
            continue
        path = config.expand(entry["stamp"])
        try:
            state.atomic_write(path, "")
            os.utime(path, (newest, newest))
        except OSError:
            continue
        written.append(str(entry["stamp"]))
    return written
