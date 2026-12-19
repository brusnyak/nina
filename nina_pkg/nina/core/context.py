from __future__ import annotations

import json
from typing import Any

KEEP_RECENT = 4


def _digest(content: str, function: dict[str, Any]) -> str:
    name = function.get("name") or "tool"
    limit = 600 if name in {"fs_glob", "fs_grep"} else 120
    if len(content) <= limit or content.startswith("[compacted: "):
        return content
    args = function.get("arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except (ValueError, TypeError):
            args = {}
    key = ""
    if isinstance(args, dict):
        for field in ("path", "query", "pattern", "command", "url"):
            if field in args:
                key = f" {field}={str(args[field])[:120]}"
                break
    return f"[compacted: {name}{key}, {len(content)} chars]\n{content[:limit]}"


def compact(messages: list[dict[str, Any]], budget_chars: int) -> list[dict[str, Any]]:
    """Digest oldest results until under the content-character budget.

    Keep the last four messages verbatim and preserve call/result pairing. Search
    maps retain 600 characters; other results retain 120 plus tool identity and a
    key argument. As before, the budget is best effort when protected content
    alone exceeds it. Digests are stable across repeated compaction.
    """
    out = [dict(m) for m in messages]
    total = sum(len(str(m.get("content") or "")) for m in out)
    calls = {}
    for m in out[: max(0, len(out) - KEEP_RECENT)]:
        if total <= budget_chars:
            break
        if m.get("role") == "assistant":
            for call in m.get("tool_calls") or []:
                calls[call.get("id")] = call.get("function") or {}
        if m.get("role") == "tool":
            content = str(m.get("content") or "")
            digest = _digest(content, calls.get(m.get("tool_call_id"), {}))
            if len(digest) < len(content):
                m["content"] = digest
                total -= len(content) - len(digest)
    return out
