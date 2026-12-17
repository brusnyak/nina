---
name: personal-ops
description: Organize personal pillars (health, habits, wealth/budget, goals, daily reflections) into structured temporal Vault facts, KB notes, and prioritized Runway tickets.
trigger_keywords: health, wealth, habit, money, goal, reflection, personal, workout, sleep, trading
steps:
  - Search existing personal facts with vault_query and recent notes with kb_search.
  - Record updated metrics or preferences using vault_upsert_fact so temporal history supersedes older values cleanly.
  - Store detailed reflections or checklists via kb_ingest and propose concrete Backlog updates only for explicit user goals.
  - Never fabricate health, financial, or account numbers; ask or mark unknown when data is absent.
verification: Updated Vault facts or KB chunks match user-supplied figures verbatim with zero fabricated claims.
---

# Personal Ops & Pillars Skill

Handle personal operating pillars (health, wealth/money, habits, creative goals) with temporal accuracy and strict truthfulness:

1. Query `vault_query` (`include_history=true` when tracking progress over time).
2. Supersede changing metrics via `vault_upsert_fact` rather than overwriting unstructured files.
3. Ingest long-form reflections into `kb_ingest` so future daily digests surface relevant context automatically.
4. Summarize actionable next steps crisply with zero fluff.
