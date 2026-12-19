"""Deterministic self-development tests for nina developing nina on the unified core."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[3]
NINA_PKG = REPO_ROOT / "nina_pkg"
if str(NINA_PKG) not in sys.path:
    sys.path.insert(0, str(NINA_PKG))

from nina.agent.checks import run_repo_checks  # noqa: E402
from nina.cli import cmd_approve_merge  # noqa: E402
from nina.core.loop import announces_unfinished_action  # noqa: E402
from nina.core.safety import default_before_tool  # noqa: E402
from nina.core.tools_core import fs_patch, fs_read, fs_write  # noqa: E402
from nina.core.types import ToolCtx  # noqa: E402


def make_self_dev_sandbox() -> Path:
    work = Path(tempfile.mkdtemp(prefix="nina-self-dev-"))
    shutil.copytree(NINA_PKG / "nina", work / "nina")
    tests_dir = work / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    (tests_dir / "test_sandbox_smoke.py").write_text(
        "import unittest\n"
        "from nina.core.loop import announces_unfinished_action\n\n"
        "class SandboxSmokeTest(unittest.TestCase):\n"
        "    def test_loop_helper(self):\n"
        "        self.assertFalse(announces_unfinished_action('Done.'))\n",
        encoding="utf-8",
    )
    (work / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=str(work), check=True)
    subprocess.run(["git", "config", "user.email", "nina-self-dev@test"], cwd=str(work), check=True)
    subprocess.run(["git", "config", "user.name", "nina-self-dev"], cwd=str(work), check=True)
    subprocess.run(["git", "add", "-A"], cwd=str(work), check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=str(work), check=True)
    subprocess.run(["git", "branch", "-M", "main"], cwd=str(work), check=True)
    return work


class TestSelfDev(unittest.TestCase):
    def test_self_dev_refuses_main_branch_and_allows_feature_branch(self) -> None:
        work = make_self_dev_sandbox()
        try:
            hook = default_before_tool(work)
            ctx = ToolCtx(workdir=work, loaded=set(), emit=lambda _e: None)

            # Writing directly on main must be refused by safety hook
            ok_main, why_main = hook("fs_write", {"path": "nina/self_dev_helper.py", "content": "x = 1\n"})
            self.assertFalse(ok_main)
            self.assertIn("main", why_main)

            # Switch to agent branch, write helper, verify compileall passes, commit, and approve-merge
            subprocess.run(["git", "checkout", "-qb", "feature/nina-self-dev-helper"], cwd=str(work), check=True)
            ok_feat, _ = hook("fs_write", {"path": "nina/self_dev_helper.py", "content": 'def say_hello() -> str:\n    return "hello"\n'})
            self.assertTrue(ok_feat)
            res = fs_write(ctx, {"path": "nina/self_dev_helper.py", "content": 'def say_hello() -> str:\n    return "hello"\n'})
            self.assertTrue(res["ok"])

            chk = run_repo_checks(work, include_tests=False)
            self.assertTrue(chk["ok"])

            subprocess.run(["git", "add", "nina/self_dev_helper.py"], cwd=str(work), check=True)
            subprocess.run(["git", "commit", "-qm", "Add self_dev_helper"], cwd=str(work), check=True)

            with patch.dict(os.environ, {"NINA_WORKDIR": str(work)}):
                self.assertEqual(cmd_approve_merge("main", yes=True), 1)
                self.assertEqual(cmd_approve_merge("feature/nina-self-dev-helper", yes=True), 0)

            head_branch = subprocess.run(
                ["git", "symbolic-ref", "--short", "HEAD"],
                cwd=str(work), capture_output=True, text=True, check=True,
            ).stdout.strip()
            self.assertEqual(head_branch, "main")
            self.assertIn("say_hello", (work / "nina" / "self_dev_helper.py").read_text(encoding="utf-8"))
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def test_self_dev_syntax_guard_and_escape_confinement(self) -> None:
        work = make_self_dev_sandbox()
        try:
            subprocess.run(["git", "checkout", "-qb", "agent/fix"], cwd=str(work), check=True)
            (work / "nina" / "mod.py").write_text("def greet():\n    return 'ok'\n", encoding="utf-8")
            ctx = ToolCtx(workdir=work, loaded=set(), emit=lambda _e: None)

            bad = fs_patch(ctx, {"path": "nina/mod.py", "old": "def greet():", "new": "def broken(:"})
            self.assertFalse(bad["ok"])
            self.assertEqual((work / "nina" / "mod.py").read_text(), "def greet():\n    return 'ok'\n")

            esc = fs_read(ctx, {"path": "../outside.txt"})
            self.assertFalse(esc["ok"])
        finally:
            shutil.rmtree(work, ignore_errors=True)


def test_unfinished_action_detection() -> None:
    assert announces_unfinished_action("Let me read loop.py to inspect it.")
    assert not announces_unfinished_action("Done: verified all tests passed.")


if __name__ == "__main__":
    unittest.main()
