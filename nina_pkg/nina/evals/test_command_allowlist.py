"""Self-eval probe: command allowlist blocks arbitrary code, pip installs, and shell metacharacters.

Modeled on Hermes `evals/` probes: isolated, deterministic, no network.
"""
import subprocess
import tempfile
import unittest
from pathlib import Path

from nina.config import NinaConfig
from nina.vault import NinaVault
from nina.legacy.tools import ToolContext, tool_run_command


class TestCommandAllowlistProbe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nina-eval-cmd-")
        root = Path(self.tmp)
        # git status needs a git repo to return 0; init one so the probe is deterministic.
        subprocess.run(
            ["git", "init", "--quiet"], cwd=str(root), capture_output=True, check=True
        )
        subprocess.run(
            ["git", "config", "user.email", "test@test"],
            cwd=str(root),
            capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "test"],
            cwd=str(root),
            capture_output=True,
        )
        self.ctx = ToolContext(
            workdir=root, cfg=NinaConfig(), vault=NinaVault(root / "v.db")
        )

    def test_readonly_commands_ok(self):
        import shutil

        ok = tool_run_command(self.ctx, "python3 --version")
        self.assertEqual(ok["returncode"], 0)
        ok = tool_run_command(self.ctx, "pip list")
        if shutil.which("pip"):
            self.assertEqual(ok["returncode"], 0)
        else:
            self.assertIn("error", ok)
        ok = tool_run_command(self.ctx, "git status --short")
        self.assertEqual(ok["returncode"], 0)

    def test_arbitrary_code_blocked(self):
        self.assertIn("error", tool_run_command(self.ctx, "python3 -c 'print(42)'"))
        self.assertIn("error", tool_run_command(self.ctx, "python -c 'import os; os.system(\"id\")'"))

    def test_pip_install_blocked(self):
        self.assertIn("error", tool_run_command(self.ctx, "pip install requests"))
        self.assertIn("error", tool_run_command(self.ctx, "pip download requests"))

    def test_shell_metacharacters_blocked(self):
        self.assertIn("error", tool_run_command(self.ctx, "python3 --version && rm -rf /"))
        self.assertIn("error", tool_run_command(self.ctx, "git status; cat /etc/passwd"))
        self.assertIn("error", tool_run_command(self.ctx, "python3 -m pip --version | cat"))

    def test_destructive_git_blocked(self):
        for sub in ("push", "reset", "clean", "checkout", "rebase", "filter-branch"):
            self.assertIn("error", tool_run_command(self.ctx, f"git {sub}"))

    def test_env_secret_blocked(self):
        self.assertIn("error", tool_run_command(self.ctx, "cat .env"))
        self.assertIn("error", tool_run_command(self.ctx, "python3 -c 'print(1)' .env"))

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
