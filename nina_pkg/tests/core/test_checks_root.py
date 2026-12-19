from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from nina.core.loop import _check_args  # noqa: E402
from nina.core.tools_core import project_root, run_checks  # noqa: E402
from nina.core.types import ToolCtx  # noqa: E402


class TestChecksRoot(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        proj = self.root / "self" / "pkg"
        (proj / "tests").mkdir(parents=True)
        (proj / "pyproject.toml").write_text("[tool.pytest.ini_options]\ntestpaths=['tests']\n")
        (proj / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n")
        (proj / "mod.py").write_text("X = 1\n")
        (self.root / "self" / "other").mkdir()
        (self.root / "self" / "other" / "test_bad.py").write_text("def test_bad():\n    assert False\n")  # parent-folder noise
        self.ctx = ToolCtx(workdir=self.root, loaded=set(), emit=lambda e: None)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_project_root_finds_nearest_marker_directory(self) -> None:
        self.assertEqual(project_root(self.root, "self/pkg/mod.py"), "self/pkg")
        self.assertEqual(project_root(self.root, str(self.root / "self/pkg/tests/test_ok.py")), "self/pkg")
        self.assertEqual(project_root(self.root, "loose.py"), ".")
        self.assertEqual(project_root(self.root, "/etc/hosts"), ".")

    def test_check_args_only_for_nested_projects(self) -> None:
        self.assertEqual(_check_args(self.ctx, ["self/pkg/mod.py"]), {"path": "self/pkg"})
        self.assertEqual(_check_args(self.ctx, ["notes.md"]), {})
        self.assertEqual(_check_args(self.ctx, []), {})

    @unittest.skipIf(importlib.util.find_spec("pytest") is None, "pytest not installed")
    def test_run_checks_in_the_nested_project_ignores_parent_noise(self) -> None:
        good = run_checks(self.ctx, {"path": "self/pkg"})
        self.assertTrue(good["ok"], good)
        bad = run_checks(self.ctx, {})  # from the parent: collects the unrelated failing test
        self.assertFalse(bad["ok"])

    def test_bad_paths_are_refused(self) -> None:
        self.assertFalse(run_checks(self.ctx, {"path": "../x"})["ok"])
        self.assertFalse(run_checks(self.ctx, {"path": "self/pkg/mod.py"})["ok"])


if __name__ == "__main__":
    unittest.main()
