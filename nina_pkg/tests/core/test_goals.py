from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.agent.goals import GoalStore

NOW = 1000.0


def add_goal(store, title="t", acceptance="a", provenance="p", priority=0, due_ts=None):
    return store.add(
        title=title,
        acceptance=acceptance,
        provenance=provenance,
        priority=priority,
        due_ts=due_ts,
    )


class TestGoalStore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "goals.db"
        self.store = GoalStore(self.path)

    def test_add_roundtrip(self) -> None:
        gid = add_goal(self.store, title="Fix the login bug",
                       acceptance="Login works with valid credentials",
                       provenance="user-alice", priority=5, due_ts=2000.0)
        goal = self.store.get(gid)
        self.assertIsNotNone(goal)
        self.assertEqual(goal["id"], gid)
        self.assertEqual(goal["title"], "Fix the login bug")
        self.assertEqual(goal["acceptance"], "Login works with valid credentials")
        self.assertEqual(goal["status"], "open")
        self.assertEqual(goal["priority"], 5)
        self.assertEqual(goal["provenance"], "user-alice")
        self.assertEqual(goal["next_action"], None)
        self.assertEqual(goal["attempts"], 0)
        self.assertIsNone(goal["blocker"])
        self.assertEqual(goal["due_ts"], 2000.0)
        self.assertIsNone(goal["lease_until"])
        self.assertIsNone(goal["evidence"])

    def test_add_rejects_empty_acceptance(self) -> None:
        with self.assertRaises(ValueError):
            self.store.add(title="t", acceptance="", provenance="p")
        with self.assertRaises(ValueError):
            self.store.add(title="t", acceptance="   ", provenance="p")

    def test_add_rejects_empty_provenance(self) -> None:
        with self.assertRaises(ValueError):
            self.store.add(title="t", acceptance="a", provenance="")
        with self.assertRaises(ValueError):
            self.store.add(title="t", acceptance="a", provenance="   ")

    def test_add_defaults(self) -> None:
        gid = add_goal(self.store)
        goal = self.store.get(gid)
        self.assertEqual(goal["priority"], 0)
        self.assertEqual(goal["attempts"], 0)
        self.assertIsNone(goal["due_ts"])
        self.assertEqual(goal["status"], "open")

    def test_lease_open_goal(self) -> None:
        gid = add_goal(self.store)
        goal = self.store.lease(NOW, ttl=300.0)
        self.assertIsNotNone(goal)
        self.assertEqual(goal["id"], gid)
        self.assertEqual(goal["status"], "leased")
        self.assertEqual(goal["lease_until"], NOW + 300.0)
        # same goal is not leaseable again while the lease is valid
        self.assertIsNone(self.store.lease(NOW, ttl=300.0))

    def test_lease_picks_highest_priority(self) -> None:
        low = add_goal(self.store, priority=1)
        high = add_goal(self.store, priority=9)
        mid = add_goal(self.store, priority=5)
        self.assertEqual(self.store.lease(NOW, ttl=300.0)["id"], high)
        self.assertEqual(self.store.lease(NOW, ttl=300.0)["id"], mid)
        self.assertEqual(self.store.lease(NOW, ttl=300.0)["id"], low)
        self.assertIsNone(self.store.lease(NOW, ttl=300.0))

    def test_lease_respects_due_ts(self) -> None:
        early = add_goal(self.store, due_ts=500.0)
        late = add_goal(self.store, due_ts=2000.0)
        self.assertEqual(self.store.lease(1000.0, ttl=10.0)["id"], early)
        self.assertIsNone(self.store.lease(1000.0, ttl=10.0))  # late not due; early leased
        self.store.complete(early, "verified")  # clear early so due_ts alone decides
        self.assertEqual(self.store.lease(2000.0, ttl=10.0)["id"], late)

    def test_lease_reclaims_expired_lease(self) -> None:
        gid = add_goal(self.store)
        first = self.store.lease(100.0, ttl=50.0)  # lease_until 150
        self.assertIsNotNone(first)
        self.assertIsNone(self.store.lease(120.0, ttl=50.0))  # lease still valid
        reclaimed = self.store.lease(200.0, ttl=50.0)  # lease expired
        self.assertIsNotNone(reclaimed)
        self.assertEqual(reclaimed["id"], gid)
        self.assertEqual(reclaimed["status"], "leased")
        self.assertEqual(reclaimed["lease_until"], 250.0)

    def test_block_puts_goal_in_cooldown(self) -> None:
        gid = add_goal(self.store)
        self.store.block(gid, "needs design review", cooldown_s=300.0, now=NOW)
        goal = self.store.get(gid)
        self.assertEqual(goal["status"], "blocked")
        self.assertEqual(goal["blocker"], "needs design review")
        self.assertEqual(goal["lease_until"], NOW + 300.0)
        self.assertIsNone(self.store.lease(NOW + 100.0, ttl=100.0))  # in cooldown
        self.store.release(gid)
        self.assertEqual(self.store.get(gid)["status"], "open")
        self.assertIsNone(self.store.get(gid)["lease_until"])
        self.assertIsNotNone(self.store.lease(NOW + 100.0, ttl=100.0))

    def test_release_opens_leased_goal(self) -> None:
        gid = add_goal(self.store)
        self.store.lease(100.0, ttl=500.0)
        self.store.release(gid)
        goal = self.store.get(gid)
        self.assertEqual(goal["status"], "open")
        self.assertIsNone(goal["lease_until"])
        self.assertIsNotNone(self.store.lease(100.0, ttl=10.0))

    def test_complete_requires_non_empty_evidence(self) -> None:
        gid = add_goal(self.store)
        with self.assertRaises(ValueError):
            self.store.complete(gid, "")
        with self.assertRaises(ValueError):
            self.store.complete(gid, "   ")
        self.store.complete(gid, "verifier: all acceptance checks passed")
        goal = self.store.get(gid)
        self.assertEqual(goal["status"], "done")
        self.assertEqual(goal["evidence"], "verifier: all acceptance checks passed")
        self.assertIsNone(goal["lease_until"])

    def test_done_goal_is_not_leaseable(self) -> None:
        gid = add_goal(self.store)
        self.store.complete(gid, "done by verifier")
        self.assertIsNone(self.store.lease(NOW, ttl=300.0))

    def test_reap_returns_expired_leases_to_open_and_increments_attempts(self) -> None:
        g1 = add_goal(self.store)
        g2 = add_goal(self.store)
        self.store.lease(100.0, ttl=50.0)   # g1: lease_until 150
        self.store.lease(100.0, ttl=500.0)  # g2: lease_until 600
        reaped = self.store.reap(200.0)
        self.assertEqual([g["id"] for g in reaped], [g1])
        self.assertEqual(self.store.get(g1)["status"], "open")
        self.assertEqual(self.store.get(g1)["attempts"], 1)
        self.assertIsNone(self.store.get(g1)["lease_until"])
        self.assertEqual(self.store.get(g2)["status"], "leased")

    def test_reap_no_expired_leases(self) -> None:
        gid = add_goal(self.store)
        self.store.lease(100.0, ttl=500.0)
        self.assertEqual(self.store.reap(200.0), [])
        self.assertEqual(self.store.get(gid)["status"], "leased")

    def test_concurrent_leases_never_duplicate(self) -> None:
        ids = [add_goal(self.store, priority=3) for _ in range(12)]
        results: list[int | None] = []
        lock = threading.Lock()

        def worker() -> None:
            goal = self.store.lease(NOW, ttl=3600.0)
            with lock:
                results.append(None if goal is None else goal["id"])

        threads = [threading.Thread(target=worker) for _ in range(16)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        leased = [result for result in results if result is not None]
        self.assertEqual(len(leased), 12, f"expected 12 goals leased, got {leased}")
        self.assertEqual(len(set(leased)), 12, "concurrent leases returned duplicate goals")
        self.assertEqual(set(leased), set(ids))

    def test_unknown_goal_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.store.complete(999999, "evidence")
        with self.assertRaises(ValueError):
            self.store.block(999999, "why", 100.0, NOW)
        with self.assertRaises(ValueError):
            self.store.release(999999)

    def test_crash_recovery_expired_lease_reclaimed_after_reopen(self) -> None:
        gid = add_goal(self.store)
        first = self.store.lease(100.0, ttl=50.0)  # lease_until 150
        self.assertIsNotNone(first)
        # A fresh store over the same file sees the durable state.
        recovered = GoalStore(self.path)
        self.assertIsNone(recovered.lease(120.0, ttl=50.0))  # lease still valid
        reclaimed = recovered.lease(200.0, ttl=50.0)  # expired lease is reclaimed
        self.assertIsNotNone(reclaimed)
        self.assertEqual(reclaimed["id"], gid)
        self.assertEqual(reclaimed["status"], "leased")
        self.assertEqual(reclaimed["lease_until"], 250.0)

    def test_budget_remaining_tracks_spend(self) -> None:
        self.store.spend("2026-12-19", 60)
        self.assertEqual(self.store.remaining("2026-12-19", 100), 40)
        self.store.spend("2026-12-19", 40)
        self.assertEqual(self.store.remaining("2026-12-19", 100), 0)
        self.store.spend("2026-12-19", 10)
        self.assertEqual(self.store.remaining("2026-12-19", 100), -10)  # exhausted
        # other days are independent
        self.assertEqual(self.store.remaining("2026-12-20", 100), 100)

    def test_budget_persists_across_reopen(self) -> None:
        self.store.spend("2026-12-19", 25)
        reopened = GoalStore(self.path)
        self.assertEqual(reopened.remaining("2026-12-19", 100), 75)
        reopened.spend("2026-12-19", 50)
        self.assertEqual(self.store.remaining("2026-12-19", 100), 25)


if __name__ == "__main__":
    unittest.main()
