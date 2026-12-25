"""One model call, one turn: resumed and forked sessions copy earlier calls between files."""

from __future__ import annotations


def once(turns: list[dict]) -> list[dict]:
    """The first turn of each (message.id, requestId); turns without an id are all kept."""
    first: dict = {}
    return [t for t in turns if t["call"] is None or first.setdefault(t["call"], t) is t]
