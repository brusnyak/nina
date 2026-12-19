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
        try: args = json.loads(args)
        except (ValueError, TypeError): args = {}
    key = ""
    if isinstance(args, dict):
        for field in ("path", "query", "pattern", "command", "url"):
            if field in args:
                key = f" {field}={str(args[field])[:120]}"
                break
    return f"[compacted: {name}{key}, {len(content)} chars]\n{content[:limit]}"


def _msg_chars(m: dict[str, Any]) -> int:
    return len(str(m.get("content") or "")) + len(str(m.get("reasoning_content") or ""))


def compact(messages: list[dict[str, Any]], budget_chars: int) -> list[dict[str, Any]]:
    out = [dict(m) for m in messages]
    total = sum(_msg_chars(m) for m in out)
    calls: dict[Any, dict[str, Any]] = {}
    for m in out[:max(0, len(out) - KEEP_RECENT)]:
        if total <= budget_chars: break
        if m.get("role") == "assistant":
            for c in m.get("tool_calls") or []: calls[c.get("id")] = c.get("function") or {}
        if m.get("role") == "tool":
            content = str(m.get("content") or "")
            if len(digest := _digest(content, calls.get(m.get("tool_call_id"), {}))) < len(content):
                m["content"] = digest; total -= len(content) - len(digest)
    return out
