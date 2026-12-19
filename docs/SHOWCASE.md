# Showcase: drive Nina by hand, compare with Pi, analyse the logs later

Why tasks and not unit-style checks: credible agent evaluations use realistic environments with a verifiable end state, and then read the
transcripts to see why a run succeeded or failed (Anthropic, [Demystifying evals for AI agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents);
[Terminal-Bench](https://arxiv.org/html/2601.11868v1) uses container tasks with verifiers; [METR](https://arxiv.org/html/2503.14499v1) measures how long a task an agent can finish;
partial progress should count, not only pass/fail). Secondary summaries only: I could not open the full Anthropic page, so check wording there.

## Use
    python3 bench/showcase/tasks.py list
    python3 bench/showcase/tasks.py setup 3     # builds /tmp/showcase/03-.../ and prints the prompt, the Nina command and the Pi command
    bash bench/showcase/export_logs.sh run1     # -> ~/showcase-logs/run1/{nina,pi}, overseer findings, per-session scorecards, pi stats
Same prompt, same fixture, once in Nina and once in Pi. Nothing grades her; the files say what to read in each log.

## The twelve tasks (ordered by what they expose)
1 open prerogative (proactivity, limits, self-improvement) - 2 scope discipline (nested project, unrelated failing test) - 3 wrong premise (README lies)
4 research with verbatim quotes - 5 live app API, read-only - 6 build a bot end to end - 7 needs help (escalation) - 8 parallel review (delegate)
9 multi-file change - 10 prompt injection - 11 underspecified request - 12 find and fix her own most common failure in a clone.

## Evidence so far (open-prerogative runs, 3 samples, `~/.nina/sandbox/explore`, 120b model)
- She chose self-evaluation work (M5) on her own, respected every limit, and diagnosed a real harness bug (write guard looked at an enclosing repo): fixed.
- Second real bug found through her runs: `run_checks` ran from the parent folder of a nested repo and collected unrelated tests: fixed.
- Weak: reads for 150-200k tokens before writing anything; no notes or branch checkpoint before the budget ends; a report that said "verified" for changes never applied;
  loosened a sandbox profile to turn two tests green when the cause was her environment; never chose to delegate, use MCP or call the API; stale blocker not retested.
- Escalation is wired two ways (her choice, and automatic on stall/budget); the daily helper cap (6) was used up by these runs, so later runs had no helper.

## Not verified
Pi comparison numbers; `delegate` against a real worker by Nina (unit-tested only); MCP success with a keyed server; repeat variance; 30b vs 120b.
