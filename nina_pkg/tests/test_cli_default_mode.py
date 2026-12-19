from __future__ import annotations

import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina import cli


class TestDefaultMode(unittest.TestCase):
    """Default turns route to the core runtime; legacy kernel/TUI are explicit opt-in."""

    def _run(self, argv: list[str]) -> tuple[int, int, int]:
        with tempfile.TemporaryDirectory() as home, patch.dict("os.environ", {"NINA_HOME": home}):
            with patch.object(cli, "run_core", return_value=0) as core, \
                 patch.object(cli, "run_repl", return_value=0) as repl, \
                 patch("nina.legacy.tui.NinaTui") as tui, \
                 patch.object(sys.stdin, "isatty", return_value=True), \
                 patch.object(sys.stdout, "isatty", return_value=True):
                cli.main(argv)
                return core.call_count, repl.call_count, tui.call_count

    def test_bare_nina_uses_core(self) -> None:
        self.assertEqual(self._run([]), (1, 0, 0))

    def test_chat_uses_core(self) -> None:
        self.assertEqual(self._run(["chat"]), (1, 0, 0))
        self.assertEqual(self._run(["chat", "-p", "ping"]), (1, 0, 0))

    def test_help_advertises_plain_nina(self) -> None:
        output = StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as exc:
            cli.main(["--help"])
        self.assertEqual(exc.exception.code, 0)
        self.assertNotIn(",chat,", output.getvalue())
        self.assertNotIn("Launch interactive Nina CLI", output.getvalue())

    def test_prompt_uses_core(self) -> None:
        self.assertEqual(self._run(["-p", "ping"]), (1, 0, 0))

    def test_tui_flag_opts_in_to_legacy(self) -> None:
        self.assertEqual(self._run(["--tui"]), (0, 0, 1))
        self.assertEqual(self._run(["chat", "--tui"]), (0, 0, 1))

    def test_legacy_flag_opts_in_to_old_kernel(self) -> None:
        self.assertEqual(self._run(["--legacy"]), (0, 1, 0))

    def test_core_args_are_forwarded(self) -> None:
        calls: list[list[str]] = []
        with tempfile.TemporaryDirectory() as home, patch.dict("os.environ", {"NINA_HOME": home}):
            with patch.object(cli, "run_core", side_effect=lambda argv: calls.append(argv) or 0):
                rc = cli.main([
                    "-p", "hi", "--json", "--model", "auto", "--home", "/tmp/nina-home",
                    "--session", "s1", "--max-steps", "7", "--workdir", "/tmp/proj",
                ])
        self.assertEqual(rc, 0)
        self.assertEqual(calls, [[
            "--session", "s1", "-p", "hi", "--workdir", "/tmp/proj", "--home", "/tmp/nina-home",
            "--model", "auto", "--max-steps", "7", "--json",
        ]])


if __name__ == "__main__":
    unittest.main()
