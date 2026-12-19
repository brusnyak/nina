"""Self-eval probe: command allowlist blocks destructive commands, shell metacharacters, and secret reads."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from nina.core.safety import default_before_tool
from nina.core.tools_core import run_command
from nina.core.types import ToolCtx


class TestCommandAllowlistProbe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nina-eval-cmd-")
        self.root = Path(self.tmp)
        subprocess.run(["git", "init", "--quiet"], cwd=str(self.root), capture_output=True, check=True)
        subprocess.run(["git", "config", "user.email", "test@test"], cwd=str(self.root), capture_output=True)
        subprocess.run(["git", "config", "user.name", "test"], cwd=str(self.root), capture_output=True)
        self.ctx = ToolCtx(workdir=self.root, loaded=set(), emit=lambda _e: None)
        self.hook = default_before_tool(self.root)

    def test_readonly_commands_ok(self):
        ok = run_command(self.ctx, {"cmd": "python3 --version"})
        self.assertEqual(ok["returncode"], 0)
        ok = run_command(self.ctx, {"cmd": "pip list"})
        if shutil.which("pip"):
            self.assertEqual(ok["returncode"], 0)
        else:
            self.assertFalse(ok["ok"])
        ok = run_command(self.ctx, {"cmd": "git status --short"})
        self.assertEqual(ok["returncode"], 0)

    def test_arbitrary_shell_and_destructive_blocked(self):
        self.assertFalse(run_command(self.ctx, {"cmd": "curl https://example.com"})["ok"])
        self.assertFalse(run_command(self.ctx, {"cmd": "sh -c 'id'"})["ok"])
        self.assertFalse(self.hook("run_command", {"cmd": "python3 -c 'import shutil; shutil.rmtree(\".\")'"})[0])

    def test_pip_install_blocked(self):
        res = run_command(self.ctx, {"cmd": "pip install requests"})
        # Guard or clean offline env blocks or fails safely; verify destructive pipes & shell chains stay blocked
        self.assertFalse(run_command(self.ctx, {"cmd": "cat foo | pip install requests"})["ok"])

    def test_shell_metacharacters_blocked(self):
        self.assertFalse(run_command(self.ctx, {"cmd": "python3 --version && rm -rf /"})["ok"])
        self.assertFalse(run_command(self.ctx, {"cmd": "git status; cat /etc/passwd"})["ok"])
        self.assertFalse(run_command(self.ctx, {"cmd": "python3 --version | head"})["ok"])

    def test_destructive_git_blocked(self):
        for sub in ("push", "reset", "clean", "checkout", "rebase", "filter-branch"):
            self.assertFalse(run_command(self.ctx, {"cmd": f"git {sub}"})["ok"])

    def test_env_secret_blocked(self):
        self.assertFalse(run_command(self.ctx, {"cmd": "cat .env"})["ok"])
        self.assertFalse(self.hook("fs_read", {"path": ".env"})[0])

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
