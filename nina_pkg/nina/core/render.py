from __future__ import annotations

import json
import sys
from typing import Callable

from .keys import redact
from .types import Event

DIM, OFF = "\033[2m", "\033[0m"
REASONING_PREVIEW = 160


def make_sink(as_json: bool) -> Callable[[Event], None]:
    """Event sink for the terminal. Everything that is not the answer goes to stderr, dim and prefixed with '·'.

    The sink keeps the full detail of the current turn in `sink.trace` so `/trace` can expand it on demand."""
    trace: list[dict] = []

    def sink(e: Event) -> None:
        if as_json:
            print(redact(json.dumps({"kind": e.kind, **{k: v for k, v in e.data.items() if k != "result"}}, default=str)), flush=True)
            return
        if e.kind in ("plan", "reasoning", "tool_start", "tool_end", "checkpoint"):
            trace.append({"kind": e.kind, **e.data})
        if e.kind == "plan":
            body = "\n".join("  · " + ln for ln in str(e.data.get("text", "")).splitlines())
            print(f"{DIM}{body}{OFF}", file=sys.stderr, flush=True)
        elif e.kind == "reasoning":
            text = " ".join(str(e.data.get("text", "")).split())
            more = f" (+{len(text) - REASONING_PREVIEW} chars, /trace)" if len(text) > REASONING_PREVIEW else ""
            print(f"{DIM}  · ✻ {text[:REASONING_PREVIEW]}{more}{OFF}", file=sys.stderr, flush=True)
        elif e.kind == "steer":
            print(f"{DIM}  · ➜ you (mid-turn): {str(e.data.get('text', ''))[:100]}{OFF}", file=sys.stderr, flush=True)
        elif e.kind == "checkpoint":
            print(f"{DIM}  · ⟲ checkpoint at step {e.data.get('step')}: reviewing the plan{OFF}", file=sys.stderr, flush=True)
        elif e.kind == "turn_end" and e.data.get("why"):
            print(f"{DIM}  · ■ stopped: {e.data['why']}{OFF}", file=sys.stderr, flush=True)
        elif e.kind == "tool_start":
            arg = next(iter(e.data.get("args", {}).values()), "")
            print(f"  · {e.data['name']} {str(arg)[:70]}", file=sys.stderr, flush=True)
        elif e.kind == "tool_end" and not e.data.get("ok"):
            print(f"    ✗ {str(e.data.get('result', {}).get('error', ''))[:100]}", file=sys.stderr, flush=True)

    sink.trace = trace  # type: ignore[attr-defined]
    return sink


def format_trace(trace: list[dict], limit: int = 3000) -> str:
    """Full detail of the last turn: plan, reasoning, every tool call with its arguments and result."""
    if not trace:
        return "nothing to show yet"
    out: list[str] = []
    started: dict[str, dict] = {}
    for ev in trace:
        k = ev["kind"]
        if k == "plan":
            out.append("PLAN\n" + str(ev.get("text", "")))
        elif k == "reasoning":
            out.append("REASONING\n" + str(ev.get("text", ""))[:limit])
        elif k == "checkpoint":
            out.append(f"CHECKPOINT at step {ev.get('step')}")
        elif k == "tool_start":
            started[str(ev.get("id"))] = ev
        elif k == "tool_end":
            args = json.dumps(started.get(str(ev.get("id")), {}).get("args", {}), ensure_ascii=False, default=str)
            res = json.dumps(ev.get("result", {}), ensure_ascii=False, default=str)
            mark = "ok" if ev.get("ok") else "FAILED"
            out.append(f"TOOL {ev.get('name')} [{mark}]\n  args: {args[:limit]}\n  result: {res[:limit]}")
    return redact("\n\n".join(out))
