from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina.config import NinaConfig
from nina.legacy.tools import ToolContext, tool_fs_read
from nina.vault import NinaVault


class TestFsReadCap(unittest.TestCase):
    def _read(self, **kw) -> dict:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as vtmp:
            root = Path(tmp)
            (root / "big.txt").write_text("\n".join(f"line {i}" for i in range(1, 1001)), encoding="utf-8")
            ctx = ToolContext(workdir=root, cfg=NinaConfig(), vault=NinaVault(Path(vtmp) / "v.db"), surface="test", org_runner=None)
            return tool_fs_read(ctx, "big.txt", **kw)

    def test_explicit_huge_range_is_capped_and_says_how_to_continue(self) -> None:
        res = self._read(start_line=1, end_line=1000)
        self.assertEqual(res["end_line"], 300)
        self.assertTrue(res["truncated"])
        self.assertIn("start_line=301", res["note"])

    def test_small_range_unchanged(self) -> None:
        res = self._read(start_line=10, end_line=20)
        self.assertEqual((res["start_line"], res["end_line"]), (10, 20))
        self.assertNotIn("note", res)


if __name__ == "__main__":
    unittest.main()
