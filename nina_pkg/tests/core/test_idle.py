from __future__ import annotations

import os
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.agent import idle
from nina.agent.goals import GoalStore
from nina.agent.idle import make_verifier, run_once

NOW = 1000.0
DAY = "2026-12-19"


_SCRIPTS = tempfile.mkdtemp(prefix="nina-idle-scripts-")


def cmd_for(code: str) -> str:
    """Acceptance command running `code` as a script file: the command policy forbids `python3 -c`."""
    path = Path(_SCRIPTS) / f"s{abs(hash(code))}.py"
    path.write_text(code, encoding="utf-8")
    return f"cmd: python3 {shlex.quote(str(path))}"


class TestIdleSupervisor(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = GoalStore(Path(self.tmp.name) / "goals.db")

    def add_goal(self, acceptance: str = "a verifiable outcome") -> int:
        return self.store.add(
            title="sample goal",
            acceptance=acceptance,
            provenance="owner",
        )

    def test_idle_with_no_goals(self) -> None:
        def never(*_args):
            raise AssertionError("turn/verify must not be called when idle")

        report = run_once(self.store, NOW, 100, DAY, never, never)
        self.assertEqual(report, {"ran": False, "why": "idle"})

    def test_budget_exhausted_returns_budget_and_does_not_lease(self) -> None:
        gid = self.add_goal()
        self.store.spend(DAY, 100)

        def never(*_args):
            raise AssertionError("turn/verify must not run when budget is exhausted")

        report = run_once(self.store, NOW, 100, DAY, never, never)
        self.assertEqual(report, {"ran": False, "why": "budget"})
        self.assertEqual(self.store.get(gid)["status"], "open")

    def test_turn_fn_raises_blocks_with_3600_cooldown(self) -> None:
        gid = self.add_goal()

        def turn(_goal):
            raise RuntimeError("provider 500")

        def verify(_goal):
            raise AssertionError("verify must not run after a failed turn")

        report = run_once(self.store, NOW, 100, DAY, turn, verify)
        self.assertFalse(report["ran"])
        self.assertEqual(report["why"], "turn_error")
        self.assertEqual(report["goal_id"], gid)
        self.assertIn("provider 500", report["error"])
        goal = self.store.get(gid)
        self.assertEqual(goal["status"], "blocked")
        self.assertIn("provider 500", goal["blocker"])
        self.assertEqual(goal["lease_until"], NOW + 3600)
        self.assertEqual(self.store.remaining(DAY, 100), 100)  # nothing spent
        self.assertIsNone(self.store.lease(NOW + 10, 900))  # in cooldown

    def test_verify_pass_completes_goal_and_spends_tokens(self) -> None:
        gid = self.add_goal()
        seen: dict = {}

        def turn(goal):
            seen["turn_status"] = goal["status"]
            return "worked on it", 42

        def verify(goal):
            seen["verify_id"] = goal["id"]
            seen["verify_acceptance"] = goal["acceptance"]
            return True, "verified: 12 checks green"

        report = run_once(self.store, NOW, 100, DAY, turn, verify)
        self.assertTrue(report["ran"])
        self.assertEqual(report["why"], "done")
        self.assertEqual(report["goal_id"], gid)
        self.assertEqual(report["tokens"], 42)
        self.assertEqual(report["evidence"], "verified: 12 checks green")
        self.assertEqual(seen["turn_status"], "leased")
        self.assertEqual(seen["verify_id"], gid)
        self.assertEqual(seen["verify_acceptance"], "a verifiable outcome")
        goal = self.store.get(gid)
        self.assertEqual(goal["status"], "done")
        self.assertEqual(goal["evidence"], "verified: 12 checks green")
        self.assertIsNone(goal["lease_until"])
        self.assertEqual(self.store.remaining(DAY, 100), 58)

    def test_verify_fail_blocks_with_1800_cooldown(self) -> None:
        gid = self.add_goal()

        def verify(_goal):
            return False, "checks failed"

        report = run_once(self.store, NOW, 100, DAY, lambda g: ("tried", 9), verify)
        self.assertTrue(report["ran"])
        self.assertEqual(report["why"], "verify_failed")
        goal = self.store.get(gid)
        self.assertEqual(goal["status"], "blocked")
        self.assertEqual(goal["blocker"], "verify failed: checks failed")
        self.assertEqual(goal["lease_until"], NOW + 1800)
        self.assertIsNone(goal["evidence"])
        self.assertEqual(self.store.remaining(DAY, 100), 91)  # tokens still spent
        self.assertIsNone(self.store.lease(NOW + 1, 900))  # in cooldown

    def test_verify_fail_truncates_evidence_in_blocker(self) -> None:
        gid = self.add_goal()
        long_evidence = "x" * 250
        run_once(self.store, NOW, 100, DAY, lambda g: ("t", 1),
                 lambda g: (False, long_evidence))
        goal = self.store.get(gid)
        self.assertEqual(goal["blocker"], "verify failed: " + "x" * 200)

    def test_model_cannot_complete_goal_itself(self) -> None:
        gid = self.add_goal()

        def turn(_goal):
            # The model claims victory in its text; the supervisor must ignore it.
            return "DONE — goal completed by model", 11

        def verify(_goal):
            return False, "owner confirmation missing"

        report = run_once(self.store, NOW, 100, DAY, turn, verify)
        self.assertEqual(report["why"], "verify_failed")
        goal = self.store.get(gid)
        self.assertNotEqual(goal["status"], "done")
        self.assertEqual(goal["status"], "blocked")
        self.assertIsNone(goal["evidence"])

    def test_non_cmd_acceptance_never_completes(self) -> None:
        verify = make_verifier(self.tmp.name)
        self.assertEqual(verify({"acceptance": "owner reads the report"}),
                         (False, "needs owner verification"))
        gid = self.add_goal("owner reads the report")
        report = run_once(self.store, NOW, 100, DAY,
                          lambda g: ("looks done to me", 3), verify)
        self.assertEqual(report["why"], "verify_failed")
        goal = self.store.get(gid)
        self.assertEqual(goal["status"], "blocked")
        self.assertEqual(goal["blocker"], "verify failed: needs owner verification")
        self.assertIsNone(goal["evidence"])

    def test_cmd_verify_pass_completes_goal(self) -> None:
        verify = make_verifier(self.tmp.name)
        gid = self.add_goal(cmd_for("print('checks pass')"))
        report = run_once(self.store, NOW, 500, DAY, lambda g: ("tried", 7), verify)
        self.assertTrue(report["ran"])
        self.assertEqual(report["why"], "done")
        goal = self.store.get(gid)
        self.assertEqual(goal["status"], "done")
        self.assertIn("checks pass", goal["evidence"])
        self.assertEqual(self.store.remaining(DAY, 500), 493)

    def test_cmd_verify_fail_blocks_goal(self) -> None:
        verify = make_verifier(self.tmp.name)
        gid = self.add_goal(cmd_for("import sys; print('broken'); sys.exit(3)"))
        report = run_once(self.store, NOW, 500, DAY, lambda g: ("tried", 9), verify)
        self.assertEqual(report["why"], "verify_failed")
        goal = self.store.get(gid)
        self.assertEqual(goal["status"], "blocked")
        self.assertEqual(goal["lease_until"], NOW + 1800)
        self.assertTrue(goal["blocker"].startswith("verify failed: "))
        self.assertIn("broken", goal["blocker"])
        self.assertIsNone(goal["evidence"])
        self.assertEqual(self.store.remaining(DAY, 500), 491)

    def test_cmd_pass_with_no_output_still_has_non_empty_evidence(self) -> None:
        verify = make_verifier(self.tmp.name)
        gid = self.add_goal(cmd_for("pass"))
        report = run_once(self.store, NOW, 100, DAY, lambda g: ("t", 1), verify)
        self.assertEqual(report["why"], "done")
        goal = self.store.get(gid)
        self.assertEqual(goal["status"], "done")
        self.assertTrue(goal["evidence"].strip())

    def test_verifier_runs_in_workdir(self) -> None:
        workdir = Path(self.tmp.name)
        verify = make_verifier(workdir)
        passed, evidence = verify({"acceptance": cmd_for("import os; print(os.getcwd())")})
        self.assertTrue(passed)
        self.assertIn(str(workdir), evidence)

    def test_verifier_does_not_use_a_shell(self) -> None:
        workdir = Path(self.tmp.name)
        marker = workdir / "injected.txt"
        verify = make_verifier(workdir)
        acceptance = f"{cmd_for('print(1)')} ; touch {shlex.quote(str(marker))}"
        passed, evidence = verify({"acceptance": acceptance})
        self.assertFalse(passed)  # shell operators are refused by the command policy
        self.assertIn("shell operators", evidence)
        self.assertFalse(marker.exists())

    def test_verifier_does_not_leak_env_key_vars(self) -> None:
        verify = make_verifier(self.tmp.name)
        code = (
            "import os\n"
            "print('NIM_1=' + os.environ.get('NIM_1', 'ABSENT'))\n"
            "print('PLAIN=' + os.environ.get('NINA_TEST_PLAIN', 'ABSENT'))\n"
        )
        gid = self.add_goal(cmd_for(code))
        with mock.patch.dict(os.environ, {
            "NIM_1": "sk-super-secret-value-1234",
            "NINA_TEST_PLAIN": "visible",
        }):
            report = run_once(self.store, NOW, 10_000, DAY, lambda g: ("t", 5), verify)
        self.assertEqual(report["why"], "done")
        goal = self.store.get(gid)
        self.assertEqual(goal["status"], "done")
        self.assertIn("NIM_1=ABSENT", goal["evidence"])
        self.assertIn("PLAIN=visible", goal["evidence"])
        self.assertNotIn("sk-super-secret-value-1234", goal["evidence"])

    def test_verifier_timeout_returns_false(self) -> None:
        verify = make_verifier(self.tmp.name)
        acceptance = cmd_for("import time; time.sleep(5)")
        with mock.patch.object(idle, "VERIFY_TIMEOUT", 0.3):
            passed, evidence = verify({"acceptance": acceptance})
        self.assertFalse(passed)
        self.assertIn("timed out", evidence)

    def test_run_once_reaps_expired_leases_before_leasing(self) -> None:
        gid = self.add_goal()
        self.store.lease(100.0, ttl=10.0)  # lease_until = 110
        report = run_once(self.store, 500.0, 100, DAY,
                          lambda g: ("ok", 1), lambda g: (True, "verified"))
        self.assertEqual(report["why"], "done")
        goal = self.store.get(gid)
        self.assertEqual(goal["attempts"], 1)  # reap incremented attempts
        self.assertEqual(goal["status"], "done")

    def test_verify_fn_raises_blocks_goal_and_reports(self) -> None:
        gid = self.add_goal()

        def verify(_goal):
            raise ValueError("verifier bug")

        report = run_once(self.store, NOW, 100, DAY, lambda g: ("ok", 4), verify)
        self.assertTrue(report["ran"])
        self.assertEqual(report["why"], "verify_error")
        goal = self.store.get(gid)
        self.assertEqual(goal["status"], "blocked")
        self.assertIn("verifier bug", goal["blocker"])
        self.assertEqual(goal["lease_until"], NOW + 1800)
        self.assertEqual(self.store.remaining(DAY, 100), 96)

    def test_verify_pass_with_empty_evidence_never_marks_done(self) -> None:
        gid = self.add_goal()
        report = run_once(self.store, NOW, 100, DAY,
                          lambda g: ("ok", 2), lambda g: (True, "   "))
        self.assertNotEqual(report["why"], "done")
        goal = self.store.get(gid)
        self.assertNotEqual(goal["status"], "done")
        self.assertEqual(goal["status"], "blocked")
        self.assertIsNone(goal["evidence"])


if __name__ == "__main__":
    unittest.main()


class TestVerifierAllowlist(unittest.TestCase):
    def test_disallowed_command_is_refused_and_never_run(self) -> None:
        import tempfile
        from pathlib import Path as P
        from nina.agent.idle import make_verifier
        with tempfile.TemporaryDirectory() as d:
            victim = P(d) / "keep.txt"
            victim.write_text("x")
            v = make_verifier(P(d))
            for cmd in (f"rm {victim}", "curl http://example.com", "sh -c true", "git push"):
                ok, ev = v({"acceptance": "cmd: " + cmd})
                self.assertFalse(ok, cmd)
            self.assertTrue(victim.exists())

    def test_allowed_command_still_runs(self) -> None:
        import sys
        import tempfile
        from pathlib import Path as P
        from nina.agent.idle import make_verifier
        with tempfile.TemporaryDirectory() as d:
            ok, _ = make_verifier(P(d))({"acceptance": "cmd: python3 --version"})
            self.assertTrue(ok)

class TestAcceptanceIntegrity(unittest.TestCase):
    def test_changed_acceptance_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'test_accept.py'
            path.write_text('assert False')
            verifier = make_verifier(root)
            path.write_text('pass')
            passed, evidence = verifier({'acceptance': 'cmd: python3 test_accept.py'})
            self.assertFalse(passed)
            self.assertIn('changed', evidence)

    def test_unchanged_acceptance_allows_source_changes(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'test_accept.py'
            path.write_text('pass')
            source = Path(root) / 'app.py'
            source.write_text('old = 1')
            verifier = make_verifier(root)
            source.write_text('new = 2')
            self.assertTrue(verifier({'acceptance': 'cmd: python3 test_accept.py'})[0])

    def test_deleted_acceptance_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'test_accept.py'
            path.write_text('pass')
            verifier = make_verifier(root)
            path.unlink()
            self.assertFalse(verifier({'acceptance': 'cmd: python3 --version'})[0])
