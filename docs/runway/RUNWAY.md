# Nina Autonomous Runway Specification

> **Core Principle:** Do not build a bloated monolith trying to compete with Google, X, or Palantir. Keep Nina as a lean, durable, self-verifying kernel ("the airline runway") that delegates heavy lifting to proven open-source infrastructure and advances future capabilities one verified `feature/` branch at a time.

---

## 1. Proven Open-Source Routing Stack (Stop Rebuilding Routers)

| Need | Recommended Tool | How Nina Integrates |
|---|---|---|
| **Multi-provider fallback (100+ models)** | **LiteLLM** (`pip install litellm` or `litellm --config` proxy) | Set `provider: litellm` or `router: litellm` in `~/.nina/config.yaml`; Nina automatically fails over on `429` / usage limits and persists cooldowns in `~/.nina/vault.db`. |
| **Zero-ops model aggregator** | **OpenRouter** | Set `OPENROUTER_API_KEY` in `~/.nina/.env` as primary or fallback tier. |
| **High-concurrency local proxy** | **Bifrost** (Go binary) | Run Bifrost on `localhost:8000/v1` and set `provider: openai_compatible` + `base_url`. |
| **Claude Code CLI usage-limit rollover** | **Claude Code Router (`@musistudio/claude-code-router`)** | Run `ccr start` on `127.0.0.1:3456` with Gemini/NIM/OpenRouter fallbacks so external CLI sessions keep running after hitting Anthropic 5-hour limits. |

---

## 2. Database & Memory Scaling Path

- **Stage 1 (Active Now — Zero Infrastructure):** SQLite WAL (`~/.nina/vault.db`) with `FTS5` BM25 lexical search + chunked `kb_chunks` + optional cosine/RRF hybrid ranking when embeddings are configured. Single-file atomic backups (`nina backup` / `nina restore`).
- **Stage 2 (Scale > 50k–100k Chunks):** Install `sqlite-vec` for in-process ANN vector tables, or implement the `VaultStore` protocol against **LanceDB** (embedded columnar + native Tantivy FTS + vector hybrid search) or **PostgreSQL + pgvector** using `export_snapshot` / `import_snapshot` for zero-loss migration.

---

## 3. Channel-Agnostic Surface Contract

Every surface (`cli`, `tui`, `terminal`, `telegram`, `viber`, `whatsapp`, `slack`, `discord`, `sms`, `webhook`) normalizes into `ChannelEnvelope` and executes through the same canonical kernel and vault.

---

## 4. Runway Stages for Self-Evolution

1. **Stage 0 — Durable Harness (Foundation):** Persisted SQLite failover cooldowns, LiteLLM/proxy adapter, `fs_write` truncation guard, pre-run backup checkpoints, optional OS sandbox (`NINA_OS_SANDBOX=1` via `bwrap`/`sandbox-exec`), and deterministic sandbox evals.
2. **Stage 1 — Digest-to-Completion Engine:** Raw thought ingestion (`nina digest parse`), deduplicated backlog tickets with acceptance criteria, bounded `nina digest run` execution loop, and evening check-in watcher (`daily_checkin`).
3. **Stage 2 — Hybrid Knowledge Base:** Automated embedding generation + `sqlite-vec` / LanceDB backend behind `VaultStore`.
4. **Stage 3 — Ecosystem & MCP Connectors:** Curated MCP stdio servers (`external_call`) for GitHub, Calendar/Tasks, browser automation, and personal data feeds without bespoke brittle scrapers.
5. **Stage 4 — Personal Pillar Specialists:** Scoped Elastic Org tickets & skills for research synthesis, trading/finance analysis sandboxes, health/habit logs, and daily summaries—each developed on a `feature/` branch and gated by `nina approve-merge`.
