from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

from rigops import cli, core, fmt, hooklog, hookretry, transcripts, usage
from rigops import config as rigops_config

HEADERS = ("guard", "fires", "denials", "share", "blocks", "rewrites")
RETRY_HEADERS = ("guard", "denials", "matched", "retried", "share", "repeated")
SKILL_HEADERS = ("skill", "invocations", "reads")
AGENT_HEADERS = ("agent", "dispatches", "tier", "launches", "model", "eit/launch p50")


def _table(rows: list, headers: tuple) -> str:
    # A name read from a log can hold a lone surrogate, which a UTF-8 stream refuses.
    return fmt.table(
        [[str(cell).encode("utf-8", "backslashreplace").decode() for cell in row]
         for row in rows],
        headers)


def print_human(report: dict) -> None:
    print(f"hook decisions {report['since']} to {report['until']}: {report['rows']} rows, "
          f"denials {report['denials']}, blocks {report['blocks']}, "
          f"rewrites {report['rewrites']}")
    rows = [
        (g["guard"], g["fires"], g["denials"], f"{g['denial_pct']:.1f}%", g["blocks"],
         g["rewrites"])
        for g in report["guards"]
    ]
    print(_table(rows, HEADERS))
    if report["skipped"]:
        print(f"unreadable rows skipped: {report['skipped']}")


def print_retries(retries: dict) -> None:
    total = retries["matched"] + retries["unmatched"]
    print(f"\ndenials followed by a success within {retries['turns']} turns: "
          f"{retries['matched']} of {total} matched to a transcript call")
    rows = [
        (g["guard"], g["denials"], g["matched"], g["retried"],
         "-" if g["retried_pct"] is None else f"{g['retried_pct']:.1f}%", g["repeated"])
        for g in retries["guards"]
    ]
    print(_table(rows, RETRY_HEADERS))


def _or_dash(value):
    return "-" if value is None else value


def print_usage(used: dict) -> None:
    print()
    if used["skills"]:
        print(_table([(s["skill"], s["invocations"], s["reads"]) for s in used["skills"]],
                     SKILL_HEADERS))
    else:
        print("no skill use in the window")
    print()
    if used["agents"]:
        rows = [
            (a["agent"], a["dispatches"], _or_dash(a["tier"]), a["launches"],
             _or_dash(a["model"]), _or_dash(a["launch_eit_p50"]))
            for a in used["agents"]
        ]
        print(_table(rows, AGENT_HEADERS))
    else:
        print("no subagent use in the window")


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
    parser.add_argument(
        "--retries", action="store_true",
        help="also count, per guard, the denials followed within 3 turns by a call of the "
             "same tool (for a shell command, the same program) that went through",
    )
    parser.add_argument(
        "--usage", action="store_true",
        help="also count skill invocations and skill-file reads per skill, and dispatches, "
             "launches and median tokens per subagent type",
    )
    parser.add_argument(
        "--transcripts-dir", default=None,
        help="session transcripts read by --retries and --usage (default: from config)")
    args = parser.parse_args(transcripts.attach_dash_values(sys.argv[1:] if argv is None else argv))

    now = dt.datetime.now(dt.timezone.utc)
    since = transcripts.parse_bound(args.since, now)
    until = transcripts.parse_bound(args.until, now) or now
    log_dir = (rigops_config.expand(args.log_dir) if args.log_dir
               else core.local_state_path(hooklog.LOG_NAME).parent)

    report = hooklog.report(log_dir, since, until)
    tdir = rigops_config.expand(args.transcripts_dir) if args.transcripts_dir else None
    if (args.retries or args.usage) and tdir is not None and not tdir.is_dir():
        print(f"error: --transcripts-dir not found: {tdir}", file=sys.stderr)
        return 2
    if args.retries:
        report["retries"] = hookretry.retries(log_dir, since, until, tdir)
    if args.usage:
        report["usage"] = usage.report(log_dir, since, until, tdir)
    if args.json:
        print(json.dumps({"version": 1, **report}, indent=2))
        return 0
    if hooklog.log_files(log_dir):
        print_human(report)
        if args.retries:
            print_retries(report["retries"])
    else:
        print(f"no hook log in {log_dir}")
    if args.usage:
        print_usage(report["usage"])
    return 0
