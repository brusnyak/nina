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
    """All default and chat invocations route cleanly to the unified core runtime."""

    def _run(self, argv: list[str]) -> int:
        with tempfile.TemporaryDirectory() as home, patch.dict("os.environ", {"NINA_HOME": home}):
            with patch.object(cli, "run_core", return_value=0) as core, \
                 patch.object(sys.stdin, "isatty", return_value=True), \
                 patch.object(sys.stdout, "isatty", return_value=True):
                cli.main(argv)
                return core.call_count

    def test_bare_nina_uses_core(self) -> None:
        self.assertEqual(self._run([]), 1)

    def test_chat_uses_core(self) -> None:
        self.assertEqual(self._run(["chat"]), 1)
        self.assertEqual(self._run(["chat", "-p", "ping"]), 1)

    def test_help_advertises_unified_core(self) -> None:
        output = StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as exc:
            cli.main(["--help"])
        self.assertEqual(exc.exception.code, 0)
        text = output.getvalue()
        self.assertNotIn("--legacy", text)
        self.assertNotIn("--tui", text)
        self.assertNotIn("--repl", text)
        self.assertIn("Nina Standalone Autonomous Agent CLI", text)

    def test_prompt_uses_core(self) -> None:
        self.assertEqual(self._run(["-p", "ping"]), 1)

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
