"""Idle supervisor: one bounded, injectable step of the always-on loop.

``run_once`` takes every dependency as an argument (store, clock, budget,
model turn, verifier) so it is deterministic under test. A model turn can
never complete a goal: only evidence returned by the supervisor-run verifier
can mark a goal done. Everything the turn or verifier reports is treated as
untrusted text and redacted before it is stored as a blocker.
"""

from __future__ import annotations

import hashlib
import shlex
import subprocess
from pathlib import Path
from typing import Any, Callable

from .keys import clean_env, redact

VERIFY_TIMEOUT = 120.0
BLOCK_COOLDOWN = 1800.0
TURN_ERROR_COOLDOWN = 3600.0
CMD_PREFIX = "cmd: "
NEEDS_OWNER = "needs owner verification"

Goal = dict[str, Any]
TurnFn = Callable[[Goal], tuple[str, Any]]
VerifyFn = Callable[[Goal], tuple[bool, str]]


def run_once(store: Any, now: float, daily_cap: int, day: str,
             turn_fn: TurnFn, verify_fn: VerifyFn, ttl: float = 900.0) -> dict[str, Any]:
    """Run one supervisor step: reap, budget-check, lease, turn, spend, verify.

    Returns a report dict.  Only ``verify_fn`` can authorize completion; the
    model's turn text is ignored for status changes.
    """
    store.reap(now)
    if store.remaining(day, daily_cap) <= 0:
        return {"ran": False, "why": "budget"}
    goal = store.lease(now, ttl)
    if goal is None:
        return {"ran": False, "why": "idle"}
    gid = goal["id"]

    try:
        _text, tokens_used = turn_fn(goal)
        tokens_used = int(tokens_used)
    except Exception as exc:
        reason = redact(f"turn failed: {type(exc).__name__}: {exc}")[:500]
        store.block(gid, reason, TURN_ERROR_COOLDOWN, now)
        return {"ran": False, "why": "turn_error", "goal_id": gid,
                "error": redact(f"{type(exc).__name__}: {exc}")[:500]}

    store.spend(day, tokens_used)

    try:
        passed, evidence = verify_fn(goal)
    except Exception as exc:
        reason = redact(f"verify error: {type(exc).__name__}: {exc}")[:500]
        store.block(gid, reason, BLOCK_COOLDOWN, now)
        return {"ran": True, "why": "verify_error", "goal_id": gid,
                "tokens": tokens_used}

    evidence = "" if evidence is None else str(evidence)
    if passed:
        try:
            store.complete(gid, evidence)
        except ValueError as exc:
            reason = redact(f"verify failed: {exc}")[:500]
            store.block(gid, reason, BLOCK_COOLDOWN, now)
            return {"ran": True, "why": "verify_failed", "goal_id": gid,
                    "tokens": tokens_used, "evidence": evidence}
        return {"ran": True, "why": "done", "goal_id": gid,
                "tokens": tokens_used, "evidence": evidence}

    reason = redact("verify failed: " + evidence[:200])
    store.block(gid, reason, BLOCK_COOLDOWN, now)
    return {"ran": True, "why": "verify_failed", "goal_id": gid,
            "tokens": tokens_used, "evidence": evidence}


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def make_verifier(workdir: str | Path) -> VerifyFn:
    """Build a verify_fn that runs ``cmd: <argv>`` acceptances without a shell.

    shlex.split builds argv, subprocess runs it in ``workdir`` with no shell,
    a 120s timeout and the key-scrubbed environment from
    ``nina.core.keys.clean_env``. ``passed`` is exit code 0 and evidence is
    the last 300 characters of output. Any other acceptance returns
    ``(False, "needs owner verification")`` so the goal is blocked, never
    auto-completed.
    """
    cwd = str(workdir)

    def snapshot():
        # Protect named tests, check material and acceptance configuration.
        return {str(p.relative_to(workdir)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in Path(workdir).rglob("*") if p.is_file()
                and ((p.name.startswith("test_") and p.suffix == ".py") or p.name.endswith("_test.py") or p.suffix in {".toml", ".ini", ".cfg", ".json", ".yaml", ".yml"}
                     or "tests" in p.parts or "checks" in p.parts)
                and not any(part in {".git", "__pycache__"} for part in p.parts)}

    baseline = snapshot()

    def verify(goal: Goal) -> tuple[bool, str]:
        if snapshot() != baseline:
            return False, "acceptance files changed since supervisor snapshot"
        acceptance = str(goal.get("acceptance") or "")
        if not acceptance.startswith(CMD_PREFIX):
            return False, NEEDS_OWNER
        raw = acceptance[len(CMD_PREFIX):]
        from .tools_core import command_refusal  # one command policy for the agent and the supervisor
        argv, why = command_refusal(raw)
        if argv is None:
            return False, f"refused by command policy: {why}"[:300]
        try:
            proc = subprocess.run(
                argv,
                cwd=cwd,
                shell=False,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=VERIFY_TIMEOUT,
                env=clean_env(),
            )
        except subprocess.TimeoutExpired as exc:
            tail = (_as_text(exc.stdout) + _as_text(exc.stderr))[-300:]
            evidence = f"timed out after {VERIFY_TIMEOUT:g}s"
            if tail:
                evidence = f"{evidence}: {tail}"
            return False, evidence[:600]
        except OSError as exc:
            return False, f"cannot run: {exc}"[:300]
        output = (proc.stdout or "") + (proc.stderr or "")
        if snapshot() != baseline:
            return False, "acceptance files changed during verification"
        passed = proc.returncode == 0
        evidence = output[-300:] if output.strip() else f"exit {proc.returncode} (no output)"
        return passed, evidence

    return verify
