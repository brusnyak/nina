from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from nina.agent.goals import GoalStore


class TestIntake(unittest.TestCase):
    def test_proposal_lifecycle(self):
        with tempfile.TemporaryDirectory() as d:
            tmp_path = Path(d)
            s = GoalStore(tmp_path / "goals.db")
            args = dict(title="fix tests", acceptance="cmd: python3 -m unittest", provenance="repo", priority=1, dedupe_key="one")
            gid = s.propose(**args)
            self.assertIsNone(s.propose(**args))
            self.assertIsNone(s.lease(100, 10))
            s.approve(gid)
            self.assertEqual(s.lease(100, 10)["id"], gid)
            other = s.propose(**dict(args, dedupe_key="two"))
            s.reject(other, "not needed")
            self.assertEqual(s.get(other)["blocker"], "not needed")
            with self.assertRaises(ValueError):
                s.approve(other)
            self.assertIsNone(s.propose(**dict(args, dedupe_key="two")))

    def test_findings_and_caps(self):
        from nina.agent.intake import collect, from_overseer

        with tempfile.TemporaryDirectory() as d:
            tmp_path = Path(d)
            path = tmp_path / "findings.jsonl"
            rows = [
                dict(check=str(i), session="s", severity="medium", what="fix tests", should="cmd: python3 -m unittest", evidence="log")
                for i in range(30)
            ]
            path.write_text("\n".join(json.dumps(r) for r in rows) + "\ninvalid\n")
            proposals = from_overseer(path, since=0)
            self.assertEqual(len(proposals), 30)
            self.assertEqual(proposals[0]["provenance"], "overseer:log")
            s = GoalStore(tmp_path / "db")
            for _ in range(6):
                self.assertLessEqual(collect(s, proposals), 5)
            self.assertEqual(len(s.proposals()), 20)
            self.assertEqual(s.get(1)["blocker"], "stale")

    def test_outbound_requires_explicit_owner(self):
        for word in ("send", "post", "email", "deploy", "install", "buy", "push"):
            with self.subTest(word=word), tempfile.TemporaryDirectory() as d:
                s = GoalStore(Path(d) / "db")
                gid = s.propose(word + " update", "needs owner verification", "owner", 0, word)
                self.assertEqual(s.get(gid)["needs_owner"], 1)
                with self.assertRaises(ValueError):
                    s.approve(gid)
                self.assertIsNone(s.lease(1, 1))
                s.approve(gid, yes_outbound=True)
                self.assertEqual(s.lease(1, 1)["id"], gid)

    def test_rejected_cannot_be_released(self):
        with tempfile.TemporaryDirectory() as d:
            s = GoalStore(Path(d) / "db")
            gid = s.propose("fix", "verify", "owner", 0, "key")
            with self.assertRaises(ValueError):
                s.release(gid)
            s.reject(gid, "no")
            with self.assertRaises(ValueError):
                s.release(gid)
            self.assertIsNone(s.lease(999999, 10))

    def test_model_visible_tools_have_no_decisions(self):
        from nina.core.__main__ import build

        with tempfile.TemporaryDirectory() as d:
            tmp_path = Path(d)
            reg, ctx = build(tmp_path, tmp_path, False)
            declarations = reg.declarations(ctx.loaded)
            self.assertTrue(declarations)
            self.assertTrue(
                all(not any(word in t["function"]["name"] for word in ("approve", "reject")) for t in declarations)
            )
            self.assertIsNone(reg.get("approve"))
            self.assertIsNone(reg.get("reject"))

    def test_cli_decisions(self):
        from test_goals_cli import run

        with tempfile.TemporaryDirectory() as d:
            tmp_path = Path(d)
            s = GoalStore(tmp_path / "goals.db")
            gid = s.propose("deploy update", "verify", "owner", 0, "key")
            base = ("--home", str(tmp_path), "--workdir", str(tmp_path))
            self.assertEqual(run(*base, "--proposals")[0], 0)
            self.assertEqual(run(*base, "--approve", str(gid))[0], 2)
            self.assertEqual(run(*base, "--approve", str(gid), "--yes-outbound")[0], 0)
            other = s.propose("fix", "verify", "owner", 0, "other")
            self.assertEqual(run(*base, "--reject", str(other), "--reason", "unneeded")[0], 0)
            self.assertEqual(s.get(other)["blocker"], "unneeded")

    def test_migration_preserves_existing_rows(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "db"
            with sqlite3.connect(path) as c:
                c.execute("""CREATE TABLE goals (
                    id INTEGER PRIMARY KEY, title TEXT, acceptance TEXT, status TEXT,
                    priority INTEGER, provenance TEXT, next_action TEXT, attempts INTEGER,
                    blocker TEXT, due_ts REAL, lease_until REAL, evidence TEXT)""")
                c.execute("INSERT INTO goals (id,title,acceptance,status,priority,provenance,attempts) VALUES (1,'old','a','open',0,'p',0)")
            s = GoalStore(path)
            self.assertEqual(s.get(1)["needs_owner"], 0)
            self.assertEqual(s.lease(1, 1)["title"], "old")
            self.assertEqual(GoalStore(path).get(1)["status"], "leased")

    def test_front_flags_forward(self):
        from nina import cli

        calls = []
        with patch.object(cli, "run_core", lambda argv: calls.append(argv) or 0):
            self.assertEqual(cli.main(["--approve", "12", "--yes-outbound"]), 0)
        self.assertTrue("--approve" in calls[0] and "12" in calls[0] and "--yes-outbound" in calls[0])

    def test_repo_gate(self):
        from nina.agent.intake import from_repo

        with tempfile.TemporaryDirectory() as d:
            tmp_path = Path(d)
            (tmp_path / "tests").mkdir()
            calls = []

            def run(argv, **kwargs):
                calls.append(argv)
                return SimpleNamespace(returncode=0 if argv[0] == "git" else 1, stdout="topic\n")

            with patch("nina.agent.intake.subprocess.run", run):
                p = from_repo(tmp_path)
            self.assertEqual(p[0]["title"], "fix failing tests")
            self.assertEqual(p[0]["acceptance"], "cmd: python3 -B -m pytest -q -p no:cacheprovider tests")
            self.assertIn("-B", calls[1])

    def test_findings_filter_and_since(self):
        from nina.agent.intake import from_overseer

        with tempfile.TemporaryDirectory() as d:
            tmp_path = Path(d)
            row = dict(check="gate", session="one", severity="high", what="fix", should="look at output", evidence="file:1", ts=100)
            path = tmp_path / "findings.jsonl"
            path.write_text("\n".join(json.dumps(r) for r in [row, row, dict(row, severity="low", session="two"), {}, [], dict(row, ts=1, session="old")]))
            proposals = from_overseer(path, since=50)
            self.assertEqual(len(proposals), 1)
            self.assertEqual(proposals[0]["acceptance"], "needs owner verification")
            self.assertEqual(from_overseer(tmp_path / "absent", since=0), [])

    def test_idle_cli_calls_intake_before_lease(self):
        from nina.agent import intake
        from test_goals_cli import run

        with tempfile.TemporaryDirectory() as d:
            tmp_path = Path(d)
            calls = []

            def collect(store, workdir):
                calls.append(workdir)
                store.propose("noticed", "needs owner verification", "fixture", 0, "idle")

            with patch.object(intake, "run_intake", collect):
                rc, out = run("--home", str(tmp_path), "--workdir", str(tmp_path), "--idle-once")
            self.assertTrue(rc == 0 and "idle" in out)
            self.assertEqual(calls, [tmp_path])
            self.assertEqual(len(GoalStore(tmp_path / "goals.db").proposals()), 1)

    def test_benchmark_sessions_are_not_proposed(self):
        from nina.agent.intake import from_overseer

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "f.jsonl"
            base = dict(severity="high", what="w", should="s", evidence="e")
            p.write_text(
                "\n".join(
                    json.dumps(r)
                    for r in [
                        dict(base, check="success-without-check", session="/x/sessions/bench-1.jsonl"),
                        dict(base, check="benchmark", session="/x/results/h.jsonl"),
                        dict(base, check="stopped", session="/x/sessions/main.jsonl"),
                    ]
                )
            )
            got = from_overseer(p)
        self.assertEqual([g["dedupe_key"] for g in got], ["overseer:" + json.dumps(["stopped", "/x/sessions/main.jsonl"])])


if __name__ == "__main__":
    unittest.main()
