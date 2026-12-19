from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.agent.mdrender import render_md  # noqa: E402
from nina.core.tools_core import self_status_tool  # noqa: E402
from nina.core.types import ToolCtx  # noqa: E402
from nina.core import models  # noqa: E402


class TestSelfStatus(unittest.TestCase):
    def test_reports_model_tier_and_key_names_never_values(self) -> None:
        info = {"model": "m/x", "tier": "weak", "keys": 3, "key_names": ["NIM_1", "NIM_2", "NIM_3"], "workdir": "/w", "version": "0.4.1"}
        t = self_status_tool(lambda: info)
        r = t.run(ToolCtx(Path("/w"), set(), lambda e: None), {})
        self.assertTrue(r["ok"])
        self.assertEqual(r["model"], "m/x")
        self.assertEqual(r["key_names"], ["NIM_1", "NIM_2", "NIM_3"])
        self.assertEqual(t.risk, "read")

    def test_reports_capabilities_text(self) -> None:
        t = self_status_tool(lambda: {"model": "m", "capabilities": "edit files in workdir", "key_names": []})
        r = t.run(ToolCtx(Path("/w"), set(), lambda e: None), {})
        self.assertIn("edit files", r["capabilities"])

    def test_default_model_is_120b(self) -> None:
        self.assertIn("120b", models.DEFAULT_MODEL)


class TestMarkdown(unittest.TestCase):
    def test_plain_when_color_off(self) -> None:
        self.assertEqual(render_md("**a** `b`", color=False), "a b")

    def test_bold_header_bullet_code(self) -> None:
        out = render_md("# Title\n- **x** and `y`\n```\ncode\n```", color=True)
        self.assertNotIn("**", out)
        self.assertNotIn("```", out)
        self.assertNotIn("# ", out)
        self.assertIn("• ", out)
        self.assertIn("\033[1m", out)
        self.assertIn("code", out)

    def test_table_has_no_pipes_separator_row(self) -> None:
        out = render_md("| a | b |\n|---|---|\n| 1 | 2 |", color=False)
        self.assertNotIn("---", out)
        self.assertIn("a", out)
        self.assertIn("1", out)

    def test_unclosed_fence_does_not_crash(self) -> None:
        self.assertIn("x", render_md("```\nx", color=True))


if __name__ == "__main__":
    unittest.main()


class TestGrepPaths(unittest.TestCase):
    def _ctx(self, d: str):
        (Path(d) / "pkg").mkdir()
        (Path(d) / "pkg" / "a.py").write_text("version = 1\n")
        return ToolCtx(Path(d), set(), lambda e: None)

    def test_absolute_prefix_inside_workdir_works(self) -> None:
        import tempfile
        from nina.core.tools_core import fs_grep
        with tempfile.TemporaryDirectory() as d:
            c = self._ctx(d)
            r = fs_grep(c, {"query": "version", "path_prefix": str(Path(d).resolve() / "pkg" / "a.py")})
            self.assertEqual(len(r["matches"]), 1)

    def test_prefix_matching_no_file_says_so(self) -> None:
        import tempfile
        from nina.core.tools_core import fs_grep
        with tempfile.TemporaryDirectory() as d:
            r = fs_grep(self._ctx(d), {"query": "version", "path_prefix": "nope/"})
            self.assertFalse(r["ok"])
            self.assertIn("path_prefix", r["error"])
