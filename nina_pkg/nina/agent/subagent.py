"""Native in-process subagent runner & async background task manager built on nina.core."""
from __future__ import annotations

import os
import shlex
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import core_home, core_runtime_settings, get_api_key_for_provider, load_config
from ..core.keys import clean_env
from ..core.llm import LLMError, env_keys, llm_from_env
from ..core.loop import run_turn
from ..core.models import choose_model
from ..core.profile import profile_for
from ..core.prompt import build_system
from ..core.registry import Registry
from ..core.safety import default_before_tool
from ..core.session import Session
from ..core.tools_core import _safe, core_tools, self_status_tool, tool_search_tool
from ..core.types import Event, Tool, ToolCtx
from ..guard import command_refusal

_TASKS_LOCK = threading.RLock()
_TASKS: dict[str, "BackgroundTask"] = {}
_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="nina-subagent")


@dataclass
class BackgroundTask:
    task_id: str
    task: str
    mode: str
    started_at: float
    cancel_event: threading.Event = field(default_factory=threading.Event)
    done_event: threading.Event = field(default_factory=threading.Event)
    status: str = "running"  # running | completed | failed | cancelled
    result: dict[str, Any] | None = None


def _build_subagent_registry(workdir: Path, mode: str) -> Registry:
    reg = Registry()
    for tool in core_tools():
        if mode == "explore" and tool.risk != "read":
            continue
        reg.register(tool)
    reg.register(tool_search_tool(reg))
    reg.register(self_status_tool(lambda: {"workdir": str(workdir), "mode": f"subagent:{mode}"}))
    return reg


def _snapshot_tree(workdir: Path, limit: int = 2000) -> dict[Path, bytes]:
    out: dict[Path, bytes] = {}
    for p in workdir.rglob("*"):
        rel = p.relative_to(workdir)
        if any(part.startswith(".") or part in {"node_modules", "__pycache__", "dist"} for part in rel.parts):
            continue
        if p.is_file() and p.stat().st_size <= 512_000:
            try:
                out[p] = p.read_bytes()
            except OSError:
                continue
        if len(out) >= limit:
            break
    return out


def _restore_tree(workdir: Path, before: dict[Path, bytes]) -> None:
    after = _snapshot_tree(workdir)
    for p in after:
        if p not in before:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
    for p, content in before.items():
        try:
            if not p.exists() or p.read_bytes() != content:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(content)
        except OSError:
            pass


def run_inprocess_subagent(
    workdir: Path,
    task: str,
    *,
    mode: str = "explore",
    gate: str = "",
    max_steps: int = 16,
    token_budget: int = 60_000,
    home: Path | None = None,
    llm: Any = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Execute a bounded Nina subagent directly on nina.core (no external lbx binary needed)."""
    resolved_home = home or core_home()
    clean_mode = "worker" if str(mode).strip().lower() == "worker" else "explore"
    if gate.strip():
        argv, why = command_refusal(gate.strip(), workdir, workdir)
        if argv is None:
            return {"ok": False, "error": f"gate refused: {why}"}
        clean_mode = "worker"
    else:
        argv = None

    if llm is None:
        settings = core_runtime_settings(resolved_home)
        cfg = load_config()
        model = settings["model"] or choose_model(prompt=task, home=resolved_home, requested="auto")
        if settings["provider"] == "nim" and not get_api_key_for_provider("nim") and env_keys("NVIDIA_API_KEY", settings.get("alt_envs", ())):
            llm = llm_from_env(model, key_env=settings["key_env"], base_url=settings["base_url"], alt_envs=settings["alt_envs"], cancel_event=cancel_event, key_log_path=resolved_home / "key-usage.jsonl")
        else:
            from .runner import _ProviderLLMAdapter
            cfg.provider = str(settings["provider"])
            llm = _ProviderLLMAdapter(cfg, model, cancel_event=cancel_event)
    else:
        model = getattr(llm, "model", "custom")

    reg = _build_subagent_registry(workdir, clean_mode)
    sub_id = f"sub-{uuid.uuid4().hex[:10]}"
    session = Session(resolved_home / "sessions" / f"{sub_id}.jsonl")
    events: list[dict[str, Any]] = []
    ctx = ToolCtx(workdir=workdir, loaded=set(), emit=lambda e: events.append({"kind": e.kind, **e.data}))
    role_hint = (
        "You are a focused read-only explore subagent. Inspect files/searches concisely and return verified findings with file paths and line numbers."
        if clean_mode == "explore"
        else "You are a focused worker subagent. Implement only the requested change cleanly, run checks, and report concisely."
    )
    system = build_system(workdir, extra=role_hint)
    before_snap = _snapshot_tree(workdir) if (clean_mode == "worker" and argv is not None) else None
    hook = default_before_tool(workdir, task=lambda: task)

    def guarded(name: str, args: dict[str, Any]) -> tuple[bool, str]:
        t = reg.get(name)
        if clean_mode == "explore" and t is not None and t.risk != "read":
            return False, f"subagent in explore mode cannot run {name}"
        return hook(name, args)

    started = time.monotonic()
    try:
        turn = run_turn(
            task,
            llm=llm,
            registry=reg,
            session=session,
            ctx=ctx,
            system=system,
            max_steps=max(2, min(32, int(max_steps))),
            before_tool=guarded,
            plan=False,
            token_budget=max(5_000, min(160_000, int(token_budget))),
            profile=profile_for(model, resolved_home),
            cancel_event=cancel_event,
        )
    except KeyboardInterrupt:
        if before_snap is not None:
            _restore_tree(workdir, before_snap)
        return {"ok": False, "status": "cancelled", "mode": clean_mode, "error": "subagent cancelled"}
    except LLMError as exc:
        if before_snap is not None:
            _restore_tree(workdir, before_snap)
        return {"ok": False, "status": "failed", "mode": clean_mode, "error": str(exc)}

    gate_passed: bool | None = None
    gate_output = ""
    if argv is not None:
        try:
            proc = subprocess.run(
                argv,
                cwd=str(workdir),
                capture_output=True,
                text=True,
                timeout=120,
                env=clean_env(),
            )
            gate_passed = proc.returncode == 0
            gate_output = ((proc.stdout or "") + (proc.stderr or ""))[-1000:]
        except (OSError, subprocess.TimeoutExpired) as exc:
            gate_passed = False
            gate_output = str(exc)
        if not gate_passed and before_snap is not None:
            _restore_tree(workdir, before_snap)

    ok = turn.stop == "final" and (gate_passed is not False)
    return {
        "ok": ok,
        "mode": clean_mode,
        "model": model,
        "stop": turn.stop,
        "steps": turn.steps,
        "tokens": turn.tokens,
        "edited": turn.edited,
        "verified": turn.verified,
        "gate_passed": gate_passed,
        "gate_output": gate_output,
        "rolled_back": bool(gate_passed is False and before_snap is not None),
        "seconds": round(time.monotonic() - started, 2),
        "report": turn.text[-3000:],
    }


def _spawn_background(workdir: Path, task: str, *, mode: str, gate: str, max_steps: int, home: Path | None) -> dict[str, Any]:
    tid = f"task_{uuid.uuid4().hex[:10]}"
    bg = BackgroundTask(task_id=tid, task=task[:200], mode=mode, started_at=time.time())
    with _TASKS_LOCK:
        _TASKS[tid] = bg

    def _run() -> None:
        try:
            res = run_inprocess_subagent(
                workdir,
                task,
                mode=mode,
                gate=gate,
                max_steps=max_steps,
                home=home,
                cancel_event=bg.cancel_event,
            )
            bg.result = res
            if res.get("status") == "cancelled":
                bg.status = "cancelled"
            elif res.get("ok"):
                bg.status = "completed"
            else:
                bg.status = "failed"
        except Exception as exc:
            bg.result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            bg.status = "failed"
        finally:
            bg.done_event.set()

    _EXECUTOR.submit(_run)
    return {"ok": True, "task_id": tid, "status": "running", "mode": mode}


def subagent_run_tool(home: Path | None = None) -> Tool:
    def run(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
        task = str(a.get("task") or "").strip()
        if not task or len(task) > 6000:
            return {"ok": False, "error": "task is required (1-6000 chars)"}
        sub_rel = str(a.get("path") or ".").strip() or "."
        target = ctx.workdir.resolve() if sub_rel == "." else _safe(ctx, sub_rel)
        if isinstance(target, dict):
            return target
        if not target.is_dir():
            return {"ok": False, "error": f"path is not a directory: {sub_rel}"}
        mode = str(a.get("mode") or "explore").strip().lower()
        gate = str(a.get("gate") or "").strip()
        max_steps = int(a.get("max_steps") or 14)
        background = bool(a.get("background", False))
        if background:
            return _spawn_background(target, task, mode=mode, gate=gate, max_steps=max_steps, home=home)
        return run_inprocess_subagent(target, task, mode=mode, gate=gate, max_steps=max_steps, home=home)

    return Tool(
        "subagent_run",
        "Run a bounded native Nina subagent (mode='explore' read-only or 'worker' with optional rollback-guarded gate; background=true for async).",
        {
            "type": "object",
            "properties": {
                "task": {"type": "string"},
                "mode": {"type": "string", "enum": ["explore", "worker"]},
                "path": {"type": "string"},
                "gate": {"type": "string"},
                "max_steps": {"type": "integer"},
                "background": {"type": "boolean"},
            },
            "required": ["task"],
        },
        run,
        "exec",
        ("subagent", "parallel", "explore", "worker", "delegate", "background"),
    )


def task_output_tool() -> Tool:
    def run(_ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
        tid = str(a.get("task_id") or "").strip()
        if not tid:
            with _TASKS_LOCK:
                return {
                    "ok": True,
                    "tasks": [
                        {"task_id": t.task_id, "status": t.status, "mode": t.mode, "task": t.task}
                        for t in list(_TASKS.values())[-20:]
                    ],
                }
        with _TASKS_LOCK:
            bg = _TASKS.get(tid)
        if bg is None:
            return {"ok": False, "error": f"unknown task_id: {tid}"}
        if bool(a.get("wait", False)):
            timeout = max(0.1, min(60.0, float(a.get("timeout") or 15.0)))
            bg.done_event.wait(timeout)
        return {
            "ok": True,
            "task_id": bg.task_id,
            "status": bg.status,
            "mode": bg.mode,
            "elapsed_s": round(time.time() - bg.started_at, 2),
            "result": bg.result,
        }

    return Tool(
        "task_output",
        "Inspect status or collect output from a background subagent task (omit task_id to list tasks).",
        {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "wait": {"type": "boolean"},
                "timeout": {"type": "number"},
            },
            "required": [],
        },
        run,
        "read",
        ("task", "background", "subagent", "output", "status"),
    )


def task_stop_tool() -> Tool:
    def run(_ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
        tid = str(a.get("task_id") or "").strip()
        if not tid:
            return {"ok": False, "error": "task_id is required"}
        with _TASKS_LOCK:
            bg = _TASKS.get(tid)
        if bg is None:
            return {"ok": False, "error": f"unknown task_id: {tid}"}
        bg.cancel_event.set()
        if bg.status == "running":
            bg.status = "cancelled"
        return {"ok": True, "task_id": tid, "status": bg.status}

    return Tool(
        "task_stop",
        "Cancel a running background subagent task.",
        {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]},
        run,
        "exec",
        ("task", "stop", "cancel", "background", "subagent"),
    )


def subagent_tools(home: Path | None = None) -> list[Tool]:
    return [subagent_run_tool(home=home), task_output_tool(), task_stop_tool()]
