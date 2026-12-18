from __future__ import annotations

from typing import Any

KEEP_RECENT = 4


def compact(messages: list[dict[str, Any]], budget_chars: int) -> list[dict[str, Any]]:
    """Replace the oldest tool results by one-line stubs until under budget. The last 4 messages and pairing stay intact."""
    out = [dict(m) for m in messages]
    total = sum(len(str(m.get("content") or "")) for m in out)
    for i, m in enumerate(out[: max(0, len(out) - KEEP_RECENT)]):
        if total <= budget_chars:
            break
        if m.get("role") == "tool" and len(str(m.get("content") or "")) > 200:
            old = len(m["content"])
            m["content"] = f"[compacted: earlier tool result, {old} chars]"
            total -= old - len(m["content"])
    return out
