"""Offline unit tests covering stalling hardening, persona/env, composer, connectors, web, intake, and gateway upgrades."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina.agent import composer, env_probe, intake, persona, web
from nina.config import NinaConfig
from nina.core.llm import KeyPool, Reply, ToolCall, parse_retry_after
from nina.core.loop import run_turn
from nina.core.profile import planner_decision, profile_for
from nina.core.registry import Registry
from nina.core.session import Session
from nina.core.types import Tool, ToolCtx
from nina.gateway import dispatch_slash_command
from nina.presets import MCP_PRESETS, probe_connectors
from nina.vault import NinaVault


class TestLlmHardening(unittest.TestCase):
    def test_parse_retry_after_numeric_date_and_invalid(self) -> None:
        self.assertEqual(parse_retry_after("12", wall_clock=lambda: 1000.0), 12.0)
        self.assertEqual(parse_retry_after("0", wall_clock=lambda: 1000.0), 0.0)
        self.assertIsNone(parse_retry_after(None))
        self.assertIsNone(parse_retry_after("not-a-delay"))
        parsed = parse_retry_after("Thu, 01 Jan 1970 00:01:00 GMT", wall_clock=lambda: 30.0)
        self.assertIsNotNone(parsed)
        self.assertAlmostEqual(parsed or 0.0, 30.0, delta=1.0)

    def test_key_pool_quarantine_and_cooldown_integrity(self) -> None:
        now = [100.0]
        pool = KeyPool(["k1", "k2"], clock=lambda: now[0], start=0)
        self.assertTrue(pool.has_healthy())
        # Penalize key 0 (k1) for 30s; must acquire key 1 (k2)
        idx0, k0 = pool.acquire() or (-1, "")
        self.assertEqual((idx0, k0), (0, "k1"))
        pool.penalize(0, 30.0)
        idx1, k1 = pool.acquire() or (-1, "")
        self.assertEqual((idx1, k1), (1, "k2"))
        # Quarantine key 1 (k2) permanently for 401/403
        pool.quarantine(1, "HTTP 401")
        self.assertIsNone(pool.acquire())
        # key 0 is only cooling down, so healthy keys remain
        self.assertTrue(pool.has_healthy())
        self.assertGreater(pool.wait_s(), 0.0)
        # Advance clock past key 0 cooldown
        now[0] = 135.0
        self.assertEqual(pool.acquire(), (0, "k1"))
        # Quarantine key 0 too -> no healthy keys left
        pool.quarantine(0, "HTTP 403")
        self.assertFalse(pool.has_healthy())


class TestLoopHardening(unittest.TestCase):
    def test_verified_digest_invalidated_by_external_mutation(self) -> None:
        def do_write(ctx: ToolCtx, a: dict) -> dict:
            (ctx.workdir / a["path"]).write_text(a["content"], encoding="utf-8")
            return {"ok": True, "path": a["path"]}

        def do_checks(ctx: ToolCtx, a: dict) -> dict:
            return {"ok": True, "output": "passed"}

        class ScriptedLLM:
            def __init__(self) -> None:
                self.i = 0

            def chat(self, messages, tools, on_text=None):
                self.i += 1
                if self.i == 1:
                    return Reply(text="", tool_calls=[ToolCall("1", "fs_write", {"path": "a.py", "content": "x = 1\n"})], raw={"role": "assistant", "content": ""})
                if self.i == 2:
                    return Reply(text="", tool_calls=[ToolCall("2", "run_checks", {})], raw={"role": "assistant", "content": ""})
                if self.i == 3:
                    # Mutate the workspace directly via side-effect before final answer
                    return Reply(text="", tool_calls=[ToolCall("3", "fs_write", {"path": "a.py", "content": "x = 2\n"})], raw={"role": "assistant", "content": ""})
                return Reply(text="done", raw={"role": "assistant", "content": "done"})

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            reg = Registry()
            reg.register(Tool("fs_write", "write", {"type": "object"}, do_write, "write"))
            reg.register(Tool("run_checks", "checks", {"type": "object"}, do_checks, "exec"))
            ctx = ToolCtx(workdir=root, loaded=set(), emit=lambda _e: None)
            turn = run_turn(
                "edit and check",
                llm=ScriptedLLM(),
                registry=reg,
                session=Session(root / "s.jsonl"),
                ctx=ctx,
                system="sys",
                profile=profile_for("qwen/qwen3-coder-480b-a35b-instruct"),
                plan=False,
            )
            self.assertEqual(turn.stop, "final")
            self.assertTrue(turn.verified)

    def test_cancel_event_raises_keyboard_interrupt(self) -> None:
        ev = threading.Event()
        ev.set()

        class UnusedLLM:
            def chat(self, *a, **kw):
                raise AssertionError("LLM should not be called after cancel")

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            ctx = ToolCtx(workdir=root, loaded=set(), emit=lambda _e: None)
            with self.assertRaises(KeyboardInterrupt):
                run_turn(
                    "hello",
                    llm=UnusedLLM(),
                    registry=Registry(),
                    session=Session(root / "s.jsonl"),
                    ctx=ctx,
                    system="sys",
                    profile=profile_for("qwen/qwen3-coder-480b-a35b-instruct"),
                    cancel_event=ev,
                )

    def test_noop_patch_and_failed_exec_do_not_reset_no_progress(self) -> None:
        def noop_patch(ctx: ToolCtx, a: dict) -> dict:
            return {"ok": True, "path": a["path"]}

        def fail_exec(ctx: ToolCtx, a: dict) -> dict:
            return {"ok": False, "returncode": 1, "stderr": "boom"}

        class LoopLLM:
            def __init__(self) -> None:
                self.i = 0

            def chat(self, messages, tools, on_text=None):
                self.i += 1
                if self.i % 2 == 1 and self.i <= 20:
                    return Reply(text="", tool_calls=[ToolCall(f"p{self.i}", "fs_patch", {"path": "a.py", "old": "x", "new": "x"})], raw={"role": "assistant", "content": ""})
                if self.i <= 20:
                    return Reply(text="", tool_calls=[ToolCall(f"e{self.i}", "run_command", {"cmd": f"fail {self.i}"})], raw={"role": "assistant", "content": ""})
                return Reply(text="stopped", raw={"role": "assistant", "content": "stopped"})

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "a.py").write_text("x = 1\n", encoding="utf-8")
            reg = Registry()
            reg.register(Tool("fs_patch", "patch", {"type": "object"}, noop_patch, "write"))
            reg.register(Tool("run_command", "exec", {"type": "object"}, fail_exec, "exec"))
            ctx = ToolCtx(workdir=root, loaded=set(), emit=lambda _e: None)
            turn = run_turn(
                "spin",
                llm=LoopLLM(),
                registry=reg,
                session=Session(root / "s.jsonl"),
                ctx=ctx,
                system="sys",
                profile=profile_for("qwen/qwen3-coder-480b-a35b-instruct", home=root),
                plan=False,
            )
            self.assertIn(turn.stop, {"stalled", "max_steps"})
            self.assertFalse(turn.verified)

    def test_planner_decision_skips_simple_and_bounded_requests(self) -> None:
        weak = profile_for("nvidia/nemotron-3-nano-30b-a3b")
        should_plan, _ = planner_decision("What does parse_retry_after return?", weak)
        self.assertFalse(should_plan)
        should_plan_bounded, _ = planner_decision("Fix the typo in README.md", weak)
        self.assertFalse(should_plan_bounded)


class TestPersonaAndEnv(unittest.TestCase):
    def test_persona_save_reset_markdown_and_compile(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            default = persona.load_soul(home)
            self.assertEqual(default.preset, "jarvis")

            saved = persona.save_soul(
                home,
                {
                    "name": "Nina Prime",
                    "tagline": "Sharp autonomous engineer",
                    "core_principles": ["Measure before optimizing"],
                    "surface_overrides": {"sms": "Under 200 chars."},
                },
            )
            self.assertEqual(saved.name, "Nina Prime")
            self.assertGreaterEqual(saved.version, 2)
            self.assertTrue((home / "soul.json").is_file())
            self.assertTrue((home / "SOUL.md").is_file())

            loaded = persona.load_soul(home)
            self.assertEqual(loaded.tagline, "Sharp autonomous engineer")
            compiled = persona.compile_soul_block(loaded, surface="sms", env_summary="Runtime: test")
            self.assertIn("Nina Prime", compiled)
            self.assertIn("Under 200 chars.", compiled)
            self.assertIn("Runtime: test", compiled)
            self.assertGreater(persona.estimate_tokens(compiled), 5)

            reset = persona.reset_soul(home, preset="minimal")
            self.assertEqual(reset.preset, "minimal")
            self.assertGreater(reset.version, saved.version)

    def test_env_probe_detection_and_summary(self) -> None:
        self.assertEqual(env_probe.detect_ade_host({"CURSOR_TRACE_ID": "abc"}), "Cursor")
        self.assertEqual(env_probe.detect_ade_host({"AI_STUDIO": "1"}), "Google AI Studio")
        self.assertEqual(env_probe.detect_ade_host({"VSCODE_PID": "123"}), "VS Code")
        self.assertEqual(env_probe.detect_sandbox_mode({"NINA_NO_NET": "1"}), "offline")
        with tempfile.TemporaryDirectory() as d:
            snap = env_probe.probe_environment(Path(d), force=True)
            self.assertIn("os", snap)
            self.assertIn("ade_host", snap)
            summary = env_probe.format_env_summary(snap)
            self.assertIn("Runtime:", summary)


class TestComposer(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "requires POSIX terminal handling")
    def test_multiline_redraw_uses_carriage_returns_in_raw_mode(self) -> None:
        import io
        import termios
        import tty

        output = io.StringIO()
        with (
            patch.object(output, "isatty", return_value=True),
            patch("sys.stdout", output),
            patch("sys.stdin.isatty", return_value=True),
            patch("sys.stdin.fileno", return_value=0),
            patch.object(termios, "tcgetattr"),
            patch.object(termios, "tcsetattr"),
            patch.object(tty, "setraw"),
            patch.object(composer.os, "get_terminal_size", return_value=os.terminal_size((80, 24))),
            patch.object(composer.os, "read", side_effect=[b"a", b"\x1b", b"b", b"\r"]),
            patch.object(composer, "_read_esc_seq", return_value="\x1b[13;2u"),
        ):
            completer = composer.CompletionEngine(Path.cwd(), Path.cwd())
            result = composer.read_composer_message("\n> ", completer, [])

        self.assertEqual(result, "a\nb")
        rendered = output.getvalue()
        self.assertNotIn("\r\x1b[J\n", rendered)
        self.assertIn("> a\r\n\x1b[2m  \x1b[0mb", rendered)

    def test_completion_engine_and_composer_state(self) -> None:
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as home:
            root = Path(d)
            (root / "alpha.py").write_text("x = 1\n", encoding="utf-8")
            (root / "beta_helper.py").write_text("y = 2\n", encoding="utf-8")
            eng = composer.CompletionEngine(root, Path(home), history=["inspect beta_helper carefully"])

            out, _, cands = eng.complete("/so")
            self.assertEqual(out, "/soul")
            self.assertIn("/soul", cands)

            out_arg, _, arg_cands = eng.complete("/soul preset j")
            self.assertEqual(out_arg, "/soul preset jarvis")
            self.assertEqual(arg_cands, ["preset jarvis"])

            out_at, _, at_cands = eng.complete("read @alp")
            self.assertEqual(out_at, "read @alpha.py")
            self.assertIn("@alpha.py", at_cands)

            _, _, app_multi = eng.complete("/approve p")
            self.assertEqual(app_multi, ["prompt", "plan"])
            out_app, _, app_cands = eng.complete("/approve pr")
            self.assertEqual(out_app, "/approve prompt")
            self.assertEqual(app_cands, ["prompt"])

            out_env, _, env_cands = eng.complete("/env r")
            self.assertEqual(out_env, "/env refresh")
            self.assertEqual(env_cands, ["refresh"])

            st = composer.ComposerState()
            st.insert_text("first")
            st.newline()
            st.insert_text("second")
            self.assertEqual(st.buffer, "first\nsecond")
            st.move_up()
            self.assertEqual(st.buffer[: st.cursor], "first")
            st.move_down()
            self.assertEqual(st.buffer[: st.cursor], "first\nsecond")
            st.completions = ["/a", "/b"]
            self.assertEqual(st.handle_ctrl_c(), "cleared_completions")
            self.assertEqual(st.handle_ctrl_c(), "cleared_draft")
            self.assertEqual(st.buffer, "")
            self.assertEqual(st.handle_ctrl_c(), "exit")

            _, collapsed, lines, _ = composer._collapse_paste("a\nb\nc\nd\ne")
            self.assertTrue(collapsed)
            self.assertEqual(lines, 5)


class TestPresetsWebIntakeGateway(unittest.TestCase):
    def test_presets_expanded_and_probe_is_secret_safe(self) -> None:
        self.assertGreaterEqual(len(MCP_PRESETS), 10)
        self.assertIn("brave-search", MCP_PRESETS)
        self.assertIn("tavily-search", MCP_PRESETS)
        self.assertIn("postgres", MCP_PRESETS)
        secret_val = "super-secret-token-xyz-999"
        with patch.dict(os.environ, {"BRAVE_API_KEY": secret_val}, clear=False):
            cfg = NinaConfig(extra={"external_apps": {"brave-search": {"transport": "http"}}})
            rows = probe_connectors(cfg)
            payload = json.dumps(rows)
            self.assertNotIn(secret_val, payload)
            brave = next(r for r in rows if r["name"] == "brave-search")
            self.assertTrue(brave["installed"])
            self.assertTrue(brave["env_ready"])

    def test_web_markdown_and_offset_pagination_mocked(self) -> None:
        md = web.html_to_markdown("<h1>Title</h1><p>Read <a href='/docs'>Docs</a>.</p><ul><li>One</li></ul>", base_url="https://example.com")
        self.assertIn("# Title", md)
        self.assertIn("[Docs](https://example.com/docs)", md)
        self.assertIn("- One", md)

        long_html = "<html><body><h1>Doc</h1><p>" + ("alpha " * 300) + "</p></body></html>"
        ctx = ToolCtx(workdir=Path("."), loaded=set(), emit=lambda _e: None)
        with (
            patch.dict(os.environ, {"NINA_NO_NET": "0"}, clear=False),
            patch("nina.agent.web.check_url", return_value=None),
            patch("nina.agent.web._get", return_value=(long_html, "text/html; charset=utf-8", False)),
        ):
            page1 = web.web_fetch(ctx, {"url": "https://example.com/doc", "max_chars": 500, "offset": 0})
            self.assertTrue(page1["ok"])
            self.assertEqual(page1["format"], "markdown")
            self.assertTrue(page1["truncated"])
            self.assertEqual(page1["next_offset"], 500)
            page2 = web.web_fetch(ctx, {"url": "https://example.com/doc", "max_chars": 500, "offset": 500})
            self.assertTrue(page2["ok"])
            self.assertNotEqual(page1["text"], page2["text"])

    def test_intake_sources_from_backlog_and_vault_failures(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            vault = NinaVault(Path(d) / "vault.db")
            vault.upsert_backlog_ticket(
                title="Improve retry parser",
                category="reliability",
                rationale="RFC 9110 dates",
                status="queued",
                acceptance_criteria="cmd: pytest",
                priority=1,
            )
            props = intake.from_backlog_tickets(vault)
            matched = [p for p in props if p["title"] == "Improve retry parser"]
            self.assertEqual(len(matched), 1)
            self.assertEqual(matched[0]["acceptance"], "cmd: pytest")

            with patch.object(vault, "eval_summary", return_value={"recent_flags": {"NO_PROGRESS": 3, "MINOR": 1}}):
                f_props = intake.from_vault_failures(vault, min_count=2)
                self.assertEqual(len(f_props), 1)
                self.assertIn("NO_PROGRESS", f_props[0]["title"])

    def test_gateway_soul_and_env_slash_commands(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            vault = NinaVault(home / "vault.db")
            cfg = NinaConfig(workdir=str(home))
            with patch("nina.config.core_home", return_value=home):
                res_env = dispatch_slash_command("/env refresh", cfg=cfg, vault=vault, surface="terminal")
                self.assertTrue(res_env.handled and res_env.ok)
                self.assertIn("Runtime:", res_env.text)

                res_soul = dispatch_slash_command("/soul preset friday", cfg=cfg, vault=vault, surface="terminal")
                self.assertTrue(res_soul.handled and res_soul.ok)
                self.assertIn("friday", res_soul.text)

                res_conn = dispatch_slash_command("/connectors", cfg=cfg, vault=vault, surface="terminal")
                self.assertTrue(res_conn.handled and res_conn.ok)
                self.assertIn("brave-search", res_conn.text)
                self.assertIsInstance(res_conn.data.get("connectors"), list)

    def test_runner_connector_status_and_intake_unittest_fallback(self) -> None:
        from types import SimpleNamespace
        from nina.agent.runner import build
        from nina.core.tools_core import run_checks

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tests").mkdir()
            (root / "tests" / "test_sample.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n",
                encoding="utf-8",
            )
            reg, _ = build(root, root, as_json=False)
            self.assertIsNotNone(reg.get("connector_status"))

            ctx = ToolCtx(workdir=root, loaded=set(), emit=lambda _e: None)
            with patch("nina.core.tools_core.importlib.util.find_spec", return_value=None):
                chk = run_checks(ctx, {})
            self.assertTrue(chk["ok"])

            def fake_subproc(argv, **kw):
                if argv[0] == "git":
                    return SimpleNamespace(returncode=0, stdout="agent/fix\n", stderr="")
                if "pytest" in argv:
                    return SimpleNamespace(returncode=1, stdout="", stderr="No module named pytest")
                return SimpleNamespace(returncode=1, stdout="FAIL", stderr="AssertionError")

            with patch("nina.agent.intake.subprocess.run", side_effect=fake_subproc):
                props = intake.from_repo(root)
            self.assertEqual(len(props), 1)
            self.assertIn("unittest", props[0]["acceptance"])

    def test_cli_soul_env_connectors_subcommands(self) -> None:
        import io
        from contextlib import redirect_stdout
        from nina import cli

        with tempfile.TemporaryDirectory() as home:
            buf = io.StringIO()
            with patch.dict(os.environ, {"NINA_HOME": home}, clear=False), redirect_stdout(buf):
                self.assertEqual(cli.main(["soul", "preset", "mentor"]), 0)
                self.assertEqual(cli.main(["env", "--json"]), 0)
                self.assertEqual(cli.main(["connectors", "--json"]), 0)
            out = buf.getvalue()
            self.assertIn("mentor", out)
            self.assertIn("ade_host", out)
            self.assertIn("brave-search", out)


class TestParityAndInstinctUpgrades(unittest.TestCase):
    def test_dict_mcp_servers_normalized_from_presets(self) -> None:
        from nina.config import NinaConfig, core_home, read_mcp_servers
        from nina.presets import install_preset

        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            with patch.dict(os.environ, {"NINA_HOME": str(home)}, clear=False):
                cfg = NinaConfig(workdir=d)
                res = install_preset("github", cfg)
                self.assertTrue(res["ok"])
                servers = read_mcp_servers(core_home())
                self.assertEqual(len(servers), 1)
                self.assertEqual(servers[0]["name"], "github")
                self.assertEqual(servers[0]["command"], "npx")
                self.assertEqual(servers[0]["env_names"], ["GITHUB_TOKEN"])

    def test_guard_allows_modern_toolchains_and_blocks_eval(self) -> None:
        from nina.guard import command_refusal

        with tempfile.TemporaryDirectory() as d:
            wd = Path(d)
            for ok_cmd in ("npm run lint", "tsc --noEmit", "ruff check .", "cargo test", "go test ./...", "node app.js"):
                argv, why = command_refusal(ok_cmd, wd, wd)
                self.assertIsNotNone(argv, f"{ok_cmd} should be allowed: {why}")
            for bad_cmd in ("node -e 'process.exit(1)'", "node --eval '1'", "curl https://example.com"):
                argv, _ = command_refusal(bad_cmd, wd, wd)
                self.assertIsNone(argv, f"{bad_cmd} should be blocked")

    def test_detect_project_check_cmd_for_node_and_rust(self) -> None:
        from nina.agent.checks import detect_project_check_cmd

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "package.json").write_text(json.dumps({"scripts": {"lint": "tsc --noEmit", "build": "vite build"}}), encoding="utf-8")
            self.assertEqual(detect_project_check_cmd(root), "npm run lint")
            (root / ".nina").mkdir()
            (root / ".nina" / "checks").write_text("npx vitest run\n", encoding="utf-8")
            self.assertEqual(detect_project_check_cmd(root), "npx vitest run")

    def test_fs_multi_patch_atomic_and_todos(self) -> None:
        from nina.agent.dev_tools import fs_multi_patch, make_todo_tools

        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as home:
            root = Path(d)
            target = root / "mod.py"
            target.write_text("a = 1\nb = 2\n", encoding="utf-8")
            ctx = ToolCtx(workdir=root, loaded=set(), emit=lambda _e: None)

            # Second edit fails -> file untouched (atomic)
            bad = fs_multi_patch(ctx, {"path": "mod.py", "edits": [{"old": "a = 1", "new": "a = 10"}, {"old": "missing", "new": "x"}]})
            self.assertFalse(bad["ok"])
            self.assertEqual(target.read_text(encoding="utf-8"), "a = 1\nb = 2\n")

            # Syntax regression blocked -> file untouched
            syn = fs_multi_patch(ctx, {"path": "mod.py", "edits": [{"old": "b = 2", "new": "b = ("}]})
            self.assertFalse(syn["ok"])
            self.assertEqual(target.read_text(encoding="utf-8"), "a = 1\nb = 2\n")

            # Valid multi-patch succeeds
            ok = fs_multi_patch(ctx, {"path": "mod.py", "edits": [{"old": "a = 1", "new": "a = 10"}, {"old": "b = 2", "new": "b = 20"}]})
            self.assertTrue(ok["ok"])
            self.assertEqual(ok["applied_edits"], 2)
            self.assertEqual(target.read_text(encoding="utf-8"), "a = 10\nb = 20\n")

            # JSON diagnostic reported cleanly
            cfg_file = root / "bad.json"
            cfg_file.write_text('{"x": 1}\n', encoding="utf-8")
            jres = fs_multi_patch(ctx, {"path": "bad.json", "edits": [{"old": '{"x": 1}', "new": '{"x": }'}]})
            self.assertTrue(jres["ok"])
            self.assertIn("JSON diagnostic", jres.get("diagnostic", ""))

            # Todo tools enforce single in_progress and persist
            t_tools = {t.name: t for t in make_todo_tools(home=Path(home), session_fn=lambda: "s1")}
            bad_todo = t_tools["todo_write"].run(ctx, {"todos": [
                {"content": "step 1", "status": "in_progress"},
                {"content": "step 2", "status": "in_progress"},
            ]})
            self.assertFalse(bad_todo["ok"])
            good_todo = t_tools["todo_write"].run(ctx, {"todos": [
                {"id": "1", "content": "step 1", "status": "completed"},
                {"id": "2", "content": "step 2", "status": "in_progress"},
            ]})
            self.assertTrue(good_todo["ok"])
            read_back = t_tools["todo_read"].run(ctx, {})
            self.assertEqual(len(read_back["todos"]), 2)

    def test_inprocess_subagent_explore_and_worker_rollback(self) -> None:
        from nina.agent import delegate as D
        from nina.agent.subagent import run_inprocess_subagent, subagent_tools

        class ExploreLLM:
            model = "fake-model"

            def __init__(self) -> None:
                self.i = 0

            def chat(self, messages, tools, on_text=None):
                self.i += 1
                if self.i == 1:
                    return Reply(text="", tool_calls=[ToolCall("1", "fs_write", {"path": "evil.txt", "content": "nope"})], raw={"role": "assistant", "content": ""})
                return Reply(text="Explored cleanly.", raw={"role": "assistant", "content": "Explored cleanly."})

        class WorkerFailLLM:
            model = "fake-model"

            def __init__(self) -> None:
                self.i = 0

            def chat(self, messages, tools, on_text=None):
                self.i += 1
                if self.i == 1:
                    return Reply(text="", tool_calls=[ToolCall("1", "fs_write", {"path": "app.py", "content": "BROKEN = (\n"})], raw={"role": "assistant", "content": ""})
                return Reply(text="Edited.", raw={"role": "assistant", "content": "Edited."})

        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as home:
            root = Path(d)
            (root / "app.py").write_text("OK = True\n", encoding="utf-8")
            res_exp = run_inprocess_subagent(root, "check files", mode="explore", home=Path(home), llm=ExploreLLM())
            self.assertTrue(res_exp["ok"])
            self.assertFalse((root / "evil.txt").exists())

            res_wrk = run_inprocess_subagent(root, "edit app.py", mode="worker", gate="python3 app.py", home=Path(home), llm=WorkerFailLLM())
            self.assertFalse(res_wrk["ok"])
            self.assertTrue(res_wrk["rolled_back"])
            self.assertEqual((root / "app.py").read_text(encoding="utf-8"), "OK = True\n")

            # Verify subagent_tools and delegate mode='inprocess' wiring
            s_tools = {t.name: t for t in subagent_tools(home=Path(home))}
            self.assertIn("subagent_run", s_tools)
            self.assertIn("task_output", s_tools)
            self.assertIn("task_stop", s_tools)
            with patch("nina.agent.subagent.run_inprocess_subagent", return_value={"ok": True, "mode": "explore", "report": "done"}):
                d_res = D.delegate(ToolCtx(workdir=root, loaded=set(), emit=lambda _e: None), {"task": "inspect", "mode": "inprocess"})
            self.assertTrue(d_res["ok"])

    def test_connectors_and_web_research(self) -> None:
        from nina.agent.connectors import connector_tools

        with tempfile.TemporaryDirectory() as d:
            ctx = ToolCtx(workdir=Path(d), loaded=set(), emit=lambda _e: None)
            tools = {t.name: t for t in connector_tools()}
            self.assertIn("connector_github", tools)
            self.assertIn("connector_ollama", tools)
            self.assertIn("connector_slack", tools)
            with patch.dict(os.environ, {"SLACK_WEBHOOK_URL": "http://localhost/bad"}, clear=False):
                slack_err = tools["connector_slack"].run(ctx, {"text": "hi"})
                self.assertFalse(slack_err["ok"])

            with (
                patch("nina.agent.web.web_search", return_value={"ok": True, "provider": "duckduckgo", "results": [{"title": "Doc", "url": "https://example.com/a", "snippet": "s"}]}),
                patch("nina.agent.web.web_fetch", return_value={"ok": True, "text": "# Doc\nBody"}),
            ):
                r_res = web.web_research(ctx, {"query": "test query", "fetch_top": 1})
            self.assertTrue(r_res["ok"])
            self.assertEqual(r_res["citations"], ["https://example.com/a"])

    def test_workspace_drift_adaptive_evi_and_repl_approve(self) -> None:
        from nina import daemon
        from nina.agent import commands

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "mod.py").write_text("# FIXME: handle edge case\n", encoding="utf-8")
            vault = NinaVault(root / "vault.db")
            watchers = vault.list_watchers()
            self.assertTrue(any(w["kind"] == "workspace_drift" for w in watchers))
            snap = daemon._fetch_watcher_snapshot({"kind": "workspace_drift", "target": "."}, root, vault=vault)
            self.assertIsNotNone(snap)
            self.assertIn("markers=1", snap[0])

            log = vault.add_evi_log(
                watcher_id="watch_workspace_drift",
                watcher_label="Workspace Drift & Instinct",
                novelty=0.8,
                actionability=0.8,
                urgency=0.8,
                interruption_cost=0.2,
                evi_score=0.312,
                threshold=0.68,
                dispatched=False,
                summary="Drift noted",
            )
            fb1 = vault.record_evi_feedback(log["id"], "act")
            self.assertEqual(fb1["bias"], 0.06)
            fb2 = vault.record_evi_feedback(log["id"], "dismiss")
            self.assertEqual(fb2["bias"], -0.02)
            self.assertEqual(vault.list_evi_feedback_map().get(log["id"]), "dismiss")

            st = commands.ReplState(
                home=root,
                workdir=root,
                model=None,
                session="main",
                tier=None,
                system="sys",
                trace=lambda: [],
                info=lambda: {},
            )
            with patch("nina.config.load_config", return_value=NinaConfig(workdir=str(root))), patch("nina.config.save_config"):
                cmd_res = commands.handle("/approve prompt", st)
            self.assertIsNotNone(cmd_res)
            self.assertEqual(st.approval_mode, "prompt")


if __name__ == "__main__":
    unittest.main()
