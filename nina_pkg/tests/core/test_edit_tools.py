from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core.tools_core import fs_patch, fs_write  # noqa: E402
from nina.core.types import ToolCtx  # noqa: E402


def ctx(d: str) -> ToolCtx:
    return ToolCtx(Path(d), set(), lambda e: None)


class TestEscapedQuotes(unittest.TestCase):
    def test_old_with_backslash_escaped_quotes_still_matches(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.py"
            f.write_text('X = {\n    "a": 1,\n}\n')
            r = fs_patch(ctx(d), {"path": "a.py", "old": '    \\"a\\": 1,', "new": '    \\"a\\": 1,\n    \\"b\\": 2,'})
            self.assertTrue(r["ok"], r)
            self.assertEqual(f.read_text(), 'X = {\n    "a": 1,\n    "b": 2,\n}\n')


class TestNotFoundHint(unittest.TestCase):
    def test_mixed_escaping_still_matches(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.py"
            f.write_text('D = {\n    "t": ("", "x", _t),\n    "e": ("", "y", _e),\n}\n')
            old = '"t": (\\"\\", \\"x\\", _t),\n    "e\\": (\\"\\", \\"y\\", _e),'
            r = fs_patch(ctx(d), {"path": "a.py", "old": old, "new": '"t": ("", "x", _t),'})
            self.assertTrue(r["ok"], r)

    def test_not_found_error_shows_the_closest_real_lines(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.py").write_text("def alpha():\n    return 1\n\ndef beta():\n    return 2\n")
            r = fs_patch(ctx(d), {"path": "a.py", "old": "def betaa():\n    return 22", "new": "x"})
            self.assertFalse(r["ok"])
            self.assertIn("def beta():", r["error"])
            self.assertIn("line 5", r["error"])


class TestSyntaxGuard(unittest.TestCase):
    def test_patch_that_breaks_python_syntax_is_refused_and_file_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.py"
            f.write_text("x = 1\ny = 2\n")
            r = fs_patch(ctx(d), {"path": "a.py", "old": "y = 2", "new": 'y = "'})
            self.assertFalse(r["ok"])
            self.assertIn("SyntaxError", r["error"])
            self.assertEqual(f.read_text(), "x = 1\ny = 2\n")

    def test_already_broken_file_and_non_python_are_not_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "b.py").write_text("x = (\n")
            self.assertTrue(fs_patch(ctx(d), {"path": "b.py", "old": "x = (", "new": "x = (("})["ok"])
            (Path(d) / "c.txt").write_text("a\n")
            self.assertTrue(fs_patch(ctx(d), {"path": "c.txt", "old": "a", "new": '"'})["ok"])


class TestFsWriteGuard(unittest.TestCase):
    def test_overwriting_existing_file_with_far_less_content_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.py"
            f.write_text("x = 1\n" * 100)
            r = fs_write(ctx(d), {"path": "a.py", "content": "x = 1\n"})
            self.assertFalse(r["ok"])
            self.assertIn("fs_patch", r["error"])
            self.assertEqual(f.read_text(), "x = 1\n" * 100)

    def test_new_file_and_similar_size_rewrite_are_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(fs_write(ctx(d), {"path": "n.py", "content": "a\n"})["ok"])
            f = Path(d) / "a.py"
            f.write_text("a\n" * 50)
            self.assertTrue(fs_write(ctx(d), {"path": "a.py", "content": "b\n" * 45})["ok"])

    def test_small_files_can_be_rewritten_freely(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "s.txt").write_text("hello world, this is small")
            self.assertTrue(fs_write(ctx(d), {"path": "s.txt", "content": "x"})["ok"])


class TestFsPatchFuzzy(unittest.TestCase):
    def test_trailing_whitespace_and_crlf_differences_still_match(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.py"
            f.write_text("def f():  \n    return 1\n")
            r = fs_patch(ctx(d), {"path": "a.py", "old": "def f():\n    return 1", "new": "def f():\n    return 2"})
            self.assertTrue(r["ok"], r)
            self.assertIn("return 2", f.read_text())

    def test_smart_quotes_in_old_match_ascii_file(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.py"
            f.write_text('s = "hi"\n')
            r = fs_patch(ctx(d), {"path": "a.py", "old": "s = \u201chi\u201d", "new": 's = "yo"'})
            self.assertTrue(r["ok"], r)
            self.assertEqual(f.read_text(), 's = "yo"\n')

    def test_ambiguous_fuzzy_match_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.py"
            f.write_text("x = 1 \nx = 1\n")
            r = fs_patch(ctx(d), {"path": "a.py", "old": "x = 1", "new": "x = 2"})
            self.assertFalse(r["ok"])
            self.assertEqual(f.read_text(), "x = 1 \nx = 1\n")

    def test_exact_unique_match_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.py"
            f.write_text("a = 1\nb = 2\n")
            self.assertTrue(fs_patch(ctx(d), {"path": "a.py", "old": "b = 2", "new": "b = 3"})["ok"])
            self.assertEqual(f.read_text(), "a = 1\nb = 3\n")


if __name__ == "__main__":
    unittest.main()
