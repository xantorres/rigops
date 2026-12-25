"""Input-token-equivalent cost of transcript turns, split by usage class."""

from __future__ import annotations

from rigops import transcripts
from rigops.errors import RigopsError

COST_WEIGHTS = {
    "input": 1.0, "cache_write": 1.25, "cache_write_1h": 2.0, "cache_read": 0.1, "output": 5.0,
}


def split(turns: list[dict]) -> dict:
    """Input-token-equivalent cost per usage class at list-price ratios: output 5x input,
    cache writes 1.25x for the 5-minute lifetime and 2x for the 1-hour one."""
    writes_1h = [min(t.get("cache_write_1h", 0), t["cache_creation"]) for t in turns]
    return {
        "input": sum(t["input"] for t in turns) * COST_WEIGHTS["input"],
        "cache_write": (sum(t["cache_creation"] for t in turns) - sum(writes_1h))
        * COST_WEIGHTS["cache_write"] + sum(writes_1h) * COST_WEIGHTS["cache_write_1h"],
        "cache_read": sum(t["cache_read"] for t in turns) * COST_WEIGHTS["cache_read"],
        "output": sum(t["output"] for t in turns) * COST_WEIGHTS["output"],
    }


def by_surface(turns: list[dict]) -> dict:
    """Share of input-equivalent cost per surface, and each one's split by usage class."""
    groups: dict[str, list[dict]] = {}
    for t in turns:
        groups.setdefault(t.get("surface") or "unknown", []).append(t)
    splits = {k: split(v) for k, v in groups.items()}
    grand = sum(sum(s.values()) for s in splits.values())
    out = {}
    for k, parts in sorted(splits.items(), key=lambda kv: -sum(kv[1].values())):
        total = sum(parts.values())
        out[k] = {
            "pct": round(total / grand * 100, 1) if grand else None,
            **{f"{c}_pct": round(v / total * 100, 1) if total else None for c, v in parts.items()},
        }
    return out


def _rate(model: str, prices: dict) -> dict | None:
    keys = [key for key in prices if key in model]
    return prices[max(keys, key=len)] if keys else None


def _usd(turn: dict, rate: dict) -> float:
    write_1h = min(turn.get("cache_write_1h", 0), turn["cache_creation"])
    tokens = {
        "input": turn["input"], "cache_write": turn["cache_creation"] - write_1h,
        "cache_write_1h": write_1h, "cache_read": turn["cache_read"], "output": turn["output"],
    }
    return sum(tokens[usage] * rate[usage] for usage in COST_WEIGHTS) / 1_000_000


def price_problems(prices: dict) -> list[str]:
    """One message per rate that does not price every usage class."""
    found = []
    for key, rate in prices.items():
        missing = [usage for usage in COST_WEIGHTS if usage not in rate]
        if missing:
            found.append(f"config key ledger.list_prices.{key}: missing {', '.join(missing)}")
    return found


def list_price_fields(turns: list[dict], prices: dict) -> dict:
    """What the window's tokens would cost at the configured per-million-token rates.

    A model takes the rate of the longest ``prices`` key its name contains. Turns of a
    model with no rate are left out of the sum and reported as a share of EIT.
    """
    if not prices:
        return {"list_usd": None, "list_usd_unpriced_eit_pct": None}
    problems = price_problems(prices)
    if problems:
        raise RigopsError(problems[0])
    usd = unpriced = total = 0.0
    for turn in turns:
        rate = _rate(turn.get("model") or "", prices)
        total += transcripts.eit(turn)
        if rate is None:
            unpriced += transcripts.eit(turn)
        else:
            usd += _usd(turn, rate)
    return {
        "list_usd": round(usd, 2),
        "list_usd_unpriced_eit_pct": round(unpriced / total * 100, 1) if total else None,
    }
