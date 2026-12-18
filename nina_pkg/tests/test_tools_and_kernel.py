from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina.config import NinaConfig
from nina.legacy.kernel import NinaKernel
from nina.legacy.tools import (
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

            with patch("nina.legacy.kernel.chat_completion", side_effect=responses):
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
        from nina.legacy.tools import _sanitized_subprocess_env, tool_external_call, tool_fs_write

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

            from nina.legacy.voc import VocDecision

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

            with patch("nina.legacy.kernel.chat_completion", side_effect=fake_chat):
                res = kernel.run_turn("List Python files")

            self.assertEqual(res.content, "Found 0 Python files in the sandbox.")
            self.assertIsNone(seen_tools_args[-1])

    def test_kernel_max_steps_exhaustion_and_org_ticket_failure_isolation(self) -> None:
        from nina.legacy.org import run_elastic_org_plan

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

            with patch("nina.legacy.kernel.chat_completion", side_effect=always_calls):
                res = kernel.run_turn("Edit m.py")

            self.assertTrue(len(res.rolled_back) >= 1)
            self.assertEqual(target.read_text(encoding="utf-8"), "X = 1\n")
            self.assertNotEqual(res.content, "Completed.")
            self.assertIn("rolled back", res.content)

            # Org ticket transient failure marks ticket 'failed' instead of crashing run
            ctx = ToolContext(workdir=root, cfg=cfg, vault=vault)
            with patch("nina.legacy.org.chat_completion", side_effect=RuntimeError("API 503")):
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

            with patch("nina.legacy.kernel.chat_completion", side_effect=fake_chat):
                res = kernel.run_turn("Check work")

            self.assertEqual(len(seen_msgs), 2)
            self.assertIn("Stop hook blocked completion", seen_msgs[1][-1]["content"])
            self.assertEqual(res.content, "Verified final answer.")

    def test_parse_tool_calls_malformed_json_and_kernel_recovery(self) -> None:
        from nina.legacy.providers import _parse_tool_calls

        raw_calls = [
            {
                "id": "bad_1",
                "type": "function",
                "function": {"name": "fs_read", "arguments": '{"path": "a.py"'},  # truncated JSON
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
            cfg = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b", max_steps=4)
            kernel = NinaKernel(cfg, vault=vault, workdir=root, session_id="t_parse_err")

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

            with patch("nina.legacy.kernel.chat_completion", side_effect=fake_chat):
                res = kernel.run_turn("Read a.py")

            self.assertEqual(res.content, "Recovered after re-emitting JSON.")
            self.assertTrue(any("valid JSON arguments" in m for m in seen_tool_msgs))

    def test_kernel_deduplicates_reads_and_resets_after_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "notes.txt").write_text("line 1\nline 2\n", encoding="utf-8")
            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b", max_steps=6)
            kernel = NinaKernel(cfg, vault=vault, workdir=root, session_id="t_dedup")

            step_idx = 0
            all_tool_msgs: list[str] = []

            def fake_chat(_cfg, msgs, **_kwargs):
                nonlocal step_idx
                step_idx += 1
                all_tool_msgs[:] = [m["content"] for m in msgs if m.get("role") == "tool"]
                if step_idx == 1:
                    return {
                        "model": cfg.model,
                        "content": "",
                        "reasoning_content": "",
                        "tool_calls": [
                            {"id": "r1", "type": "function", "name": "fs_read", "arguments": {"path": "notes.txt"}}
                        ],
                        "usage": {"total_tokens": 10},
                        "raw_message": {"role": "assistant", "content": None, "tool_calls": []},
                    }
                if step_idx == 2:
                    # Identical read should be deduplicated
                    return {
                        "model": cfg.model,
                        "content": "",
                        "reasoning_content": "",
                        "tool_calls": [
                            {"id": "r2", "type": "function", "name": "fs_read", "arguments": {"path": "notes.txt"}}
                        ],
                        "usage": {"total_tokens": 10},
                        "raw_message": {"role": "assistant", "content": None, "tool_calls": []},
                    }
                if step_idx == 3:
                    # Mutation clears seen_reads
                    return {
                        "model": cfg.model,
                        "content": "",
                        "reasoning_content": "",
                        "tool_calls": [
                            {
                                "id": "p1",
                                "type": "function",
                                "name": "fs_patch",
                                "arguments": {"path": "notes.txt", "old_text": "line 2", "new_text": "line 2 edited"},
                            }
                        ],
                        "usage": {"total_tokens": 10},
                        "raw_message": {"role": "assistant", "content": None, "tool_calls": []},
                    }
                if step_idx == 4:
                    # Same read after mutation must execute fresh (not deduplicated)
                    return {
                        "model": cfg.model,
                        "content": "",
                        "reasoning_content": "",
                        "tool_calls": [
                            {"id": "r3", "type": "function", "name": "fs_read", "arguments": {"path": "notes.txt"}}
                        ],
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

            with patch("nina.legacy.kernel.chat_completion", side_effect=fake_chat):
                res = kernel.run_turn("Update notes.txt")

            self.assertEqual(res.content, "Updated notes.txt.")
            # r1 executed, r2 deduplicated, p1 executed, r3 executed -> 3 executed traces in tool_trace (plus auto-gate)
            fs_read_traces = [t for t in res.tools if t["name"] == "fs_read"]
            self.assertEqual(len(fs_read_traces), 2)
            self.assertTrue(any('"deduplicated": true' in m for m in all_tool_msgs))
            self.assertIn("line 2 edited", all_tool_msgs[-1])

    def test_kernel_cancel_event_rolls_back_unverified_edits(self) -> None:
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "app.py"
            target.write_text("X = 1\n", encoding="utf-8")
            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b", max_steps=5)
            kernel = NinaKernel(cfg, vault=vault, workdir=root, session_id="t_cancel_ev")
            cancel_ev = threading.Event()

            def fake_chat(_cfg, _msgs, **_kwargs):
                if not cancel_ev.is_set():
                    cancel_ev.set()
                    return {
                        "model": cfg.model,
                        "content": "",
                        "reasoning_content": "",
                        "tool_calls": [
                            {
                                "id": "w1",
                                "type": "function",
                                "name": "fs_write",
                                "arguments": {"path": "app.py", "content": "X = 2\n"},
                            }
                        ],
                        "usage": {"total_tokens": 10},
                        "raw_message": {"role": "assistant", "content": None, "tool_calls": []},
                    }
                return {
                    "model": cfg.model,
                    "content": "Should not reach",
                    "reasoning_content": "",
                    "tool_calls": [],
                    "usage": {"total_tokens": 10},
                    "raw_message": {"role": "assistant", "content": "Should not reach"},
                }

            with patch("nina.legacy.kernel.chat_completion", side_effect=fake_chat):
                with self.assertRaises(KeyboardInterrupt):
                    kernel.run_turn("Edit app.py", cancel_event=cancel_ev)

            self.assertEqual(target.read_text(encoding="utf-8"), "X = 1\n")

    def test_fs_patch_line_hints_and_presenter_target(self) -> None:
        from nina.presenter import format_tool_line
        from nina.legacy.tools import tool_fs_patch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sample = root / "foo.py"
            sample.write_text("alpha = 1\nbeta = 2\ndef compute_total(items):\n    return sum(items)\n", encoding="utf-8")
            ctx = ToolContext(workdir=root, cfg=NinaConfig(), vault=NinaVault(root / "v.db"))

            miss = tool_fs_patch(ctx, "foo.py", "def compute_total(values):\n    return 0", "def compute_total(values):\n    return 1")
            self.assertIn("error", miss)
            self.assertIn("line(s)", miss["error"])
            self.assertIn("3", miss["error"])

            read_exec = execute_tool("fs_read", {"path": "foo.py", "start_line": 1, "end_line": 3}, ctx)
            self.assertEqual(read_exec["trace"]["target"], "foo.py:1-3")
            self.assertTrue(read_exec["output"]["truncated"])
            line = format_tool_line(read_exec["trace"])
            self.assertIn("✓ fs_read foo.py:1-3", line)

    def test_kernel_compacts_on_context_limit_and_breaks_repeated_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "app.py"
            target.write_text("alpha = 1\n", encoding="utf-8")
            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b", max_steps=6)
            kernel = NinaKernel(cfg, vault=vault, workdir=root, session_id="t_loop_compact")

            calls_seen: list[int] = []
            tool_contents: list[str] = []

            def fake_chat(_cfg, msgs, **_kwargs):
                calls_seen.append(len(msgs))
                tool_contents[:] = [m["content"] for m in msgs if m.get("role") == "tool"]
                idx = len(calls_seen)
                if idx in {1, 2}:
                    return {
                        "model": cfg.model,
                        "content": "",
                        "reasoning_content": "",
                        "tool_calls": [
                            {
                                "id": f"p_{idx}",
                                "type": "function",
                                "name": "fs_patch",
                                "arguments": {"path": "app.py", "old_text": "missing_snippet", "new_text": "beta"},
                            }
                        ],
                        "usage": {"total_tokens": 10},
                        "raw_message": {"role": "assistant", "content": None, "tool_calls": []},
                    }
                if idx == 3:
                    raise RuntimeError("HTTP 400: maximum context length exceeded")
                return {
                    "model": cfg.model,
                    "content": "Recovered cleanly after compaction and loop hint.",
                    "reasoning_content": "",
                    "tool_calls": [],
                    "usage": {"total_tokens": 10},
                    "raw_message": {"role": "assistant", "content": "Recovered cleanly after compaction and loop hint."},
                }

            with patch("nina.legacy.kernel.chat_completion", side_effect=fake_chat):
                res = kernel.run_turn("Update app.py")

            self.assertEqual(len(calls_seen), 4)
            self.assertTrue(any("loop_breaker" in tc for tc in tool_contents))
            self.assertEqual(res.content, "Recovered cleanly after compaction and loop hint.")


if __name__ == "__main__":
    unittest.main()
