"""Resumed and forked sessions copy earlier entries between files; the first copy read owns each."""

from __future__ import annotations


def once(turns: list[dict]) -> list[dict]:
    """The first turn of each (message.id, requestId); turns without an id are all kept."""
    first: dict = {}
    return [t for t in turns if t["call"] is None or first.setdefault(t["call"], t) is t]


def claim(claimed: set | None, key) -> bool:
    """False when an earlier read already claimed ``key``; entries without a usable one are kept."""
    if claimed is None or not key or not isinstance(key, (str, tuple)):
        return True
    if key in claimed:
        return False
    claimed.add(key)
    return True


def own_user_row(obj, claimed: set | None) -> bool:
    return (isinstance(obj, dict) and obj.get("type") == "user"
            and claim(claimed, obj.get("uuid")))
