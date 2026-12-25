"""Outcome columns of a ledger row: where spend concentrates, and what gets paid for twice."""

from __future__ import annotations

from rigops import config as rigops_config
from rigops import cost, rebuilds, trees

OUTCOME_COLUMNS = [
    ("tree_top10_eit_pct", "top-10 tree EIT %"), ("tree_launches_p90", "launches p90"),
    ("compactions_per_1k_calls", "compact/1k calls"),
    ("subagent_reread_pct", "reread %"), ("list_usd", "list USD"),
]

OUTCOME_NOTE = """\
Top-10 tree EIT % and launches p90 track how concentrated spend is: a tree is a session with
the subagents it launched. Compact/1k calls is compactions per 1,000 main-thread tool calls.
Reread % is the share of subagent launches that read files whose parent session read one of
them again afterwards. List USD prices the window at the rates in `ledger.list_prices`.
"""


def outcome_fields(scanned, win: list[dict], win_main: list[dict], cfg) -> dict:
    tool_calls = sum(len(turn["tools"]) for turn in win_main)
    prices = rigops_config.get(cfg, "ledger.list_prices", {}) or {}
    return {
        **rebuilds.compaction_rate(scanned.compactions, tool_calls),
        **trees.tree_fields(win),
        **trees.reread_fields(win, scanned.reads),
        **cost.list_price_fields(win, prices),
    }
