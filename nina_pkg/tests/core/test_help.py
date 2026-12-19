from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core.__main__ import help_text  # noqa: E402


class TestHelp(unittest.TestCase):
    def test_help_text_lists_all_commands_with_descriptions(self) -> None:
        text = help_text()
        from nina.agent.commands import COMMANDS
        for cmd in COMMANDS:
            self.assertIn("/" + cmd, text)
        # one non-empty description line per command
        lines = [ln for ln in text.splitlines() if ln.strip()]
        self.assertGreaterEqual(len(lines), 10)
        for ln in lines:
            self.assertTrue(ln.lstrip().startswith("/"))


if __name__ == "__main__":
    unittest.main()
