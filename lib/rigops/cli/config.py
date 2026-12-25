from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from rigops import check_tags, cli, cost
from rigops import config as rigops_config
from rigops import config_spec
from rigops.errors import RigopsError

_MISSING = object()


def cmd_get(args) -> int:
    cfg = rigops_config.load()
    value = rigops_config.get(cfg, args.key, _MISSING)
    if value is _MISSING:
        return 1
    print(json.dumps(value, separators=(",", ":"), sort_keys=True))
    return 0


def cmd_path(_args) -> int:
    print(rigops_config.config_path())
    return 0


def cmd_check(_args) -> int:
    path = rigops_config.config_path()
    try:
        cfg = rigops_config.load()
    except RigopsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for key, note in rigops_config.unknown_keys(cfg):
        if note is None:
            print(f"warning: unknown config key: {key}", file=sys.stderr)
        else:
            print(f"removed in {config_spec.REMOVED_RELEASE}: {key} ({note})", file=sys.stderr)
    problems = _tag_problems(cfg)
    problems += cost.price_problems(rigops_config.get(cfg, "ledger.list_prices", {}) or {})
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"config: OK ({path})")
    return 0


def _tag_problems(cfg: dict) -> list:
    today = date.today()
    found = []
    for check in rigops_config.get(cfg, "doctor.checks.custom", []) or []:
        name = check.get("name", rigops_config.UNNAMED_CUSTOM_CHECK) if isinstance(check, dict) else "?"
        for index, tag in enumerate(check.get("tags") or [] if isinstance(check, dict) else []):
            problem = check_tags.tag_problem(tag, today)
            if problem:
                found.append(f"custom check {name!r} tags[{index}]: {problem}")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rigops config", description=cli.COMMANDS["config"])
    sub = parser.add_subparsers(dest="command", required=True)

    get_parser = sub.add_parser("get", help="print a dotted config key")
    get_parser.add_argument("key")
    get_parser.set_defaults(func=cmd_get)

    path_parser = sub.add_parser("path", help="print the resolved config file path")
    path_parser.set_defaults(func=cmd_path)

    check_parser = sub.add_parser("check", help="load config and report status")
    check_parser.set_defaults(func=cmd_check)

    args = parser.parse_args(argv)
    return args.func(args)

