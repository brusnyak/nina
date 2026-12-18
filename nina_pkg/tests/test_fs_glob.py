from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina.config import NinaConfig
from nina.legacy.tools import ToolContext, tool_fs_glob
from nina.vault import NinaVault

LAYOUT = ["a.py", "pkg/b.py", "pkg/sub/c.py", "pkg/c.pyc", "tests/t.py", "README.md", "pyproject.toml"]


class TestFsGlob(unittest.TestCase):
    def _glob(self, pattern: str | None) -> dict:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as vtmp:
            root = Path(tmp)
            for rel in LAYOUT:
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text("x\n", encoding="utf-8")
            ctx = ToolContext(workdir=root, cfg=NinaConfig(), vault=NinaVault(Path(vtmp) / "v.db"), surface="test", org_runner=None)
            return tool_fs_glob(ctx, pattern)

    def test_star_extension_matches_only_real_extension_at_any_depth(self) -> None:
        res = self._glob("*.py")
        self.assertEqual(res["files"], ["a.py", "pkg/b.py", "pkg/sub/c.py", "tests/t.py"])
        self.assertEqual(res["total"], 4)

    def test_directory_pattern_is_scoped(self) -> None:
        self.assertEqual(self._glob("pkg/*.py")["files"], ["pkg/b.py"])
        self.assertEqual(self._glob("pkg/**/*.py")["files"], ["pkg/b.py", "pkg/sub/c.py"])

    def test_plain_word_still_substring_match(self) -> None:
        self.assertEqual(self._glob("readme")["files"], ["README.md"])

    def test_no_pattern_lists_everything(self) -> None:
        self.assertEqual(self._glob(None)["total"], len(LAYOUT))


if __name__ == "__main__":
    unittest.main()
