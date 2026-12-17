---
name: runway-builder
description: Advance Nina's self-evolution runway one verified feature branch at a time using proven OSS tools.
tags: [runway, evolve, self-dev, architecture, oss, litellm, mcp]
---

### Step 1: Check Existing OSS First
Before building custom infrastructure, inspect whether an established open-source tool (LiteLLM, OpenRouter, Bifrost, Claude Code Router, sqlite-vec, LanceDB, or an MCP server via `external_call`) already solves the need.

### Step 2: Read Before Mutate
Inspect target modules via `fs_symbols` and `fs_read`. Batch independent reads in parallel.

### Step 3: Patch & Verify
Apply surgical `fs_patch` changes, run `run_checks`, and commit only to a single `feature/...` branch via `git_commit` (never `main`, never push).

### Step 4: Update Runway Backlog
Record verified evidence on the active backlog ticket via `backlog_update` and inform the operator how to run `nina approve-merge <branch>`.
