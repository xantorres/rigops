"""Field types of a transcript line, checked before the reader uses them."""

from __future__ import annotations


def harness_reply(message: dict) -> bool:
    """True for a reply the harness wrote in place of a model call, which spent no tokens."""
    return message.get("model") == "<synthetic>"


def well_typed(obj: dict) -> bool:
    """False for an assistant line holding a field the reader, or a sum over it, cannot use."""
    if obj.get("type") != "assistant":
        return True
    message = obj.get("message") or {}
    if not isinstance(message, dict):
        return False
    usage = message.get("usage") or {}
    content = message.get("content") or []
    if not isinstance(usage, dict) or not isinstance(content, list):
        return False
    cache = usage.get("cache_creation") or {}
    if not isinstance(cache, dict):
        return False
    blocks = [item for item in content if isinstance(item, dict)]
    texts = [obj.get("timestamp"), obj.get("sessionId"), obj.get("requestId"),
             message.get("id"), message.get("model")]
    texts += [block.get(key) for block in blocks for key in ("text", "id", "name")]
    numbers = [cache.get("ephemeral_1h_input_tokens")]
    numbers += [usage.get(f"{kind}_tokens") for kind in
                ("input", "output", "cache_creation_input", "cache_read_input")]
    return (all(v is None or isinstance(v, str) for v in texts)
            and all(v is None or isinstance(v, (int, float)) for v in numbers)
            and all(isinstance(block.get("input") or {}, dict) for block in blocks))
