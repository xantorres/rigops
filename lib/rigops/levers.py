from __future__ import annotations

import datetime as dt
import glob
import os
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

from rigops import config as rigops_config
from rigops import core, corpus, cost, fmt, ledger_row, modelmix, rebuilds, starts, transcripts
from rigops.detector import Detector
from rigops.errors import RigopsError
from rigops.outcomes import OUTCOME_COLUMNS, OUTCOME_NOTE, outcome_fields
from rigops.sources import ccusage, command

WINDOW_DAYS = 7
SMOOTH_DAYS = 30
CHEAP_MODELS = ("sonnet", "haiku")

BASE_MD_COLUMNS = [
    ("date", "date"), ("label", "label"), ("turns", "turns"), ("sessions", "sessions"),
    ("eit_per_turn", "EIT/turn 7d"), ("eit_per_turn_30d", "EIT/turn 30d"),
    ("out_per_turn", "out/turn"), ("text_per_prompt", "text/prompt"),
    ("ctx_p50", "ctx p50"), ("over300k_pct", ">300k EIT %"),
    ("cache_hit_pct", "cache %"), ("turn1_p10", "turn-1 p10"), ("turn1_p50", "turn-1 p50"),
]
TAIL_MD_COLUMNS = [
    ("agent_per_100", "Agent/100"), ("cheap_model_eit_pct", "cheap-model EIT %"),
    ("subagent_cheap_eit_pct", "subagent cheap %"),
    ("fixed_tax_b", "fixed tax"), ("denials", "denials"), ("denials_headless", "denials hl"),
    ("corrections", "corrections"), ("tier3_breaches", "tier3 sess"),
    ("tool_err_per_100", "tool err/100"),
]

MD_HEADER = """# Token ledger

One row per ledger run (`rigops ledger`). Window = the 7 full days before the row date.
Columns map to levers: turn-1 and ctx p50 track context diet and discipline (p10 is the
floor a bare harness plus a small first prompt costs, p50 is a typical session start);
Agent/100 tracks delegation rate; cheap-model EIT % is the overall cheap-model share
(moves with the main session's model), while subagent cheap % is the same share over
subagent turns only, the routing lever; out/turn counts every output token (thinking,
tool-call arguments, text) per API response, so it moves with effort level and
batching; text/prompt tracks prose verbosity as main-thread
text characters per human prompt; cache % tracks prompt-cache reuse; fixed tax tracks the
always-loaded config bytes named in `fixed_tax.paths`/`fixed_tax.globs`, the regrowth
gauge for the per-session fixed context cost.
Denials, denials hl, corrections, tier3 sess, and tool err/100 track interaction friction:
permission denials (all vs. headless-run only), user self-corrections, sessions that crossed
the third context-nudge tier, and tool-result errors per 100 turns; a correction counts when
it opens any of the first three non-blank lines of a message; one later goes uncounted.
""" + starts.TURN1_NOTE + OUTCOME_NOTE + (
    "Machine form of the same rows: `ledger.jsonl`. Re-run with `--show` to print this table.\n\n")


def md_columns(watch_projects: dict) -> list[tuple[str, str]]:
    per_project = [(f"turn1_{slug}", f"{slug} turn-1 p10") for slug in sorted(watch_projects)]
    return BASE_MD_COLUMNS + starts.TURN1_COLUMNS + per_project + TAIL_MD_COLUMNS + OUTCOME_COLUMNS


def model_family(model: str) -> str:
    m = re.match(r"^claude-([a-z]+)", model or "")
    return m.group(1) if m else "other"


def median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def fixed_tax_entries(cfg=None) -> list[tuple[Path, int]]:
    """Per-file byte sizes counted toward the fixed context tax (always-loaded config).

    fixed_tax.paths are flat files, always counted. fixed_tax.globs are glob
    patterns; a matched file is excluded when its frontmatter declares
    a top-level paths: key (it's path-scoped, not always-loaded).
    """
    cfg = cfg if cfg is not None else rigops_config.load()
    entries: list[tuple[Path, int]] = []
    seen: set[Path] = set()
    for raw in rigops_config.get(cfg, "fixed_tax.paths", []) or []:
        p = rigops_config.expand(raw)
        if not p.is_file():
            print(f"warning: fixed_tax.paths entry not found: {raw}", file=sys.stderr)
            continue
        resolved = p.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        entries.append((p, p.stat().st_size))
    for pattern in rigops_config.get(cfg, "fixed_tax.globs", []) or []:
        expanded = str(rigops_config.expand(pattern))
        for match in sorted(glob.glob(expanded, recursive=True)):
            p = Path(match)
            if not p.is_file():
                continue
            if not core.is_always_on(p):
                continue
            resolved = p.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            entries.append((p, p.stat().st_size))
    return entries


BUILTIN_SOURCES = {"ccusage": (ccusage, 60)}


def source_annotations(cfg, since: dt.datetime, until: dt.datetime) -> dict:
    """External-tool annotations for one ledger row. probe() gates each
    built-in adapter so an absent tool never spawns a subprocess."""
    out = {}
    for name, (adapter, timeout_default) in BUILTIN_SOURCES.items():
        spec = rigops_config.get(cfg, f"sources.{name}", {}) or {}
        spec = spec if isinstance(spec, dict) else {}
        timeout = spec.get("timeout_s", timeout_default)
        out[name] = (
            adapter.window(since, until, argv=spec.get("argv"), timeout_s=timeout)
            if adapter.probe() else None
        )
    custom_specs = rigops_config.get(cfg, "sources.custom", []) or []
    # A custom entry reusing a built-in name would replace its shape and crash
    # summary_line's cost_usd read.
    custom_specs = [
        spec for spec in custom_specs
        if not (isinstance(spec, dict) and spec.get("name") in BUILTIN_SOURCES)
    ]
    out.update(command.custom_annotations(custom_specs))
    return out


def tier3_breach_sessions(turns: list[dict], tier3) -> int:
    if not tier3:
        return 0
    return len({t["session"] for t in turns if transcripts.ctx(t) >= tier3})


def build_row(at: dt.date, label: str, cfg=None, transcripts_dir=None) -> dict:
    cfg = cfg if cfg is not None else rigops_config.load()
    watch_projects = rigops_config.get(cfg, "ledger.watch_projects", {}) or {}
    if transcripts_dir is None:
        transcripts_dir = rigops_config.expand(
            rigops_config.get(cfg, "transcripts_dir", rigops_config.DEFAULTS["transcripts_dir"])
        )
    until = transcripts.start_of_day(at)
    since = transcripts.start_of_day(at - dt.timedelta(days=WINDOW_DAYS))
    since_30 = transcripts.start_of_day(at - dt.timedelta(days=SMOOTH_DAYS))
    if not Path(transcripts_dir).is_dir():
        raise RigopsError(f"transcripts dir not found: {transcripts_dir}")

    # One pass over the corpus; first turns need history before the window, so no lower bound.
    headless = tuple(rigops_config.get(cfg, "friction.headless_projects", []) or [])
    scanned = corpus.scan(
        transcripts_dir, since, until, headless_projects=headless,
        detector=Detector.from_config(cfg),
    )
    turns = scanned.turns
    main = [t for t in turns if "/subagents/" not in t.get("path", "")]

    first_by_session: dict[str, dict] = {}
    for t in main:
        cur = first_by_session.get(t["session"])
        if cur is None or t["ts"] < cur["ts"]:
            first_by_session[t["session"]] = t
    started = [t for t in first_by_session.values() if since <= t["ts"] < until]
    turn1_all = [transcripts.ctx(t) for t in started]
    turn1_by_project: dict[str, list[float]] = defaultdict(list)
    for t in started:
        rel_path = os.path.relpath(t.get("path", ""), transcripts_dir)
        for col, substr in watch_projects.items():
            if substr and substr in rel_path:
                turn1_by_project[col].append(transcripts.ctx(t))

    win = [t for t in turns if since <= t["ts"] < until]
    win_main = [t for t in win if "/subagents/" not in t.get("path", "")]
    nudge_tiers = rigops_config.get(cfg, "context.nudge_tiers", [250000, 350000, 500000])
    tier3 = nudge_tiers[2] if isinstance(nudge_tiers, list) and len(nudge_tiers) >= 3 else None
    fr = scanned.friction
    win30 = [t for t in turns if since_30 <= t["ts"] < until]
    n = len(win)
    eits = [transcripts.eit(t) for t in win]
    ctxs = sorted(transcripts.ctx(t) for t in win)
    total_eit = sum(eits)
    total_ctx = sum(ctxs)
    cache_read = sum(t["cache_read"] for t in win)
    over300k = sum(e for e, c in zip(eits, (transcripts.ctx(t) for t in win)) if c > 300_000)
    agent_calls = sum(1 for t in win_main for name in t["tools"] if name == "Agent")
    eit_by_family: dict[str, float] = defaultdict(float)
    sub_eit_by_family: dict[str, float] = defaultdict(float)
    for t, e in zip(win, eits):
        fam = model_family(t["model"])
        eit_by_family[fam] += e
        if "/subagents/" in t.get("path", ""):
            sub_eit_by_family[fam] += e
    cheap_eit = sum(v for k, v in eit_by_family.items() if k in CHEAP_MODELS)
    sub_total_eit = sum(sub_eit_by_family.values())
    sub_cheap_eit = sum(v for k, v in sub_eit_by_family.items() if k in CHEAP_MODELS)
    eit30 = sum(transcripts.eit(t) for t in win30)

    row = {
        "version": ledger_row.ROW_VERSION,
        "metric_defs": dict(ledger_row.METRIC_DEFS),
        "date": at.isoformat(),
        "label": label,
        "window": {
            "since": since.astimezone(dt.timezone.utc).isoformat(),
            "until": until.astimezone(dt.timezone.utc).isoformat(),
            "days": WINDOW_DAYS,
        },
        "turns": n,
        "window_empty": n == 0,
        "lines_seen": scanned.lines_seen,
        "lines_parsed": scanned.lines_parsed,
        "sessions": len(started),
        "eit_total": round(total_eit),
        "eit_per_turn": round(total_eit / n) if n else None,
        "eit_per_turn_30d": round(eit30 / len(win30)) if win30 else None,
        "out_per_turn": round(sum(t["output"] for t in win) / n) if n else None,
        "text_per_prompt": (
            round(sum(t["text_chars"] for t in win_main) / fr["prompts"]) if fr["prompts"] else None
        ),
        "ctx_p50": round(transcripts.percentile(ctxs, 0.5)) if ctxs else None,
        "ctx_mean": round(total_ctx / n) if n else None,
        "over300k_pct": round(over300k / total_eit * 100, 1) if total_eit else None,
        "cache_hit_pct": round(cache_read / total_ctx * 100, 1) if total_ctx else None,
        "turn1_p10": round(transcripts.percentile(sorted(turn1_all), 0.1)) if turn1_all else None,
        "turn1_p50": round(median(turn1_all)) if turn1_all else None,
        "agent_per_100": round(agent_calls / len(win_main) * 100, 2) if win_main else None,
        "cheap_model_eit_pct": round(cheap_eit / total_eit * 100, 1) if total_eit else None,
        "subagent_cheap_eit_pct": (
            round(sub_cheap_eit / sub_total_eit * 100, 1) if sub_total_eit else None
        ),
        "eit_pct_by_model": (
            {k: round(v / total_eit * 100, 1) for k, v in sorted(eit_by_family.items())}
            if total_eit else {}
        ),
    }
    for col in watch_projects:
        vals = turn1_by_project.get(col, [])
        row[f"turn1_{col}"] = round(transcripts.percentile(sorted(vals), 0.1)) if vals else None
        row[f"turn1_{col}_p50"] = round(median(vals)) if vals else None
        row[f"sessions_{col}"] = len(vals)
    row.update({k: fr[k] for k in ("denials", "denials_headless", "corrections")})
    row["tier3_breaches"] = tier3_breach_sessions(win_main, tier3)
    row["tool_err_per_100"] = (
        round(fr["tool_errors"] / len(win_main) * 100, 1) if win_main else None
    )
    row["cost_by_surface"] = cost.by_surface(win)
    tax_entries = fixed_tax_entries(cfg)
    row["fixed_tax_b"] = sum(size for _, size in tax_entries) if tax_entries else None
    row["fixed_tax_sha"] = ledger_row.fixed_tax_sha(tax_entries)
    row["config_sha"] = ledger_row.config_sha(cfg)
    row.update({**starts.ledger_fields(scanned.starts), **starts.turn1_fields(started)})
    row.update(rebuilds.ledger_fields(scanned.rebuilds, scanned.rebuild_eit))
    row.update(outcome_fields(scanned, win, win_main, cfg))
    row.update(modelmix.ledger_fields(win_main, Path(transcripts_dir).parent / "settings.json"))
    row["sources"] = source_annotations(cfg, since, until)
    return row


def format_cell(key: str, value) -> str:
    if value is None:
        return "-"
    if key in ("eit_per_turn", "eit_per_turn_30d", "ctx_p50") or key.startswith("turn1_"):
        return f"{value / 1000:.1f}k"
    if key == "fixed_tax_b":
        return fmt.human_bytes(value)
    if isinstance(value, float):
        return f"{value:.1f}"
    return str(value)


def pct_delta(new, old) -> str:
    if new is None or old in (None, 0):
        return "n/a"
    d = (new - old) / old * 100
    return f"{d:+.0f}%"


DIFF_SKIP_COLUMNS = {
    "date", "label", "notes", "version",
    "rtk_commands", "rtk_saved_pct", "rtk_saved_tokens",
    "lines_seen", "lines_parsed",
}


def flatten_for_diff(row: dict) -> dict:
    """Top-level scalars plus per-model shares and the cave score lifted out of `sources`."""
    flat = {k: v for k, v in row.items() if not isinstance(v, dict)}
    # Both lifts defer to a flat key of the same name: older rows wrote these
    # at the top level, and a lift that overwrote one would silently rewrite
    # history mid-comparison.
    for model, share in (row.get("eit_pct_by_model") or {}).items():
        flat.setdefault(f"{model}_pct", share)
    nested_cave = ((row.get("sources") or {}).get("cave") or {}).get("cave_score")
    if "cave_score" not in flat and isinstance(nested_cave, (int, float)):
        flat["cave_score"] = nested_cave
    return flat


def diff_columns(old: dict, new: dict) -> list[str]:
    """Numeric columns present in either row; non-numeric metadata excluded."""
    cols = []
    for key in sorted(set(old) | set(new)):
        if key in DIFF_SKIP_COLUMNS:
            continue
        if any(
            isinstance(row.get(key), (int, float)) and not isinstance(row.get(key), bool)
            for row in (old, new)
        ):
            cols.append(key)
    return cols


def compute_deltas(old: dict, new: dict) -> dict:
    old_row, new_row = old, new
    old, new = flatten_for_diff(old), flatten_for_diff(new)
    deltas = {}
    for key in diff_columns(old, new):
        ov, nv = old.get(key), new.get(key)
        if ov is not None and nv is not None:
            delta = nv - ov
            if isinstance(ov, float) or isinstance(nv, float):
                delta = round(delta, 1)
        else:
            delta = None
        pct = round((nv - ov) / ov * 100, 1) if nv is not None and ov not in (None, 0) else None
        same = ledger_row.comparable(key, old_row, new_row)
        deltas[key] = {"old": ov, "new": nv, "delta": delta if same else None,
                       "pct": pct if same else None, "comparable": same}
    return deltas


def format_delta(key: str, delta) -> str:
    if delta is None:
        return "-"
    return format_cell(key, delta)


def format_pct(value) -> str:
    return f"{value:+.1f}%" if value is not None else "-"


def render_markdown(rows: list[dict], watch_projects: dict) -> str:
    columns = md_columns(watch_projects)
    lines = [MD_HEADER,
             "| " + " | ".join(h for _, h in columns) + " |\n",
             "|" + "|".join("---" for _ in columns) + "|\n"]
    lines += [
        "| " + " | ".join(format_cell(k, r.get(k)) for k, _ in columns) + " |\n" for r in rows
    ]
    return "".join(lines)


def summary_line(row: dict, prev: dict | None, base: dict | None, watch_projects: dict) -> str:
    parts = [f"ledger {row['date']}" + (f" [{row['label']}]" if row.get("label") else "") + ":"]
    e = row.get("eit_per_turn")
    deltas = []
    def against(other: dict) -> str:
        if not ledger_row.comparable("eit_per_turn", other, row):
            return f"vs {other['date']} not comparable"
        return f"vs {other['date']} {pct_delta(e, other.get('eit_per_turn'))}"

    if prev and prev.get("date") != row["date"]:
        deltas.append(against(prev))
    if base and base is not prev:
        deltas.append(against(base))
    delta_suffix = f" ({', '.join(deltas)})" if deltas else ""
    parts.append(f"EIT/turn {format_cell('eit_per_turn', e)}" + delta_suffix)
    parts.append(f"| ctx p50 {format_cell('ctx_p50', row.get('ctx_p50'))}")
    parts.append(f"| out/turn {format_cell('out_per_turn', row.get('out_per_turn'))}")
    parts.append(f"| text/prompt {format_cell('text_per_prompt', row.get('text_per_prompt'))}")
    turn1_line = (
        f"| turn-1 p10/p50 {format_cell('turn1_p10', row.get('turn1_p10'))}"
        f"/{format_cell('turn1_p50', row.get('turn1_p50'))}"
    )
    if watch_projects:
        per_project = ", ".join(
            f"{col} {format_cell(f'turn1_{col}', row.get(f'turn1_{col}'))}"
            for col in sorted(watch_projects)
        )
        turn1_line += f" (p10 {per_project})"
    parts.append(turn1_line)
    parts.append(f"| Agent/100 {format_cell('agent_per_100', row.get('agent_per_100'))}")
    cheap_pct = format_cell("cheap_model_eit_pct", row.get("cheap_model_eit_pct"))
    parts.append(f"| cheap-model EIT {cheap_pct}%")
    parts.append(f"| fixed tax {format_cell('fixed_tax_b', row.get('fixed_tax_b'))}")
    sources = row.get("sources") or {}
    ccusage_src = sources.get("ccusage")
    if isinstance(ccusage_src, dict) and ccusage_src.get("cost_usd") is not None:
        parts.append(f"| spend ${ccusage_src.get('cost_usd')} (ccusage)")
    for surface, c in (row.get("cost_by_surface") or {}).items():
        if (c.get("pct") or 0) >= 1:
            parts.append(f"| {surface} {c['pct']}% cost (read {c.get('cache_read_pct')}%"
                         f" write {c.get('cache_write_pct')}% out {c.get('output_pct')}%)")
    parts.append(f"| turns {row.get('turns')} sessions {row.get('sessions')}")
    parts.append(
        f"| denials {format_cell('denials', row.get('denials'))}"
        f" corrections {format_cell('corrections', row.get('corrections'))}"
    )
    return " ".join(parts)
