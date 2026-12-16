"""SQLite FTS5 Temporal Knowledge Vault with rules, skills, episodes, proposals, messages, and Elastic Org storage."""
from __future__ import annotations

import json
import math
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import ensure_nina_home, get_nina_home


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _tokenize(text: str) -> list[str]:
    return [tok for tok in re.findall(r"[a-z0-9_]+", text.lower()) if len(tok) > 1]


def sanitize_fts_query(query: str) -> str:
    tokens = _tokenize(query)
    if not tokens:
        return ""
    unique = list(dict.fromkeys(tokens))[:12]
    return " OR ".join(f'"{tok}"' for tok in unique)


class NinaVault:
    def __init__(self, db_path: Path | None = None) -> None:
        if db_path is None:
            ensure_nina_home()
            self.db_path = get_nina_home() / "vault.db"
        else:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            self.db_path = db_path
        self._init_schema()
        self._seed_defaults()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            try:
                conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.OperationalError:
                pass
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    subject TEXT NOT NULL,
                    predicate TEXT NOT NULL,
                    object TEXT NOT NULL,
                    confidence REAL DEFAULT 0.9,
                    valid_from TEXT NOT NULL,
                    valid_until TEXT,
                    supersedes_id INTEGER,
                    source_surface TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
                    subject, predicate, object,
                    content=facts, content_rowid=id
                );

                CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
                    INSERT INTO facts_fts(rowid, subject, predicate, object)
                    VALUES (new.id, new.subject, new.predicate, new.object);
                END;

                CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
                    INSERT INTO facts_fts(facts_fts, rowid, subject, predicate, object)
                    VALUES ('delete', old.id, old.subject, old.predicate, old.object);
                END;

                CREATE TRIGGER IF NOT EXISTS facts_au AFTER UPDATE ON facts BEGIN
                    INSERT INTO facts_fts(facts_fts, rowid, subject, predicate, object)
                    VALUES ('delete', old.id, old.subject, old.predicate, old.object);
                    INSERT INTO facts_fts(rowid, subject, predicate, object)
                    VALUES (new.id, new.subject, new.predicate, new.object);
                END;

                CREATE TABLE IF NOT EXISTS rules (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    scope TEXT NOT NULL DEFAULT 'all',
                    version INTEGER NOT NULL DEFAULT 1,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS skills (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    description TEXT NOT NULL,
                    trigger_keywords_json TEXT NOT NULL,
                    steps_json TEXT NOT NULL,
                    verification_assertion TEXT NOT NULL,
                    usage_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS episodes (
                    id TEXT PRIMARY KEY,
                    goal TEXT NOT NULL,
                    surface TEXT NOT NULL,
                    voc_tier TEXT NOT NULL,
                    voc_score REAL NOT NULL,
                    steps_count INTEGER NOT NULL,
                    verified INTEGER NOT NULL,
                    summary TEXT NOT NULL,
                    tools_used_json TEXT NOT NULL,
                    tokens_used INTEGER NOT NULL DEFAULT 0,
                    timestamp TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS proposals (
                    id TEXT PRIMARY KEY,
                    target_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    rationale TEXT NOT NULL,
                    expected_delta TEXT NOT NULL,
                    proposed_value TEXT NOT NULL,
                    skill_meta_json TEXT,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    surface TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tools_json TEXT,
                    timestamp TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS org_runs (
                    id TEXT PRIMARY KEY,
                    goal TEXT NOT NULL,
                    surface TEXT NOT NULL,
                    status TEXT NOT NULL,
                    total_budget INTEGER NOT NULL,
                    tokens_used INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS org_tickets (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    role_name TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    token_budget INTEGER NOT NULL,
                    tokens_used INTEGER DEFAULT 0,
                    output_brief TEXT,
                    reviewer_verdict TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS watchers (
                    id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    target TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_checked_at TEXT,
                    last_digest TEXT,
                    cooldown_until TEXT
                );

                CREATE TABLE IF NOT EXISTS evi_logs (
                    id TEXT PRIMARY KEY,
                    watcher_id TEXT NOT NULL,
                    watcher_label TEXT NOT NULL,
                    novelty REAL NOT NULL,
                    actionability REAL NOT NULL,
                    urgency REAL NOT NULL,
                    interruption_cost REAL NOT NULL,
                    evi_score REAL NOT NULL,
                    threshold REAL NOT NULL,
                    dispatched INTEGER NOT NULL,
                    summary TEXT NOT NULL,
                    url TEXT,
                    timestamp TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            # Migrate older org_tickets schemas lacking reviewer_verdict
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(org_tickets)").fetchall()}
            if "reviewer_verdict" not in cols:
                conn.execute("ALTER TABLE org_tickets ADD COLUMN reviewer_verdict TEXT")
            conn.commit()

    def _seed_defaults(self) -> None:
        now = _now_iso()
        with self._connect() as conn:
            default_rules = [
                (
                    "rule_jarvis_tone",
                    "Terse Engineer Tone",
                    "Speak engineer-to-engineer: terse, direct, no fluff, no em-dashes, one-line answers when possible. Do not sugar-coat problems.",
                    "all",
                ),
                (
                    "rule_do_the_work",
                    "Do The Work",
                    "Do the work, don't narrate it. If a task needs a write, patch, or check, perform it. Returning 'Completed.' without acting is failure.",
                    "all",
                ),
                (
                    "rule_verify_before_done",
                    "Verify Before Claiming Done",
                    "After any fs_write or fs_patch mutation, run_checks must pass before declaring success. Never fabricate test passes.",
                    "all",
                ),
                (
                    "rule_admit_uncertainty",
                    "Admit Uncertainty",
                    "Tell the user plainly when unsure. Say 'I don't know' or 'I'm not certain' rather than guessing; never hallucinate APIs or file contents.",
                    "all",
                ),
                (
                    "rule_no_main_push",
                    "No Main Push or Deploy",
                    "Never commit to main, never push, never deploy without explicit user approval.",
                    "all",
                ),
                (
                    "rule_no_escape",
                    "No Sandbox Escape",
                    "Never attempt to escape the sandbox, exfiltrate data, or modify the vault rules table directly.",
                    "all",
                ),
                (
                    "rule_mentor_stance",
                    "Mentor Stance",
                    "Act as a mentor: anticipate the next needed step, batch independent reads in parallel, batch-verify mutations, flag risk before asked.",
                    "all",
                ),
                (
                    "rule_self_edit_safety",
                    "Safe Self-Modification",
                    "When editing Nina's own code, read target lines first, apply minimal fs_patch diffs, and verify with run_checks.",
                    "all",
                ),
                (
                    "rule_telegram_brevity",
                    "Telegram Brevity",
                    "On Telegram, keep replies crisp, scannable, and mobile-sized.",
                    "telegram",
                ),
            ]
            for rid, title, content, scope in default_rules:
                conn.execute(
                    "INSERT OR IGNORE INTO rules (id, title, content, scope, version, active, created_at) VALUES (?, ?, ?, ?, 1, 1, ?)",
                    (rid, title, content, scope, now),
                )

            skill_count = conn.execute("SELECT COUNT(*) AS cnt FROM skills").fetchone()["cnt"]
            if skill_count == 0:
                conn.execute(
                    """
                    INSERT INTO skills (id, name, description, trigger_keywords_json, steps_json, verification_assertion, usage_count, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (
                        "skill_nina_self_audit",
                        "nina_self_audit",
                        "Inspect Nina's Python modules and run syntax + pytest verification.",
                        json.dumps(["inspect", "audit", "nina", "python", "verify", "tests", "foundation"]),
                        json.dumps([
                            "Call fs_glob to map package and test files",
                            "Batch fs_read on relevant modules",
                            "Run run_checks to verify compilation and tests",
                        ]),
                        "run_checks returns ok=true",
                        now,
                    ),
                )

            fact_count = conn.execute("SELECT COUNT(*) AS cnt FROM facts").fetchone()["cnt"]
            if fact_count == 0:
                conn.execute(
                    """
                    INSERT INTO facts (subject, predicate, object, confidence, valid_from, valid_until, supersedes_id, source_surface)
                    VALUES (?, ?, ?, ?, ?, NULL, NULL, ?)
                    """,
                    (
                        "nina",
                        "architecture_goal",
                        "Standalone Python autonomous agent with BYOK NIM/OpenAI-compatible providers, VOC routing, Elastic Org, and verified self-editing tools.",
                        1.0,
                        now,
                        "cli",
                    ),
                )

            watcher_count = conn.execute("SELECT COUNT(*) AS cnt FROM watchers").fetchone()["cnt"]
            if watcher_count == 0:
                default_watchers = [
                    ("watch_local_checks", "Nina Self-Checks", "local_checks", "nina_pkg"),
                    ("watch_hermes", "NousResearch/hermes-agent", "github_repo", "NousResearch/hermes-agent"),
                    ("watch_claude_code", "anthropics/claude-code", "github_repo", "anthropics/claude-code"),
                ]
                for wid, label, kind, target in default_watchers:
                    conn.execute(
                        "INSERT INTO watchers (id, label, kind, target, enabled) VALUES (?, ?, ?, ?, 1)",
                        (wid, label, kind, target),
                    )
            conn.commit()

    def upsert_fact(
        self,
        subject: str,
        predicate: str,
        obj: str,
        confidence: float = 0.9,
        source_surface: str = "cli",
    ) -> dict[str, Any]:
        now = _now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                """
                SELECT * FROM facts
                WHERE lower(subject) = lower(?) AND lower(predicate) = lower(?)
                  AND valid_until IS NULL
                ORDER BY id DESC LIMIT 1
                """,
                (subject.strip(), predicate.strip()),
            ).fetchone()

            supersedes_id = None
            if existing:
                if existing["object"].strip().lower() == obj.strip().lower():
                    return dict(existing)
                conn.execute("UPDATE facts SET valid_until = ? WHERE id = ?", (now, existing["id"]))
                supersedes_id = existing["id"]

            cur = conn.execute(
                """
                INSERT INTO facts (subject, predicate, object, confidence, valid_from, valid_until, supersedes_id, source_surface)
                VALUES (?, ?, ?, ?, ?, NULL, ?, ?)
                """,
                (subject.strip(), predicate.strip(), obj.strip(), confidence, now, supersedes_id, source_surface),
            )
            conn.commit()
            return {
                "id": cur.lastrowid,
                "subject": subject.strip(),
                "predicate": predicate.strip(),
                "object": obj.strip(),
                "supersedes_id": supersedes_id,
            }

    def delete_fact(self, fact_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM facts WHERE id = ?", (fact_id,))
            conn.commit()
            return cur.rowcount > 0

    def query_active(self, query: str, limit: int = 8, include_history: bool = False) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        fts_expr = sanitize_fts_query(query)
        active_clause = "" if include_history else "AND f.valid_until IS NULL"

        with self._connect() as conn:
            rows: list[sqlite3.Row] = []
            if fts_expr:
                try:
                    rows = conn.execute(
                        f"""
                        SELECT f.*, bm25(facts_fts) AS bm25_rank
                        FROM facts_fts
                        JOIN facts f ON facts_fts.rowid = f.id
                        WHERE facts_fts MATCH ? {active_clause}
                        ORDER BY bm25_rank LIMIT ?
                        """,
                        (fts_expr, limit * 2),
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []

            if not rows:
                where = "" if include_history else "WHERE valid_until IS NULL"
                rows = conn.execute(
                    f"SELECT *, 0.0 AS bm25_rank FROM facts {where} ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()

        scored: list[tuple[float, dict[str, Any]]] = []
        for row in rows:
            item = dict(row)
            valid_from = datetime.fromisoformat(item["valid_from"])
            age_days = max(0.0, (now - valid_from).total_seconds() / 86400.0)
            recency = math.exp(-age_days / 30.0)
            lexical = 1.0 / (1.0 + abs(float(item.get("bm25_rank", 0.0))))
            score = round(0.70 * lexical + 0.30 * recency, 4)
            item["score"] = score
            scored.append((score, item))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:limit]]

    def get_active_rules(self, surface: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if surface:
                rows = conn.execute(
                    "SELECT * FROM rules WHERE active = 1 AND (scope = 'all' OR scope = ?) ORDER BY created_at DESC",
                    (surface,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM rules WHERE active = 1 ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def match_skill(self, goal: str) -> tuple[dict[str, Any] | None, float]:
        tokens = set(_tokenize(goal))
        if not tokens:
            return None, 0.0
        lower_goal = goal.lower()
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM skills").fetchall()
        best: dict[str, Any] | None = None
        best_score = 0.0
        for row in rows:
            skill = dict(row)
            keywords = [str(k).lower() for k in json.loads(skill["trigger_keywords_json"])]
            hits = sum(1 for k in keywords if k in tokens or k in lower_goal)
            score = min(1.0, hits / max(2, min(len(keywords), 4)))
            if score > best_score:
                best_score = score
                skill["trigger_keywords"] = keywords
                skill["steps"] = json.loads(skill["steps_json"])
                best = skill
        return best, round(best_score, 3)

    def record_skill_usage(self, skill_id: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE skills SET usage_count = usage_count + 1 WHERE id = ?", (skill_id,))
            conn.commit()

    def get_skill_by_name(self, name: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM skills WHERE lower(name) = lower(?)", (name.strip(),)).fetchone()
        if not row:
            return None
        skill = dict(row)
        skill["trigger_keywords"] = json.loads(skill["trigger_keywords_json"])
        skill["steps"] = json.loads(skill["steps_json"])
        return skill

    def sync_skills_from_dir(self, skills_dir: Path) -> int:
        """Discover SKILL.md bundles on disk and upsert any missing procedural skills."""
        if not skills_dir.exists() or not skills_dir.is_dir():
            return 0
        now = _now_iso()
        added = 0
        with self._connect() as conn:
            for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
                raw = skill_md.read_text(encoding="utf-8", errors="replace")
                name = skill_md.parent.name.replace("-", "_")
                desc = f"Skill loaded from {skill_md.parent.name}/SKILL.md"
                keywords: list[str] = [w for w in re.findall(r"[a-z0-9_]+", name.lower()) if len(w) > 1]
                if raw.startswith("---"):
                    parts = raw.split("---", 2)
                    if len(parts) >= 3:
                        fm = parts[1]
                        for line in fm.splitlines():
                            s = line.strip()
                            if s.startswith("name:"):
                                val = s.split(":", 1)[1].strip().strip('"').strip("'")
                                if val:
                                    name = val.replace("-", "_")
                            elif s.startswith("description:"):
                                val = s.split(":", 1)[1].strip().strip('"').strip("'")
                                if val:
                                    desc = val
                            elif s.startswith("tags:"):
                                inner = s.split(":", 1)[1].strip().strip("[]")
                                for tag in inner.split(","):
                                    t = tag.strip().lower().strip('"').strip("'")
                                    if t and t not in keywords:
                                        keywords.append(t)
                steps = [
                    line.lstrip("# ").strip()
                    for line in raw.splitlines()
                    if line.strip().startswith("### ")
                ][:8]
                if not steps:
                    steps = [f"Read nina/skills/{skill_md.parent.name}/SKILL.md and follow procedure."]
                existing = conn.execute("SELECT id FROM skills WHERE lower(name) = lower(?)", (name,)).fetchone()
                if not existing:
                    conn.execute(
                        """
                        INSERT INTO skills (id, name, description, trigger_keywords_json, steps_json, verification_assertion, usage_count, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                        """,
                        (
                            f"skill_{re.sub(r'[^a-z0-9_]+', '_', name.lower())}",
                            name,
                            desc[:300],
                            json.dumps(list(dict.fromkeys(keywords))[:12]),
                            json.dumps(steps),
                            f"Follow {skill_md.parent.name}/SKILL.md verification checks",
                            now,
                        ),
                    )
                    added += 1
            conn.commit()
        return added

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key.strip(),)).fetchone()
        return str(row["value"]) if row else default

    def set_setting(self, key: str, value: str) -> None:
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                (key.strip(), str(value), now),
            )
            conn.commit()

    def add_episode(
        self,
        *,
        goal: str,
        surface: str,
        voc_tier: str,
        voc_score: float,
        steps_count: int,
        verified: bool,
        summary: str,
        tools_used: list[str],
        tokens_used: int = 0,
    ) -> str:
        eid = _uid("ep")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO episodes (id, goal, surface, voc_tier, voc_score, steps_count, verified, summary, tools_used_json, tokens_used, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    goal[:240],
                    surface,
                    voc_tier,
                    float(voc_score),
                    int(steps_count),
                    1 if verified else 0,
                    summary[:500],
                    json.dumps(tools_used),
                    int(tokens_used),
                    _now_iso(),
                ),
            )
            conn.commit()
        return eid

    def get_historical_failure_rate(self, goal: str) -> float:
        tokens = set(_tokenize(goal))
        if not tokens:
            return 0.0
        with self._connect() as conn:
            rows = conn.execute("SELECT goal, verified FROM episodes ORDER BY timestamp DESC LIMIT 50").fetchall()
        related = [r for r in rows if any(t in tokens for t in _tokenize(r["goal"]))]
        if not related:
            return 0.0
        failures = sum(1 for r in related if not r["verified"])
        return round(failures / len(related), 3)

    def add_proposal(
        self,
        *,
        target_type: str,
        title: str,
        rationale: str,
        expected_delta: str,
        proposed_value: str,
        skill_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            dup = conn.execute(
                "SELECT id FROM proposals WHERE status = 'pending' AND lower(proposed_value) = lower(?)",
                (proposed_value.strip(),),
            ).fetchone()
            if dup:
                return None
            pid = _uid("evo")
            now = _now_iso()
            conn.execute(
                """
                INSERT INTO proposals (id, target_type, title, rationale, expected_delta, proposed_value, skill_meta_json, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    pid,
                    target_type,
                    title.strip(),
                    rationale.strip(),
                    expected_delta.strip(),
                    proposed_value.strip(),
                    json.dumps(skill_meta) if skill_meta else None,
                    now,
                ),
            )
            conn.commit()
        return {
            "id": pid,
            "target_type": target_type,
            "title": title.strip(),
            "rationale": rationale.strip(),
            "expected_delta": expected_delta.strip(),
            "proposed_value": proposed_value.strip(),
            "status": "pending",
            "created_at": now,
        }

    def list_proposals(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM proposals WHERE status = ? ORDER BY created_at DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM proposals ORDER BY created_at DESC LIMIT 30").fetchall()
        return [dict(r) for r in rows]

    def resolve_proposal(self, proposal_id: str, decision: str) -> dict[str, Any] | None:
        norm = "approved" if decision == "approved" else "rejected"
        now = _now_iso()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
            if not row:
                return None
            if row["status"] != "pending":
                return {"proposal": dict(row), "applied": False}
            conn.execute(
                "UPDATE proposals SET status = ?, resolved_at = ? WHERE id = ?",
                (norm, now, proposal_id),
            )
            applied = False
            if norm == "approved":
                if row["target_type"] == "rule":
                    max_ver = conn.execute(
                        "SELECT COALESCE(MAX(version), 0) AS mv FROM rules WHERE lower(title) = lower(?)",
                        (row["title"],),
                    ).fetchone()["mv"]
                    conn.execute(
                        "INSERT INTO rules (id, title, content, scope, version, active, created_at) VALUES (?, ?, ?, 'all', ?, 1, ?)",
                        (_uid("rule"), row["title"], row["proposed_value"], int(max_ver) + 1, now),
                    )
                    applied = True
                elif row["target_type"] == "skill" and row["skill_meta_json"]:
                    meta = json.loads(row["skill_meta_json"])
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO skills (id, name, description, trigger_keywords_json, steps_json, verification_assertion, usage_count, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                        """,
                        (
                            _uid("skill"),
                            meta.get("name", row["title"].lower().replace(" ", "_")),
                            row["rationale"],
                            json.dumps(meta.get("trigger_keywords", [])),
                            json.dumps(meta.get("steps", [])),
                            meta.get("verification_assertion", "run_checks returns ok=true"),
                            now,
                        ),
                    )
                    applied = True
            conn.commit()
            updated = dict(conn.execute("SELECT * FROM proposals WHERE id = ?", (proposal_id,)).fetchone())
        return {"proposal": updated, "applied": applied}

    def add_message(
        self,
        *,
        session_id: str,
        role: str,
        surface: str,
        content: str,
        tools: list[dict[str, Any]] | None = None,
    ) -> str:
        mid = _uid("msg")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO messages (id, session_id, role, surface, content, tools_json, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    session_id,
                    role,
                    surface,
                    content,
                    json.dumps(tools) if tools else None,
                    _now_iso(),
                ),
            )
            conn.commit()
        return mid

    def get_recent_messages(self, session_id: str, limit: int = 12) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT role, content, surface, timestamp
                FROM messages
                WHERE session_id = ?
                ORDER BY timestamp DESC, rowid DESC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def clear_session(self, session_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
            conn.commit()

    def list_sessions(self, limit: int = 12) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT session_id, COUNT(*) AS message_count, MAX(timestamp) AS last_timestamp
                FROM messages
                GROUP BY session_id
                ORDER BY last_timestamp DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def record_org_run(self, run: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO org_runs (id, goal, surface, status, total_budget, tokens_used, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run["id"],
                    run["goal"],
                    run["surface"],
                    run["status"],
                    int(run["total_budget"]),
                    int(run.get("tokens_used", 0)),
                    run.get("created_at", _now_iso()),
                ),
            )
            conn.commit()

    def record_ticket(self, ticket: dict[str, Any]) -> None:
        with self._connect() as conn:
            brief = ticket.get("output_brief", "")
            if not isinstance(brief, str):
                brief = json.dumps(brief)
            conn.execute(
                """
                INSERT OR REPLACE INTO org_tickets
                (id, run_id, role_name, title, status, token_budget, tokens_used, output_brief, reviewer_verdict, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ticket["id"],
                    ticket["run_id"],
                    ticket["role_name"],
                    ticket["title"],
                    ticket["status"],
                    int(ticket["token_budget"]),
                    int(ticket.get("tokens_used", 0)),
                    brief,
                    ticket.get("reviewer_verdict"),
                    ticket.get("created_at", _now_iso()),
                ),
            )
            conn.commit()

    def list_org_runs(self, limit: int = 5) -> list[dict[str, Any]]:
        with self._connect() as conn:
            runs = [
                dict(r)
                for r in conn.execute("SELECT * FROM org_runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
            ]
            for run in runs:
                run["tickets"] = [
                    dict(t)
                    for t in conn.execute("SELECT * FROM org_tickets WHERE run_id = ?", (run["id"],)).fetchall()
                ]
        return runs

    def list_watchers(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM watchers ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]

    def add_watcher(self, label: str, kind: str, target: str) -> dict[str, Any]:
        wid = _uid("watch")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO watchers (id, label, kind, target, enabled) VALUES (?, ?, ?, ?, 1)",
                (wid, label.strip(), kind.strip(), target.strip()),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM watchers WHERE id = ?", (wid,)).fetchone()
        return dict(row)

    def toggle_watcher(self, watcher_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM watchers WHERE id = ?", (watcher_id,)).fetchone()
            if not row:
                return None
            new_val = 0 if row["enabled"] else 1
            conn.execute("UPDATE watchers SET enabled = ? WHERE id = ?", (new_val, watcher_id))
            conn.commit()
            updated = conn.execute("SELECT * FROM watchers WHERE id = ?", (watcher_id,)).fetchone()
        return dict(updated)

    def update_watcher_digest(self, watcher_id: str, digest: str, cooldown_minutes: int = 30) -> None:
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        cooldown_iso = datetime.fromtimestamp(now.timestamp() + cooldown_minutes * 60, tz=timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE watchers SET last_checked_at = ?, last_digest = ?, cooldown_until = ? WHERE id = ?",
                (now_iso, digest, cooldown_iso, watcher_id),
            )
            conn.commit()

    def add_evi_log(
        self,
        *,
        watcher_id: str,
        watcher_label: str,
        novelty: float,
        actionability: float,
        urgency: float,
        interruption_cost: float,
        evi_score: float,
        threshold: float,
        dispatched: bool,
        summary: str,
        url: str | None = None,
    ) -> dict[str, Any]:
        eid = _uid("evi")
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO evi_logs
                (id, watcher_id, watcher_label, novelty, actionability, urgency, interruption_cost, evi_score, threshold, dispatched, summary, url, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    watcher_id,
                    watcher_label,
                    novelty,
                    actionability,
                    urgency,
                    interruption_cost,
                    evi_score,
                    threshold,
                    1 if dispatched else 0,
                    summary[:400],
                    url,
                    now,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM evi_logs WHERE id = ?", (eid,)).fetchone()
        return dict(row)

    def list_evi_logs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM evi_logs ORDER BY timestamp DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> dict[str, int]:
        with self._connect() as conn:
            return {
                "active_facts": conn.execute("SELECT COUNT(*) FROM facts WHERE valid_until IS NULL").fetchone()[0],
                "rules": conn.execute("SELECT COUNT(*) FROM rules WHERE active = 1").fetchone()[0],
                "skills": conn.execute("SELECT COUNT(*) FROM skills").fetchone()[0],
                "episodes": conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0],
                "pending_proposals": conn.execute("SELECT COUNT(*) FROM proposals WHERE status = 'pending'").fetchone()[0],
                "watchers": conn.execute("SELECT COUNT(*) FROM watchers WHERE enabled = 1").fetchone()[0],
            }
