#!/usr/bin/env python3
"""Review an AI agent session log and flag behavioral/quality issues.

Usage:
    python3 review_session_log.py ./session.jsonl --root /path/to/repo
    python3 review_session_log.py ./session.jsonl --format json --out review.json --flagged-only --min-severity high

Exit 1 if a flag at or above --fail-on is found.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SEVERITY_ORDER = {"info": 0, "medium": 1, "high": 2, "critical": 3}


def load_events(path: Path) -> list[dict[str, Any]]:
    """Load events from a session log (auto-detect format)."""
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []

    # Try JSON array first (chat messages format)
    try:
        data = json.loads(text)
        if isinstance(data, dict) and "messages" in data:
            return _normalise_messages(data["messages"])
        if isinstance(data, list):
            return _normalise_generic_list(data)
    except json.JSONDecodeError:
        pass

    # JSONL
    events: list[dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "type" in obj:
            events.append(_normalise_jsonl_event(obj))
        elif isinstance(obj, dict) and "role" in obj:
            events.append(_normalise_message(obj))
    return events


def _normalise_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    events = []
    for i, m in enumerate(messages):
        role = m.get("role", "unknown")
        content = m.get("content") or ""
        tool_calls = m.get("tool_calls") or []
        events.append(
            {
                "index": i,
                "timestamp": m.get("timestamp", ""),
                "kind": "message",
                "role": role,
                "tool": None,
                "summary": content[:120] if content else f"[tool_calls: {len(tool_calls)}]",
                "raw": m,
            }
        )
        for tc in tool_calls:
            fn = tc.get("function", {})
            events.append(
                {
                    "index": i,
                    "timestamp": m.get("timestamp", ""),
                    "kind": "tool_call",
                    "role": role,
                    "tool": fn.get("name", "unknown"),
                    "summary": f"{fn.get('name', 'unknown')}({str(fn.get('arguments', {}))[:80]})",
                    "raw": tc,
                }
            )
    return events


def _normalise_generic_list(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for i, e in enumerate(events):
        out.append(
            {
                "index": i,
                "timestamp": e.get("timestamp", ""),
                "kind": e.get("type", "message"),
                "tool": e.get("tool"),
                "role": e.get("role"),
                "summary": str(e.get("output", e.get("content", "")))[:120],
                "raw": e,
            }
        )
    return out


def _normalise_jsonl_event(e: dict[str, Any]) -> dict[str, Any]:
    return {
        "index": 0,
        "timestamp": e.get("timestamp", ""),
        "kind": e.get("type", "message"),
        "tool": e.get("tool"),
        "role": e.get("role"),
        "summary": str(e.get("output", e.get("content", "")))[:120],
        "raw": e,
    }


def _normalise_message(m: dict[str, Any]) -> dict[str, Any]:
    return {
        "index": 0,
        "timestamp": m.get("timestamp", ""),
        "kind": "message",
        "role": m.get("role", "unknown"),
        "tool": None,
        "summary": str(m.get("content", ""))[:120],
        "raw": m,
    }


def audit(events: list[dict[str, Any]], root: str | None = None) -> list[dict[str, Any]]:
    """Run audit rules over events and return flags."""
    flags: list[dict[str, Any]] = []

    # Track consecutive tool calls for loop detection (ignore tool_result events)
    last_tool: str | None = None
    consecutive = 0
    assistant_since_user = 0

    for i, ev in enumerate(events):
        kind = ev.get("kind", "")
        tool = ev.get("tool")
        role = ev.get("role")

        # TOOL_LOOP: same tool 3+ times consecutively (skip tool_result in between)
        if kind == "tool_call":
            if tool == last_tool:
                consecutive += 1
            else:
                if consecutive >= 3:
                    flags.append(
                        {
                            "flag": "TOOL_LOOP",
                            "severity": "high",
                            "tool": last_tool,
                            "finding": f"Same tool called {consecutive} times consecutively",
                            "evidence": f"events ~{i-consecutive}-{i-1}",
                            "fix": "Break the loop — synthesize an answer instead of retrying the same tool",
                        }
                    )
                last_tool = tool
                consecutive = 1

        # EMPTY_ANSWER / COMPLETED_FALLBACK
        if kind == "message" and role == "assistant":
            assistant_since_user += 1
            content = str(ev.get("raw", {}).get("content", "") or "")
            if not content.strip():
                flags.append(
                    {
                        "flag": "EMPTY_ANSWER",
                        "severity": "high",
                        "tool": None,
                        "finding": "Assistant turn with no content",
                        "evidence": f"event {i}",
                        "fix": "Force synthesis after tool results; don't fall back to stub",
                    }
                )
            elif content.strip() in ("Completed.", "Done.", "Finished."):
                flags.append(
                    {
                        "flag": "COMPLETED_FALLBACK",
                        "severity": "high",
                        "tool": None,
                        "finding": "Model returned generic stub instead of real answer",
                        "evidence": f"event {i}: {content!r}",
                        "fix": "Kernel loop must produce real content after tool synthesis",
                    }
                )

    # Handle loop at end of log
    if consecutive >= 3:
        flags.append(
            {
                "flag": "TOOL_LOOP",
                "severity": "high",
                "tool": last_tool,
                "finding": f"Same tool called {consecutive} times consecutively at end of session",
                "evidence": f"last {consecutive} tool calls",
                "fix": "Break the loop — synthesize an answer instead of retrying the same tool",
            }
        )

    # Sort by severity
    flags.sort(key=lambda f: SEVERITY_ORDER.get(f["severity"], 0), reverse=True)
    return flags


def render_markdown(events: list[dict[str, Any]], flags: list[dict[str, Any]]) -> str:
    lines = []
    high = sum(1 for f in flags if f["severity"] == "high")
    medium = sum(1 for f in flags if f["severity"] == "medium")
    lines.append("## AI Session Audit")
    lines.append("")
    lines.append(f"**Summary:** {len(events)} events, {high} high, {medium} medium flags.")
    lines.append("")

    if flags:
        lines.append("| Flag | Severity | Tool | Finding | Evidence | Recommended Fix |")
        lines.append("|------|----------|------|---------|----------|-----------------|")
        for f in flags:
            lines.append(
                f"| {f['flag']} | {f['severity']} | {f['tool'] or '-'} | {f['finding']} | {f['evidence']} | {f['fix']} |"
            )
        lines.append("")

    lines.append("### Timeline")
    lines.append("| # | Kind | Role | Tool | Summary | |")
    lines.append("|---|------|------|------|---------|---|")
    for ev in events:
        lines.append(
            f"| {ev['index']} | {ev['kind']} | {ev.get('role', '-') or '-'} | {ev['tool'] or '-'} | {ev['summary']} | |"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit AI agent session logs")
    parser.add_argument("log", help="Path to session log file")
    parser.add_argument("--root", help="Working root of the session")
    parser.add_argument(
        "--min-severity",
        choices=["info", "medium", "high", "critical"],
        default="info",
    )
    parser.add_argument(
        "--fail-on",
        choices=["info", "medium", "high", "critical"],
        default="high",
    )
    parser.add_argument("--format", choices=["markdown", "json"], default="markdown")
    parser.add_argument("--out", help="Write output to file instead of stdout")
    args = parser.parse_args()

    path = Path(args.log)
    if not path.exists():
        print(f"Log not found: {path}", file=sys.stderr)
        return 2

    events = load_events(path)
    flags = audit(events, args.root)

    # Filter by min severity
    min_sev = SEVERITY_ORDER[args.min_severity]
    flags = [f for f in flags if SEVERITY_ORDER[f["severity"]] >= min_sev]

    if args.format == "json":
        output = json.dumps({"events": len(events), "flags": flags}, indent=2)
    else:
        output = render_markdown(events, flags)

    if args.out:
        Path(args.out).write_text(output, encoding="utf-8")
        print(f"Written to {args.out}")
    else:
        print(output)

    fail_sev = SEVERITY_ORDER[args.fail_on]
    if any(SEVERITY_ORDER[f["severity"]] >= fail_sev for f in flags):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
