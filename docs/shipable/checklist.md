# Shipable-without-babysitting Checklist

## Reliability definition — the unattended contract

An agent is "shipable without babysitting" only if **every mutation** satisfies all of the following, unattended:

| # | Requirement | nina status |
|---|---|---|
| 1 | Read-first: every write/patch preceded by `fs_read` of exact target lines | Done (system prompt + `fs_patch` exact-match) |
| 2 | Exact-match patch: `old_text` must occur exactly once | Done (`tools.py`) |
| 3 | Compile + test gate after any mutation: `compileall -q` + `pytest -q` | Done (`run_checks`) |
| 4 | Auto-rollback on red at turn end | Done (`kernel.py` auto-gate + `rollback_edits`) |
| 5 | Commit to feature branch only, never `main`/`master`/`head` | Done (`git_commit`) |
| 6 | Never push — push is not a tool, blocked in `run_command` | Done |
| 7 | Observable evidence: test outcomes, file paths, durations, tokens, verified flag | Done (turn result + vault episodes) |
| 8 | Per-write syntax verification & turn-end test gate | Done (`tools.py` `py_compile` feedback + `kernel.py` auto-gate) |
| 9 | Single active feature branch at a time | Done (`tools.py` `git_commit` enforces single `feature/`/`fix/` branch) |
| 10 | Human approval before merge to main | Done (`nina approve-merge <branch>`) |
| 11 | Subprocess secret scrubbing & offline self-dev flag | Done (`_sanitized_subprocess_env` + `NINA_NO_NET=1`) |
| 12 | Mid-turn `cancel_event`, malformed tool JSON recovery, & per-turn read deduplication | Done (`kernel.py`, `providers.py`, `tools.py` line hints) |
| 13 | OS-level sandbox (container/seccomp/`sandbox-exec`/`bwrap`) for self-dev | **Gap** — process-level confinement only |

## Evals without a live model (deterministic sandbox)

Modeled on Hermes `ab_eval`: isolated `tempfile.mkdtemp` sandbox per task → actions through the real tool dispatcher → observable checks on files/exit codes. No network, no live provider, no LLM-output assertions.

### Existing suites (`nina_pkg/tests/` & `nina_pkg/nina/evals/`)

| File | Tests | What they assert |
|---|---|---|
| `nina_pkg/tests/` | 51+ | Vault FTS5/skills/settings, config/YAML/retries, tools/kernel synthesis/cancel rollback/read dedup/JSON recovery/`external_call`, themes, TUI slash drawer & thread-safe scheduling, daemon EVI isolation, bridge `--stream`, Telegram allowlist/slash commands |
| `test_command_allowlist.py` | 6 | `python3 --version`/`git status` OK; `python -c` blocked; `pip install/download` blocked; shell metacharacters blocked; destructive git blocked; `.env` reads blocked |
| `test_path_confinement.py` | 6 | `../` rejected; absolute `/etc/passwd` rejected; symlink escaping rejected; `.env` blocked, `.env.example` allowed; write→read roundtrip works |
| `test_agent_tasks.py` | 1 | Isolated sandbox task suite (write+verify, path escape, arbitrary-code, pip install, rollback) |
| `test_self_dev.py` | 6 | Edit→verify→commit to feature branch; refuses `main`; rollback on broken edit; path escape blocked; `python3 -c` blocked; single active feature branch + `nina approve-merge` gate |

Run: `PYTHONPATH=nina_pkg python3 -m unittest discover -s nina_pkg/tests && PYTHONPATH=nina_pkg python3 -m unittest discover -s nina_pkg/nina/evals` (or `pytest -q nina_pkg/tests nina_pkg/nina/evals`).

## Observability (what to keep for auditing unattended agents)

- Tool traces: name, duration, ok (per tool call)
- Token budgets per turn/ticket (VOC + Elastic Org)
- Reviewer verdicts (`org.py` Reviewer Gate persists `reviewer_verdict`)
- Episode log: goal, tools used, verified flag, tokens, duration, summary
- EVI watcher logs: drift detection, threshold crossings, dispatch/suppression

## Proactive / instinct work (bounded, not Ultron)

EVI daemon computes Expected Value of Information across:
- Local repo checks (`run_repo_checks`)
- GitHub releases/commits (`github_inspect`)
- AI topic web search (`web_search`)

Threshold-based dispatch to Telegram when `evi_score > evi_threshold` (default 0.45), with `TELEGRAM_ALLOWED_CHAT_IDS` gating, owner `chat_id` persistence, and inline `Run Pulse` / `Acknowledge` buttons. Bounded by cooldowns, watcher enables/disables, and tool confinement — never autonomous main/push/deploy.

## What remains before full unattended OS isolation

1. OS-level sandbox (`sandbox-exec` on macOS, `bwrap`/`unshare` on Linux VPS) around subprocesses and self-dev runs
2. Production systemd / `launchd` service activation with live `TELEGRAM_BOT_TOKEN` & `TELEGRAM_ALLOWED_CHAT_IDS`
3. Multimodal image-URL forwarding in `providers.py` if direct screenshot inspection is preferred over structured vision-app JSON via `external_call`

No push, no commit to main, and no deploy without human approval.

See `docs/research/gen4-evolution-blueprint.md` for the Darwin Gödel Machine (DGM) and GEPA self-evolution research roadmap.
