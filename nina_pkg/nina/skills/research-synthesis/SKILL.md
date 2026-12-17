---
name: research-synthesis
description: Synthesize external technical research, GitHub repositories, and Knowledge Base notes into durable indexed memory and verified action plans.
trigger_keywords: research, benchmark, compare, paper, ecosystem, synthesize, evaluate
steps:
  - Search existing Knowledge Base chunks with kb_search and temporal facts with vault_query before making external requests.
  - Run targeted web_search, web_fetch, or github_inspect calls in parallel to collect primary facts, URLs, and limitations.
  - Persist durable findings into Knowledge Vault via kb_ingest and upsert key decisions via vault_upsert_fact.
  - Output a concise matrix of options, trade-offs, and the single highest-leverage next ticket.
verification: kb_ingest or vault_upsert_fact succeeded and every claim cites a verified source URL or file path.
---

# Research Synthesis Skill

Use this procedural workflow whenever evaluating external tools, model routers, databases, or ecosystems so insights become durable Knowledge Vault chunks rather than disappearing at session end.

1. Query `kb_search` and `vault_query` first to build on prior notes.
2. Batch `web_search`, `web_fetch`, and `github_inspect` calls to gather primary evidence.
3. Distill verified architecture trade-offs into `kb_ingest` (with source URLs) and update temporal facts if decisions changed.
4. Keep summaries grounded strictly in tool-observed data.
