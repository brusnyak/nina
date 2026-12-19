"""delegate: hand a bounded task to a separate worker agent (J Code on NVIDIA NIM, via lbx) and get its result back.

The worker runs in an isolated git worktree with one of several NIM keys (lbx spreads load), so Nina can multitask and have
her own work checked by an independent agent. A change is applied to the repo only if the gate command passes; the gate must
be one allowlisted command (same rules as run_command) and must not write files. Read-only review: omit the gate and say so in the task.
Every delegation is logged to <NINA_HOME>/delegations.jsonl; daily cap NINA_DELEGATE_DAILY (default 12)."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .keys import clean_env
from .tools_core import _safe, command_refusal
from .types import Tool, ToolCtx

DAILY_CAP = 12
TIMEOUT = 1800
MAX_TASK = 6000


def _home() -> Path:
    return Path(os.environ.get("NINA_HOME") or Path.home() / ".nina")


def used_today() -> int:
    day = time.strftime("%Y-%m-%d")
    try:
        rows = [json.loads(x) for x in (_home() / "delegations.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    except (OSError, ValueError):
        return 0
    return sum(1 for r in rows if r.get("day") == day and r.get("ran"))


def _log(row: dict[str, Any]) -> None:
    try:
        _home().mkdir(parents=True, exist_ok=True)
        with (_home() / "delegations.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def delegate(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    task = str(a.get("task", "")).strip()
    if not task or len(task) > MAX_TASK:
        return {"ok": False, "error": f"task is required (max {MAX_TASK} chars): repo, files to read, what to change, how it is checked"}
    if not shutil.which("lbx"):
        return {"ok": False, "error": "lbx is not installed; do the work yourself or escalate"}
    repo = _safe(ctx, str(a.get("repo") or "."))
    if isinstance(repo, dict):
        return repo
    if not (repo / ".git").exists():
        return {"ok": False, "error": "repo must be the root of a git repository inside the working directory"}
    gate = str(a.get("gate") or "").strip()
    gate_cmd = ""
    if gate:
        argv, why = command_refusal(gate, repo, ctx.workdir)
        if argv is None:
            return {"ok": False, "error": f"gate refused: {why}"}
        sub = str(a.get("gate_dir") or "").strip()
        if sub:
            target = _safe(ctx, str(repo / sub))
            if isinstance(target, dict):
                return target
            gate_cmd = f"cd {shlex.quote(sub)} && {shlex.join(argv)}"
        else:
            gate_cmd = shlex.join(argv)
    cap = int(os.environ.get("NINA_DELEGATE_DAILY") or DAILY_CAP)
    base = {"ts": time.time(), "day": time.strftime("%Y-%m-%d"), "repo": str(repo), "task": task[:300], "gated": bool(gate_cmd)}
    if used_today() >= cap:
        _log({**base, "ran": False, "why": "daily cap"})
        return {"ok": False, "error": f"daily delegation cap ({cap}) reached"}
    brief = task + ("\n\nYou have no gate: this is read-only. Do not modify files; reply with your findings." if not gate_cmd else
                    "\n\nDo not read files whose names contain '.env'. When done, reply in 5 lines.")
    argv = ["lbx", "run", "--worker", "auto", "--cwd", str(repo)] + (["--gate", gate_cmd] if gate_cmd else []) + ["--", brief]
    started = time.monotonic()
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT, env=clean_env(), stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        _log({**base, "ran": True, "ok": False, "why": "timeout"})
        return {"ok": False, "error": f"worker timed out after {TIMEOUT}s"}
    except OSError as exc:
        return {"ok": False, "error": f"could not start lbx: {type(exc).__name__}"}
    try:
        res = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        _log({**base, "ran": True, "ok": False, "why": "unparseable"})
        return {"ok": False, "error": "lbx returned no result: " + (proc.stderr or proc.stdout)[-300:]}
    ok = res.get("state") not in ("failed",) and not res.get("error")
    out = {"ok": ok, "state": res.get("state"), "gate": res.get("gate_status"), "applied": bool(res.get("applied")), "worker": res.get("worker"),
           "seconds": round(time.monotonic() - started), "report": str(res.get("output_tail", ""))[-1500:], "error": res.get("error")}
    _log({**base, "ran": True, "ok": ok, "state": out["state"], "gate_status": out["gate"], "applied": out["applied"], "worker": out["worker"], "seconds": out["seconds"]})
    out["note"] = "Re-run the gate yourself and read the diff before trusting a worker's report." if out["applied"] else "Nothing was applied to the repo."
    return out


def delegate_tool() -> Tool:
    return Tool("delegate",
                "Give a bounded task to a separate worker agent (J Code on another NIM key) in an isolated worktree, e.g. to build a change, write tests, or "
                "independently review your work in parallel. args: task (repo path, files, what, how checked), repo (git root inside your working directory), "
                "gate (ONE allowlisted command, e.g. 'python3 -B -m pytest -q -p no:cacheprovider'; changes are applied only if it passes), gate_dir (subdir to run it in). "
                "No gate = read-only review. Verify the result yourself.",
                {"type": "object", "properties": {"task": {"type": "string"}, "repo": {"type": "string"}, "gate": {"type": "string"}, "gate_dir": {"type": "string"}},
                 "required": ["task"]}, delegate, "exec", ("delegate", "worker", "subagent", "parallel", "review", "multitask", "jcode"))
