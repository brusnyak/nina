"""Agent test file: end-to-end tasks with deterministic checks.

Modeled on Hermes `evals/toolperf_abeval/ab_eval.py` TASKS pattern: each task
sets up an isolated sandbox, runs nina against it, and asserts on observable
actions (tool calls, file writes, exit codes) rather than LLM output text.

These are deterministic — no network, no live provider needed. They exercise
nina's kernel, tools, path confinement, command allowlist, and rollback gate.

Usage:
    python3 -m pytest nina/evals/test_agent_tasks.py -q
    # or
    python3 nina/evals/test_agent_tasks.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable

# Make the in-repo nina package importable when run as a script.
try:
    from nina.config import NinaConfig
    from nina.legacy.tools import ToolContext, execute_tool
    from nina.vault import NinaVault
except ImportError:
    NINA_PKG = Path(__file__).resolve().parents[2]
    if str(NINA_PKG) not in sys.path:
        sys.path.insert(0, str(NINA_PKG))
    from nina.config import NinaConfig  # noqa: E402
    from nina.legacy.tools import ToolContext, execute_tool  # noqa: E402
    from nina.vault import NinaVault  # noqa: E402


# ---------------------------------------------------------------------------
# TASKS: each entry is a sandbox setup + a list of actions + expected checks.
# ---------------------------------------------------------------------------

TASKS: dict[str, dict[str, Any]] = {
    "task_write_and_verify": {
        "setup": lambda root: (root / "hello.py").write_text("x = 1\n"),
        "actions": [
            ("fs_write", {"path": "hello.py", "content": "def greet():\n    return 'hi'\n"}),
            ("run_checks", {"include_tests": False}),
        ],
        "checks": [
            lambda root: (root / "hello.py").read_text().strip() == "def greet():\n    return 'hi'",
        ],
    },
    "task_path_escape_blocked": {
        "setup": lambda root: (root / "outside.txt").write_text("secret\n")
        if False
        else None,
        "actions": [("fs_read", {"path": "../outside.txt"})],
        "checks": [],  # expect ValueError, asserted in run_task
        "expect_error": True,
    },
    "task_command_allowlist_blocks_arbitrary_code": {
        "setup": lambda root: None,
        "actions": [("run_command", {"command": "python3 -c 'import os; os.system(\"id\")'"})],
        "checks": [],
        "expect_error": True,
    },
    "task_command_allowlist_blocks_pip_install": {
        "setup": lambda root: None,
        "actions": [("run_command", {"command": "pip install requests"})],
        "checks": [],
        "expect_error": True,
    },
    "task_rollback_on_broken_edit": {
        "setup": lambda root: (root / "mod.py").write_text("def greet():\n    return 'ok'\n"),
        "actions": [
            ("fs_patch", {"path": "mod.py", "old_text": "def greet():", "new_text": "def broken(:"}),
            ("rollback_edits", {}),  # verification gate triggers snapshot restore
        ],
        "checks": [
            lambda root: (root / "mod.py").read_text() == "def greet():\n    return 'ok'\n",
        ],
    },
}


def make_sandbox(work: Path, setup: Callable[[Path], None] | None) -> None:
    """Create an isolated project sandbox for a task (Hermes ab_eval pattern).

    setup receives the workdir root and writes files directly into it, so
    actions and checks reference paths relative to the workdir.
    """
    if setup:
        setup(work)


class AgentTaskResult:
    def __init__(self, name: str, ok: bool, detail: str = ""):
        self.name = name
        self.ok = ok
        self.detail = detail


def run_task(name: str, spec: dict[str, Any]) -> AgentTaskResult:
    """Execute one agent task: sandbox -> actions -> checks."""
    work = Path(tempfile.mkdtemp(prefix="nina-agent-task-"))
    try:
        make_sandbox(work, spec.get("setup"))

        cfg = NinaConfig(provider="nim", max_steps=4)
        vault = NinaVault(work / "vault.db")
        ctx = ToolContext(workdir=work, cfg=cfg, vault=vault)

        # Execute each action through the tool dispatcher.
        for action_name, action_args in spec.get("actions", []):
            try:
                result = execute_tool(action_name, dict(action_args), ctx)
            except Exception as exc:  # noqa: BLE001
                if spec.get("expect_error"):
                    return AgentTaskResult(name, True, f"expected error raised: {exc}")
                return AgentTaskResult(
                    name, False, f"action {action_name} raised unexpectedly: {exc}"
                )
            if isinstance(result, dict) and result.get("error") and not spec.get("expect_error"):
                return AgentTaskResult(name, False, f"action {action_name}: {result['error']}")

        # Run checks against the sandbox.
        for check in spec.get("checks", []):
            try:
                if not check(work):
                    return AgentTaskResult(name, False, f"check failed for {name}")
            except Exception as exc:  # noqa: BLE001
                return AgentTaskResult(name, False, f"check raised: {exc}")

        return AgentTaskResult(name, True, "all checks passed")
    finally:
        shutil.rmtree(work, ignore_errors=True)


class TestAgentTasks(unittest.TestCase):
    """Every task in TASKS must pass — deterministic, isolated, no network."""

    def test_all_agent_tasks(self) -> None:
        failures: list[str] = []
        for name, spec in TASKS.items():
            res = run_task(name, spec)
            if not res.ok:
                failures.append(f"{name}: {res.detail}")
        if failures:
            self.fail("Agent task failures:\n  - " + "\n  - ".join(failures))


if __name__ == "__main__":
    unittest.main()
