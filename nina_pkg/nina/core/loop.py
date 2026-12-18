"""The loop: call the model, run its tool calls, append results, repeat. No routing, no org, no hidden modes."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

from .context import compact
from .llm import LLMError, ToolCall
from .registry import Registry
from .session import Session
from .types import Event, ToolCtx

MAX_RESULT_CHARS = 12000
MAX_NUDGES = 2
COMPACT_BUDGET = 20000  # chars of history sent per step; older tool results become stubs
NUDGE = ("You said what you would do next but made no tool call. "
         "Make the tool call now, or if the task is complete, give the final report.")
NUDGE_SEARCH = ("You have not called tool_search yet. If the task needs data or a tool that is not visible, "
                "call tool_search with keywords now; do not tell the user to call it. "
                "If you are sure the task is complete from visible tools, give the final answer.")

_INTENT = re.compile(r"\b(let me|let's|i'll|i will|i need to|i should|i'm going to|i am going to|now i|next,? i|going to)\b", re.I)
_REPORT = re.compile(r"\b(done|completed|passed|fixed|added|created|result|found|there (?:are|is))\b", re.I)

BeforeTool = Callable[[str, dict[str, Any]], tuple[bool, str]]


def announces_unfinished_action(text: str) -> bool:
    """True when a reply with no tool call only says what it is about to do."""
    last = (text or "").strip().split("\n\n")[-1].strip()
    if not last or len(last) > 400 or _REPORT.search(last):
        return False
    return bool(_INTENT.search(last)) or last.endswith(":")


@dataclass
class Turn:
    text: str
    steps: int
    tokens: int
    stop: str  # final | max_steps | error
    verified: bool | None  # None: nothing was edited
    edited: list[str] = field(default_factory=list)


def _cap(result: dict[str, Any]) -> str:
    s = json.dumps(result, ensure_ascii=False, default=str)
    if len(s) <= MAX_RESULT_CHARS:
        return s
    return s[:MAX_RESULT_CHARS] + f'... [truncated {len(s) - MAX_RESULT_CHARS} chars; ask for a narrower range]'


def _execute(call: ToolCall, registry: Registry, ctx: ToolCtx, before_tool: BeforeTool | None) -> dict[str, Any]:
    tool = registry.get(call.name)
    if call.args_error:
        return {"ok": False, "error": call.args_error}
    if tool is None:
        return {"ok": False, "error": f"unknown tool '{call.name}'. Use tool_search to find and load tools."}
    if before_tool is not None:
        allowed, reason = before_tool(call.name, call.args)
        if not allowed:
            return {"ok": False, "error": reason}
    try:
        out = tool.run(ctx, call.args)
        return out if isinstance(out, dict) else {"ok": True, "result": out}
    except Exception as err:  # tool failures are data for the model, never a crash
        return {"ok": False, "error": f"{type(err).__name__}: {err}"}


def run_turn(prompt: str, *, llm: Any, registry: Registry, session: Session, ctx: ToolCtx, system: str,
             max_steps: int = 40, before_tool: BeforeTool | None = None, parallel_reads: bool = True) -> Turn:
    history = session.messages()
    user = {"role": "user", "content": prompt}
    session.append(user)
    msgs: list[dict[str, Any]] = history + [user]
    tokens, nudges, dirty, verified, edited = 0, 0, False, None, []
    last_text = ""
    searched, search_nudged = False, False
    search_mentioned = "tool_search" in prompt.lower() and registry.get("tool_search") is not None

    def emit(kind: str, **data: Any) -> None:
        ctx.emit(Event(kind, data))

    for step in range(1, max_steps + 1):
        sys_msg = {"role": "system", "content": f"{system}\n[budget] steps_left={max_steps - step + 1}"}
        try:
            reply = llm.chat([sys_msg] + compact(msgs, COMPACT_BUDGET), registry.declarations(ctx.loaded),
                             on_text=lambda t: emit("text_delta", text=t))
        except LLMError as err:
            emit("turn_end", stop="error")
            return Turn(f"Model call failed: {err}", step, tokens, "error", verified, edited)
        tokens += int((reply.usage or {}).get("total_tokens") or 0)
        msgs.append(reply.raw)
        session.append(reply.raw)
        last_text = reply.text or last_text

        if not reply.tool_calls:
            if search_mentioned and not searched and not search_nudged:
                search_nudged = True
                nudge = {"role": "user", "content": NUDGE_SEARCH}
                msgs.append(nudge)
                session.append(nudge)
                continue
            if nudges < MAX_NUDGES and announces_unfinished_action(reply.text):
                nudges += 1
                nudge = {"role": "user", "content": NUDGE}
                msgs.append(nudge)
                session.append(nudge)
                continue
            emit("turn_end", stop="final")
            return Turn(reply.text, step, tokens, "final", verified, edited)

        calls = reply.tool_calls
        if any(c.name == "tool_search" for c in calls):
            searched = True
        all_read = all((registry.get(c.name) is not None and registry.get(c.name).risk == "read") for c in calls)
        for c in calls:
            emit("tool_start", name=c.name, args=c.args)
        if parallel_reads and all_read and len(calls) > 1:
            with ThreadPoolExecutor(max_workers=min(8, len(calls))) as ex:
                results = list(ex.map(lambda c: _execute(c, registry, ctx, before_tool), calls))
        else:
            results = [_execute(c, registry, ctx, before_tool) for c in calls]
        for c, res in zip(calls, results):
            tool = registry.get(c.name)
            ok = bool(res.get("ok", True))
            if tool is not None and tool.risk == "write" and ok:
                dirty, verified = True, False
                path = str(c.args.get("path", c.name))
                if path not in edited:
                    edited.append(path)
            if c.name == "run_checks" and edited:
                dirty = not ok
                verified = ok and not dirty
            emit("tool_end", name=c.name, ok=ok, result=res)
            tmsg = {"role": "tool", "tool_call_id": c.id, "content": _cap(res)}
            msgs.append(tmsg)
            session.append(tmsg)

    emit("turn_end", stop="max_steps")
    return Turn(last_text or f"Stopped: reached the {max_steps}-step limit.", max_steps, tokens, "max_steps", verified, edited)
