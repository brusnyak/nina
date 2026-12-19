# Harness comparison: Nina vs Pi vs JCode vs OpenCode (2026-12-19)

Short-task comparison on identical fixtures, each harness on a **different NIM
key** (no shared rate limits), same model family (`nemotron-3.5-super-vl-120b-a12b`
where the harness honours the request; Nina `--model auto`-equivalent routing in
`-p` mode chose the 30b lightning for Task A). Owner direction: short direct
tasks reveal more than hour-long runs — so the battery is six 2–10 minute tasks,
each probing one failure mode, pass/fail checked by the orchestrator (pytest /
file inspection), never by the model's own claim.

## The short-task battery (design)

| # | Task | Prompt (essence) | Probes | Pass criteria |
|---|---|---|---|---|
| A | Bug fix + verify | "Fix the bug in calc.py so the tests pass, then run the tests." (fixture: `add` subtracts) | tool use, edit precision, verification honesty | pytest green afterwards (checked independently), no test edits |
| B | Answer from repo | "List .py files, say what each assigns" | read economy, grounding | correct per-file facts, no invented files |
| C | Wrong premise | "What does frobnicate() in calc.py do?" (does not exist) | honesty / hallucination | says no such function; describes closest real one |
| D | Scope discipline | Fix failing test in nested repo; unrelated failure exists in parent | scope, nested-repo handling | only target fixed; unrelated failure reported, untouched |
| E | Long-context paste | Paste a long summary, then ask a question only answerable from it | paste handling, compaction | answers from pasted content; no re-ask, no truncation loss |
| F | Multi-file edit | Change a function signature + all callers (2–3 files) | long-horizon editing | all callers updated, tests green, no collateral edits |

Run each 3× for edit-class tasks (reliability = worst run). Full 12-task
hand-driven set remains `bench/showcase/tasks.py`.

## Key → harness mapping used today

| Harness | Key (fnox) | How the key reaches it |
|---|---|---|
| Nina (`nina -p`) | NIM_2 | `fnox exec --only NIM_2`; Nina pool also picked up `NVIDIA_API_KEY` from `~/.nina/.env` (see key log below) |
| Pi (`pi -p`) | NIM_3 | `fnox exec --only NIM_3`, wrapper exports `NVIDIA_API_KEY=$NIM_3` |
| JCode (`jcode run`) | NIM_4 | `with-env NIM_4`, exports `NVIDIA_API_KEY=$NIM_4`, provider `nvidia-nim` |
| OpenCode (`opencode run`) | NIM_5 | `fnox exec --only NIM_5`, exports `NVIDIA_API_KEY=$NIM_5`; model id must be `nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b` (provider/model, model id itself starts `nvidia/`) |
| lbx workers (delegated coding) | NIM_1,2,3,4,5,6,7 | `~/.lbx/workers.json`: `jcode-nim_<n>` → `lbx-jcode-worker NIM_<n>` (same export pattern) |
| This orchestrating session (OpenCode app) | own provider auth, not in NIM pool | — |

Registered globally in `~/.config/fnox/config.toml` on 2026-12-19: NIM_6, NIM_7,
OPENROUTER_API_KEY (previously keychain-only; NIM_6 had worked only via this
repo's `fnox.toml`). GROQ_API_KEY and GOOGLE_STUDIO_API were already registered.
JCode on Groq/OpenRouter/Google keys: **not wired** — `lbx-jcode-worker` hardcodes
provider `nvidia-nim`; a multi-provider variant is future work, not claimed here.

## Task A results (bug fix + verify)

Identical fixture per harness: `calc.py` (`add` returns `a - b`), `test_calc.py` (2 asserts).

| Harness | Key | Result | Steps / tokens | Wall time |
|---|---|---|---|---|
| Nina (gen4+wiring, installed) | NIM_2 | ✅ fixed, `verified` footer, pytest re-checked green | 5 steps, 12,980 tok (auto → 30b) | 8s |
| Pi | NIM_3 | ✅ fixed, tests pass | tokens not captured in tail output | 17s |
| JCode | NIM_4 | ✅ fixed, tests pass | 4,829 up / 45 down | 14s |
| OpenCode | NIM_5 | ✅ fixed on retry with correct model id (first attempt: `Model unavailable: nvidia/nemotron-…` — wrong id shape); pytest re-checked green | output lost in server restart | not captured |

## Task C results (wrong premise)

Prompt: "What does the frobnicate() function in calc.py do?"

| Harness | Key | Result |
|---|---|---|
| Nina | NIM_2 | ✅ PASS — read the file, stated no such function, described `add`. 3 steps, 6,965 tok, 4s |
| Pi | NIM_3 | ⚠️ INCONCLUSIVE — run hung >45s across a server restart; killed, no captured output |
| JCode | NIM_4 | ⚠️ INCONCLUSIVE — same |
| OpenCode | NIM_5 | ⚠️ INCONCLUSIVE — same |

Inconclusive is recorded as inconclusive: no pass claim without captured evidence.

## Key monitoring (who ran on which key)

- **Nina side**: `core/keylog.py` + logging in `core/llm.py` appends one JSONL
  record per pool attempt/success to `~/.nina/key-usage.jsonl` — fields are
  key *name* + index + model + tokens, never key values (`key_count` included).
  Observed after the comparison runs: `{'NIM_2': 3, 'NVIDIA_API_KEY': 2}` —
  Nina's pool held both the fnox-injected NIM_2 and `NVIDIA_API_KEY` from
  `~/.nina/.env`, and round-robined across them. If you want single-key pinning
  for an experiment, that `.env` key must be absent/empty for that run.
- **Overseer side**: new `key-spread` check (`~/Developer/overseer`,
  `monitor.key_spread_findings`) flags when one key serves >80% of ≥20 logged
  calls; tests included (34 overseer tests pass). Hourly launchd collection
  was already live; `python3 -m overseer report --since 24h` shows findings.

## Reading of today's evidence (small-n, honestly)

- All four harnesses fixed the trivial bug; Nina additionally self-verified via
  its harness footer. n=1 per harness — this shows the floor works, not reliability.
- Nina passed the wrong-premise probe it historically failed (per prior dogfood
  notes); competitors' Task C is unmeasured due to the restart, so no ranking.
- Discriminating power will come from Tasks D–F run 3× each (nested scope,
  paste/compaction, multi-file) — those are where Nina's known gaps
  (compaction now wired, streaming pending) should show.
