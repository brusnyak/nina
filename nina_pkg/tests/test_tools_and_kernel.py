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
            import shutil

            ok_pip_list = tool_run_command(ctx, "pip list")
            if shutil.which("pip"):
                self.assertEqual(ok_pip_list["returncode"], 0)
            else:
                self.assertIn("error", ok_pip_list)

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

    def test_security_audit_and_hardening_guards(self) -> None:
        import os
        from nina.skills.security_audit import run_audit
        from nina.tools import _sanitized_subprocess_env, tool_external_call, tool_fs_write

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.dict(os.environ, {"NINA_HOME": tmp, "NVIDIA_API_KEY": "nvapi-secret-value"}, clear=False):
                scrubbed = _sanitized_subprocess_env()
                self.assertNotIn("NVIDIA_API_KEY", scrubbed)

                audit = run_audit(workdir=root)
                self.assertIsInstance(audit, list)
                self.assertGreaterEqual(len(audit), 1)
                self.assertTrue(all("severity" in item and "title" in item for item in audit))

            ctx = ToolContext(workdir=root, cfg=NinaConfig(), vault=NinaVault(root / "v.db"))
            bad_py = tool_fs_write(ctx, "bad.py", "def broken(:\n")
            self.assertFalse(bad_py.get("syntax_ok"))
            self.assertIn("syntax_error", bad_py)
            good_py = tool_fs_write(ctx, "good.py", "x = 1\n")
            self.assertTrue(good_py.get("syntax_ok"))

            with patch.dict(os.environ, {"NINA_NO_NET": "1"}):
                blocked_search = execute_tool("web_search", {"query": "test"}, ctx)
                self.assertIn("NINA_NO_NET=1", blocked_search["output"]["error"])
                blocked_gh = execute_tool("github_inspect", {"repo": "owner/repo"}, ctx)
                self.assertIn("NINA_NO_NET=1", blocked_gh["output"]["error"])

            # external_call: list, cli, and real stdio JSON-RPC MCP mock script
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
                }
            )
            ext_ctx = ToolContext(workdir=root, cfg=cfg, vault=ctx.vault)
            listed = tool_external_call(ext_ctx, "list")
            self.assertEqual({item["name"] for item in listed["configured"]}, {"vision", "pyver"})

            mcp_tools = tool_external_call(ext_ctx, "vision", "tools/list")
            self.assertEqual(mcp_tools["result"]["tools"][0]["name"], "capture_screen")
            mcp_called = tool_external_call(ext_ctx, "vision", "capture_screen", {"region": "full"})
            self.assertTrue(mcp_called["result"]["ok"])

            cli_out = tool_external_call(ext_ctx, "pyver")
            self.assertEqual(cli_out["returncode"], 0)

    def test_kernel_injects_matched_skill_and_retries_synthesis(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b", max_steps=4)
            kernel = NinaKernel(cfg, vault=vault, workdir=root, session_id="t_skill")

            from nina.voc import VocDecision

            # Prompt matching security_audit skill
            voc = VocDecision(
                tier="HIGH",
                thinking_level="high",
                provider="nim",
                model=cfg.model,
                voc_score=0.72,
                ambiguity=0.3,
                mutation_risk=0.2,
                skill_match_score=0.9,
                matched_skill_name="security_audit",
                rationale="Matched security audit skill",
            )
            prompt_text = kernel._build_system_prompt(voc, "Run security audit on nina", "cli")
            self.assertIn("MATCHED PROCEDURAL SKILL (security_audit", prompt_text)

            seen_tools_args: list[object] = []

            def fake_chat(_cfg, _msgs, **kwargs):
                seen_tools_args.append(kwargs.get("tools"))
                if len(seen_tools_args) == 1:
                    return {
                        "model": cfg.model,
                        "content": "",
                        "reasoning_content": "",
                        "tool_calls": [
                            {
                                "id": "c1",
                                "type": "function",
                                "name": "fs_glob",
                                "arguments": {"pattern": ".py"},
                                "function": {"name": "fs_glob", "arguments": "{}"},
                            }
                        ],
                        "usage": {"total_tokens": 30},
                        "raw_message": {"role": "assistant", "content": None, "tool_calls": []},
                    }
                if len(seen_tools_args) == 2:
                    # Empty response triggers tools=None synthesis retry
                    return {
                        "model": cfg.model,
                        "content": "",
                        "reasoning_content": "thinking",
                        "tool_calls": [],
                        "usage": {"total_tokens": 20},
                        "raw_message": {"role": "assistant", "content": ""},
                    }
                return {
                    "model": cfg.model,
                    "content": "Found 0 Python files in the sandbox.",
                    "reasoning_content": "",
                    "tool_calls": [],
                    "usage": {"total_tokens": 25},
                    "raw_message": {"role": "assistant", "content": "Found 0 Python files in the sandbox."},
                }

            with patch("nina.kernel.chat_completion", side_effect=fake_chat):
                res = kernel.run_turn("List Python files")

            self.assertEqual(res.content, "Found 0 Python files in the sandbox.")
            self.assertIsNone(seen_tools_args[-1])

    def test_kernel_max_steps_exhaustion_and_org_ticket_failure_isolation(self) -> None:
        from nina.org import run_elastic_org_plan

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "nina_pkg" / "nina"
            pkg.mkdir(parents=True)
            target = pkg / "m.py"
            target.write_text("X = 1\n", encoding="utf-8")

            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b", max_steps=2)
            kernel = NinaKernel(cfg, vault=vault, workdir=root, session_id="t_max")

            # Model keeps emitting tool calls on every step until max_steps is exhausted,
            # leaving a broken unverified mutation -> must auto-gate, roll back, and synthesize!
            def always_calls(_cfg, _msgs, **kwargs):
                if kwargs.get("tools") is None:
                    return {
                        "model": cfg.model,
                        "content": "Broken edit rolled back cleanly.",
                        "reasoning_content": "",
                        "tool_calls": [],
                        "usage": {"total_tokens": 15},
                        "raw_message": {"role": "assistant", "content": "Broken edit rolled back cleanly."},
                    }
                return {
                    "model": cfg.model,
                    "content": "",
                    "reasoning_content": "",
                    "tool_calls": [
                        {
                            "id": "call_x",
                            "type": "function",
                            "name": "fs_write",
                            "arguments": {"path": "nina_pkg/nina/m.py", "content": "def bad(:\n"},
                            "function": {"name": "fs_write", "arguments": "{}"},
                        }
                    ],
                    "usage": {"total_tokens": 20},
                    "raw_message": {"role": "assistant", "content": None, "tool_calls": []},
                }

            with patch("nina.kernel.chat_completion", side_effect=always_calls):
                res = kernel.run_turn("Edit m.py")

            self.assertTrue(len(res.rolled_back) >= 1)
            self.assertEqual(target.read_text(encoding="utf-8"), "X = 1\n")
            self.assertNotEqual(res.content, "Completed.")
            self.assertIn("rolled back", res.content)

            # Org ticket transient failure marks ticket 'failed' instead of crashing run
            ctx = ToolContext(workdir=root, cfg=cfg, vault=vault)
            with patch("nina.org.chat_completion", side_effect=RuntimeError("API 503")):
                run = run_elastic_org_plan(
                    "Audit workspace",
                    [{"role_name": "Researcher", "title": "Check docs", "brief": "Read files"}],
                    ctx,
                )
            self.assertEqual(run["status"], "completed")
            self.assertEqual(run["tickets"][0]["status"], "failed")
            self.assertIn("API 503", run["tickets"][0]["output_brief"])

    def test_skill_load_progressive_disclosure_and_stop_hook_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = NinaVault(root / "vault.db")
            ctx = ToolContext(workdir=root, cfg=NinaConfig(), vault=vault)

            listed = execute_tool("skill_load", {"name": "list"}, ctx)["output"]
            self.assertIn("security_audit", listed["skills"])
            self.assertIn("ai-session-audit", listed["skills"])

            loaded = execute_tool("skill_load", {"name": "ai_session_audit"}, ctx)["output"]
            self.assertEqual(loaded["name"], "ai-session-audit")
            self.assertIn("review_session_log.py", loaded["scripts"])
            self.assertTrue(len(loaded["content"]) > 40)

            hook_script = root / "stop_hook.py"
            state_file = root / "hook_runs.txt"
            hook_script.write_text(
                "import pathlib, sys\n"
                f"p = pathlib.Path({str(state_file)!r})\n"
                "count = int(p.read_text()) if p.exists() else 0\n"
                "count += 1\n"
                "p.write_text(str(count))\n"
                "if count == 1:\n"
                "    sys.stderr.write('Missing verification summary')\n"
                "    sys.exit(2)\n"
                "sys.exit(0)\n",
                encoding="utf-8",
            )
            cfg = NinaConfig(
                provider="nim",
                model="nvidia/nemotron-3.5-lightning-30b-a3b",
                max_steps=4,
                extra={"hooks": {"stop": [f"{sys.executable} {hook_script}"]}},
            )
            kernel = NinaKernel(cfg, vault=vault, workdir=root, session_id="t_stop_hook")
            seen_msgs: list[list[dict]] = []

            def fake_chat(_cfg, msgs, **_kwargs):
                seen_msgs.append(list(msgs))
                if len(seen_msgs) == 1:
                    return {
                        "provider": "nim",
                        "model": cfg.model,
                        "content": "Initial draft.",
                        "reasoning_content": "",
                        "tool_calls": [],
                        "usage": {"total_tokens": 10},
                        "raw_message": {"role": "assistant", "content": "Initial draft."},
                    }
                return {
                    "provider": "nim",
                    "model": cfg.model,
                    "content": "Verified final answer.",
                    "reasoning_content": "",
                    "tool_calls": [],
                    "usage": {"total_tokens": 10},
                    "raw_message": {"role": "assistant", "content": "Verified final answer."},
                }

            with patch("nina.kernel.chat_completion", side_effect=fake_chat):
                res = kernel.run_turn("Check work")

            self.assertEqual(len(seen_msgs), 2)
            self.assertIn("Stop hook blocked completion", seen_msgs[1][-1]["content"])
            self.assertEqual(res.content, "Verified final answer.")


if __name__ == "__main__":
    unittest.main()
