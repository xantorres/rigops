from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

from rigops import config as rigops_config
from rigops import core as rigops_core
from rigops import doctor as config_checks
from rigops import state
from rigops.errors import RigopsError

RED = config_checks.ids.EXIT_1_STATUSES


def with_since(gates: list, previous, ts: str) -> list:
    """A gate keeps its first ts while it stays in the record at the same red-or-not level."""
    known = {}
    if isinstance(previous, dict) and isinstance(previous.get("gates"), list):
        known = {(g.get("kind"), g.get("name"), g.get("status") in RED): g["since"]
                 for g in previous["gates"]
                 if isinstance(g, dict) and isinstance(g.get("since"), str)}
    return [{**g, "since": known.get((g["kind"], g["name"], g["status"] in RED), ts)}
            for g in gates]


def _record_config_error(exc: Exception) -> None:
    """A config that will not load must still leave a red gate for the session card."""
    ts = datetime.now(timezone.utc).strftime(rigops_core.UTC_STAMP)
    path = rigops_core.local_state_path(rigops_core.GATES_STATE_NAME)
    gate = {"kind": "config", "name": "load", "detail": str(exc), "status": "fail"}
    try:
        try:
            previous = json.loads(path.read_text())
        except (ValueError, OSError):
            previous = None
        record = {"version": 1, "ts": ts, "gates": with_since([gate], previous, ts)}
        state.atomic_write(path, json.dumps(record, indent=2, sort_keys=True))
    except OSError as err:
        print(f"warning: gates record not written: {err}", file=sys.stderr)


def load_config(args):
    """The config, or None when it will not load and --exit-zero asks for a quiet exit."""
    try:
        return rigops_config.load()
    except RigopsError as exc:
        if not args.config_only:
            _record_config_error(exc)
        if args.exit_zero:
            print(f"error: {exc}", file=sys.stderr)
            return None
        raise
