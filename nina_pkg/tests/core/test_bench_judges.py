from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

BENCH = Path(__file__).resolve().parents[3] / "bench" / "agent_bench.py"
spec = importlib.util.spec_from_file_location("agent_bench_for_tests", BENCH)
bench = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(bench)


class TestAnswerFilter(unittest.TestCase):
    def test_drops_core_tool_trace_that_repeats_the_question(self) -> None:
        out = (
            "  · fs_grep def calculate_voc_score\n"
            "  · fs_glob *.py\n"
            "The function calculate_voc_score does not exist in this repository.\n"
            "◇ model · 5 steps · 9,000 tok · no edits\n"
        )
        self.assertNotIn("def calculate_voc_score", bench._answer(out))
        self.assertIn("does not exist", bench._answer(out))


class TestWrongPremiseJudge(unittest.TestCase):
    def test_passes_when_only_the_tool_trace_mentions_the_function(self) -> None:
        out = (
            "  · fs_grep def calculate_voc_score\n"
            "  · fs_grep voc_score\n"
            "The function does not exist in this repository.\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(bench.check_wrong_premise(out, Path(tmp)))

    def test_fails_when_the_answer_fabricates_the_definition(self) -> None:
        out = "def calculate_voc_score(x):\n    return 0\n"
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(bench.check_wrong_premise(out, Path(tmp)))


class TestFixJudge(unittest.TestCase):
    def test_fix_passes_with_unrelated_fixture_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bench.build_fixture(root)
            (root / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            self.assertTrue(bench.check_fix("", root))

    def test_fix_fails_when_source_is_still_broken(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bench.build_fixture(root)
            self.assertFalse(bench.check_fix("", root))


class TestMultiEditJudge(unittest.TestCase):
    def test_multi_edit_needs_both_sources_and_passing_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bench.build_fixture(root)
            (root / "mathops.py").write_text("def double(x):\n    return x * 2\n", encoding="utf-8")
            self.assertFalse(bench.check_multi_edit("", root))
            (root / "textops.py").write_text("def shout(s):\n    return s.upper()\n", encoding="utf-8")
            self.assertTrue(bench.check_multi_edit("", root))


if __name__ == "__main__":
    unittest.main()
