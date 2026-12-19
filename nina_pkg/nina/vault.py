"""SQLite FTS5 Temporal Knowledge Vault with rules, skills, episodes, proposals, messages, and Elastic Org storage."""
from __future__ import annotations

import json
import math
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .config import ensure_nina_home, get_nina_home


@runtime_checkable
class VaultStore(Protocol):
    """Backend-agnostic persistence contract (SQLite WAL locally, PostgreSQL for multi-host scale)."""

    def upsert_fact(
        self, subject: str, predicate: str, obj: str, confidence: float = 0.9, source_surface: str = "cli"
    ) -> dict[str, Any]: ...
    def query_active(self, query: str, limit: int = 8, include_history: bool = False) -> list[dict[str, Any]]: ...
    def get_active_rules(self, surface: str | None = None) -> list[dict[str, Any]]: ...
    def add_message(
        self, *, session_id: str, role: str, surface: str, content: str, tools: list[dict[str, Any]] | None = None
    ) -> str: ...
    def get_recent_messages(self, session_id: str, limit: int = 12) -> list[dict[str, Any]]: ...
    def list_sessions(self, limit: int = 12) -> list[dict[str, Any]]: ...
    def stats(self) -> dict[str, int]: ...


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
                    eval_score REAL NOT NULL DEFAULT 1.0,
                    eval_flags_json TEXT NOT NULL DEFAULT '[]',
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

                CREATE TABLE IF NOT EXISTS backlog_tickets (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    rationale TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    priority INTEGER NOT NULL DEFAULT 2,
                    pillar TEXT NOT NULL DEFAULT 'harness',
                    acceptance_criteria TEXT NOT NULL DEFAULT '',
                    source_digest_id TEXT,
                    branch_name TEXT,
                    verification_evidence TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT
                );

                CREATE TABLE IF NOT EXISTS digests (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    raw_text TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    items_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS provider_cooldowns (
                    provider TEXT PRIMARY KEY,
                    model TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL,
                    cooldown_until REAL NOT NULL,
                    consecutive_failures INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS kb_chunks (
                    id TEXT PRIMARY KEY,
                    doc_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    embedding_json TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS kb_chunks_fts USING fts5(
                    title, source, content,
                    content=kb_chunks, content_rowid=rowid
                );

                CREATE TRIGGER IF NOT EXISTS kb_chunks_ai AFTER INSERT ON kb_chunks BEGIN
                    INSERT INTO kb_chunks_fts(rowid, title, source, content)
                    VALUES (new.rowid, new.title, new.source, new.content);
                END;

                CREATE TRIGGER IF NOT EXISTS kb_chunks_ad AFTER DELETE ON kb_chunks BEGIN
                    INSERT INTO kb_chunks_fts(kb_chunks_fts, rowid, title, source, content)
                    VALUES ('delete', old.rowid, old.title, old.source, old.content);
                END;

                CREATE TRIGGER IF NOT EXISTS kb_chunks_au AFTER UPDATE ON kb_chunks BEGIN
                    INSERT INTO kb_chunks_fts(kb_chunks_fts, rowid, title, source, content)
                    VALUES ('delete', old.rowid, old.title, old.source, old.content);
                    INSERT INTO kb_chunks_fts(rowid, title, source, content)
                    VALUES (new.rowid, new.title, new.source, new.content);
                END;

                CREATE TABLE IF NOT EXISTS run_checkpoints (
                    id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    snapshot_path TEXT NOT NULL,
                    git_branch TEXT NOT NULL DEFAULT '',
                    git_head TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            # Migrate older org_tickets schemas lacking reviewer_verdict
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(org_tickets)").fetchall()}
            if "reviewer_verdict" not in cols:
                conn.execute("ALTER TABLE org_tickets ADD COLUMN reviewer_verdict TEXT")
            # Migrate older backlog_tickets schemas lacking runway fields
            bcols = {row["name"] for row in conn.execute("PRAGMA table_info(backlog_tickets)").fetchall()}
            for col_name, col_def in (
                ("priority", "INTEGER NOT NULL DEFAULT 2"),
                ("pillar", "TEXT NOT NULL DEFAULT 'harness'"),
                ("acceptance_criteria", "TEXT NOT NULL DEFAULT ''"),
                ("source_digest_id", "TEXT"),
                ("branch_name", "TEXT"),
                ("verification_evidence", "TEXT"),
                ("updated_at", "TEXT"),
            ):
                if col_name not in bcols:
                    conn.execute(f"ALTER TABLE backlog_tickets ADD COLUMN {col_name} {col_def}")
            ecols = {row["name"] for row in conn.execute("PRAGMA table_info(episodes)").fetchall()}
            for col_name, col_def in (
                ("eval_score", "REAL NOT NULL DEFAULT 1.0"),
                ("eval_flags_json", "TEXT NOT NULL DEFAULT '[]'"),
            ):
                if col_name not in ecols:
                    conn.execute(f"ALTER TABLE episodes ADD COLUMN {col_name} {col_def}")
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
                    ("watch_workspace_drift", "Workspace Drift & Instinct", "workspace_drift", "."),
                    ("watch_daily_checkin", "Evening Digest & Runway Check-In", "daily_checkin", "pillars:harness,research,personal"),
                    ("watch_hermes", "NousResearch/hermes-agent", "github_repo", "NousResearch/hermes-agent"),
                    ("watch_claude_code", "anthropics/claude-code", "github_repo", "anthropics/claude-code"),
                ]
                for wid, label, kind, target in default_watchers:
                    conn.execute(
                        "INSERT INTO watchers (id, label, kind, target, enabled) VALUES (?, ?, ?, ?, 1)",
                        (wid, label, kind, target),
                    )
            conn.execute(
                "INSERT OR IGNORE INTO watchers (id, label, kind, target, enabled) VALUES (?, ?, ?, ?, 1)",
                ("watch_workspace_drift", "Workspace Drift & Instinct", "workspace_drift", "."),
            )

            backlog_count = conn.execute("SELECT COUNT(*) AS cnt FROM backlog_tickets").fetchone()["cnt"]
            if backlog_count == 0:
                default_backlog = [
                    (
                        "ticket_runway_litellm_proxy",
                        "Benchmark LiteLLM / Bifrost / Claude Code Router failover",
                        "routing",
                        "harness",
                        1,
                        "Compare latency and 429 rollover across NIM, Gemini, OpenRouter, and Claude Code Router.",
                        "Document benchmark matrix and verify automatic fallback on simulated 429.",
                    ),
                    (
                        "ticket_hybrid_vector_kb",
                        "Scale Knowledge Base with sqlite-vec / LanceDB adapter",
                        "memory",
                        "memory",
                        2,
                        "Add embedding sync and evaluate LanceDB once kb_chunks grows past 50k entries.",
                        "Hybrid RRF search returns relevant chunks with latency < 50ms.",
                    ),
                    (
                        "ticket_channel_adapters",
                        "Wire live Viber, WhatsApp, and Twilio SMS webhook verifiers",
                        "integration",
                        "channels",
                        2,
                        "Extend ChannelEnvelope adapters with signature validation for mobile messaging apps.",
                        "Inbound webhook payloads normalize to ChannelEnvelope and return verified responses.",
                    ),
                    (
                        "ticket_mcp_ecosystem",
                        "Configure curated MCP stdio presets (GitHub, Calendar, Local Tools)",
                        "integration",
                        "ecosystem",
                        3,
                        "Provide ready-to-enable MCP templates via external_call instead of bespoke scrapers.",
                        "nina doctor / external_call list validates configured MCP targets.",
                    ),
                ]
                for tid, title, cat, pillar, prio, rationale, criteria in default_backlog:
                    conn.execute(
                        """
                        INSERT INTO backlog_tickets
                        (id, title, category, rationale, status, priority, pillar, acceptance_criteria, created_at, updated_at)
                        VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?)
                        """,
                        (tid, title, cat, rationale, prio, pillar, criteria, now, now),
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
        eval_score: float = 1.0,
        eval_flags: list[str] | None = None,
    ) -> str:
        eid = _uid("ep")
        flags = [str(f) for f in (eval_flags or [])]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO episodes (id, goal, surface, voc_tier, voc_score, steps_count, verified, summary, tools_used_json, tokens_used, eval_score, eval_flags_json, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    round(max(0.0, min(1.0, float(eval_score))), 3),
                    json.dumps(flags),
                    _now_iso(),
                ),
            )
            conn.commit()
        return eid

    def list_episodes(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM episodes ORDER BY timestamp DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["tools_used"] = json.loads(item.get("tools_used_json") or "[]")
            except Exception:
                item["tools_used"] = []
            try:
                item["eval_flags"] = json.loads(item.get("eval_flags_json") or "[]")
            except Exception:
                item["eval_flags"] = []
            out.append(item)
        return out

    def query_relevant_episodes(self, goal: str, limit: int = 3) -> list[dict[str, Any]]:
        tokens = set(_tokenize(goal))
        recent = self.list_episodes(limit=60)
        if not recent:
            return []
        if not tokens:
            return recent[:limit]
        scored: list[tuple[float, dict[str, Any]]] = []
        for idx, ep in enumerate(recent):
            ep_tokens = set(_tokenize(f"{ep.get('goal', '')} {ep.get('summary', '')}"))
            overlap = len(tokens & ep_tokens)
            if overlap == 0:
                continue
            jaccard = overlap / max(1, len(tokens | ep_tokens))
            recency_bonus = max(0.0, 0.25 * (1.0 - idx / 60.0))
            scored.append((round(jaccard + recency_bonus, 4), ep))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [ep for _, ep in scored[:limit]]

    def eval_summary(self, limit: int = 30) -> dict[str, Any]:
        eps = self.list_episodes(limit=limit)
        if not eps:
            return {
                "total": 0,
                "verified_count": 0,
                "pass_rate": 1.0,
                "avg_eval_score": 1.0,
                "recent_flags": {},
                "consecutive_failures": 0,
            }
        verified_count = sum(1 for ep in eps if ep.get("verified"))
        scores = [float(ep.get("eval_score", 1.0) or 0.0) for ep in eps]
        flag_counts: dict[str, int] = {}
        for ep in eps:
            for fl in ep.get("eval_flags") or []:
                flag_counts[fl] = flag_counts.get(fl, 0) + 1
        consec_failures = 0
        for ep in eps:
            if not ep.get("verified") or float(ep.get("eval_score", 1.0) or 0.0) < 0.6:
                consec_failures += 1
            else:
                break
        return {
            "total": len(eps),
            "verified_count": verified_count,
            "pass_rate": round(verified_count / len(eps), 3),
            "avg_eval_score": round(sum(scores) / len(scores), 3),
            "recent_flags": dict(sorted(flag_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
            "consecutive_failures": consec_failures,
        }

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

    def get_evi_bias(self, watcher_id: str) -> float:
        raw = self.get_setting(f"evi_bias:{watcher_id}", "0.0")
        try:
            return max(-0.25, min(0.25, float(raw)))
        except (TypeError, ValueError):
            return 0.0

    def record_evi_feedback(self, evi_log_id: str, decision: str) -> dict[str, Any] | None:
        clean = "act" if decision == "act" else "dismiss"
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM evi_logs WHERE id = ?", (evi_log_id,)).fetchone()
        if not row:
            return None
        wid = str(row["watcher_id"])
        delta = 0.06 if clean == "act" else -0.08
        new_bias = round(max(-0.25, min(0.25, self.get_evi_bias(wid) + delta)), 3)
        self.set_setting(f"evi_bias:{wid}", str(new_bias))
        self.set_setting(f"evi_feedback:{evi_log_id}", clean)
        return {"id": evi_log_id, "watcher_id": wid, "decision": clean, "bias": new_bias}

    def list_evi_feedback_map(self) -> dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE 'evi_feedback:%'").fetchall()
        prefix = "evi_feedback:"
        return {str(r["key"])[len(prefix):]: str(r["value"]) for r in rows}

    def list_backlog(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM backlog_tickets WHERE status = ? ORDER BY priority ASC, created_at DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM backlog_tickets ORDER BY CASE status WHEN 'in_progress' THEN 0 WHEN 'queued' THEN 1 WHEN 'blocked' THEN 2 ELSE 3 END, priority ASC, created_at DESC"
                ).fetchall()
        return [dict(r) for r in rows]

    def upsert_backlog_ticket(
        self,
        *,
        title: str,
        category: str = "task",
        rationale: str = "",
        priority: int = 2,
        pillar: str = "harness",
        acceptance_criteria: str = "",
        source_digest_id: str | None = None,
        status: str = "queued",
    ) -> dict[str, Any]:
        clean_title = title.strip()[:140]
        now = _now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM backlog_tickets WHERE lower(title) = lower(?) AND status != 'done' LIMIT 1",
                (clean_title,),
            ).fetchone()
            if existing:
                return dict(existing)
            tid = _uid("tkt")
            conn.execute(
                """
                INSERT INTO backlog_tickets
                (id, title, category, rationale, status, priority, pillar, acceptance_criteria, source_digest_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tid,
                    clean_title,
                    category.strip()[:40] or "task",
                    rationale.strip()[:500],
                    status,
                    max(1, min(5, int(priority))),
                    pillar.strip()[:40] or "harness",
                    acceptance_criteria.strip()[:400],
                    source_digest_id,
                    now,
                    now,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM backlog_tickets WHERE id = ?", (tid,)).fetchone()
        return dict(row)

    def update_backlog_ticket(
        self,
        ticket_id: str,
        *,
        status: str | None = None,
        verification_evidence: str | None = None,
        branch_name: str | None = None,
    ) -> dict[str, Any] | None:
        now = _now_iso()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM backlog_tickets WHERE id = ?", (ticket_id,)).fetchone()
            if not row:
                return None
            new_status = status if status is not None else row["status"]
            new_ev = verification_evidence if verification_evidence is not None else row["verification_evidence"]
            new_br = branch_name if branch_name is not None else row["branch_name"]
            conn.execute(
                """
                UPDATE backlog_tickets
                SET status = ?, verification_evidence = ?, branch_name = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_status, new_ev, new_br, now, ticket_id),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM backlog_tickets WHERE id = ?", (ticket_id,)).fetchone()
        return dict(updated)

    def get_next_backlog_ticket(self, pillar: str | None = None) -> dict[str, Any] | None:
        with self._connect() as conn:
            if pillar:
                row = conn.execute(
                    "SELECT * FROM backlog_tickets WHERE status IN ('queued', 'in_progress') AND lower(pillar) = lower(?) ORDER BY priority ASC, created_at ASC LIMIT 1",
                    (pillar,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM backlog_tickets WHERE status IN ('queued', 'in_progress') ORDER BY CASE status WHEN 'in_progress' THEN 0 ELSE 1 END, priority ASC, created_at ASC LIMIT 1"
                ).fetchone()
        return dict(row) if row else None

    def create_digest(self, title: str, raw_text: str, summary: str, items_count: int) -> dict[str, Any]:
        did = _uid("dig")
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO digests (id, title, raw_text, summary, items_count, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (did, title.strip()[:140], raw_text[:40000], summary.strip()[:1200], int(items_count), now),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM digests WHERE id = ?", (did,)).fetchone()
        return dict(row)

    def list_digests(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, title, summary, items_count, created_at FROM digests ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def set_provider_cooldown(self, provider: str, reason: str, seconds: float = 60.0, model: str = "") -> None:
        import time

        now_epoch = time.time()
        until = now_epoch + max(1.0, float(seconds))
        now_iso = _now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT consecutive_failures FROM provider_cooldowns WHERE provider = ?",
                (provider,),
            ).fetchone()
            failures = int(existing["consecutive_failures"]) + 1 if existing else 1
            conn.execute(
                """
                INSERT OR REPLACE INTO provider_cooldowns
                (provider, model, reason, cooldown_until, consecutive_failures, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (provider.strip(), model.strip(), reason[:200], until, failures, now_iso),
            )
            conn.commit()

    def get_active_cooldowns(self) -> dict[str, dict[str, Any]]:
        import time

        now_epoch = time.time()
        active: dict[str, dict[str, Any]] = {}
        with self._connect() as conn:
            conn.execute("DELETE FROM provider_cooldowns WHERE cooldown_until <= ?", (now_epoch,))
            rows = conn.execute("SELECT * FROM provider_cooldowns").fetchall()
            conn.commit()
        for row in rows:
            active[row["provider"]] = {
                "remaining_s": round(max(0.0, float(row["cooldown_until"]) - now_epoch), 1),
                "reason": row["reason"],
                "model": row["model"],
                "consecutive_failures": row["consecutive_failures"],
            }
        return active

    def clear_provider_cooldown(self, provider: str | None = None) -> None:
        with self._connect() as conn:
            if provider:
                conn.execute("DELETE FROM provider_cooldowns WHERE provider = ?", (provider.strip(),))
            else:
                conn.execute("DELETE FROM provider_cooldowns")
            conn.commit()

    def ingest_document(
        self,
        *,
        source: str,
        title: str,
        text: str,
        chunk_size: int = 900,
        overlap: int = 120,
        embed_fn: Any = None,
    ) -> dict[str, Any]:
        doc_id = _uid("doc")
        clean = (text or "").strip()
        if not clean:
            return {"doc_id": doc_id, "chunks_added": 0}
        step = max(200, chunk_size - overlap)
        slices: list[str] = []
        pos = 0
        while pos < len(clean):
            part = clean[pos : pos + chunk_size].strip()
            if part:
                slices.append(part)
            pos += step
        now = _now_iso()
        added = 0
        with self._connect() as conn:
            for idx, chunk in enumerate(slices[:80]):
                emb_json = None
                if callable(embed_fn):
                    try:
                        vec = embed_fn(chunk)
                        if isinstance(vec, list) and vec:
                            emb_json = json.dumps(vec)
                    except Exception:
                        emb_json = None
                conn.execute(
                    """
                    INSERT INTO kb_chunks (id, doc_id, source, title, content, embedding_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (f"{doc_id}_{idx}", doc_id, source[:160], title[:160], chunk, emb_json, now),
                )
                added += 1
            conn.commit()
        return {"doc_id": doc_id, "chunks_added": added}

    def list_kb_chunks_missing_embeddings(self, limit: int = 80) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, doc_id, source, title, content, created_at FROM kb_chunks WHERE embedding_json IS NULL ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def update_kb_chunk_embedding(self, chunk_id: str, embedding: list[float]) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE kb_chunks SET embedding_json = ? WHERE id = ?",
                (json.dumps([float(x) for x in embedding]), chunk_id),
            )
            conn.commit()

    def search_kb(
        self,
        query: str,
        *,
        limit: int = 6,
        query_embedding: list[float] | None = None,
    ) -> list[dict[str, Any]]:
        fts_expr = sanitize_fts_query(query)
        fts_ranks: dict[str, int] = {}
        chunks_by_id: dict[str, dict[str, Any]] = {}

        with self._connect() as conn:
            if fts_expr:
                try:
                    rows = conn.execute(
                        """
                        SELECT k.id, k.doc_id, k.source, k.title, k.content, k.embedding_json, k.created_at,
                               bm25(kb_chunks_fts) AS bm25_rank
                        FROM kb_chunks_fts
                        JOIN kb_chunks k ON kb_chunks_fts.rowid = k.rowid
                        WHERE kb_chunks_fts MATCH ?
                        ORDER BY bm25_rank LIMIT ?
                        """,
                        (fts_expr, max(10, limit * 3)),
                    ).fetchall()
                    for idx, r in enumerate(rows):
                        item = dict(r)
                        fts_ranks[item["id"]] = idx + 1
                        chunks_by_id[item["id"]] = item
                except sqlite3.OperationalError:
                    pass

            vec_ranks: dict[str, int] = {}
            if query_embedding:
                q_norm = math.sqrt(sum(x * x for x in query_embedding)) or 1.0
                vec_rows = conn.execute(
                    "SELECT id, doc_id, source, title, content, embedding_json, created_at FROM kb_chunks WHERE embedding_json IS NOT NULL ORDER BY created_at DESC LIMIT 400"
                ).fetchall()
                sims: list[tuple[float, dict[str, Any]]] = []
                for r in vec_rows:
                    try:
                        vec = json.loads(r["embedding_json"])
                        if len(vec) != len(query_embedding):
                            continue
                        v_norm = math.sqrt(sum(x * x for x in vec)) or 1.0
                        dot = sum(a * b for a, b in zip(query_embedding, vec))
                        sim = dot / (q_norm * v_norm)
                        item = dict(r)
                        sims.append((sim, item))
                        chunks_by_id.setdefault(item["id"], item)
                    except Exception:
                        continue
                sims.sort(key=lambda pair: pair[0], reverse=True)
                for idx, (_, item) in enumerate(sims[: max(10, limit * 3)]):
                    vec_ranks[item["id"]] = idx + 1

            if not chunks_by_id and not query.strip():
                rows = conn.execute(
                    "SELECT id, doc_id, source, title, content, created_at FROM kb_chunks ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                return [{**dict(r), "score": 1.0, "match_mode": "recent"} for r in rows]

        scored: list[tuple[float, dict[str, Any]]] = []
        mode = "hybrid_rrf" if (fts_ranks and vec_ranks) else ("vector" if vec_ranks else "fts5_bm25")
        for cid, item in chunks_by_id.items():
            rrf = 0.0
            if cid in fts_ranks:
                rrf += 1.0 / (60.0 + fts_ranks[cid])
            if cid in vec_ranks:
                rrf += 1.0 / (60.0 + vec_ranks[cid])
            clean_item = {
                "id": item["id"],
                "doc_id": item["doc_id"],
                "source": item["source"],
                "title": item["title"],
                "content": item["content"],
                "created_at": item["created_at"],
                "score": round(rrf, 5),
                "match_mode": mode,
            }
            scored.append((rrf, clean_item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:limit]]

    def record_checkpoint(
        self,
        label: str,
        snapshot_path: str,
        git_branch: str = "",
        git_head: str = "",
    ) -> dict[str, Any]:
        cid = _uid("chk")
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO run_checkpoints (id, label, snapshot_path, git_branch, git_head, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (cid, label[:120], snapshot_path, git_branch[:80], git_head[:64], now),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM run_checkpoints WHERE id = ?", (cid,)).fetchone()
        return dict(row)

    def list_checkpoints(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM run_checkpoints ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def export_snapshot(self, output_path: Path | None = None) -> dict[str, Any]:
        """Export full vault state to a portable JSON snapshot (backup & Postgres migration seed)."""
        tables = (
            "facts",
            "rules",
            "skills",
            "episodes",
            "proposals",
            "messages",
            "org_runs",
            "org_tickets",
            "watchers",
            "evi_logs",
            "settings",
            "backlog_tickets",
            "digests",
            "kb_chunks",
            "run_checkpoints",
            "provider_cooldowns",
        )
        payload: dict[str, Any] = {"exported_at": _now_iso(), "schema_version": 2, "tables": {}}
        with self._connect() as conn:
            for tbl in tables:
                rows = conn.execute(f"SELECT * FROM {tbl}").fetchall()
                payload["tables"][tbl] = [dict(r) for r in rows]
        if output_path is None:
            backup_dir = self.db_path.parent / "backups"
            backup_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            output_path = backup_dir / f"vault_snapshot_{stamp}.json"
        else:
            output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        counts = {k: len(v) for k, v in payload["tables"].items()}
        return {"path": str(output_path), "exported_at": payload["exported_at"], "counts": counts}

    def import_snapshot(self, input_path: Path) -> dict[str, int]:
        """Restore vault rows from a JSON snapshot without losing schema integrity."""
        data = json.loads(input_path.read_text(encoding="utf-8"))
        tables = data.get("tables") or {}
        restored: dict[str, int] = {}
        allowed_tables = {
            "facts", "rules", "skills", "episodes", "proposals",
            "messages", "org_runs", "org_tickets", "watchers",
            "evi_logs", "settings", "backlog_tickets",
            "digests", "kb_chunks", "run_checkpoints", "provider_cooldowns",
        }
        with self._connect() as conn:
            for tbl, rows in tables.items():
                if not isinstance(rows, list) or not rows:
                    continue
                if tbl not in allowed_tables:
                    continue
                valid_cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                cols = [c for c in rows[0].keys() if c in valid_cols]
                if not cols:
                    continue
                placeholders = ", ".join("?" for _ in cols)
                col_list = ", ".join(cols)
                for row in rows:
                    conn.execute(
                        f"INSERT OR IGNORE INTO {tbl} ({col_list}) VALUES ({placeholders})",
                        tuple(row.get(c) for c in cols),
                    )
                restored[tbl] = len(rows)
            conn.commit()
        return restored

    def stats(self) -> dict[str, int]:
        with self._connect() as conn:
            return {
                "active_facts": conn.execute("SELECT COUNT(*) FROM facts WHERE valid_until IS NULL").fetchone()[0],
                "rules": conn.execute("SELECT COUNT(*) FROM rules WHERE active = 1").fetchone()[0],
                "skills": conn.execute("SELECT COUNT(*) FROM skills").fetchone()[0],
                "episodes": conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0],
                "pending_proposals": conn.execute("SELECT COUNT(*) FROM proposals WHERE status = 'pending'").fetchone()[0],
                "watchers": conn.execute("SELECT COUNT(*) FROM watchers WHERE enabled = 1").fetchone()[0],
                "kb_chunks": conn.execute("SELECT COUNT(*) FROM kb_chunks").fetchone()[0],
                "open_backlog": conn.execute("SELECT COUNT(*) FROM backlog_tickets WHERE status != 'done'").fetchone()[0],
            }
