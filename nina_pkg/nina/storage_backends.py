"""Storage scale adapters for Nina: sqlite-vec / LanceDB hooks, KB embedding reindex, and Postgres+pgvector migration."""
from __future__ import annotations

import importlib.util
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import NinaConfig
from .legacy.providers import embed_text
from .vault import NinaVault


def detect_kb_backends() -> dict[str, Any]:
    """Inspect installed vector/SQL scale backends without requiring optional packages."""
    has_sqlite_vec = importlib.util.find_spec("sqlite_vec") is not None
    has_lancedb = importlib.util.find_spec("lancedb") is not None
    has_psycopg = importlib.util.find_spec("psycopg") is not None
    pg_configured = bool(os.environ.get("NINA_POSTGRES_URL", "").strip())
    active = "sqlite_vec" if has_sqlite_vec else ("lancedb" if has_lancedb else "sqlite_fts5_hybrid")
    return {
        "active": active,
        "sqlite_fts5": True,
        "sqlite_vec": has_sqlite_vec,
        "lancedb": has_lancedb,
        "psycopg": has_psycopg,
        "postgres_configured": pg_configured,
    }


def sync_lancedb_chunks(nina_home: Path, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Mirror vectorized KB chunks to LanceDB when installed; no-op otherwise."""
    if importlib.util.find_spec("lancedb") is None:
        return {"ok": False, "synced": 0, "reason": "lancedb not installed"}
    if not rows:
        return {"ok": True, "synced": 0}
    try:
        import lancedb  # type: ignore

        lance_dir = nina_home / "lancedb"
        lance_dir.mkdir(parents=True, exist_ok=True)
        db = lancedb.connect(str(lance_dir))
        records = [
            {
                "id": r["id"],
                "doc_id": r["doc_id"],
                "source": r["source"],
                "title": r["title"],
                "content": r["content"],
                "vector": r["embedding"],
                "created_at": r["created_at"],
            }
            for r in rows
            if isinstance(r.get("embedding"), list) and r["embedding"]
        ]
        if not records:
            return {"ok": True, "synced": 0}
        if "kb_chunks" in db.table_names():
            tbl = db.open_table("kb_chunks")
            tbl.add(records)
        else:
            db.create_table("kb_chunks", data=records)
        return {"ok": True, "synced": len(records), "path": str(lance_dir)}
    except Exception as err:
        return {"ok": False, "synced": 0, "reason": str(err)}


def reindex_kb_embeddings(
    vault: NinaVault,
    cfg: NinaConfig,
    *,
    limit: int = 80,
) -> dict[str, Any]:
    """Backfill dense embeddings for existing kb_chunks rows missing embedding_json."""
    if os.environ.get("NINA_NO_NET") == "1":
        return {"ok": False, "checked": 0, "updated": 0, "reason": "NINA_NO_NET=1"}

    missing = vault.list_kb_chunks_missing_embeddings(limit=max(1, min(200, int(limit))))
    updated_rows: list[dict[str, Any]] = []
    skipped = 0
    for chunk in missing:
        vec = embed_text(cfg, f"{chunk['title']}\n{chunk['content']}", input_type="passage")
        if not vec:
            skipped += 1
            if len(updated_rows) == 0 and skipped >= 2:
                # Provider has no embedding key or endpoint unreachable; stop early cleanly.
                break
            continue
        vault.update_kb_chunk_embedding(chunk["id"], vec)
        updated_rows.append({**chunk, "embedding": vec})

    lance_res = (
        sync_lancedb_chunks(vault.db_path.parent, updated_rows)
        if updated_rows and importlib.util.find_spec("lancedb") is not None
        else {"synced": 0}
    )
    return {
        "ok": True,
        "checked": len(missing),
        "updated": len(updated_rows),
        "skipped": skipped,
        "lancedb_synced": lance_res.get("synced", 0),
        "backends": detect_kb_backends(),
    }


def _sql_literal(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, (int, float)):
        return str(val)
    s = str(val).replace("'", "''")
    return f"'{s}'"


POSTGRES_DDL = """\
-- Nina Vault Schema v2 for PostgreSQL + pgvector
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS facts (
    id BIGINT PRIMARY KEY,
    subject TEXT NOT NULL,
    predicate TEXT NOT NULL,
    object TEXT NOT NULL,
    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.9,
    valid_from TEXT NOT NULL,
    valid_until TEXT,
    supersedes_id BIGINT,
    source_surface TEXT NOT NULL DEFAULT 'cli'
);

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
    name TEXT UNIQUE NOT NULL,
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
    voc_score DOUBLE PRECISION NOT NULL,
    steps_count INTEGER NOT NULL,
    verified INTEGER NOT NULL,
    summary TEXT NOT NULL,
    tools_used_json TEXT NOT NULL DEFAULT '[]',
    tokens_used INTEGER NOT NULL DEFAULT 0,
    eval_score DOUBLE PRECISION NOT NULL DEFAULT 1.0,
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
    id BIGINT PRIMARY KEY,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    surface TEXT NOT NULL,
    content TEXT NOT NULL,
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
    run_id TEXT NOT NULL REFERENCES org_runs(id),
    role_name TEXT NOT NULL,
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    status TEXT NOT NULL,
    token_budget INTEGER NOT NULL,
    tokens_used INTEGER NOT NULL DEFAULT 0,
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
    novelty DOUBLE PRECISION NOT NULL,
    actionability DOUBLE PRECISION NOT NULL,
    urgency DOUBLE PRECISION NOT NULL,
    interruption_cost DOUBLE PRECISION NOT NULL,
    evi_score DOUBLE PRECISION NOT NULL,
    threshold DOUBLE PRECISION NOT NULL,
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
    cooldown_until DOUBLE PRECISION NOT NULL,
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
    embedding vector,
    tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(title, '') || ' ' || coalesce(content, ''))) STORED,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_tsv ON kb_chunks USING GIN (tsv);

CREATE TABLE IF NOT EXISTS run_checkpoints (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    snapshot_path TEXT NOT NULL,
    git_branch TEXT NOT NULL DEFAULT '',
    git_head TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""


def generate_postgres_migration_sql(vault: NinaVault, output_path: Path | None = None) -> dict[str, Any]:
    """Export idempotent PostgreSQL + pgvector DDL and INSERT statements for every Vault table."""
    snap = vault.export_snapshot()
    data = json.loads(Path(snap["path"]).read_text(encoding="utf-8"))
    tables = data.get("tables") or {}

    lines = [POSTGRES_DDL, "\n-- Seeded rows exported from SQLite Vault", "BEGIN;"]
    exported_rows = 0
    for tbl, rows in tables.items():
        if not isinstance(rows, list) or not rows:
            continue
        for row in rows:
            cols = list(row.keys())
            vals = [_sql_literal(row.get(c)) for c in cols]
            if tbl == "kb_chunks" and row.get("embedding_json"):
                try:
                    vec = json.loads(row["embedding_json"])
                    if isinstance(vec, list) and vec:
                        cols.append("embedding")
                        vec_lit = "[" + ",".join(str(float(x)) for x in vec) + "]"
                        vals.append(f"{_sql_literal(vec_lit)}::vector")
                except Exception:
                    pass
            col_sql = ", ".join(cols)
            val_sql = ", ".join(vals)
            lines.append(f"INSERT INTO {tbl} ({col_sql}) VALUES ({val_sql}) ON CONFLICT DO NOTHING;")
            exported_rows += 1
    lines.append("COMMIT;")

    if output_path is None:
        backup_dir = vault.db_path.parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        output_path = backup_dir / f"vault_postgres_migration_{stamp}.sql"
    else:
        output_path.parent.mkdir(parents=True, exist_ok=True)

    sql_text = "\n".join(lines) + "\n"
    output_path.write_text(sql_text, encoding="utf-8")
    return {
        "ok": True,
        "sql_path": str(output_path),
        "snapshot_path": snap["path"],
        "rows_exported": exported_rows,
    }


def migrate_vault_to_postgres(
    vault: NinaVault,
    *,
    postgres_url: str = "",
    sql_only: bool = False,
) -> dict[str, Any]:
    """Generate Postgres+pgvector migration SQL and optionally execute directly via psycopg."""
    gen = generate_postgres_migration_sql(vault)
    url = (postgres_url or os.environ.get("NINA_POSTGRES_URL", "")).strip()
    if sql_only or not url:
        return {
            **gen,
            "applied": False,
            "mode": "sql_file",
            "hint": f'psql "$NINA_POSTGRES_URL" -f {gen["sql_path"]}',
        }

    if importlib.util.find_spec("psycopg") is None:
        return {
            **gen,
            "applied": False,
            "mode": "sql_file_missing_psycopg",
            "hint": f"Install `psycopg[binary]` or run: psql <url> -f {gen['sql_path']}",
        }

    import psycopg  # type: ignore

    sql_body = Path(gen["sql_path"]).read_text(encoding="utf-8")
    with psycopg.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(sql_body)
        conn.commit()
    return {**gen, "applied": True, "mode": "psycopg_live"}
