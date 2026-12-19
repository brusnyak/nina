"""escalate: Nina asks a stronger helper agent (Claude Code or Codex, headless, read-only) when she is stuck.

She is meant to run standalone, so she must also know when she cannot: after two failed approaches, a stall or a
budget stop, she calls this instead of guessing. The helper gets a bounded brief, runs in plan/read-only mode, and its
answer is returned as text she applies herself. Every call is logged; a daily cap bounds the cost.

Helper order (first found): NINA_HELPER env ("claude" | "codex" | "none"), else claude, else codex.
Credentials never enter the model-visible environment: claude is started through `fnox exec --only CLAUDE_CODE_OAUTH_TOKEN`."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from .keys import clean_env, redact as _redact
from .types import Tool, ToolCtx

_TOKEN = re.compile(r"(?i)\b(?:nvapi|sk|ghp|gho|ghs|github_pat|xox[abp]|hf|AKIA|AIza)[-_A-Za-z0-9]{16,}|bearer\s+[A-Za-z0-9._~+/=-]{16,}")
DAILY_CAP = 6
TIMEOUT = 600
MAX_ANSWER = 6000
BRIEF = ("You are helping Nina, a smaller autonomous coding agent that got stuck. Work read-only: inspect files and run "
         "read-only commands, never edit or delete. Reply with: (1) the diagnosis in 2-3 lines, (2) the exact next steps or a "
         "unified diff she can apply with fs_patch, (3) what she should verify afterwards. Be concise; no preamble.\n\n")


def redact(text: str) -> str:
    """Known env secret values plus token-shaped strings (the helper and the log are outside Nina's trust boundary)."""
    return _TOKEN.sub("[REDACTED]", _redact(text))


def _home() -> Path:
    return Path(os.environ.get("NINA_HOME") or Path.home() / ".nina")


def _log_path() -> Path:
    return _home() / "escalations.jsonl"


def used_today(now: float | None = None) -> int:
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    try:
        rows = [json.loads(x) for x in _log_path().read_text(encoding="utf-8").splitlines() if x.strip()]
    except (OSError, ValueError):
        return 0
    return sum(1 for r in rows if r.get("day") == day and r.get("ran"))


def _log(row: dict[str, Any]) -> None:
    try:
        _log_path().parent.mkdir(parents=True, exist_ok=True)
        with _log_path().open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def helper_command(prompt: str, which: str | None = None) -> tuple[str, list[str]] | None:
    choice = (which or os.environ.get("NINA_HELPER") or "").strip().lower()
    if choice == "none":
        return None
    if choice in ("", "claude") and shutil.which("claude") and shutil.which("fnox"):
        return "claude", ["fnox", "exec", "--only", "CLAUDE_CODE_OAUTH_TOKEN", "--", "claude", "-p", prompt,
                          "--permission-mode", "plan", "--max-turns", "10"]
    if choice in ("", "claude", "codex") and shutil.which("codex"):
        return "codex", ["codex", "exec", "-s", "read-only", "--config", 'approval_policy="never"', prompt]
    return None


def escalate(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    question = str(a.get("question", "")).strip()
    if not question:
        return {"ok": False, "error": "question is required: say what you tried, what failed, and what you need"}
    cap = int(os.environ.get("NINA_ESCALATE_DAILY") or DAILY_CAP)
    base = {"ts": time.time(), "day": time.strftime("%Y-%m-%d"), "question": redact(question)[:300], "workdir": str(ctx.workdir)}
    if used_today() >= cap:
        _log({**base, "ran": False, "why": "daily cap"})
        return {"ok": False, "error": f"daily escalation cap ({cap}) reached; report the blocker to the owner instead"}
    prompt = BRIEF + f"Working directory: {ctx.workdir}\n\nQuestion:\n{question}\n\nContext:\n{str(a.get('context', ''))[:4000]}"
    picked = helper_command(redact(prompt))
    if picked is None:
        _log({**base, "ran": False, "why": "no helper"})
        return {"ok": False, "error": "no helper agent available (claude/codex not found); report the blocker to the owner"}
    name, argv = picked
    started = time.monotonic()
    try:
        proc = subprocess.run(argv, cwd=ctx.workdir, capture_output=True, text=True, timeout=TIMEOUT, env=clean_env(), stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        _log({**base, "ran": True, "helper": name, "ok": False, "why": "timeout"})
        return {"ok": False, "error": f"helper {name} timed out after {TIMEOUT}s"}
    except OSError as exc:
        _log({**base, "ran": False, "helper": name, "why": f"{type(exc).__name__}"})
        return {"ok": False, "error": f"helper {name} could not start: {type(exc).__name__}"}
    answer = redact((proc.stdout or "").strip())[:MAX_ANSWER]
    ok = proc.returncode == 0 and bool(answer)
    _log({**base, "ran": True, "helper": name, "ok": ok, "seconds": round(time.monotonic() - started, 1), "answer_chars": len(answer)})
    if not ok:
        return {"ok": False, "error": f"helper {name} failed (exit {proc.returncode}): {redact((proc.stderr or '')[-300:])}"}
    return {"ok": True, "helper": name, "answer": answer,
            "note": "Apply this yourself with your own tools, then run_checks. Do not escalate the same question again."}


def escalate_tool() -> Tool:
    return Tool("escalate",
                "Ask a stronger helper agent (read-only) when you are stuck: after two failed approaches, a stall, or a task beyond your tools. "
                "Say what you tried, what failed, and what you need. Capped per day; returns advice you apply yourself.",
                {"type": "object", "properties": {"question": {"type": "string"}, "context": {"type": "string"}}, "required": ["question"]},
                escalate, "exec")


RESCUE_STOPS = frozenset({"stalled", "budget", "max_steps"})


def rescue(turn: Any, prompt: str, ctx: ToolCtx, run_again: Any) -> Any:
    """After a stalled/budget/max_steps stop, ask the helper once and run one more turn on its advice.

    `run_again(text)` runs a follow-up turn and returns a Turn. Returns the original turn when no rescue applies or the
    helper is unavailable; otherwise the follow-up turn with tokens/steps summed. Off with NINA_AUTO_ESCALATE=0."""
    import dataclasses

    from .types import Event
    if getattr(turn, "stop", None) not in RESCUE_STOPS or os.environ.get("NINA_AUTO_ESCALATE", "1") == "0":
        return turn
    advice = escalate(ctx, {"question": f"Task: {prompt[:1500]}\nI stopped ({turn.stop}). My own status report:\n{str(turn.text)[:2000]}\n"
                                        "What is the most likely cause and what exactly should I do next?"})
    ctx.emit(Event("escalated", {"ok": bool(advice.get("ok")), "helper": advice.get("helper"), "why": advice.get("error", "")[:200]}))
    if not advice.get("ok"):
        return turn
    follow = run_again("[advice from a stronger helper agent; verify it before trusting it]\n" + advice["answer"] +
                       "\n\nApply it with your own tools to finish the original task, run_checks if you edit, then report.\nOriginal task: " + prompt)
    return dataclasses.replace(follow, tokens=turn.tokens + follow.tokens, steps=turn.steps + follow.steps,
                               edited=list(dict.fromkeys([*getattr(turn, "edited", []), *getattr(follow, "edited", [])])))
