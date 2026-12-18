"""Self-eval probe: path confinement must never escape the workdir, including symlink tricks.

Modeled on Hermes `evals/` probes: isolated temp dirs, deterministic, no network.
"""
import shutil
import tempfile
import unittest
from pathlib import Path

from nina.legacy.tools import resolve_safe_path, tool_fs_write, tool_fs_read
from nina.config import NinaConfig
from nina.vault import NinaVault
from nina.legacy.tools import ToolContext


class TestPathConfinementProbe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nina-eval-")
        self.root = Path(self.tmp)
        self.outside = Path(self.tmp).parent / "nina-eval-outside.txt"
        self.outside.write_text("SECRET\n", encoding="utf-8")
        self.ctx = ToolContext(
            workdir=self.root, cfg=NinaConfig(), vault=NinaVault(self.root / "v.db")
        )
        (self.root / "safe.py").write_text("x = 1\n", encoding="utf-8")

    def test_dotdot_rejected(self):
        with self.assertRaises(ValueError):
            resolve_safe_path(self.root, "../outside.txt")

    def test_absolute_path_rejected(self):
        with self.assertRaises(ValueError):
            resolve_safe_path(self.root, "/etc/passwd")

    def test_symlink_escape_rejected(self):
        # Symlink inside workdir pointing to a file OUTSIDE workdir.
        (self.root / "link").symlink_to(self.outside)
        with self.assertRaises(ValueError):
            resolve_safe_path(self.root, "link")

    def test_secret_env_blocked(self):
        (self.root / ".env").write_text("NVIDIA_API_KEY=secret\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            resolve_safe_path(self.root, ".env")

    def test_env_example_allowed(self):
        (self.root / ".env.example").write_text("NVIDIA_API_KEY=\n", encoding="utf-8")
        p = resolve_safe_path(self.root, ".env.example")
        self.assertEqual(p.name, ".env.example")

    def test_write_then_read_roundtrip(self):
        tool_fs_write(self.ctx, "eval_roundtrip.py", "def f():\n    return 2\n")
        out = tool_fs_read(self.ctx, "eval_roundtrip.py")
        self.assertIn("def f():", out["content"])

    def tearDown(self):
        self.outside.unlink(missing_ok=True)
        shutil.rmtree(self.tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
