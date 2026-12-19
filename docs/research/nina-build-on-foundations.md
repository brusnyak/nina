# Nina: build on foundations — lineage, options, decision

19 December 2026. Research question: how should Nina be assembled from proven reference
foundations instead of failure-iterating on basics? Method: read-only inspection of shallow
clones in `/tmp/foundation-src/` (pi, opencode, aider, codex, mini-swe-agent, SWE-agent,
OpenHands, software-agent-sdk, crush, goose, cline, Roo-Code) plus local read-only J Code
(`~/Developer/refs/jcode`) and Hermes (`~/Developer/hermes-agent-main`). No cloned code was
executed; citations are files actually read unless marked **unverified**.

## Result: keep Nina's Python core; vendor the proven pieces around it (option a)

Nina is not losing because its loop or architecture is wrong. The measured evidence says the
opposite: on the repo's own acceptance suite, Nina's Python core already sits next to the
strongest reference harness and well ahead of the most extensible one.

Snapshot of `bench/results/harness_compare_tasks.jsonl` (mtime 19 Dec 03:16):

| Harness (30b) | Passed | Tasks run | Avg wall time | 429-hit rows | Failures |
|---|---|---|---|---|---|
| nina | 15/16 | 16 | 48 s | 0 | `rename_notify_function` |
| jcode | 16/16 | 16 | 39 s | 0 | none |
| pi | 8/8 | 8 | 118 s | 4 | none |

Note: this differs from the "8/8 toy, 2/3 realistic" figure quoted for Nina; the file above is
the current measured state and includes `test_untouched` per row. Nina has 344 collected tests
(`python3 -B -m pytest nina_pkg/tests -q --collect-only`) across 35 files, with goals, idle,
steering, key pool, tier profiles and vault memory already implemented in
`nina_pkg/nina/core/` and free of third-party agent/runtime dependencies (`pyproject.toml`
declares only rich, prompt_toolkit, httpx, pyyaml).

Therefore: **do not fork a harness and do not re-host Nina as a plugin inside pi/OpenCode.**
Keep the Python core, and graft the three things it actually lacks, in order: (1) a robust
fuzzy edit matcher/strategy proven by pi/aider/Codex, (2) provider retry/error-classification
behavior, (3) an MCP client. Take mini-swe-agent's loop only as a reading reference and as a
regression oracle; Nina's loop is already narrower and more capable (goals/idle/steer).

Why the alternatives lose on total effort:

- **Fork (c)** discards 344 passing tests and every Nina-specific module, and puts goals,
  idle, keys, tier profile and vault memory behind another project's release schedule.
  Crush is additionally FSL-1.1-MIT (not plain OSS), Goose's reusable `oi-kit` is alpha-level
  and Rust, OpenCode/pi are TypeScript/Effect/Bun, Codex/J Code are Rust, Hermes is a very
  large Python product whose architecture explicitly keeps capability at plugin edges.
- **Layer (b)** makes Nina's differentiating features plugin code. Both hosts can do it
  (details below), so it is the right fallback if Nina ever needs pi's/OpenCode's TUI, session
  tree or provider breadth for free; it is not the cheapest way to fix one failing edit task.

## Lineage: what each reference is built on

| Project | License / language | Verified basis / lineage | Gaps (**unverified**) |
|---|---|---|---|
| pi (`earendil-works/pi`, ex badlogic/pi-mono) | MIT, TS monorepo | Own packages: `ai` (unified LLM API over official `openai`, `@anthropic-ai/sdk`, `@google/genai`, Bedrock; `utils/retry.ts`, `provider-retry.ts`, `overflow.ts`), `agent`, `coding-agent` (tools incl. fuzzy `edit-diff.ts`), standalone `mcp` client, `evals`, `tui`; extension API + RPC JSONL mode; docs `extensions.md`, `rpc-commands.md`, `skills.md` (implements agentskills.io). Version 1.10.0. | No published SWE-bench/Terminal-Bench claim found in repo; benchmark scores unverified. |
| OpenCode (`anomalyco/opencode`, ex sst) | MIT, TS/Bun + Effect | Packages `core`, `server`, `client`, `sdk`, `plugin`, `protocol` (OpenAPI), `cli` (ACP via `@agentclientprotocol/sdk`), desktop (Rust). Deps in `packages/core/package.json` include `@modelcontextprotocol/{client,core,server}` 2.4.0, `@ai-sdk/provider` 3.0.19, Effect, drizzle. Built-in plugin `packages/core/src/plugin/goal.ts` implements session goals with kickoff/continuation/judge prompts, MAX_ROUNDS 50, MAX_STALLS 3, WAIT_LIMIT. Plugin API Promise + Effect; version 2.6.4. | Historical Go origin and any fork relation: not in README, unverified. |
| Aider (`Aider-AI/aider`) | Apache-2.0, Python | Deps `litellm==1.82.3`, `openai==2.28.0`, tree-sitter-language-pack, grep-ast, networkx, diff-match-patch. Multiple edit formats (`aider/coders/`: editblock search/replace + `search_replace.py` fuzzy match, udiff, patch adapted from apply_patch, wholefile, architect, editor variants). Repo map via tree-sitter. Benchmarks in `benchmark/` (Exercism, polyglot, `swe_bench.py`). | Current leaderboard numbers unverified. |
| Codex CLI (`openai/codex`) | Apache-2.0, Rust (legacy thin TS wrapper) | Workspace `codex-rs`: `core`, `core-api`, `app-server` + protocol, `rmcp-client` (MCP + OAuth), `apply-patch` (`parser`, `file_update`, `seek_sequence.rs` decreasing-strictness matcher), sandboxes (`linux-sandbox`, `windows-sandbox`, `sandboxing`), `execpolicy`, `exec-server`, `code-mode`, `mcp-server`. | ACP support not found in inspected crates; unverified. |
| mini-swe-agent (`SWE-agent/mini-swe-agent`) | MIT, Python | Deliberately minimal loop (`agents/default.py`, ~196 lines): query → execute bash action → append observation, with step/cost/time and format-error limits, trajectory log, context compaction/truncation (`context/compact.py`); litellm + tenacity; YAML configs; benchmark scripts (`run/benchmarks/swebench.py`). README: successor to SWE-agent; >74% SWE-bench verified claim. | Independent verification of that score: unverified. |
| SWE-agent (`SWE-agent/SWE-agent`) | MIT, Python | YAML-configured tools/agent (`sweagent`), litellm. README states development moved to mini-swe-agent, which supersedes it. | — |
| OpenHands (`OpenHands/OpenHands`) | MIT | Current repo is `@openhands/agent-canvas` app driving Agent Server and external ACP agents (Claude Code, Codex, Gemini CLI, Pi, OpenCode; `docs/ACP_AGENTS.md`). Agent core moved to `OpenHands/software-agent-sdk` (Python, MIT, `openhands-sdk`, `openhands-tools`, `openhands-agent-server`, `openhands-workspace`): litellm, conversation hooks, goal, critic, MCP, extensions, ACP agent. | Maturity of SDK V1 API surface unverified. |
| Crush (`charmbracelet/crush`) | FSL-1.1-MIT, Go | Built on Charm libraries: `charm.land/fantasy` (providers), bubbletea, catwalk, glamour, sqlite sessions; LSP context; MCP (http/stdio/sse); hooks; `internal/agent`, `internal/tools`. | FSL is source-available with non-compete terms for 2 years, not plain OSS; reuse in another product needs legal care. |
| Goose (`aaif-goose/goose`) | Apache-2.0, Rust | Linux Foundation AAIF. `oi-kit` reusable crates (`oi-kit-agent`, `oi-kit-context-management`, `oi-kit-providers`, `oi-kit-acp`); MCP via `rmcp`; ACP via `agent-client-protocol` 2.2.0 (goose as ACP agent); `goose-acp-types`; evals/harbor. README: "goose is a complete agent built with oi-kit". | oi-kit quality/API stability: docs label alpha; unverified beyond that. |
| Cline (`cline/cline`) | Apache-2.0, TS/Bun | Monorepo; SDK packages `core`, `agents`, `llms`, `shared`, `ui`, `sdk`; Vercel AI SDK 7 (`ai`, `@ai-sdk/openai*`), `@modelcontextprotocol/sdk`; evals framework with Harbor, pass@k/pass^k. | — |
| Roo Code (`RooCodeInc/Roo-Code`) | Apache-2.0, TS | README explicitly says Roo Code originated from Cline (fork). Packages core, types, ipc, vscode-shim, cli; VS Code extension heritage. Last shallow-clone commit 2026-05. | — |
| J Code (`1jehuang/jcode`) | MIT, Rust | ~80 workspace crates: `jcode-core`, `jcode-agent-runtime`, per-vendor `jcode-provider-*`, `jcode-sdk`, `jcode-harness-api`, `jcode-tui*`, `jcode-tool-core`, `jcode-swarm-core`, `jcode-memory-types`. Lifecycle hooks (`docs/HOOKS.md`), native MCP (`docs/MCP_REMOTE_ACCEPTANCE.md`), own TS SDK. | No evidence of being forked from pi/OpenCode/Claude Code; treated as independent. |
| Hermes (`NousResearch/hermes-agent`) | MIT, Python >=3.11,<3.15 | Exact-pinned deps incl. `openai==2.54.0`; optional `mcp==2.3.0`, `agent-client-protocol==0.9.0` (ACP adapter/server under `acp_adapter/`). Plugin kinds under `plugins/` (not modifying core; `plugins/AGENTS.md`), skills compatible with agentskills.io, memory, cron, gateway. | "Self-improving" claims unverified. |

Pattern confirmed across lineage: every serious harness either (i) wraps official provider SDKs
(pi, Cline, Hermes, OpenCode via AI SDK) or (ii) owns a Rust/Go provider layer (Codex, J Code,
Crush). All of them converge on three shared primitives — edit matching, retry classification,
and MCP — not on novel agent loops. The loops are small (mini-swe-agent's is ~200 lines).

## Options for Nina

| Option | License fit | Language fit | Effort | Keep vs drop |
|---|---|---|---|---|
| (a) Own core + vendor proven pieces | Good: MIT/Apache pieces (pi edit-diff, Codex seek_sequence, aider matching, `mcp` Python SDK, `openai` Python SDK) | Native Python 3.11+; no runtime change | Low–medium: port matcher (~300 lines TS→Py), add retry rules, add MCP client, keep keys pooled | Keeps all of goals/idle, steering, keys, self-status, vault memory, tier profile and 344 tests. Drops nothing; discards Aider's repo-map/wholefile complexity and litellm's breadth until a task needs them. |
| (b) Layer on pi extension or OpenCode plugin | Host MIT; Nina code stays yours | Requires running a TS/Bun host + Python bridge, or rewriting Nina modules to TS | Medium–high; two runtimes or full port | Host gains: pi session tree, TUI, provider breadth, compaction, RPC; OpenCode gets built-in goal plugin, idle hook, ACP/server. Must rebuild: vault memory integration, NIM six-key rotation semantics, tier profile routing, Nina's want/need/idle supervision. |
| (c) Fork one | Crush FSL is restrictive; Goose/OpenCode/pi MIT; J Code/Codex Rust; Hermes MIT but large | Rust/TS/Go/Python mismatch except Hermes and OpenHands SDK | High: rebase and release line, feature placement, test migration | Keeps host features listed above; drops or strands Nina's 344 tests and all `nina_pkg` modules until ported. |

Detail on (b) hosting Nina-specific features:

- **pi extension API** (`packages/coding-agent/docs/extensions.md`): TS modules loaded via
  `--extension` or auto-discovery. `pi.on(...)` fires `session_start`, `before_agent_start`,
  `agent_start`, `agent_end`, `agent_before_settle`, `agent_settled`, `turn_end`,
  `tool_call`, `tool_result`, `input`, `context`, `before_provider_request`,
  `session_before_compact`/`session_compact`, `model_select`, etc. `pi.registerTool()`,
  `pi.registerCommand()`, `pi.appendEntry()` persist state across restarts; custom tools
  reference an `input-transform-streaming.ts` example for mid-stream steering via
  `streamingBehavior`. The RPC mode (`rpc-commands.md`) exposes `steer`, `follow_up`, `abort`,
  `set_steering_mode`, `compact`, `set_auto_retry`, `fork`, `switch_session` over JSONL —
  workable for an external Python supervisor, but goals/idle would be an outer process
  polling `agent_settled`, and memory/key routing would not be first-class.
- **OpenCode plugin API** (`packages/plugin/src/promise/`, `packages/core/src/plugin/goal.ts`):
  `Plugin.define({id, setup})`, domain transforms (`tool.transform`, model/provider/mcp/skill
  registration), runtime hooks incl. `ctx.session.hook("retry", ...)`, `ctx.permission.hook`,
  `ctx.shell.hook`, and `experimental.idle` (runs when a session has no pending input and can
  inject a synthetic message). OpenCode already ships a session goal plugin with a
  continuation/judge loop, so goals would be duplicated or replaced rather than owned.
  Control comes from an in-process `OpenCode.create()` SDK, HTTP server, or ACP CLI.

So hosting is technically viable in both (evidence above), but makes steering/goals/idle
second-class in pi or duplicated in OpenCode, and adds a runtime bridge for Nina's Python
memory and key pool.

## Recommended composition (a): what to take and what to leave

| Need | Take from | Evidence | Leave out |
|---|---|---|---|
| Fuzzy edit / rename matching | pi `coding-agent/src/core/tools/edit-diff.ts` (normalize, fuzzy fallback, CRLF/CJK handling, multiple replacements) + Codex `apply-patch/src/seek_sequence.rs` (exact → trailing-ws → both-ws, EOF-start preference) | Read both; Nina's only bench failure is `rename_notify_function` | Aider's whole repo-map and editor/architect formats (large complexity, separate product bet) |
| Edit strategy / prompt shape | Aider edit-format findings; Nina already uses `fs_patch`; add Codex-style strict patch hint only for failing cases | Aider coders + existing Nina gap analysis | new model-specific coder zoo |
| Provider reliability | Keep Nina KeyPool + Retry-After logic; port pi's retry classification (`packages/ai/src/utils/retry.ts`, `provider-retry.ts`, overflow detection) or Codex `codex-client/src/retry.rs` rule set; optionally adopt official `openai` Python SDK (Apache-2.0) behind KeyPool when streaming/tool-call parsing needs it | Verified files; Nina already tests cooldown ordering | litellm as a dependency for now (140+ providers, heavy; it also exists under an enterprise license directory) — add only when non-OpenAI-compatible providers become a goal |
| Loop reference | mini-swe-agent `agents/default.py` as a minimal regression oracle and cost/step cap checklist | Read | rewriting Nina's loop; it is not the failure point |
| MCP client | Python `mcp` SDK (MIT, pinned by Hermes as `mcp==2.3.0`) or a port of pi's `pi-mcp` | Verified dependency/license via `gh repo view`; pi package read | building an MCP transport from scratch |
| Goals / idle / steering / keys / memory / tier profile | Stay in `nina_pkg/nina/core/` | 344 tests, existing modules | migration into a foreign plugin API |

## First step and one-week test-first plan

**First step (before any refactor):** reproduce the single failing acceptance task and make
the edit-matching gap explicit in tests. Run the existing gate once to confirm the baseline
(`python3 bench/harness_compare.py --tasks --models 30b`, ~15 min, writes
`bench/results/harness_compare_tasks.jsonl`). Add failing unit tests in `nina_pkg/tests/core/`
derived from the `rename_notify_function` trace: function rename with repeated whitespace,
CRLF, partial-line context, and two occurrences where one is already renamed. No `nina_pkg/`
edits happen in this research task; this is the first implementation move.

| Day | Work | Done when |
|---|---|---|
| 1 | Pin baseline gate result; extract failing prompts/traces into failing matcher tests | New tests fail for the same reason the bench task fails |
| 2 | Port pi's edit-diff matching (with MIT attribution) into `tools_core.py`'s fuzzy replace path; keep existing behavior as fallback | Matcher tests green; all existing 344 tests still green |
| 3 | Add Codex-style strictness ladder / hints for unmatched patches; reproduce `rename_notify_function` locally | Failing task passes in local harness run; tests prove no test/bench files are touched (`test_untouched`) |
| 4 | Port retry classification rules from pi/Codex into `llm.py` without changing KeyPool cooldown semantics; add tests for 429/5xx/overlong-context | Failure-path tests green; existing KeyPool tests unchanged |
| 5 | Vendor Python `mcp` client behind a small Nina interface with fake-server unit tests; no network calls in tests | Unit tests green; optional extra, not required by the edit gate |
| 6 | Run full gate `python3 bench/harness_compare.py --tasks --models 30b`; compare per-task pass and avg seconds to the 15/16 / 48 s baseline; write results to the existing JSONL | 16/16 on 30b with no `test_untouched` violations and no avg-time regression beyond noise |
| 7 | Review diff (fresh eyes/other model if available), update this doc and the owning ticket; keep fallback branch (b) notes only if falsified | Decision recorded with measured before/after |

## Acceptance and what falsifies the recommendation

Acceptance command (unchanged):

```
python3 bench/harness_compare.py --tasks --models 30b
```

Pass condition: Nina 16/16 on the 15:16 baseline → 16:16, `test_untouched` true on every row,
no rate-limit rows caused by removed retry/cooldown logic, avg wall time comparable to 48 s.
jcode remains the comparison ceiling at 16/16 / 39 s; pi's row covers only 8 tasks, so it is
not a full-suite comparison.

Falsifiers (any one means switch direction rather than tune):

1. If after the fuzzy matcher port and the failure trace test, `rename_notify_function` still
   fails, the bottleneck is not edit matching (likely loop/prompt/tool schema) — stop porting
   and profile that task before adding more pieces.
2. If 16/16 is achieved only by touching test or bench files, or by special-casing task names,
   the result is invalid; revert.
3. If Nina's own core fails a second, independent capability family (e.g. mid-turn steering,
   multi-turn goal continuation with verification, compaction under long tool schemas) that pi
   or OpenCode passes out of the box without custom plugin code, then option (b) becomes
   cheaper than maintaining those modules — record the failing trace, then trial a pi RPC
   supervisor or OpenCode plugin prototype for one day and compare tests/pass rate.
4. If implementing retries/MCP inside (a) requires duplicating more than ~2 weeks of provider
   reconciliation that pi `ai` or OpenCode already has (e.g. many non-OpenAI providers with
   streaming/tool-call edge cases), reconsider adopting an existing provider layer or (b)/OpenHands
   SDK rather than rebuilding it.
5. If two independent attempts at the matcher port fail, stop and say what is ruled out; do
   not start a fork of a whole harness as a rescue.

## Unverified and limits

- No cloned repository code was run; all lineage facts are from files read in this session.
  Benchmark scores quoted by upstream READMEs (mini-swe-agent >74% SWE-bench, etc.) are
  unverified claims.
- OpenCode's pre-rewrite history and any lineage to prior Go code was not verified.
- pi's benchmark performance outside the repo's `evals` suite is unverified; our direct
  comparison shows pi 8/8 on 8 tasks at 118 s avg with 4 rate-limited rows.
- Prompt-supplied Nina numbers ("8/8 toy, 2/3 realistic") were not reproduced here; the
  current `harness_compare_tasks.jsonl` shows 15/16 on 16 edit tasks. `bench/real_bench.py`
  exists but was not run.
- Prior related notes: `docs/research/nina-foundation-research.md`,
  `docs/research/nina-harness-gap-analysis.md`, `docs/specs/core-bench-results.md`.
