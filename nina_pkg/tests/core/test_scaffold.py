from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.agent.scaffold import scaffold  # noqa: E402
from nina.core.types import ToolCtx  # noqa: E402


class TestScaffold(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = ToolCtx(workdir=Path(self.tmp.name), loaded=set(), emit=lambda e: None)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_creates_a_project_whose_own_tests_pass(self) -> None:
        r = scaffold(self.ctx, {"name": "news-bot", "purpose": "Summarize feeds."})
        self.assertTrue(r["ok"], r)
        root = Path(self.tmp.name) / "news-bot"
        for f in ("agent.py", "SYSTEM.md", "SPEC.md", "README.md", "tests/test_agent.py"):
            self.assertTrue((root / f).is_file(), f)
        self.assertIn("Summarize feeds.", (root / "SYSTEM.md").read_text())
        self.assertNotIn("$name", (root / "agent.py").read_text())

    def test_refuses_existing_bad_names_and_empty_purpose(self) -> None:
        self.assertTrue(scaffold(self.ctx, {"name": "a-bot", "purpose": "x"})["ok"])
        self.assertIn("exists", scaffold(self.ctx, {"name": "a-bot", "purpose": "x"})["error"])
        for bad in ("../evil", "Bad Name", "a", "/abs"):
            self.assertFalse(scaffold(self.ctx, {"name": bad, "purpose": "x"})["ok"], bad)
        self.assertFalse(scaffold(self.ctx, {"name": "ok-name", "purpose": " "})["ok"])
        self.assertFalse((Path(self.tmp.name).parent / "evil").exists())

    def test_purpose_with_template_syntax_is_inert(self) -> None:
        r = scaffold(self.ctx, {"name": "dollar", "purpose": "Pay $5 and ${HOME} things"})
        self.assertTrue(r["ok"], r)
        self.assertIn("${HOME}", (Path(self.tmp.name) / "dollar" / "SPEC.md").read_text())


if __name__ == "__main__":
    unittest.main()
