---
name: daily-digest
description: Parse raw thoughts or daily notes into verified, prioritized backlog tickets and work them end-to-end.
tags: [digest, thoughts, tasks, daily, parse, work, runway]
---

### Step 1: Ingest Raw Context
Store the full raw note or thought dump into the chunked Knowledge Base via `kb_ingest` so no detail or nuance is lost.

### Step 2: Decompose Into Verifiable Tickets
Break unstructured prose into distinct, non-duplicative items with explicit `pillar`, `priority`, and `acceptance_criteria`.

### Step 3: Execute Till Done (No Inch-Deep Answers)
Pick the top queued ticket, read relevant files or KB chunks first, run tests/checks with `run_checks`, and record verified evidence via `backlog_update`.

### Step 4: Checkpoint & Surface Gates
Never leave half-finished edits. If verification fails or human merge approval is required, roll back or mark `blocked` with exact evidence.
