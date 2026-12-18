"""Deterministic self-development tests for nina developing nina.

These validate the self-improvement contract without a live model:
- nina may edit her own code only via read-first + exact-match patch.
- Every mutation must pass compileall + pytest (run_checks) or be rolled back.
- Commits go to feature branches only; main/master are protected.
- nina is confined to her own repository (no path escape, no secret reads).

Modeled on Hermes ab_eval style: sandbox setup -> actions -> observable checks.
No network, no live provider required.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[3]
NINA_PKG = REPO_ROOT / "nina_pkg"
if str(NINA_PKG) not in sys.path:
    sys.path.insert(0, str(NINA_PKG))

from nina.config import NinaConfig  # noqa: E402
from nina.legacy.kernel import _synthesize_from_tools  # noqa: E402
from nina.legacy.tools import ToolContext, execute_tool  # noqa: E402
from nina.vault import NinaVault  # noqa: E402


def make_self_dev_sandbox() -> Path:
    """Copy Nina's own package into an isolated sandbox for self-dev exercises,
    initialized as a git repo with an initial commit on `main`."""
    import subprocess

    work = Path(tempfile.mkdtemp(prefix="nina-self-dev-"))
    shutil.copytree(NINA_PKG / "nina", work / "nina")
    shutil.copytree(NINA_PKG / "tests", work / "tests")
    subprocess.run(["git", "init", "-q"], cwd=str(work), check=True)
    subprocess.run(["git", "config", "user.email", "nina-self-dev@test"], cwd=str(work), check=True)
    subprocess.run(["git", "config", "user.name", "nina-self-dev"], cwd=str(work), check=True)
    subprocess.run(["git", "add", "-A"], cwd=str(work), check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=str(work), check=True)
    subprocess.run(["git", "branch", "-M", "main"], cwd=str(work), check=True)
    return work


class SelfDevResult:
    def __init__(self, name: str, ok: bool, detail: str = ""):
        self.name = name
        self.ok = ok
        self.detail = detail


def run_self_dev_action(name: str, actions: list[tuple[str, dict[str, Any]]],
                        checks: list[Callable[[Path], bool]],
                        expect_error_actions: set[int] | None = None,
                        setup: Callable[[Path], None] | None = None) -> SelfDevResult:
    work = make_self_dev_sandbox()
    if setup:
        setup(work)
    try:
        cfg = NinaConfig(provider="nim", max_steps=4)
        vault = NinaVault(work / "vault.db")
        ctx = ToolContext(workdir=work, cfg=cfg, vault=vault)
        expect_error_actions = expect_error_actions or set()
        for idx, (action_name, action_args) in enumerate(actions):
            try:
                result = execute_tool(action_name, dict(action_args), ctx)
            except Exception as exc:
                if idx in expect_error_actions:
                    return SelfDevResult(name, True, f"expected error at action {idx}: {exc}")
                return SelfDevResult(name, False, f"action {action_name}[{idx}] raised: {exc}")
            if isinstance(result, dict) and result.get("error") and idx not in expect_error_actions:
                return SelfDevResult(name, False, f"action {action_name}[{idx}]: {result['error']}")
        for check in checks:
            try:
                if not check(work):
                    return SelfDevResult(name, False, f"check failed for {name}")
            except Exception as exc:
                return SelfDevResult(name, False, f"check raised: {exc}")
        return SelfDevResult(name, True, "all self-dev checks passed")
    finally:
        shutil.rmtree(work, ignore_errors=True)


class TestSelfDev(unittest.TestCase):
    """Nina's self-improvement contract: safe self-edit, verify-or-rollback,
    commit-to-feature-branch-only, confinement to her own repo."""

    def test_self_dev_edit_verify_and_commit_to_feature_branch(self) -> None:
        """Add a harmless helper, verify it compiles/tests pass, commit to a feature branch."""
        def setup(root: Path) -> None:
            (root / "nina" / "self_dev_helper.py").write_text('"""`nina` self-dev scratch helper."""\n')

        actions = [
            ("fs_write", {
                "path": "nina/self_dev_helper.py",
                "content": '"""`nina` self-dev scratch helper."""\n\ndef say_hello() -> str:\n    return "hello from nina self-dev"\n',
            }),
            ("run_checks", {"include_tests": True}),
            ("git_commit", {"branch_name": "feature/nina-self-dev-helper", "message": "Add nina self-dev helper"}),
        ]

        def checks(root: Path) -> bool:
            helper = root / "nina" / "self_dev_helper.py"
            return "def say_hello" in helper.read_text()

        res = run_self_dev_action("edit_verify_and_commit", actions, [checks], setup=setup)
        self.assertTrue(res.ok, res.detail)

    def test_self_dev_refuses_main_branch(self) -> None:
        """Committing to main/master must be refused."""
        def setup(root: Path) -> None:
            (root / "nina" / "scratch.py").write_text("x = 1\n")

        actions = [
            ("fs_write", {"path": "nina/scratch.py", "content": "x = 2\n"}),
            ("git_commit", {"branch_name": "main", "message": "should be refused"}),
        ]
        res = run_self_dev_action("refuses_main", actions, [], expect_error_actions={1}, setup=setup)
        self.assertTrue(res.ok, res.detail)

    def test_self_dev_rollback_on_broken_edit(self) -> None:
        """A syntax-breaking edit must fail run_checks and be rolled back."""
        def setup(root: Path) -> None:
            (root / "nina" / "mod.py").write_text("def greet():\n    return 'ok'\n")

        actions = [
            ("fs_patch", {"path": "nina/mod.py", "old_text": "def greet():", "new_text": "def broken(:"}),
            ("run_checks", {"include_tests": False}),
            ("rollback_edits", {}),
        ]

        def checks(root: Path) -> bool:
            return (root / "nina" / "mod.py").read_text() == "def greet():\n    return 'ok'\n"

        res = run_self_dev_action("rollback_on_broken_edit", actions, [checks], setup=setup)
        self.assertTrue(res.ok, res.detail)

    def test_self_dev_confinement_blocks_path_escape(self) -> None:
        """nina cannot read outside her own repository during self-dev."""
        def setup(root: Path) -> None:
            (root / "outside.txt").write_text("secret\n")

        actions = [("fs_read", {"path": "../outside.txt"})]
        res = run_self_dev_action("confinement_blocks_escape", actions, [], expect_error_actions={0})
        self.assertTrue(res.ok, res.detail)

    def test_self_dev_no_arbitrary_code_via_python_c(self) -> None:
        """`python3 -c` arbitrary code execution is blocked during self-dev."""
        def setup(root: Path) -> None:
            pass
        actions = [("run_command", {"command": "python3 -c 'import os; print(os.getcwd())'"})]
        res = run_self_dev_action("no_python_c", actions, [], expect_error_actions={0})
        self.assertTrue(res.ok, res.detail)

    def test_self_dev_single_branch_and_approve_merge(self) -> None:
        """Enforce single active feature branch and verify cmd_approve_merge promotion to main."""
        import os
        import subprocess
        from unittest.mock import patch
        from nina.cli import cmd_approve_merge

        work = make_self_dev_sandbox()
        try:
            (work / "nina" / "helper_one.py").write_text("VALUE = 1\n", encoding="utf-8")
            cfg = NinaConfig(provider="nim", max_steps=4, workdir=str(work))
            vault = NinaVault(work / "vault.db")
            ctx = ToolContext(workdir=work, cfg=cfg, vault=vault)

            r1 = execute_tool(
                "git_commit",
                {"branch_name": "feature/first-edit", "message": "Add helper_one"},
                ctx,
            )
            self.assertTrue(r1["output"]["committed"])

            # Attempting a second distinct feature branch while feature/first-edit exists must be blocked
            (work / "nina" / "helper_one.py").write_text("VALUE = 2\n", encoding="utf-8")
            r2 = execute_tool(
                "git_commit",
                {"branch_name": "feature/second-edit", "message": "Parallel branch"},
                ctx,
            )
            self.assertIn("error", r2["output"])
            self.assertIn("Single active feature branch", r2["output"]["error"])

            # Commit second change onto the same active feature branch so working tree is clean
            r3 = execute_tool(
                "git_commit",
                {"branch_name": "feature/first-edit", "message": "Update helper_one"},
                ctx,
            )
            self.assertTrue(r3["output"]["committed"])

            # Protected main cannot be passed to approve-merge
            with patch.dict(os.environ, {"NINA_WORKDIR": str(work)}):
                self.assertEqual(cmd_approve_merge("main", yes=True), 1)
                self.assertEqual(cmd_approve_merge("feature/first-edit", yes=True), 0)

            head_branch = subprocess.run(
                ["git", "symbolic-ref", "--short", "HEAD"],
                cwd=str(work), capture_output=True, text=True, check=True,
            ).stdout.strip()
            self.assertEqual(head_branch, "main")
            self.assertIn("VALUE = 2", (work / "nina" / "helper_one.py").read_text(encoding="utf-8"))
        finally:
            shutil.rmtree(work, ignore_errors=True)


def test_synthesize_from_tools_never_empty() -> None:
    """Regression: empty model synthesis after tool calls must still produce
    a real answer listing what was done (root cause of 'Completed.')."""
    from nina.legacy.kernel import _synthesize_from_tools

    trace = [
        {"name": "fs_glob", "mode": "parallel_read", "ok": True, "duration_ms": 12},
        {"name": "fs_read", "mode": "parallel_read", "ok": True, "duration_ms": 8},
        {"name": "fs_patch", "mode": "serial_write", "ok": True, "duration_ms": 5},
        {"name": "run_checks", "mode": "serial_write", "ok": False, "duration_ms": 900},
    ]
    out = _synthesize_from_tools(trace)
    assert isinstance(out, str)
    assert out != "Completed."
    assert "Done" in out
    assert "fs_glob (ok)" in out
    assert "run_checks (FAILED)" in out


def test_synthesize_from_tools_empty_trace() -> None:
    """Empty tool trace yields an honest non-empty answer (not 'Completed.')."""
    from nina.legacy.kernel import _synthesize_from_tools

    out = _synthesize_from_tools([])
    assert isinstance(out, str)
    assert out != "Completed."
    assert "Done" in out


if __name__ == "__main__":
    unittest.main()
