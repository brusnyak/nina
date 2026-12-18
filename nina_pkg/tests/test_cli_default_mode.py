from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina import cli


class TestDefaultMode(unittest.TestCase):
    """Default is the inline REPL (native scrollback); the full-screen TUI is opt-in."""

    def _run(self, argv: list[str]) -> tuple[int, int]:
        with tempfile.TemporaryDirectory() as home, patch.dict("os.environ", {"NINA_HOME": home}):
            with patch.object(cli, "run_repl", return_value=0) as repl, patch("nina.tui.NinaTui") as tui, \
                 patch.object(sys.stdin, "isatty", return_value=True), patch.object(sys.stdout, "isatty", return_value=True):
                cli.main(argv)
                return repl.call_count, tui.call_count

    def test_bare_nina_uses_repl_on_a_tty(self) -> None:
        self.assertEqual(self._run([]), (1, 0))

    def test_chat_uses_repl_by_default(self) -> None:
        self.assertEqual(self._run(["chat"]), (1, 0))

    def test_tui_flag_opts_in(self) -> None:
        repl, tui = self._run(["--tui"])
        self.assertEqual((repl, tui), (0, 1))
        repl, tui = self._run(["chat", "--tui"])
        self.assertEqual((repl, tui), (0, 1))


if __name__ == "__main__":
    unittest.main()
