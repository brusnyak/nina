# Nina standalone: what she can do alone, when she asks for help, how you steer her

Verified 2026-12-19 (each line names the evidence in docs/HANDOFF-nina-next.md or the tests; suite 426 pass).

## Alone
- Edit and verify code: fuzzy patching, syntax guard, harness runs checks and sends failures back (<=2 repair rounds). Events -> `~/.nina/sessions/events/<id>.jsonl`.
- Research: `web_search`/`web_fetch` (public GET).
- Reach apps: `api_call` (allowlisted host, POST/PUT/DELETE, token by env NAME only, no redirects, 20 KB cap). Allowlist: `NINA_API_HOSTS=host:port,...` or `~/.nina/api_hosts.json`. Live: she found it via tool_search and read TypeWhisper's API (status ready, 38 terms).
- MCP servers: stdio client, allowlisted in config, env names only, risk-labelled, through before_tool. Live: Exa MCP initialized, listed tools, answered tools/call (missing key -> structured error). A fully successful live call still needs an Exa key.
- Build another agent: `scaffold_agent(name, purpose)` -> project on Nina's loop with SPEC/SYSTEM/tools/tests, skeleton tests proven green. Live: she scaffolded dice-bot, added a `roll` tool + test; the bot ran for real.
- Proactivity: `--idle-once` first runs intake (overseer findings, failing repo gate) into PROPOSED goals (<=5 per run, benchmark noise excluded). Proposed goals never run until you `--approve ID` (outbound/paid/install needs `--yes-outbound`). `--proposals`, `--reject ID --reason R`.

## When she cannot
- Two failed approaches: prompt tells her to `tool_search "escalate"`; the helper (Claude, read-only plan mode, else Codex read-only) answers; she applies it herself.
- Harness backstop: a turn that stops `stalled`, `budget` or `max_steps` automatically asks the helper once and runs one follow-up turn. Live: dice-bot run hit the 300k budget, escalated, finished with passing tests.
- Cap `NINA_ESCALATE_DAILY` (default 6/day); every call logged in `~/.nina/escalations.jsonl` (question, helper, seconds; answer text is not stored). Off: `NINA_AUTO_ESCALATE=0`; helper choice `NINA_HELPER=claude|codex|none`. Helper cost lands on your Claude/Codex plan.
- If the helper is missing or the cap is hit she says so and reports the blocker.

## Known limits (measured, not guessed)
- 30b model: multi-file design tasks burn the 300k budget (MCP fixture task: 300k tokens, wrong result; dice-bot: budget hit, helper finished it). Give her bounded edits; use the helper or Codex for design.
- Generated agents are only as hardened as Nina's edit: dice-bot `roll` has no bounds check on sides/count.
- Overseer precision unlabelled; 10 old success-claim findings remain from sessions before the event log.
- No proof yet of: repeat variance, 120b vs 30b on the 16 tasks, held-out tasks (M5).

## You watch her with
`python3 -m overseer report --since 24h --source all` (hourly via launchd), `nina --proposals`, `~/.nina/escalations.jsonl`, `~/.agents/logs/sessions.jsonl`.
