from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

from rigops import cli, core, fmt, hooklog, transcripts
from rigops import config as rigops_config

HEADERS = ("guard", "fires", "denials", "share", "blocks", "rewrites")


def print_human(report: dict) -> None:
    print(f"hook decisions {report['since']} to {report['until']}: {report['rows']} rows, "
          f"denials {report['denials']}, blocks {report['blocks']}, "
          f"rewrites {report['rewrites']}")
    rows = [
        (g["guard"], g["fires"], g["denials"], f"{g['denial_pct']:.1f}%", g["blocks"],
         g["rewrites"])
        for g in report["guards"]
    ]
    print(fmt.table(rows, HEADERS))
    if report["skipped"]:
        print(f"unreadable rows skipped: {report['skipped']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rigops hooks", description=cli.COMMANDS["hooks"])
    parser.add_argument("--since", default="-30d", help="ISO date/time, 'today', or '-Nd'")
    parser.add_argument("--until", default=None, help="ISO date/time (default: now)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--log-dir", default=None,
        help="directory holding hooks.jsonl and its dated rotations "
             "(default: $XDG_STATE_HOME/rigops)",
    )
    args = parser.parse_args(transcripts.attach_dash_values(sys.argv[1:] if argv is None else argv))

    now = dt.datetime.now(dt.timezone.utc)
    since = transcripts.parse_bound(args.since, now)
    until = transcripts.parse_bound(args.until, now) or now
    log_dir = (rigops_config.expand(args.log_dir) if args.log_dir
               else core.local_state_path(hooklog.LOG_NAME).parent)

    report = hooklog.report(log_dir, since, until)
    if args.json:
        print(json.dumps({"version": 1, **report}, indent=2))
    elif not hooklog.log_files(log_dir):
        print(f"no hook log in {log_dir}")
    else:
        print_human(report)
    return 0
