from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core import models
from nina.core.__main__ import main
from nina.core.models import DEFAULT_MODEL, TASK_CLASSES, choose_model, classify_task, load_catalog, record


class TestModels(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_classify_task(self) -> None:
        self.assertEqual(classify_task("test_calc.py fails. Fix the bug in the source file."), "fix")
        self.assertEqual(classify_task("How many .py files are in this project?"), "explain")
        self.assertEqual(classify_task("Show me the code of the function calculate_voc_score and explain it."), "explain")
        self.assertEqual(classify_task("Rename add to plus in calc.py and update the caller."), "edit")
        self.assertEqual(classify_task("Write a plan for refactoring the CLI."), "plan")
        self.assertEqual(classify_task("Remember this for later: the release codeword is tangerine-42."), "chat")
        self.assertEqual(classify_task(""), "chat")

    def test_catalog_has_seeded_models_and_default(self) -> None:
        cat = load_catalog(self.home)
        self.assertEqual(cat["default"], DEFAULT_MODEL)
        self.assertIn(DEFAULT_MODEL, cat["models"])
        self.assertTrue(cat["models"][DEFAULT_MODEL]["tools"])
        self.assertGreaterEqual(len(cat["models"]), 10)
        self.assertEqual(set(TASK_CLASSES), {"chat", "explain", "edit", "fix", "plan"})

    def test_corrupt_catalog_falls_back_not_crash(self) -> None:
        p = self.home / "models.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{not json", encoding="utf-8")
        cat = load_catalog(self.home)
        self.assertEqual(cat["default"], DEFAULT_MODEL)
        self.assertEqual(choose_model(prompt="hi", home=self.home, requested="auto"), DEFAULT_MODEL)

    def test_explicit_model_wins_and_auto_routes(self) -> None:
        self.assertEqual(choose_model(prompt="fix it", home=self.home, requested="some/model"), "some/model")
        self.assertEqual(choose_model(prompt="fix it", home=self.home, requested="auto"), DEFAULT_MODEL)
        self.assertEqual(choose_model(prompt="fix it", home=self.home, requested=None), DEFAULT_MODEL)

    def test_record_persists_and_routes_to_best_measured(self) -> None:
        record(self.home, "nvidia/nemotron-3.5-lightning-30b-a3b", "fix", False, tokens=100, secs=5)
        record(self.home, "nvidia/nemotron-3.5-super-vl-120b-a12b", "fix", True, tokens=200, secs=4)
        self.assertEqual(choose_model(prompt="fix the failing test", home=self.home, requested="auto"),
                         "nvidia/nemotron-3.5-super-vl-120b-a12b")
        # a class with no measured model uses the overall best measured model
        self.assertEqual(choose_model(prompt="how many files?", home=self.home, requested="auto"),
                         "nvidia/nemotron-3.5-super-vl-120b-a12b")

    def test_class_stats_beat_overall_fallback(self) -> None:
        record(self.home, "a/explain-ok", "explain", True, tokens=100, secs=1)
        record(self.home, "b/fix-ok", "fix", True, tokens=100, secs=1)
        self.assertEqual(choose_model(prompt="how many files?", home=self.home, requested="auto"), "a/explain-ok")
        self.assertEqual(choose_model(prompt="fix the bug", home=self.home, requested="auto"), "b/fix-ok")

    def test_fewer_tokens_breaks_a_pass_rate_tie(self) -> None:
        record(self.home, "expensive", "edit", True, tokens=900, secs=1)
        record(self.home, "cheap", "edit", True, tokens=100, secs=1)
        self.assertEqual(choose_model(prompt="rename add to plus", home=self.home, requested="auto"), "cheap")

    def test_tools_false_models_are_never_routed(self) -> None:
        cat = load_catalog(self.home)
        cat["models"]["no-tools"] = {"id": "no-tools", "tools": False, "stats": {}}
        (self.home / "models.json").write_text(json.dumps(cat), encoding="utf-8")
        record(self.home, "no-tools", "fix", True, tokens=1, secs=1)
        record(self.home, "with-tools", "fix", True, tokens=100, secs=1)
        self.assertEqual(choose_model(prompt="fix the bug", home=self.home, requested="auto"), "with-tools")

    def test_describe_shows_measurements_and_stats_file_is_json(self) -> None:
        record(self.home, "m1", "fix", True, tokens=123, secs=2)
        text = models.describe(self.home)
        self.assertIn("fix 1/1 tok~123", text)
        saved = json.loads((self.home / "models.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["models"]["m1"]["stats"]["fix"]["runs"], 1)

    def test_cli_list_models_does_not_need_a_key(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--list-models", "--home", str(self.home)])
        self.assertEqual(rc, 0)
        self.assertIn(DEFAULT_MODEL, buf.getvalue())


if __name__ == "__main__":
    unittest.main()
