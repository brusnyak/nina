"""Durable goal / work queue for the always-on agent (sqlite3, stdlib only)."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import re
import sqlite3
from typing import Any

_GOAL_COLUMNS = (
    "id, title, acceptance, status, priority, provenance, next_action, "
    "attempts, blocker, due_ts, lease_until, evidence, dedupe_key, needs_owner"
)
_INSERT_COLUMNS = (
    "title, acceptance, status, priority, provenance, next_action, "
    "attempts, blocker, due_ts, lease_until, evidence"
)


class GoalStore:
    """Sqlite-backed durable goal queue."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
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
            columns = {r[1] for r in conn.execute("PRAGMA table_info(goals)")}
            for name, definition in (("dedupe_key", "TEXT"), ("needs_owner", "INTEGER NOT NULL DEFAULT 0")):
                if name not in columns:
                    conn.execute(f"ALTER TABLE goals ADD COLUMN {name} {definition}")
            conn.commit()

    def add(self, *, title: str, acceptance: str, provenance: str, priority: int = 0,
            next_action: str | None = None, due_ts: float | None = None) -> int:
        if not acceptance or not str(acceptance).strip():
            raise ValueError("acceptance is required")
        if not provenance or not str(provenance).strip():
            raise ValueError("provenance is required")
        with self._conn() as conn:
            cur = conn.execute(
                f"INSERT INTO goals ({_INSERT_COLUMNS}) VALUES (?, ?, 'open', ?, ?, ?, 0, NULL, ?, NULL, NULL)",
                (title, acceptance, int(priority), provenance, next_action, due_ts),
            )
            conn.commit()
            return int(cur.lastrowid)

    def propose(self, title: str, acceptance: str, provenance: str,
                priority: int = 0, dedupe_key: str = "") -> int | None:
        if not acceptance.strip() or not provenance.strip() or not dedupe_key.strip():
            raise ValueError("acceptance, provenance and dedupe_key are required")
        outbound = bool(re.search(r"\b(send|post|email|deploy|install|buy|push)(?:s|ed|ing)?\b",
                                  title + " " + acceptance, re.I))
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT id FROM goals WHERE dedupe_key = ? AND status != 'done'",
                            (dedupe_key,)).fetchone():
                return None
            cur = conn.execute(
                "INSERT INTO goals (title, acceptance, provenance, priority, dedupe_key, needs_owner, status) "
                "VALUES (?, ?, ?, ?, ?, ?, 'proposed')",
                (title, acceptance, provenance, priority, dedupe_key, int(outbound)))
            conn.commit()
            return int(cur.lastrowid)

    def proposals(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(
                f"SELECT {_GOAL_COLUMNS} FROM goals WHERE status = 'proposed' ORDER BY id")]

    def list_goals(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(f"SELECT {_GOAL_COLUMNS} FROM goals ORDER BY priority DESC, id ASC")]

    def approve(self, goal_id: int, *, yes_outbound: bool = False) -> None:
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE goals SET status = 'open' WHERE id = ? AND status = 'proposed' "
                "AND (needs_owner = 0 OR ?)", (goal_id, int(yes_outbound)))
            if not cur.rowcount:
                raise ValueError("proposal missing, already decided, or requires --yes-outbound")
            conn.commit()

    def reject(self, goal_id: int, reason: str) -> None:
        if not reason.strip():
            raise ValueError("reason is required")
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE goals SET status = 'blocked', blocker = ?, lease_until = NULL "
                "WHERE id = ? AND status = 'proposed'", (reason, goal_id))
            if not cur.rowcount:
                raise ValueError("proposal missing or already decided")
            conn.commit()

    def trim_proposals(self, cap: int = 20) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE goals SET status = 'blocked', blocker = 'stale' WHERE id IN "
                "(SELECT id FROM goals WHERE status = 'proposed' ORDER BY id DESC LIMIT -1 OFFSET ?)",
                (cap,))
            conn.commit()

    def get(self, goal_id: int) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                f"SELECT {_GOAL_COLUMNS} FROM goals WHERE id = ?", (goal_id,)
            ).fetchone()
        return None if row is None else dict(row)

    def lease(self, now: float, ttl: float) -> dict[str, Any] | None:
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
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE goals SET status = 'blocked', blocker = ?, lease_until = ? WHERE id = ?",
                (reason, now + cooldown_s, goal_id),
            )
            conn.commit()
            if cur.rowcount == 0:
                raise ValueError(f"unknown goal id: {goal_id}")

    def release(self, goal_id: int) -> None:
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE goals SET status = 'open', lease_until = NULL, blocker = NULL WHERE id = ? AND (status = 'leased' OR (status = 'blocked' AND lease_until IS NOT NULL))",
                (goal_id,),
            )
            conn.commit()
            if cur.rowcount == 0:
                raise ValueError(f"unknown goal id: {goal_id}")

    def reap(self, now: float) -> list[dict[str, Any]]:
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
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(tokens), 0) FROM budget WHERE day = ?", (day,)
            ).fetchone()
        return int(daily_cap) - int(row[0])
