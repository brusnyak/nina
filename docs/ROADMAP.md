# Nina roadmap (2026-12-18)

> Historical product roadmap P0–P4. Execution is now tracked in the single roadmap `docs/runway/RUNWAY.md` (section 10 for harness+agent phases); target architecture and final state are in `docs/VISION.md`.

Sources: three read-only audits run 18 Dec (repo and CI state, Telegram and voice surface, Google memory course). Claims marked `unverified` were not checked.

## Goal
Nina is a standalone, config-driven agent. First proof: she runs on Telegram with her own voice and tests her own CLI. Later she grows tools and channels without core changes.

## Ground truth
- Local `main` is behind remote `main` by 3 commits (4a337db, 4430fe2, d618ba2: theme, stream, KB, channels.py, storage_backends.py, CI changes). Our unpushed d979718 is not yet reconciled with them.
- CI is red on 3 of the last 4 remote commits. Failures: the launcher node test (`npm/test/nina.test.mjs`), `tool_run_command` returning non-zero for `python3 --version` on ubuntu, and `test_self_dev.py:201` (approve-merge refuses a dirty tree).
- Locally `pytest tests` gives 36 passed. Including `nina/evals` gives 56 passed and 1 failed, the same self-dev test. The "57 pass" claim in d979718 is false.
- Voice code in Nina: none. Telegram: raw HTTP, no `parse_mode`, reactions wired but the failure reaction (❌) is not an allowed Telegram emoji and errors are swallowed, typing is sent once per message.
- Memory: facts have valid_from/valid_until/supersedes, FTS5 search, and a messages table per session. No extraction or consolidation, no embeddings, no session-to-memory promotion.
- Foundation docs (FUNDAMENT-PLAN, HARNESS-FINDINGS, FOUNDATION) are not in git. Copies are in `~/.Trash/nina/docs/`. CURRENT.md and ticket T-20261215-02 point at them.

## Verified 18 Dec (Orca terminal, Nina on NIM_2)
- Headless `nina -p` answers (847 ms). The interactive TUI runs, uses `fs_glob`, and returns a final answer after the tool call (the old "Completed." bug is gone).
- DEFECT (P0): asked to count `.py` files in `nina_pkg/nina`, Nina answered 40 with a "verified" footer. The real count is 31 (`find`, excluding `__pycache__`). The "verified" label does not check tool results against the claim. Needs a failing test first.
- `nina/evals/test_command_allowlist.py:48`: a command returns 128 instead of 0 (same eval fails in CI).
- Orca test recipe: `orca terminal create`, `orca terminal send --terminal H --text X --enter`, `orca terminal read --terminal H`. Wrap it in a reusable script during P2.
- Memory research: ADK Sessions/State/Memory docs read from the primary site (adk.dev). The course whitepaper itself was only found as a third-party mirror.

## Phases (each ends with a gate command that must pass)
### P0 Clean base (do first)
1. `git fetch`, rebase d979718 onto origin/main, resolve conflicts. Push needs owner approval.
2. Fix the 3 CI failures at the root. Reproduce on Linux (Oracle VM or container) first. Gate: CI green on main, `pytest nina_pkg/tests nina_pkg/nina/evals` all pass.
3. Restore foundation docs from Trash into `docs/`, delete duplicates (`nina_CLI_SCOPE.md` vs `docs/superpowers/*`, root `pyproject.toml`, empty `evals/test_cli_chat.py`).

### P1 Telegram front-end (first deliverable)
Raw HTTP stays, no new dependency. Spec: Telegram audit section 5.
- HTML `parse_mode` with a small Markdown to HTML converter and plain-text fallback on 400.
- Reactions: swap ❌ for an allowed emoji, log failures, add a test against the allowed list.
- Typing: refresher every ~4 s during `run_turn`; `record_voice` during TTS.
- Voice notes: `nina/voice_out.py`, Piper to WAV, ffmpeg to OGG/Opus, `sendVoice` via multipart. `/voice on|off` per chat, short replies only. Piper and ffmpeg (libopus) are installed; synthesis end to end is unverified.
- Route Telegram through `gateway.dispatch_envelope` so channels share one contract.
- Gate: unit tests with fake `_call` and mocked subprocess, then one live round trip (needs bot token and chat id from the owner).

### P2 Self-test of the CLI
Text-level first: drive `nina` through `orca agent launch|send|read|wait` and assert on output. Computer vision (`screencapture` or ego-browser) only for TUI rendering checks. Gate: scripted scenario passes with no live model, then one live scenario.

### P3 Memory (from the Google course)
Build in this order, each behind a test from the checklist below:
1. Namespaced state: `session`, `user:`, `temp:` scopes on top of the existing vault.
2. Background extraction after the reply with a topic allowlist; writes nothing on noise.
3. Consolidation: fetch top-k similar facts, one LLM call returns CREATE/UPDATE/DELETE, applied in one transaction, using the existing supersession columns.
4. Provenance per fact (source type, timestamp, session), trust order explicit user > inferred > tool output.
5. Retrieval as a tool plus a small preloaded profile block. Embeddings only if FTS5 recall fails the golden set.
6. Delete, opt-out, TTL.
Cheapest first gates: cross-session recall, update-over-stale, hard delete, poison guard (instruction in a message or tool output is not stored), restart durability. Golden set of conversations with expected memories, precision and recall run on every change.

### P4 Standalone and extensible
Tool and channel registry config-driven, sandbox beyond process level (checklist row 12), web UI build check, voice pipeline (`nina-voice`, Pipecat) kept as a separate stack and only linked.

## Decisions (owner, 18 Dec) - do not ask again
- Telegram poller runs on the Oracle VM (systemd, `deploy/systemd/nina-telegram.service`) so Nina survives a Mac outage. Mac launchd is optional.
- Bot tokens in fnox (names only): `ROUTER_BOT_*` (@router_lingonberry_bot) and `BIZ_BOT_*` (@berry_ployee_bot), each with USERNAME/CHAT_ID. There is no Nina-specific bot yet. For testing use a dedicated new bot or one of these only with the owner's pick; creating a bot via BotFather is an owner step.
- Telegram voice is self-contained: Piper TTS on the host that runs the poller, sent as voice notes (Instinct/Mira style: a regular user sending TTS voice messages). No `nina-voice` dependency.
- Mac voice (wake word "Nina", listen and speak directly) is a later channel via Lingonberry Buddy or a Nina-owned module. The wake word must require more than the bare name, because the owner says "Nina" constantly while developing.
- Remote `main` already contains the Google Studio update (3 commits, 17 Dec). Local `main` is rebased onto it (b0f2e76).

## Process rule
Delegation goes through Orca, `lbx` and J Code, never internal subagents (added to `~/ai-context/CLAUDE.md`, section Delegation).
