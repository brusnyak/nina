# Research: Adapting an Agent Harness to Model Strength (30B weak ↔ strong)

**Goal:** How an agent harness should adapt so a weak model (~30B) still works reliably while a strong model is not slowed down.

## Scope & Method
Primary sources only: OpenHands docs (stuck detector, context condenser, agent arch), aider docs (edit formats, advanced model settings, leaderboards), Cline docs (auto-compact). Searched for SWE-agent and pi-agent papers/repos; web search returned no results for those specific queries, so they are **not** cited here. Every claim below is tagged with its source URL or marked `unverified` if it was not read in a source.

## Table of Techniques

| Technique | Source URL | What it needs from the model | Measured effect (if stated) | Suitable for Nina's small core? |
|-----------|------------|------------------------------|-----------------------------|---------------------------------|
| Stuck/loop detection (5 patterns) | https://docs.openhands.dev/sdk/guides/agent-stuck-detector | Nothing from the model; counters over the action/observation history | Not quantified. Documented patterns (verified by re-reading the page 19 Dec 2026): same action+observation 4+ times; same action+error 3+ times; 3+ consecutive agent messages with no progress (monologue); two action/observation pairs alternating 6+ cycles; repeated context-window errors. On by default; halts the run | Yes. Nina covers 1, 2, 3 and (added 19 Dec) 4 |
| Context condenser / compaction | https://docs.openhands.dev/sdk/guides/context-condenser | Summarization capability (to compress history); long context window | Not quantified in doc | Partial — compaction logic is harness-side; needs model able to summarize reliably (weak 30B may lose detail; unverified) |
| Edit format matched per model (whole/diff/diff-fenced/udiff) | https://aider.chat/docs/more/edit-formats.html | Exact fenced-block syntax conformance; diff hunks vs full-file rewrite | aider: "whole" slow & costly (returns entire file); "diff"/"udiff" efficient (return only changed parts); udiff reduced GPT-4 Turbo "lazy coding" (# … original code … elisions); diff-fenced primarily for Gemini (which often fails diff fencing) | Yes — harness picks format per model; no extra model capability beyond syntax conformance |
| Weak-model pairing (strong model delegates sub-tasks to a weak/cheap model) | https://aider.chat/docs/config/adv-model-settings.html | Strong model: planning/delegation; weak model: simple edits (e.g., Claude Haiku paired with Opus/Sonnet) | Not quantified in doc | Yes for mid/strong tiers; not applicable if only one weak 30B model (unverified) |
| Repo map (symbol indexing injected into context) | https://aider.chat/docs/config/adv-model-settings.html | Read symbol definitions; no generation needed | Not quantified | Yes — harness-side index, model just reads it |
| edit_format / weak_model_name / editor_model_name per model (model-specific YAML settings) | https://aider.chat/docs/config/adv-model-settings.html | Conformance to chosen edit format; temperature on/off; tool-calling (thinking_tokens, reasoning_effort) | Not quantified | Yes — per-model config table is harness-side |
| max_tokens / max_input_tokens / max_output_tokens per model | https://aider.chat/docs/config/adv-model-settings.html | None (harness enforces) | aider: "never enforces token limits, only reports API provider errors" | Yes |
| cache_control / prompt caching per model | https://aider.chat/docs/config/adv-model-settings.html | None (harness/API-side) | Not quantified | Yes |
| Auto-compact (drop/resummarize old context when near limit) | https://docs.cline.bot/features/auto-compact | Summarization for compaction | Not quantified | Partial — compaction harness-side, but weak 30B summarization quality is unverified |
| Tool-set size limits | (no primary source found for a specific numeric cap) | Follow tool schemas; more tools = more prompt tokens & higher mis-selection risk | Not stated | Yes — harness chooses tool subset per tier (unverified value) |
| Retry & verification gates (test-lint-fix loop, re-run on failure) | (no primary source found with measured values) | Generate code; read errors; iterate | Not stated | Yes — harness-run tests; model just reads output (unverified gate thresholds) |

### Notes on what was NOT found
- SWE-agent paper/repo: web search returned no results; **not cited**.
- pi agent: web search returned no results; **not cited**.
- Measured results for stuck-detector thresholds beyond "enabled by default" were not quantified in the OpenHands doc read.
- No source gave a specific numeric tool-set size cap per model tier; those values below are unverified recommendations.

## Recommended Per-Model-Tier Profile (Nina small core)

Knobs below marked `unverified` were not read in any source and are starting values to tune.

| Knob | Weak (~30B) | Mid | Strong | Source / status |
|------|-------------|-----|--------|-----------------|
| edit_format | whole | diff | diff (or udiff if lazy-coding observed) | aider edit formats doc (source); tier mapping unverified |
| weak_model_name | self (none) | a cheaper weak model | a cheaper weak model (e.g. Haiku-class) | aider advanced settings (source) |
| use_repo_map | false | true | true | aider advanced settings (source) |
| max_input_tokens | ~16k (small context) | ~32k | ~64k–128k | aider model-metadata example (source); tier values unverified |
| max_output_tokens | ~2k | ~4k | ~8k–32k | aider model-metadata example (source); tier values unverified |
| cache_control | false | true | true | aider advanced settings (source) |
| tool-set size | small (core tools only: read, write/edit, run, grep) | medium (+search, file ops) | full set | unverified — no source gave numeric caps |
| stuck detection | enabled, tight thresholds (repeat ≥3) | enabled, default thresholds | enabled, default thresholds | OpenHands stuck detector (source); tight threshold unverified |
| context compaction | aggressive (summarize at ~50% of window) | moderate (~70%) | light (~85%) | OpenHands context condenser + Cline auto-compact (source); percentages unverified |
| retry/verification gates | every turn: lint + test + re-run on failure | on failure only | on failure only | unverified — no primary source with measured gate thresholds |
| temperature | 0 (deterministic) | 0–0.2 | 0–0.2 | aider use_temperature defaults (source); tier values unverified |
| reasoning/thinking | off | on (if supported) | on (thinking_tokens / reasoning_effort) | aider advanced settings (source) |

### Rationale (mix of sourced and unverified)
- **Weak (~30B):** Use `whole` edit format (simplest syntax, no diff-hunk conformance needed) per aider; small context and output caps because long-context handling is unreliable (unverified); tight stuck detection because weak models loop more (unverified); aggressive compaction only if the model can summarize (unverified — risk of losing detail). Do NOT pair with a separate weak model (only one model available).
- **Mid:** `diff` format; repo map on; cache on; medium tool set; default stuck thresholds.
- **Strong:** `diff`/`udiff`; full tool set; repo map + cache; high token caps; reasoning on; light compaction so the strong model is not slowed by unnecessary summarization (unverified).

### Open items (to verify with measurements)
- Exact stuck-detector thresholds that minimize false positives on a 30B model (OpenHands doc lists patterns but no tuning data).
- Whether `whole` vs `diff` actually improves success rate on a 30B model (aider states efficiency, not success-rate per model size).
- Tool-set size caps per tier (no source found).
- Measured effect of context compaction on task success for weak vs strong models (no quantified source found).

## Sources
1. OpenHands — Agent stuck detector: https://docs.openhands.dev/sdk/guides/agent-stuck-detector
2. OpenHands — Context condenser: https://docs.openhands.dev/sdk/guides/context-condenser
3. OpenHands — Agent architecture: https://docs.openhands.dev/sdk/arch/agent
4. aider — Edit formats: https://aider.chat/docs/more/edit-formats.html
5. aider — Advanced model settings: https://aider.chat/docs/config/adv-model-settings.html
6. Cline — Auto-compact: https://docs.cline.bot/features/auto-compact

**Unverified claims** in this document: tier-specific knob values (tokens, thresholds, compaction percentages, tool-set sizes), the claim that weak models loop more, the claim that strong models are "slowed" by compaction, and all measured-effect statements except those explicitly quoted above from aider/OpenHands docs.


## Correction log
- 19 Dec 2026: the first draft (written by Nina on the 120b model) listed invented stuck-detector thresholds ('thought repeated >=3 cycles', 'same action >=6 cycles total'). Row replaced after re-fetching the OpenHands page. Treat the other rows of this file as unverified until re-read; this is the failure mode the harness should expect from mid-tier models: plausible detail beyond what the fetched text says.
