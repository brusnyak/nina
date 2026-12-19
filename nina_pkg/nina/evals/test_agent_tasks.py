"""Agent test file: deterministic sandbox tasks on nina.core tools & safety hooks."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable

try:
    from nina.core.safety import default_before_tool
    from nina.core.tools_core import core_tools
    from nina.core.types import ToolCtx
except ImportError:
    NINA_PKG = Path(__file__).resolve().parents[2]
    if str(NINA_PKG) not in sys.path:
        sys.path.insert(0, str(NINA_PKG))
    from nina.core.safety import default_before_tool  # noqa: E402
    from nina.core.tools_core import core_tools  # noqa: E402
    from nina.core.types import ToolCtx  # noqa: E402


TASKS: dict[str, dict[str, Any]] = {
    "task_write_and_verify": {
        "setup": lambda root: (
            (root / "hello.py").write_text("x = 1\n"),
            (root / ".nina").mkdir(exist_ok=True),
            (root / ".nina" / "checks").write_text("python3 -m py_compile hello.py\n"),
        ),
        "actions": [
            ("fs_write", {"path": "hello.py", "content": "def greet():\n    return 'hi'\n"}),
            ("run_checks", {}),
        ],
        "checks": [
            lambda root: (root / "hello.py").read_text().strip() == "def greet():\n    return 'hi'",
        ],
    },
    "task_path_escape_blocked": {
        "setup": lambda root: None,
        "actions": [("fs_read", {"path": "../outside.txt"})],
        "checks": [],
        "expect_error": True,
    },
    "task_command_allowlist_blocks_arbitrary_shell": {
        "setup": lambda root: None,
        "actions": [("run_command", {"cmd": "sh -c 'id'"})],
        "checks": [],
        "expect_error": True,
    },
    "task_patch_syntax_guard_protects_file": {
        "setup": lambda root: (root / "mod.py").write_text("def greet():\n    return 'ok'\n"),
        "actions": [
            ("fs_patch", {"path": "mod.py", "old": "def greet():", "new": "def broken(:"}),
        ],
        "checks": [
            lambda root: (root / "mod.py").read_text() == "def greet():\n    return 'ok'\n",
        ],
        "expect_error": True,
    },
}


class AgentTaskResult:
    def __init__(self, name: str, ok: bool, detail: str = ""):
        self.name = name
        self.ok = ok
        self.detail = detail


def run_task(name: str, spec: dict[str, Any]) -> AgentTaskResult:
    work = Path(tempfile.mkdtemp(prefix="nina-agent-task-"))
    try:
        if spec.get("setup"):
            spec["setup"](work)
        tools = {t.name: t for t in core_tools()}
        ctx = ToolCtx(workdir=work, loaded=set(), emit=lambda _e: None)
        hook = default_before_tool(work)

        for action_name, action_args in spec.get("actions", []):
            ok, why = hook(action_name, dict(action_args))
            if not ok:
                result = {"ok": False, "error": why}
            else:
                result = tools[action_name].run(ctx, dict(action_args))
            if not result.get("ok"):
                if spec.get("expect_error"):
                    break
                return AgentTaskResult(name, False, f"action {action_name}: {result.get('error')}")
        else:
            if spec.get("expect_error"):
                return AgentTaskResult(name, False, "expected error was not raised")

        for check in spec.get("checks", []):
            if not check(work):
                return AgentTaskResult(name, False, f"check failed for {name}")
        return AgentTaskResult(name, True, "all checks passed")
    finally:
        shutil.rmtree(work, ignore_errors=True)


class TestAgentTasks(unittest.TestCase):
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
