from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core import keys, models  # noqa: E402
from nina.agent.render import format_trace  # noqa: E402
from nina.core.tools_core import _run, self_status_tool  # noqa: E402
from nina.core.types import ToolCtx  # noqa: E402

SECRET = "nvapi-SYNTHETIC-SECRET-123456"


def keyfile(d: str, text: str, mode: int = 0o600) -> Path:
    p = Path(d) / "keys.env"
    p.write_text(text)
    p.chmod(mode)
    return Path(d)


class TestKeyFile(unittest.TestCase):
    def test_file_keys_are_loaded_and_env_wins(self) -> None:
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"NIM_2": "from-env"}, clear=True):
            home = keyfile(d, '# c\nNIM_1=a\nexport NIM_2="from-file"\n\nNIM_3 = \'c\'\nbad line\n')
            keys.load_key_file(home)
            self.assertEqual(os.environ["NIM_1"], "a")
            self.assertEqual(os.environ["NIM_2"], "from-env")
            self.assertEqual(os.environ["NIM_3"], "c")

    def test_world_readable_file_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {}, clear=True):
            warn = keys.load_key_file(keyfile(d, "NIM_1=a\n", 0o644))
            self.assertNotIn("NIM_1", os.environ)
            self.assertIn("0600", warn)

    def test_missing_file_is_fine(self) -> None:
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(keys.load_key_file(Path(d)))

    def test_only_known_key_names_are_imported(self) -> None:
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {}, clear=True):
            keys.load_key_file(keyfile(d, "PATH=/evil\nNIM_1=a\n"))
            self.assertNotIn("PATH", os.environ)


class TestNoLeaks(unittest.TestCase):
    def test_self_status_is_an_allowlist(self) -> None:
        t = self_status_tool(lambda: {"model": "m", "api_key": SECRET, "extra": {"token": SECRET}, "key_names": ["NIM_1"], "keys": 1})
        out = repr(t.run(ToolCtx(Path("/w"), set(), lambda e: None), {}))
        self.assertNotIn(SECRET, out)
        self.assertIn("NIM_1", out)

    def test_subprocess_env_has_no_key_vars(self) -> None:
        with patch.dict(os.environ, {"NIM_1": SECRET, "NVIDIA_API_KEY": SECRET, "HOME": os.environ.get("HOME", "/")}, clear=True):
            r = _run([sys.executable, "-c", "import os;print([k for k in os.environ if 'NIM_' in k or 'API_KEY' in k])"], Path("."), 10)
        self.assertIn("[]", r["output"])

    def test_redact_and_trace(self) -> None:
        with patch.dict(os.environ, {"NIM_1": SECRET}, clear=True):
            self.assertNotIn(SECRET, keys.redact(f"Authorization: Bearer {SECRET}"))
            tr = [{"kind": "tool_start", "id": "1", "name": "x", "args": {"a": SECRET}},
                  {"kind": "tool_end", "id": "1", "name": "x", "ok": True, "result": {"o": SECRET}}]
            self.assertNotIn(SECRET, format_trace(tr))


class TestTierLearning(unittest.TestCase):
    def test_unjudged_run_does_not_change_pass_stats(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            h = Path(d)
            models.record(h, "m/x", "chat", ok=True, tokens=10, judged=False)
            st = models.load_catalog(h)["models"]["m/x"]["stats"]["chat"]
            self.assertEqual((st["runs"], st["ok"]), (0, 0))
            models.record(h, "m/x", "chat", ok=True, tokens=10)
            st = models.load_catalog(h)["models"]["m/x"]["stats"]["chat"]
            self.assertEqual((st["runs"], st["ok"]), (1, 1))


if __name__ == "__main__":
    unittest.main()
