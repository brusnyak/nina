from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina.agent.checks import external_call_target
from nina.agent.runner import run_headless_turn
from nina.agent.web import web_search
from nina.config import NinaConfig
from nina.core.keys import clean_env
from nina.core.safety import default_before_tool
from nina.core.tools_core import fs_patch, fs_read, fs_write, run_command
from nina.core.types import ToolCtx
from nina.guard import resolve_safe_path
from nina.presenter import format_tool_line
from nina.providers import _parse_tool_calls
from nina.skills.security_audit import run_audit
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
            ctx = ToolCtx(workdir=root, loaded=set(), emit=lambda _e: None)
            blocked = run_command(ctx, {"cmd": "rm -rf /"})
            self.assertFalse(blocked["ok"])
            blocked_git = run_command(ctx, {"cmd": "git push origin main"})
            self.assertFalse(blocked_git["ok"])
            blocked_env = run_command(ctx, {"cmd": "cat .env"})
            self.assertFalse(blocked_env["ok"])
            ok = run_command(ctx, {"cmd": "python3 --version"})
            self.assertEqual(ok["returncode"], 0)
            ok_pip_list = run_command(ctx, {"cmd": "pip list"})
            if shutil.which("pip"):
                self.assertEqual(ok_pip_list["returncode"], 0)
            else:
                self.assertFalse(ok_pip_list["ok"])

    def test_fs_patch_refuses_syntax_regression_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "nina_pkg" / "nina"
            pkg.mkdir(parents=True)
            target = pkg / "mod.py"
            target.write_text("def greet():\n    return 'ok'\n", encoding="utf-8")
            ctx = ToolCtx(workdir=root, loaded=set(), emit=lambda _e: None)

            res = fs_patch(ctx, {"path": "nina_pkg/nina/mod.py", "old": "def greet():", "new": "def broken(:"})
            self.assertFalse(res["ok"])
            self.assertIn("SyntaxError", res["error"])
            self.assertEqual(target.read_text(encoding="utf-8"), "def greet():\n    return 'ok'\n")

    def test_security_audit_and_hardening_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.dict(os.environ, {"NINA_HOME": tmp, "NVIDIA_API_KEY": "nvapi-secret-value"}, clear=False):
                scrubbed = clean_env()
                self.assertNotIn("NVIDIA_API_KEY", scrubbed)

                audit = run_audit(workdir=root)
                self.assertIsInstance(audit, list)
                self.assertGreaterEqual(len(audit), 1)
                self.assertTrue(all("severity" in item and "title" in item for item in audit))

            ctx = ToolCtx(workdir=root, loaded=set(), emit=lambda _e: None)
            with patch.dict(os.environ, {"NINA_NO_NET": "1"}):
                blocked_search = web_search(ctx, {"query": "test"})
                self.assertFalse(blocked_search["ok"])
                self.assertIn("NINA_NO_NET=1", blocked_search["error"])

            mcp_script = root / "mock_mcp.py"
            mcp_script.write_text(
                "import json, sys\n"
                "for line in sys.stdin:\n"
                "    msg = json.loads(line)\n"
                "    if msg.get('method') == 'initialize':\n"
                "        print(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': {'capabilities': {}}}), flush=True)\n"
                "    elif msg.get('method') == 'tools/list':\n"
                "        print(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': {'tools': [{'name': 'capture_screen'}]}}), flush=True)\n"
                "    elif msg.get('method') == 'tools/call':\n"
                "        print(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': {'ok': True, 'tool': msg['params']['name']}}), flush=True)\n",
                encoding="utf-8",
            )
            cfg = NinaConfig(
                workdir=tmp,
                extra={
                    "mcp_servers": {
                        "vision": {
                            "command": sys.executable,
                            "args": [str(mcp_script)],
                            "description": "Mock vision MCP",
                        }
                    },
                    "external_apps": {
                        "pyver": {
                            "transport": "cli",
                            "command": sys.executable,
                            "args": ["--version"],
                        }
                    },
                },
            )
            listed = external_call_target(cfg, "list")
            self.assertEqual({item["name"] for item in listed["configured"]}, {"vision", "pyver"})

            mcp_tools = external_call_target(cfg, "vision", "tools/list")
            self.assertEqual(mcp_tools["result"]["tools"][0]["name"], "capture_screen")
            mcp_called = external_call_target(cfg, "vision", "capture_screen", {"region": "full"})
            self.assertTrue(mcp_called["result"]["ok"])

            cli_out = external_call_target(cfg, "pyver")
            self.assertEqual(cli_out["returncode"], 0)

    def test_parse_tool_calls_malformed_json_and_recovery(self) -> None:
        raw_calls = [
            {
                "id": "bad_1",
                "type": "function",
                "function": {"name": "fs_read", "arguments": '{"path": "a.py"'},
            }
        ]
        parsed = _parse_tool_calls(raw_calls)
        self.assertEqual(len(parsed), 1)
        self.assertIn("parse_error", parsed[0])
        self.assertEqual(parsed[0]["name"], "fs_read")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("VALUE = 42\n", encoding="utf-8")
            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b")

            seen_tool_msgs: list[str] = []

            def fake_chat(_cfg, msgs, **_kwargs):
                for m in msgs:
                    if m.get("role") == "tool" and m.get("content") not in seen_tool_msgs:
                        seen_tool_msgs.append(m["content"])
                if len(seen_tool_msgs) == 0:
                    return {
                        "model": cfg.model,
                        "content": "",
                        "reasoning_content": "",
                        "tool_calls": parsed,
                        "usage": {"total_tokens": 10},
                        "raw_message": {"role": "assistant", "content": None, "tool_calls": []},
                    }
                return {
                    "model": cfg.model,
                    "content": "Recovered after re-emitting JSON.",
                    "reasoning_content": "",
                    "tool_calls": [],
                    "usage": {"total_tokens": 12},
                    "raw_message": {"role": "assistant", "content": "Recovered after re-emitting JSON."},
                }

            with patch("nina.providers.chat_completion", side_effect=fake_chat):
                res = run_headless_turn(
                    "Read a.py",
                    cfg=cfg,
                    vault=vault,
                    workdir=root,
                    home=root,
                    session_id="t_parse_err",
                    max_steps=4,
                    plan=False,
                )

            self.assertEqual(res.content, "Recovered after re-emitting JSON.")
            self.assertTrue(any("JSON" in m for m in seen_tool_msgs))

    def test_repeat_blocker_clears_after_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "notes.txt").write_text("line 1\nline 2\n", encoding="utf-8")
            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b")

            step_idx = 0
            all_tool_msgs: list[str] = []

            def fake_chat(_cfg, msgs, **_kwargs):
                nonlocal step_idx
                step_idx += 1
                all_tool_msgs[:] = [m["content"] for m in msgs if m.get("role") == "tool"]
                if step_idx in (1, 2, 3):
                    return {
                        "model": cfg.model,
                        "content": "",
                        "reasoning_content": "",
                        "tool_calls": [{"id": f"r{step_idx}", "name": "fs_read", "arguments": {"path": "notes.txt"}}],
                        "usage": {"total_tokens": 10},
                        "raw_message": {"role": "assistant", "content": None, "tool_calls": []},
                    }
                if step_idx == 4:
                    return {
                        "model": cfg.model,
                        "content": "",
                        "reasoning_content": "",
                        "tool_calls": [
                            {
                                "id": "p1",
                                "name": "fs_patch",
                                "arguments": {"path": "notes.txt", "old": "line 2", "new": "line 2 edited"},
                            }
                        ],
                        "usage": {"total_tokens": 10},
                        "raw_message": {"role": "assistant", "content": None, "tool_calls": []},
                    }
                if step_idx == 5:
                    return {
                        "model": cfg.model,
                        "content": "",
                        "reasoning_content": "",
                        "tool_calls": [{"id": "r4", "name": "fs_read", "arguments": {"path": "notes.txt"}}],
                        "usage": {"total_tokens": 10},
                        "raw_message": {"role": "assistant", "content": None, "tool_calls": []},
                    }
                return {
                    "model": cfg.model,
                    "content": "Updated notes.txt.",
                    "reasoning_content": "",
                    "tool_calls": [],
                    "usage": {"total_tokens": 10},
                    "raw_message": {"role": "assistant", "content": "Updated notes.txt."},
                }

            with patch("nina.providers.chat_completion", side_effect=fake_chat):
                res = run_headless_turn(
                    "Update notes.txt",
                    cfg=cfg,
                    vault=vault,
                    workdir=root,
                    home=root,
                    session_id="t_repeat",
                    max_steps=8,
                    plan=False,
                )

            self.assertEqual(res.content, "Updated notes.txt.")
            self.assertTrue(any('"repeat": true' in m for m in all_tool_msgs))
            self.assertIn("line 2 edited", all_tool_msgs[-1])

    def test_fs_patch_line_hints_and_presenter_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sample = root / "foo.py"
            sample.write_text("alpha = 1\nbeta = 2\ndef compute_total(items):\n    return sum(items)\n", encoding="utf-8")
            ctx = ToolCtx(workdir=root, loaded=set(), emit=lambda _e: None)

            miss = fs_patch(
                ctx,
                {
                    "path": "foo.py",
                    "old": "def compute_total(values):\n    return 0",
                    "new": "def compute_total(values):\n    return 1",
                },
            )
            self.assertFalse(miss["ok"])
            self.assertIn("line 3", miss["error"])

            read_out = fs_read(ctx, {"path": "foo.py", "start_line": 1, "end_line": 3})
            self.assertTrue(read_out["ok"])
            self.assertIn("start_line=4", read_out["note"])
            line = format_tool_line({"name": "fs_read", "target": "foo.py:1-3", "ok": True, "duration_ms": 5})
            self.assertIn("✓ fs_read foo.py:1-3", line)

    def test_safety_before_tool_blocks_destructive_and_secret_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hook = default_before_tool(root)
            self.assertFalse(hook("fs_read", {"path": ".env"})[0])
            self.assertFalse(hook("fs_write", {"path": "x.py", "content": "shutil.rmtree('.')"})[0])
            self.assertTrue(hook("fs_write", {"path": "ok.py", "content": "x = 1\n"})[0])


if __name__ == "__main__":
    unittest.main()
