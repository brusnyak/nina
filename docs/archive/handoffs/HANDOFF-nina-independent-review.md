# Independent review of Nina's foundation

18 Dec 2026. Paste the prompt below into separate fresh Claude and Codex sessions in the Nina workspace and provide the two exports from the original chat's scratch directory. The new session will have its own scratch location, so attach or pass the absolute paths of the original exports. Ask both for a read-only review and keep the first reports separate. If the reviewers can see prior agent memory, tell them to ignore it for the first pass. Fresh sessions reduce anchoring and do not guarantee independence.

## Paste into each fresh session

> I want an independent product and architecture review of Nina in `/Users/yegor/Developer/nina`. The user wants a small standalone agent with a strong engine that learns the owner and the work, takes initiative, and can grow its reach through research, observation, tools and integrations. The goal includes verified outcomes, useful capability growth, and gated self-evolution. The user suspects an important part of the vision is still missing.
>
> Start with the supplied owner-only vision excerpts, `nina-owner-vision-excerpts.md`. Then inspect the current checkout and the Phase A evidence in `docs/specs/core-bench-results.md`. Use the source and Git status to distinguish shipped behavior, legacy behavior, local changes, and aspirations. Draft and preserve your own first-pass interpretation **before** reading the full transcript, current design docs, prior research, or the other review. Treat the owner's statements as intent to interpret and the source files as evidence.
>
> In the first pass, name at least two genuinely different possible foundations. Explain what each would make easier, what each would fail at, and which concrete observation would change your choice. Identify the missing product question and the least expensive proof that could settle it. Test the build-versus-compose alternative using a configured personal agent with the same mandate and tools. Keep the approved inline Nina entry point in view.
>
> In the second pass, read the supplied `nina-session-transcript.md` and compare your view with `docs/VISION.md`, `docs/runway/RUNWAY.md`, and `docs/research/nina-jarvis-competitive-evidence.md`. Read `docs/research/nina-foundation-research.md` after that comparison. Record what you changed and why. Independently verify important claims against primary sources and include adjacent precedents, for example human-computer interaction, control or operations, process observation, experimental design, and safe software delivery. Existing products and benchmarks may be reused. Identify which claims are documented capabilities and which require comparable runs.
>
> Return (1) a one-sentence product definition, (2) a short account of what the owner wants and what remains unresolved, (3) a current-vs-target map, (4) a minimum foundation spec with explicit responsibilities, (5) a stage-gated roadmap and first executable acceptance case, and (6) the strongest reason to build Nina and the strongest reason to use an existing agent. Include stop, simplify, or reuse criteria. Name one question the owner actually needs to decide. Show the sources and evidence that drove the verdict. Favor direct disagreement over consensus. Read-only review, no production changes, paid runs, credential access, or external sharing of owner material.

## Compare the two reviews

Compare the stated product, the missing variable, the first test, and the proposed stopping criteria before comparing feature lists. Resolve disagreements with a replay or an owner decision. Shared agreement alone does not count as evidence. Give each reviewer the other's report only after both initial reviews are saved.

The transcript export contains conversation text. Pass it by local file reference to an authorized session. The raw JSONL also contains tool traffic and internal events and is unnecessary for the design review.
