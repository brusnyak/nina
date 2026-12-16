# Nina — Standalone Autonomous Agent Core

A lean, framework-free Python 3.11+ agent runtime you can invoke from any terminal as `nina` and safely use to develop Nina through herself.

## Core Capabilities
- **Hermes-Style BYOK & Config**: Secrets stay in `~/.nina/.env` (`0600`) with fallback to repo `.env`; routing and workdir live in `~/.nina/config.yaml`.
- **Chat-Filtered Provider Discovery**: Supports **NVIDIA NIM**, **Gemini**, **OpenRouter**, and **OpenAI-compatible** endpoints, filtering out embedding/guard/non-chat models automatically.
- **Standalone Agent Kernel & Self-Dev Tools**: Multi-turn OpenAI function-calling loop with parallel read batching (`fs_glob`, `fs_read`, `fs_grep`), surgical edits (`fs_patch`, `fs_write`) with pre-edit snapshots, and a mandatory `compileall` + `pytest` verification gate with automatic rollback on broken edits.
- **VOC Router & Elastic Budgeted Org**: Scores task complexity and mutation risk to pick fast vs. deep Nemotron tiers, escalating multi-domain work into role-scoped tickets with hard token caps and a Reviewer Gate.
- **Temporal SQLite FTS5 Vault**: Stores facts with temporal supersession (`valid_from`, `valid_until`), behavioral rules, procedural skills, episodes, evolution proposals, and cross-turn conversation history.
- **Expressive Telegram Bridge (`nina telegram`)**: Standalone long-poller using `setMessageReaction` and inline evolution approval buttons.

## Quickstart
```bash
pip install -e "./nina_pkg[all]"
nina setup
nina doctor
nina test
nina test --live
nina
```
