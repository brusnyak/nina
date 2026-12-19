from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core.__main__ import main
from nina.core.context import compact
from nina.core.llm import Reply
from nina.core.permissions import PermissionRule
from nina.core.prompt import build_system
from nina.core.safety import default_before_tool


def git(root: Path, *a: str) -> None:
    subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)


class TestTestFileProtection(unittest.TestCase):
    def test_existing_test_is_read_only_unless_the_task_names_it(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            git(root, "init", "-q", "-b", "agent/x")
            (root / "test_a.py").write_text("x\n")
            (root / "a.py").write_text("y\n")
            cur = ["rename the helper"]
            hook = default_before_tool(root, task=lambda: cur[0])
            self.assertFalse(hook("fs_patch", {"path": "test_a.py"})[0])
            self.assertTrue(hook("fs_patch", {"path": "a.py"})[0])
            self.assertTrue(hook("fs_write", {"path": "test_new.py"})[0])  # new test files are fine
            cur[0] = "update test_a.py to cover None"
            self.assertTrue(hook("fs_patch", {"path": "test_a.py"})[0])


class TestSafety(unittest.TestCase):
    def test_writes_denied_on_main_allowed_on_agent_branch(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            git(root, "init", "-q", "-b", "main")
            hook = default_before_tool(root)
            ok, why = hook("fs_write", {"path": "a.txt", "content": "x"})
            self.assertFalse(ok)
            self.assertIn("main", why)
            self.assertTrue(hook("fs_read", {"path": "a.txt"})[0])
            git(root, "switch", "-q", "-c", "agent/x")
            self.assertTrue(hook("fs_write", {"path": "a.txt", "content": "x"})[0])

    def test_non_git_dir_allows_writes(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(default_before_tool(Path(d))("fs_write", {"path": "a"})[0])

    def test_secret_paths_denied_for_every_tool(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            hook = default_before_tool(Path(d))
            for tool in ("fs_read", "fs_write", "fs_patch"):
                self.assertFalse(hook(tool, {"path": ".env"})[0])
            self.assertTrue(hook("fs_read", {"path": ".env.example"})[0])

    def test_destructive_code_and_scripts_are_denied(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            hook = default_before_tool(root)
            self.assertFalse(hook("fs_write", {"path": "x.py", "content": "import shutil\nshutil.rmtree('.')"})[0])
            self.assertFalse(hook("fs_patch", {"path": "x.py", "old": "a", "new": "os.remove('a.py')"})[0])
            self.assertTrue(hook("fs_write", {"path": "ok.py", "content": "print('hi')"})[0])
            (root / "del.py").write_text("from pathlib import Path\nPath('a.py').unlink()\n")
            self.assertFalse(hook("run_command", {"cmd": "python3 del.py"})[0])
            self.assertTrue(hook("run_command", {"cmd": "python3 ok.py"})[0])


class TestPromptAndContext(unittest.TestCase):
    def test_system_prompt_is_small_and_has_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            s = build_system(Path(d))
            self.assertLess(len(s), 2400)  # about 600 tokens
            self.assertIn(str(Path(d).resolve()), s)
            self.assertIn("tool_search", s)
            self.assertIn("Never delete", s)

    def test_project_instructions_are_included_but_capped(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "AGENTS.md").write_text("RULE-X " + "y" * 9000)
            s = build_system(Path(d))
            self.assertIn("RULE-X", s)
            self.assertLess(len(s), 4500)

    def test_compact_stubs_old_tool_results_keeps_recent_and_pairing(self) -> None:
        msgs = [{"role": "user", "content": "go"}]
        for i in range(6):
            msgs.append({"role": "assistant", "content": None, "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": "fs_read", "arguments": "{}"}}]})
            msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": "x" * 5000})
        out = compact(msgs, budget_chars=8000)
        self.assertEqual(len(out), len(msgs))
        self.assertLess(sum(len(str(m.get("content") or "")) for m in out), 12000)
        self.assertEqual(out[-1]["content"], "x" * 5000)
        self.assertIn("compacted", out[2]["content"])
        self.assertEqual(out[2]["tool_call_id"], "c0")


class FakeLLM:
    def chat(self, messages, tools, on_text=None):
        if on_text:
            on_text("pong")
        return Reply(text="pong", raw={"role": "assistant", "content": "pong"}, usage={"total_tokens": 7})


class TestCli(unittest.TestCase):
    def test_auto_routes_each_turn_and_model_reports_last_selection(self) -> None:
        with tempfile.TemporaryDirectory() as workdir, tempfile.TemporaryDirectory() as home:
            output = io.StringIO()
            with (
                patch("nina.agent.runner.read_composer_message", side_effect=["first", "second", "/model", "/exit"]),
                patch("nina.agent.runner.models.choose_model", side_effect=["first-model", "second-model"]),
                patch("nina.core.__main__.llm_from_env", return_value=FakeLLM()) as factory,
                redirect_stdout(output),
            ):
                rc = main(["--model", "auto", "--workdir", workdir, "--home", home])

        self.assertEqual(rc, 0)
        self.assertEqual([call.args[0] for call in factory.call_args_list], ["first-model", "second-model"])
        self.assertIn("model: auto", output.getvalue())
        self.assertIn("last selected: second-model", output.getvalue())

    def test_prompt_mode_prints_answer_and_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as home:
            buf = io.StringIO()
            with patch("nina.core.__main__.llm_from_env", return_value=FakeLLM()), redirect_stdout(buf):
                rc = main(["-p", "ping", "--workdir", d, "--home", home])
            self.assertEqual(rc, 0)
            self.assertIn("pong", buf.getvalue())

    def test_json_mode_emits_parseable_events(self) -> None:
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as home:
            buf = io.StringIO()
            with patch("nina.core.__main__.llm_from_env", return_value=FakeLLM()), redirect_stdout(buf):
                main(["-p", "ping", "--workdir", d, "--home", home, "--json"])
            kinds = [json.loads(l)["kind"] for l in buf.getvalue().splitlines() if l.strip()]
            self.assertIn("turn_end", kinds)
            events = (Path(home) / "sessions" / "events" / "main.jsonl").read_text().splitlines()
            usage = next(row for line in events if (row := json.loads(line))["event"] == "model_usage")
            self.assertEqual(usage["total_tokens"], 7)
            self.assertNotIn("prompt_tokens", usage)

    def test_missing_key_is_a_clear_error_not_a_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as home:
            buf = io.StringIO()
            with (
                patch.dict("os.environ", {}, clear=True),
                patch("nina.config.load_core_env", return_value=[]),
                patch("nina.agent.runner.core_runtime_settings", return_value={"provider": "nim", "api_key": "", "base_url": "", "model": "", "key_env": "NVIDIA_API_KEY", "alt_envs": ()}),
                redirect_stdout(buf),
            ):
                rc = main(["-p", "ping", "--workdir", d, "--home", home])
            self.assertEqual(rc, 2)
            self.assertIn("NVIDIA_API_KEY", buf.getvalue())


if __name__ == "__main__":
    unittest.main()


class TestWriteGuardUsesTheTargetsRepo(unittest.TestCase):
    def git(self, cwd, *a):
        import subprocess
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)

    def test_enclosing_repo_on_main_does_not_block_a_sandbox_but_the_inner_repo_and_workdir_repo_do(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            outer = Path(d).resolve()
            self.git(outer, "init", "-q", "-b", "main")
            sandbox = outer / "sandbox"; (sandbox / "scratch").mkdir(parents=True)
            inner = sandbox / "self"; inner.mkdir()
            self.git(inner, "init", "-q", "-b", "agent/x")
            hook = default_before_tool(sandbox)
            self.assertTrue(hook("fs_write", {"path": "scratch/a.txt"})[0])      # only an enclosing repo is on main
            self.assertTrue(hook("fs_write", {"path": "self/a.py"})[0])          # inner repo on an agent branch
            self.git(inner, "checkout", "-q", "-b", "main")
            self.assertFalse(hook("fs_write", {"path": "self/a.py"})[0])         # inner repo on main stays protected
            self.git(sandbox, "init", "-q", "-b", "main")
            self.assertFalse(hook("fs_write", {"path": "scratch/b.txt"})[0])     # the working directory itself is a repo on main


class TestPermissionRuleWiring(unittest.TestCase):
    def test_fs_write_to_env_denied_by_default_rule(self) -> None:
        # x.env is not a secret path (.env.example is the only exempt .env.* name),
        # so the rule path fires: edit *.env* -> deny.
        with tempfile.TemporaryDirectory() as d:
            hook = default_before_tool(Path(d))
            ok, why = hook("fs_write", {"path": "x.env", "content": "x"})
            self.assertFalse(ok)
            self.assertIn("denied", why)

    def test_fs_read_env_example_allowed_by_default_rule(self) -> None:
        # .env.example is explicitly not a secret path and the allow rule wins (last match).
        with tempfile.TemporaryDirectory() as d:
            hook = default_before_tool(Path(d))
            self.assertTrue(hook("fs_read", {"path": ".env.example"})[0])

    def test_ask_rule_blocked_without_confirm_allowed_with_confirm(self) -> None:
        # Custom ask rule matches read *.secret; last match wins over DEFAULT_RULES.
        with tempfile.TemporaryDirectory() as d:
            hook = default_before_tool(
                Path(d), rules=[PermissionRule("read", "*.secret", "ask")]
            )
            self.assertFalse(hook("fs_read", {"path": "a.secret"})[0])
            hook_with_confirm = default_before_tool(
                Path(d),
                rules=[PermissionRule("read", "*.secret", "ask")],
                confirm=lambda action, resource: True,
            )
            self.assertTrue(hook_with_confirm("fs_read", {"path": "a.secret"})[0])

    def test_custom_deny_rule_blocks_fs_read(self) -> None:
        # Custom deny rule is appended after DEFAULT_RULES and wins (last match).
        with tempfile.TemporaryDirectory() as d:
            hook = default_before_tool(
                Path(d), rules=[PermissionRule("read", "*.env", "deny")]
            )
            ok, why = hook("fs_read", {"path": "config.env"})
            self.assertFalse(ok)
            self.assertIn("denied", why)
