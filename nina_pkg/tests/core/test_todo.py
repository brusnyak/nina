"""Tests for nina.core.todo."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core import todo  # noqa: E402


class TestTodoValidate(unittest.TestCase):
    def test_valid_items_pass(self) -> None:
        todo.validate([
            {"content": "Write parser", "status": "pending"},
            {"content": "Fix parser", "status": "in_progress"},
            {"content": "Add tests", "status": "completed"},
        ])

    def test_empty_list_valid(self) -> None:
        todo.validate([])

    def test_bad_status_raises(self) -> None:
        with self.assertRaises(ValueError):
            todo.validate([{"content": "x", "status": "done"}])

    def test_empty_content_raises(self) -> None:
        with self.assertRaises(ValueError):
            todo.validate([{"content": "", "status": "pending"}])

    def test_whitespace_content_raises(self) -> None:
        with self.assertRaises(ValueError):
            todo.validate([{"content": "   ", "status": "pending"}])

    def test_two_in_progress_raises(self) -> None:
        with self.assertRaises(ValueError):
            todo.validate([
                {"content": "a", "status": "in_progress"},
                {"content": "b", "status": "in_progress"},
            ])


class TestTodoSummarize(unittest.TestCase):
    def test_empty(self) -> None:
        self.assertEqual(todo.summarize([]), "Todos cleared")

    def test_all_completed(self) -> None:
        self.assertEqual(
            todo.summarize([
                {"content": "a", "status": "completed"},
                {"content": "b", "status": "completed"},
            ]),
            "2/2 completed",
        )

    def test_partial_in_progress(self) -> None:
        self.assertEqual(
            todo.summarize([
                {"content": "Fix parser", "status": "in_progress"},
                {"content": "Write parser", "status": "completed"},
                {"content": "Add tests", "status": "pending"},
            ]),
            '1/3 completed, in progress: "Fix parser"',
        )

    def test_no_in_progress(self) -> None:
        self.assertEqual(
            todo.summarize([
                {"content": "a", "status": "pending"},
                {"content": "b", "status": "completed"},
            ]),
            "1/2 completed",
        )


class TestTodoRender(unittest.TestCase):
    def test_empty(self) -> None:
        self.assertEqual(todo.render([]), "")

    def test_checklist(self) -> None:
        out = todo.render([
            {"content": "Fix parser", "status": "completed"},
            {"content": "Add tests", "status": "pending"},
        ])
        self.assertEqual(
            out,
            "- [x] Fix parser\n- [ ] Add tests",
        )


if __name__ == "__main__":
    unittest.main()
