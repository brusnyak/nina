from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core.__main__ import main  # noqa: E402


def run(*argv: str) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = main(list(argv))
    return rc, buf.getvalue()


class TestGoalsCli(unittest.TestCase):
    def test_add_and_list(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            rc, out = run("--home", d, "--workdir", d, "--goal-add", "check python", "--acceptance", "cmd: python3 --version", "--provenance", "owner")
            self.assertEqual(rc, 0)
            self.assertIn("goal 1", out)
            rc, out = run("--home", d, "--workdir", d, "--goals")
            self.assertIn("check python", out)
            self.assertIn("open", out)

    def test_add_without_acceptance_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            rc, out = run("--home", d, "--workdir", d, "--goal-add", "x", "--provenance", "owner")
            self.assertNotEqual(rc, 0)
            self.assertIn("acceptance", out)

    def test_idle_once_with_no_goals_is_quiet_noop(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            rc, out = run("--home", d, "--workdir", d, "--idle-once")
            self.assertEqual(rc, 0)
            self.assertIn("idle", out)


class TestFrontCliForwards(unittest.TestCase):
    def test_goal_flags_reach_core(self) -> None:
        from nina import cli
        captured: list[list[str]] = []
        orig = cli.run_core
        cli.run_core = lambda argv: captured.append(argv) or 0  # type: ignore[assignment]
        try:
            cli.main(["--goal-add", "t", "--acceptance", "cmd: python3 --version", "--provenance", "owner"])
            cli.main(["--idle-once", "--daily-tokens", "5000"])
        finally:
            cli.run_core = orig  # type: ignore[assignment]
        self.assertIn("--goal-add", captured[0])
        self.assertIn("cmd: python3 --version", captured[0])
        self.assertIn("--idle-once", captured[1])
        self.assertIn("5000", captured[1])


if __name__ == "__main__":
    unittest.main()
