from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core.registry import CORE, Registry
from nina.core.tools_core import core_tools, tool_search_tool
from nina.core.types import Tool, ToolCtx


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.ctx = ToolCtx(workdir=self.root, loaded=set(), emit=lambda e: None)
        self.t = {t.name: t for t in core_tools()}

    def w(self, rel: str, body: str) -> None:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")

    def run_tool(self, name: str, **args):
        return self.t[name].run(self.ctx, args)


class TestCoreTools(Base):
    def test_exactly_the_seven_core_tools_with_risks(self) -> None:
        self.assertEqual(set(self.t), set(CORE))
        self.assertEqual(self.t["fs_read"].risk, "read")
        self.assertEqual(self.t["fs_patch"].risk, "write")
        self.assertEqual(self.t["run_command"].risk, "exec")

    def test_glob_is_scoped_and_real(self) -> None:
        for f in ["a.py", "pkg/b.py", "pkg/c.pyc", "README.md"]:
            self.w(f, "x")
        self.assertEqual(self.run_tool("fs_glob", pattern="*.py")["files"], ["a.py", "pkg/b.py"])
        self.assertEqual(self.run_tool("fs_glob", pattern="pkg/*.py")["total"], 1)
        self.assertEqual(self.run_tool("fs_glob", pattern=f"{self.root}/pkg/*.py")["files"], ["pkg/b.py"])
        outside = self.run_tool("fs_glob", pattern=str(self.root.parent / "nina-voice" / "**"))
        self.assertFalse(outside["ok"])
        self.assertIn("--workdir", outside["error"])

    def test_read_cap_has_continue_note(self) -> None:
        self.w("big.txt", "\n".join(f"l{i}" for i in range(1000)))
        r = self.run_tool("fs_read", path="big.txt", start_line=1, end_line=1000)
        self.assertEqual(r["end_line"], 300)
        self.assertIn("start_line=301", r["note"])

    def test_read_binary_returns_error_not_crash(self) -> None:
        (self.root / "b.bin").write_bytes(b"\x00\x01\xff\xfe" * 100)
        self.assertFalse(self.run_tool("fs_read", path="b.bin")["ok"])

    def test_read_missing_and_outside(self) -> None:
        self.assertFalse(self.run_tool("fs_read", path="nope.py")["ok"])
        self.assertFalse(self.run_tool("fs_read", path="../outside.txt")["ok"])

    def test_absolute_path_inside_workdir_is_accepted_outside_is_denied(self) -> None:
        self.w("a.py", "x = 1\n")
        inside = self.run_tool("fs_read", path=str((self.root / "a.py").resolve()))
        self.assertTrue(inside["ok"])
        self.assertFalse(self.run_tool("fs_read", path="/etc/hosts")["ok"])

    def test_patch_unique_ambiguous_missing(self) -> None:
        self.w("a.py", "x = 1\ny = 1\n")
        self.assertTrue(self.run_tool("fs_patch", path="a.py", old="x = 1", new="x = 2")["ok"])
        self.assertEqual((self.root / "a.py").read_text(), "x = 2\ny = 1\n")
        amb = self.run_tool("fs_patch", path="a.py", old="= ", new="=")
        self.assertFalse(amb["ok"])
        self.assertIn("2", amb["error"])
        self.assertFalse(self.run_tool("fs_patch", path="a.py", old="zzz", new="q")["ok"])

    def test_write_creates_dirs_and_refuses_protected_paths(self) -> None:
        self.assertTrue(self.run_tool("fs_write", path="d/e.txt", content="hi")["ok"])
        self.assertEqual((self.root / "d/e.txt").read_text(), "hi")
        self.assertFalse(self.run_tool("fs_write", path=".git/config", content="x")["ok"])

    def test_grep_finds_lines_and_caps(self) -> None:
        self.w("a.py", "\n".join("needle" for _ in range(300)))
        r = self.run_tool("fs_grep", query="needle")
        self.assertEqual(len(r["matches"]), 100)
        self.assertTrue(r["truncated"])
        self.assertEqual(r["matches"][0]["line"], 1)

    def test_run_command_no_shell_allowlist(self) -> None:
        self.assertTrue(self.run_tool("run_command", cmd="python3 --version")["ok"])
        self.assertTrue(self.run_tool("run_command", cmd="python3 -c 'print(1)'")["ok"])
        self.assertTrue(self.run_tool("run_command", cmd="ls | cat")["ok"])
        self.assertFalse(self.run_tool("run_command", cmd="curl http://example.invalid")["ok"])

    def test_run_command_pipe_refusal_says_what_to_do(self) -> None:
        r = self.run_tool("run_command", cmd="python3 --version | head")
        self.assertFalse(r["ok"])
        self.assertIn("python3", r["error"])
        self.assertIn("without the pipe", r["error"])
        self.assertIn("run_checks", r["error"])

    def test_run_command_cd_gets_a_corrective_hint(self) -> None:
        r = self.run_tool("run_command", cmd="cd /tmp")
        self.assertFalse(r["ok"])
        self.assertIn("working directory", r["error"])

    def test_run_command_timeout(self) -> None:
        self.w("slow.py", "import time\ntime.sleep(5)\n")
        r = self.t["run_command"].run(self.ctx, {"cmd": "python3 slow.py", "timeout": 1})
        self.assertFalse(r["ok"])
        self.assertIn("timed out", r["error"])

    def test_shell_habits(self) -> None:
        self.w("x/f", "one\ntwo\nthree\n")
        for cmd, expected in [
            ("cat -A x/f | head -1", "one$"),
            ("sed -n 2,3p x/f", "two\nthree"),
            ("sed s/one/ONE/ x/f | head -1", "ONE"),
            ("cd x && cat f | tail -1", "three"),
            ('python3 -c "from pathlib import Path; print(Path.cwd())"', str(self.root)),
            ("cat x/f | grep two | sort | uniq | wc -l", "1"),
        ]:
            with self.subTest(cmd=cmd):
                result = self.run_tool("run_command", cmd=cmd)
                self.assertTrue(result["ok"], result)
                self.assertIn(expected, result["output"])

    def test_shell_habits_refuse_unsafe_forms(self) -> None:
        self.w("f", "one\n")
        for cmd in ["cd .. && cat f", "cat ../secrets.txt", "cat f | sh",
                    "cat f; ls", "cat `ls`", "cat $(ls)", "cat f > out",
                    "sed -i s/one/two/ f", "sed -n '1w out' f", "sort -o out f",
                    "sed 's/one/two/w out' f", "sed 's/one/two/e' f",
                    "cat /etc/passwd", "cat f | python3 -c 'print(1)'",
                    "cd . && git checkout main"]:
            with self.subTest(cmd=cmd):
                self.assertFalse(self.run_tool("run_command", cmd=cmd)["ok"])
        self.assertEqual((self.root / "f").read_text(), "one\n")
        self.assertFalse((self.root / "out").exists())

    def test_read_command_symlink_escape(self) -> None:
        (self.root / "escape").symlink_to(self.root.parent, target_is_directory=True)
        self.assertFalse(self.run_tool("run_command", cmd="ls escape")["ok"])

    def test_inline_timeout(self) -> None:
        result = self.run_tool("run_command", cmd="python3 -c 'import time; time.sleep(5)'", timeout=1)
        self.assertIn("timed out", result["error"])

    def test_inline_scrubs_keys_and_cd_sets_cwd(self) -> None:
        from unittest.mock import patch
        self.w("x/f", "ok")
        with patch.dict("os.environ", {"NIM_API_KEY": "synthetic-secret"}):
            result = self.run_tool("run_command", cmd='cd x && python3 -c "import os; print(os.getcwd()); print(os.getenv(\'NIM_API_KEY\'))"')
        self.assertTrue(result["ok"], result)
        self.assertIn(str(self.root / "x"), result["output"])
        self.assertNotIn("synthetic-secret", result["output"])

    def test_run_checks_uses_project_file(self) -> None:
        self.w(".nina/checks", "python3 --version")
        self.assertTrue(self.run_tool("run_checks")["ok"])
        self.w(".nina/checks", "python3 missing_script.py")
        self.assertFalse(self.run_tool("run_checks")["ok"])

    def test_tool_search_loads_found_tools(self) -> None:
        reg = Registry()
        reg.register(Tool("vault_query", "Search memory facts.", {"type": "object", "properties": {}}, lambda c, a: {}, tags=("memory",)))
        r = tool_search_tool(reg).run(self.ctx, {"query": "memory"})
        self.assertEqual([x["name"] for x in r["tools"]], ["vault_query"])
        self.assertIn("vault_query", self.ctx.loaded)


if __name__ == "__main__":
    unittest.main()
