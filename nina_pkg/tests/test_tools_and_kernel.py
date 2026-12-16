from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina.config import NinaConfig
from nina.kernel import NinaKernel
from nina.tools import (
    ToolContext,
    execute_tool,
    resolve_safe_path,
    tool_fs_symbols,
    tool_run_command,
)
from nina.vault import NinaVault


class TestToolsAndKernel(unittest.TestCase):
    def test_path_confinement_and_secret_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text("NVIDIA_API_KEY=secret", encoding="utf-8")
            (root / ".env.example").write_text("NVIDIA_API_KEY=", encoding="utf-8")
            (root / "ok.py").write_text("x = 1\n", encoding="utf-8")

            with self.assertRaises(ValueError):
                resolve_safe_path(root, "../outside.txt")
            with self.assertRaises(ValueError):
                resolve_safe_path(root, ".env")
            with self.assertRaises(ValueError):
                resolve_safe_path(root, ".git/config")

            self.assertEqual(resolve_safe_path(root, ".env.example").name, ".env.example")
            self.assertEqual(resolve_safe_path(root, "ok.py").name, "ok.py")

    def test_command_allowlist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = ToolContext(workdir=root, cfg=NinaConfig(), vault=NinaVault(root / "v.db"))
            blocked = tool_run_command(ctx, "rm -rf /")
            self.assertIn("error", blocked)
            blocked_git = tool_run_command(ctx, "git push origin main")
            self.assertIn("error", blocked_git)
            blocked_env = tool_run_command(ctx, "python3 -c 'print(1)' .env")
            self.assertIn("error", blocked_env)
            ok = tool_run_command(ctx, "python3 --version")
            self.assertEqual(ok["returncode"], 0)
            blocked_py_c = tool_run_command(ctx, "python3 -c 'print(42)'")
            self.assertIn("error", blocked_py_c)
            blocked_pip_install = tool_run_command(ctx, "pip install requests")
            self.assertIn("error", blocked_pip_install)
            ok_pip_list = tool_run_command(ctx, "pip list")
            self.assertEqual(ok_pip_list["returncode"], 0)

    def test_kernel_auto_rollback_on_broken_python_edit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "nina_pkg" / "nina"
            pkg.mkdir(parents=True)
            target = pkg / "mod.py"
            target.write_text("def greet():\n    return 'ok'\n", encoding="utf-8")

            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b", max_steps=4)
            kernel = NinaKernel(cfg, vault=vault, workdir=root, session_id="t_rb")

            responses = [
                {
                    "model": cfg.model,
                    "content": "",
                    "reasoning_content": "",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "name": "fs_write",
                            "arguments": {"path": "nina_pkg/nina/mod.py", "content": "def broken(:\n"},
                            "function": {"name": "fs_write", "arguments": "{}"},
                        }
                    ],
                    "usage": {"total_tokens": 50},
                    "raw_message": {"role": "assistant", "content": None, "tool_calls": []},
                },
                {
                    "model": cfg.model,
                    "content": "Done editing.",
                    "reasoning_content": "",
                    "tool_calls": [],
                    "usage": {"total_tokens": 20},
                    "raw_message": {"role": "assistant", "content": "Done editing."},
                },
                {
                    "model": cfg.model,
                    "content": "Unable to fix.",
                    "reasoning_content": "",
                    "tool_calls": [],
                    "usage": {"total_tokens": 20},
                    "raw_message": {"role": "assistant", "content": "Unable to fix."},
                },
                {
                    "model": cfg.model,
                    "content": "Still broken.",
                    "reasoning_content": "",
                    "tool_calls": [],
                    "usage": {"total_tokens": 20},
                    "raw_message": {"role": "assistant", "content": "Still broken."},
                },
            ]

            with patch("nina.kernel.chat_completion", side_effect=responses):
                res = kernel.run_turn("Update mod.py")

            self.assertTrue(len(res.rolled_back) >= 1)
            self.assertEqual(target.read_text(encoding="utf-8"), "def greet():\n    return 'ok'\n")

    def test_fs_symbols_lists_real_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "sample.py"
            target.write_text(
                "def greet():\n    return 'ok'\n\n"
                "class Greeter:\n    def say(self):\n        return 'hi'\n",
                encoding="utf-8",
            )
            ctx = ToolContext(workdir=root, cfg=NinaConfig(), vault=NinaVault(root / "v.db"))
            res = tool_fs_symbols(ctx, "sample.py")
            self.assertNotIn("error", res)
            self.assertEqual(res["path"], "sample.py")
            names = {s["name"] for s in res["symbols"]}
            self.assertIn("greet", names)
            self.assertIn("Greeter", names)
            greet = next(s for s in res["symbols"] if s["name"] == "greet")
            self.assertEqual(greet["kind"], "function")
            self.assertEqual(greet["parent"], "(module)")
            greeter = next(s for s in res["symbols"] if s["name"] == "Greeter")
            self.assertEqual(greeter["kind"], "class")
            self.assertIn("say", greeter["methods"])

    def test_fs_symbols_error_on_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = ToolContext(workdir=root, cfg=NinaConfig(), vault=NinaVault(root / "v.db"))
            res = tool_fs_symbols(ctx, "does_not_exist.py")
            self.assertIn("error", res)
            self.assertIn("File not found", res["error"])


if __name__ == "__main__":
    unittest.main()
