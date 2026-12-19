"""Durable goal / work queue for the always-on agent.

All state is persisted in sqlite3 (stdlib only): a ``goals`` table plus a
``budget`` table. Every clock read is explicit -- methods take ``now`` as an
argument, so tests are deterministic and the store never depends on the
system clock.

Statuses: ``open`` | ``leased`` | ``done`` | ``blocked``.

``add`` rejects an empty acceptance and requires non-empty provenance; ``complete``
requires non-empty evidence (produced by a verifier -- the model itself can never
mark its own goal done).

``lease(now, ttl)`` is atomic (``BEGIN IMMEDIATE``): it hands out the
highest-priority eligible goal -- open, or leased with an expired lease
(``lease_until <= now``) -- that is due (``due_ts <= now`` or no due time) and not
in cooldown (``blocked`` with ``lease_until > now``). Two concurrent leases can
never return the same goal.
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Any

_GOAL_COLUMNS = (
    "id, title, acceptance, status, priority, provenance, next_action, "
    "attempts, blocker, due_ts, lease_until, evidence"
)
_INSERT_COLUMNS = (
    "title, acceptance, status, priority, provenance, next_action, "
    "attempts, blocker, due_ts, lease_until, evidence"
)


class GoalStore:
    """Sqlite-backed durable goal queue."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._init_db()

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS goals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL DEFAULT '',
                    acceptance TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    priority INTEGER NOT NULL DEFAULT 0,
                    provenance TEXT NOT NULL,
                    next_action TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    blocker TEXT,
                    due_ts REAL,
                    lease_until REAL,
                    evidence TEXT
                );
                CREATE TABLE IF NOT EXISTS budget (
                    day TEXT NOT NULL,
                    tokens INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (day)
                );
                """
            )
            conn.commit()

    def add(self, *, title: str, acceptance: str, provenance: str, priority: int = 0,
            next_action: str | None = None, due_ts: float | None = None) -> int:
        """Insert a new open goal and return its id.

        Raises ValueError if acceptance or provenance is empty.
        """
        if not acceptance or not str(acceptance).strip():
            raise ValueError("acceptance is required")
        if not provenance or not str(provenance).strip():
            raise ValueError("provenance is required")
        with self._conn() as conn:
            cur = conn.execute(
                f"INSERT INTO goals ({_INSERT_COLUMNS}) "
                "VALUES (?, ?, 'open', ?, ?, ?, 0, NULL, ?, NULL, NULL)",
                (title, acceptance, int(priority), provenance, next_action, due_ts),
            )
            conn.commit()
            return int(cur.lastrowid)

    def get(self, goal_id: int) -> dict[str, Any] | None:
        """Return a goal row by id, or None."""
        with self._conn() as conn:
            row = conn.execute(
                f"SELECT {_GOAL_COLUMNS} FROM goals WHERE id = ?", (goal_id,)
            ).fetchone()
        return None if row is None else dict(row)

    def lease(self, now: float, ttl: float) -> dict[str, Any] | None:
        """Atomically lease the highest-priority eligible goal.

        Eligible: status ``open``, or ``leased`` with an expired lease
        (``lease_until <= now``); not in cooldown (``blocked`` with
        ``lease_until > now``); due (``due_ts IS NULL`` or ``due_ts <= now``).
        Returns the leased goal, or None when nothing is eligible.
        """
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    f"""
                    SELECT {_GOAL_COLUMNS}
                    FROM goals
                    WHERE (status = 'open'
                           OR (status = 'leased' AND lease_until <= ?))
                      AND NOT (status = 'blocked' AND lease_until > ?)
                      AND (due_ts IS NULL OR due_ts <= ?)
                    ORDER BY priority DESC, id ASC
                    LIMIT 1
                    """,
                    (now, now, now),
                ).fetchone()
                if row is None:
                    conn.rollback()
                    return None
                goal = dict(row)
                conn.execute(
                    "UPDATE goals SET status = 'leased', lease_until = ? WHERE id = ?",
                    (now + ttl, goal["id"]),
                )
                conn.commit()
                goal["status"] = "leased"
                goal["lease_until"] = now + ttl
                return goal
            except BaseException:
                conn.rollback()
                raise

    def complete(self, goal_id: int, evidence: str) -> None:
        """Mark a goal done.

        Requires non-empty evidence produced by a verifier.
        """
        if not evidence or not str(evidence).strip():
            raise ValueError("evidence is required")
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE goals SET status = 'done', evidence = ?, lease_until = NULL WHERE id = ?",
                (evidence, goal_id),
            )
            conn.commit()
            if cur.rowcount == 0:
                raise ValueError(f"unknown goal id: {goal_id}")

    def block(self, goal_id: int, reason: str, cooldown_s: float, now: float) -> None:
        """Set the goal to ``blocked`` with a cooldown until ``now + cooldown_s``."""
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE goals SET status = 'blocked', blocker = ?, lease_until = ? WHERE id = ?",
                (reason, now + cooldown_s, goal_id),
            )
            conn.commit()
            if cur.rowcount == 0:
                raise ValueError(f"unknown goal id: {goal_id}")

    def release(self, goal_id: int) -> None:
        """Return a leased or blocked goal to ``open`` (clears lease and cooldown)."""
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE goals SET status = 'open', lease_until = NULL, blocker = NULL WHERE id = ?",
                (goal_id,),
            )
            conn.commit()
            if cur.rowcount == 0:
                raise ValueError(f"unknown goal id: {goal_id}")

    def reap(self, now: float) -> list[dict[str, Any]]:
        """Return goals with expired leases to ``open`` and increment their attempts.

        Returns the reapplied goals (post-update state).
        """
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = conn.execute(
                    f"""
                    SELECT {_GOAL_COLUMNS}
                    FROM goals
                    WHERE status = 'leased'
                      AND lease_until IS NOT NULL
                      AND lease_until <= ?
                    ORDER BY id ASC
                    """,
                    (now,),
                ).fetchall()
                for row in rows:
                    conn.execute(
                        "UPDATE goals SET status = 'open', lease_until = NULL, "
                        "attempts = attempts + 1 WHERE id = ?",
                        (row["id"],),
                    )
                conn.commit()
                reapplied: list[dict[str, Any]] = []
                for row in rows:
                    goal = dict(row)
                    goal["status"] = "open"
                    goal["lease_until"] = None
                    goal["attempts"] = int(goal["attempts"]) + 1
                    reapplied.append(goal)
                return reapplied
            except BaseException:
                conn.rollback()
                raise

    def spend(self, day: str, tokens: int) -> None:
        """Add ``tokens`` to the budget spent on ``day`` (persisted)."""
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO budget (day, tokens) VALUES (?, ?)
                ON CONFLICT(day) DO UPDATE SET tokens = tokens + excluded.tokens
                """,
                (day, int(tokens)),
            )
            conn.commit()

    def remaining(self, day: str, daily_cap: int) -> int:
        """Return ``daily_cap`` minus tokens spent on ``day`` (negative = exhausted)."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(tokens), 0) FROM budget WHERE day = ?", (day,)
            ).fetchone()
        return int(daily_cap) - int(row[0])
