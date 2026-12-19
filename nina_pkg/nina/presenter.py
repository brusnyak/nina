"""Universal turn status & formatting presenter shared across CLI, TUI, Telegram, SMS, and Web."""
from __future__ import annotations

from datetime import datetime
from typing import Any


def format_duration(duration_ms: int | float) -> str:
    """Format milliseconds like Crush/pi: 850ms, 3s, 1m52s."""
    ms = max(0, int(round(float(duration_ms))))
    if ms < 1000:
        return f"{ms}ms"
    total_sec = round(ms / 1000)
    if total_sec < 60:
        return f"{total_sec}s"
    mins, secs = divmod(total_sec, 60)
    if mins < 60:
        return f"{mins}m{secs:02d}s"
    hours, rem_mins = divmod(mins, 60)
    return f"{hours}h{rem_mins:02d}m"


def format_tokens(tokens: int) -> str:
    tok = max(0, int(tokens or 0))
    if tok <= 0:
        return "0 tok"
    if tok >= 1000:
        return f"{tok:,} tok"
    return f"{tok} tok"


def format_clock(iso_ts: str | None = None) -> str:
    if iso_ts:
        try:
            dt = datetime.fromisoformat(iso_ts)
            return dt.astimezone().strftime("%H:%M")
        except ValueError:
            pass
    return datetime.now().strftime("%H:%M")


def _extract_turn_fields(res: Any) -> dict[str, Any]:
    if isinstance(res, dict):
        voc = res.get("voc") or {}
        verified = res.get("verified", True) if "verified" in res else True
        return {
            "content": str(res.get("content") or res.get("text") or ""),
            "reasoning_content": str(res.get("reasoning_content") or ""),
            "model": str(res.get("model") or voc.get("model") or "auto"),
            "provider_used": str(res.get("provider_used") or voc.get("provider") or "nim"),
            "fallback_from": str(res.get("fallback_from") or ""),
            "verified": verified,
            "verification_note": str(res.get("verification_note") or res.get("verification_reason") or ""),
            "rolled_back": list(res.get("rolled_back") or []),
            "tools": list(res.get("tools") or []),
            "tokens_used": int(res.get("tokens_used") or res.get("tokens") or 0),
            "duration_ms": int(res.get("duration_ms") or 0),
            "tier": str(res.get("tier") or voc.get("tier") or "mid"),
            "voc_score": voc.get("voc_score"),
            "org_run": res.get("org_run"),
        }

    voc_obj = getattr(res, "voc", None)
    raw_verified = getattr(res, "verified", True)
    return {
        "content": str(getattr(res, "content", None) or getattr(res, "text", "") or ""),
        "reasoning_content": str(getattr(res, "reasoning_content", "") or ""),
        "model": str(getattr(res, "model", "") or (getattr(voc_obj, "model", "") if voc_obj else "") or "auto"),
        "provider_used": str(
            getattr(res, "provider_used", "")
            or (getattr(voc_obj, "provider", "") if voc_obj else "")
            or "nim"
        ),
        "fallback_from": str(getattr(res, "fallback_from", "") or ""),
        "verified": raw_verified,
        "verification_note": str(
            getattr(res, "verification_note", "") or getattr(res, "verification_reason", "") or ""
        ),
        "rolled_back": list(getattr(res, "rolled_back", None) or []),
        "tools": list(getattr(res, "tools", None) or []),
        "tokens_used": int(getattr(res, "tokens_used", 0) or getattr(res, "tokens", 0) or 0),
        "duration_ms": int(getattr(res, "duration_ms", 0) or 0),
        "tier": str(getattr(res, "tier", "") or (getattr(voc_obj, "tier", "mid") if voc_obj else "mid")),
        "voc_score": getattr(voc_obj, "voc_score", None) if voc_obj else None,
        "org_run": getattr(res, "org_run", None),
    }


def format_tool_line(tool: dict[str, Any]) -> str:
    name = str(tool.get("name") or "?")
    target = str(tool.get("target") or "").strip()
    ok = bool(tool.get("ok", False))
    dur = format_duration(int(tool.get("duration_ms") or 0))
    glyph = "✓" if ok else "✗"
    suffix = "" if ok else " (failed)"
    label = f"{name} {target}" if target else name
    return f"{glyph} {label} ({dur}){suffix}"


def format_status_footer(res: Any, *, clock: str | None = None, include_voc: bool = True) -> str:
    """Build universal single-line turn status footer:
    ◇ <model> via <provider> in <3s> · ✓ verified · 2 tools · 1,240 tok · 22:41
    """
    fields = _extract_turn_fields(res)
    prov = "nvidia" if fields["provider_used"] == "nim" else fields["provider_used"]
    dur = format_duration(fields["duration_ms"])
    now_clock = clock or format_clock()
    head = f"◇ {fields['model']} via {prov}"
    if fields["fallback_from"]:
        head += f" (failover from {fields['fallback_from']})"
    head += f" in {dur}"

    parts = [head]
    if fields["verified"] is True:
        parts.append("✓ verified")
    elif fields["verified"] is False:
        parts.append("✗ unverified")
    else:
        parts.append("· no edits")
    if include_voc and fields["tier"]:
        parts.append(fields["tier"])
    tools_count = len(fields["tools"])
    if tools_count:
        parts.append(f"{tools_count} tool" if tools_count == 1 else f"{tools_count} tools")
    if fields["tokens_used"]:
        parts.append(format_tokens(fields["tokens_used"]))
    parts.append(now_clock)
    return " · ".join(parts)


def reasoning_excerpt(reasoning: str, max_chars: int = 180) -> str:
    clean = " ".join((reasoning or "").split()).strip()
    if not clean:
        return ""
    if len(clean) <= max_chars:
        return clean
    return clean[: max_chars - 3].rstrip() + "..."


def format_telegram_turn(res: Any, *, show_tools: bool = True) -> str:
    """Format a universal turn reply for Telegram (or SMS/webhooks) with clean status footer."""
    fields = _extract_turn_fields(res)
    blocks: list[str] = []

    if show_tools and fields["tools"]:
        tool_lines = [format_tool_line(t) for t in fields["tools"][:6]]
        if len(fields["tools"]) > 6:
            tool_lines.append(f"... +{len(fields['tools']) - 6} more tools")
        blocks.append("\n".join(tool_lines))

    excerpt = reasoning_excerpt(fields["reasoning_content"], max_chars=140)
    if excerpt:
        blocks.append(f"Thought: {excerpt}")

    if fields["rolled_back"]:
        blocks.append(f"Rolled back: {', '.join(fields['rolled_back'])}")

    content = fields["content"].strip() or "Done."
    blocks.append(content)
    blocks.append(format_status_footer(fields, include_voc=True))
    return "\n\n".join(blocks)


def turn_presentation_meta(res: Any) -> dict[str, Any]:
    """Structured presentation metadata included in JSON bridge / API responses."""
    fields = _extract_turn_fields(res)
    return {
        "duration_human": format_duration(fields["duration_ms"]),
        "clock": format_clock(),
        "status_footer": format_status_footer(fields, include_voc=True),
        "reasoning_excerpt": reasoning_excerpt(fields["reasoning_content"]),
        "tool_lines": [format_tool_line(t) for t in fields["tools"]],
    }
