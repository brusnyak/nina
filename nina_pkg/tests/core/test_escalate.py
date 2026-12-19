from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core import escalate as E  # noqa: E402
from nina.core.types import ToolCtx  # noqa: E402


class TestEscalate(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"NINA_HOME": str(self.home)})
        self.env.start()
        self.ctx = ToolCtx(workdir=self.home, loaded=set(), emit=lambda e: None)

    def tearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()

    def fake(self, script: str):
        return mock.patch.object(E, "helper_command", lambda prompt, which=None: ("fake", [sys.executable, "-c", script]))

    def rows(self):
        return [json.loads(x) for x in (self.home / "escalations.jsonl").read_text().splitlines()]

    def test_returns_helper_answer_and_logs(self) -> None:
        with self.fake("print('use fs_patch on line 3')"):
            r = E.escalate(self.ctx, {"question": "tests fail with NameError", "context": "tried twice"})
        self.assertTrue(r["ok"])
        self.assertIn("fs_patch", r["answer"])
        self.assertEqual(self.rows()[0]["helper"], "fake")
        self.assertTrue(self.rows()[0]["ok"])

    def test_empty_question_is_refused(self) -> None:
        self.assertFalse(E.escalate(self.ctx, {"question": " "})["ok"])

    def test_daily_cap(self) -> None:
        with self.fake("print('x')"), mock.patch.dict(os.environ, {"NINA_ESCALATE_DAILY": "2"}):
            self.assertTrue(E.escalate(self.ctx, {"question": "a"})["ok"])
            self.assertTrue(E.escalate(self.ctx, {"question": "b"})["ok"])
            r = E.escalate(self.ctx, {"question": "c"})
        self.assertFalse(r["ok"])
        self.assertIn("cap", r["error"])
        self.assertEqual(E.used_today(), 2)

    def test_no_helper_reports_to_owner(self) -> None:
        with mock.patch.object(E, "helper_command", lambda prompt, which=None: None):
            r = E.escalate(self.ctx, {"question": "q"})
        self.assertFalse(r["ok"])
        self.assertIn("owner", r["error"])
        self.assertEqual(E.used_today(), 0)

    def test_helper_failure_and_timeout_are_errors_not_exceptions(self) -> None:
        with self.fake("import sys; sys.exit(3)"):
            self.assertFalse(E.escalate(self.ctx, {"question": "q"})["ok"])
        with self.fake("import time; time.sleep(5)"), mock.patch.object(E, "TIMEOUT", 0.3):
            r = E.escalate(self.ctx, {"question": "q"})
        self.assertIn("timed out", r["error"])

    def test_secrets_are_redacted_in_prompt_answer_and_log(self) -> None:
        secret = "nvapi-" + "A" * 40
        with self.fake(f"print('key is {secret}')"):
            r = E.escalate(self.ctx, {"question": f"why does {secret} fail"})
        self.assertNotIn(secret, json.dumps(r))
        self.assertNotIn(secret, (self.home / "escalations.jsonl").read_text())

    def test_helper_none_disables(self) -> None:
        with mock.patch.dict(os.environ, {"NINA_HELPER": "none"}):
            self.assertIsNone(E.helper_command("p"))

    def test_helper_commands_are_read_only(self) -> None:
        with mock.patch("shutil.which", lambda n: "/bin/" + n):
            name, argv = E.helper_command("p")
            self.assertEqual(name, "claude")
            self.assertIn("plan", argv)
            name, argv = E.helper_command("p", "codex")
            self.assertIn("read-only", argv)


if __name__ == "__main__":
    unittest.main()
