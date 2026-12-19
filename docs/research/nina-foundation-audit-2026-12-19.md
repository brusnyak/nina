# Nina foundation audit

## What the failures showed

| Observation | Evidence | Conclusion |
|---|---|---|
| An update could silently follow an older checkout | The updater searched cwd and configured workdir before choosing pipx. The old verification added the source directory to `PYTHONPATH`. | Update must follow the installed origin or an explicit source. It must verify the interpreter that the launcher actually uses. |
| Model display disagreed with the footer | The startup banner and bare `/model` displayed the fallback. The prior runner assigned the first Auto result back to the requested mode, then treated it as a pin. | Auto now routes per turn. The CLI reports mode and last selection independently. Catalog ranking still trusts sparse, non-comparable samples, so use fixed-model repeated runs for benchmarking. |
| Nina said GitHub was unavailable | Both `gh --version` and `gh api user --jq 'true'` worked through `run_command` with its scrubbed environment. The rejected chains and pipes from the transcript failed the command policy in a direct reproduction. Bare Nina in Orca successfully ran `gh --version` on a live model turn. | Improve descriptions, recovery and connector discovery. Keep the existing shell boundaries. A rejected invocation proves only that invocation was rejected. |
| Nina claimed the sibling voice project did not exist | The supplied transcript searched Nina's workspace. Code actually exists under `~/Developer/nina-voice`. An absolute workspace glob returned an apparent empty result before this fix. | Absolute globs now resolve within the workspace and report out-of-root requests. Use `nina --workdir ~/Developer/nina-voice` for direct sibling work. |
| Large token counts and slow turns | In the shared keylog interval bounded by that session's final replies, one sample had 41 entries and 159,550 reported tokens. The stopped turn's interval had four entries totaling 104,018, around 26k each. The shared log cannot attribute overlapping calls or distinguish missing usage from retries. | The footer sums multiple provider requests and can grow even with few tool steps. This data does not establish throttling or a provider error code. |
| Some counts are underestimates | The fresh live GitHub check logged two `model_usage` entries of 52 and 17, both marked estimated, with no prompt/completion usage from the streaming provider. The fallback counts response size. | Use the new phase, model and usage counters before changing limits. Real input and output tokens need provider accounting. |

Two code paths can inflate context. Each turn starts from persisted history.
`compact()` trims only older tool results once its character target is exceeded.
Old user messages and assistant reasoning can remain over budget, while the
summarization trigger estimates content separately against the model window.
Repeat the captured workflows in a new and a long session with the model pinned
and compare provider-reported input, tool errors, request count and latency. Next,
record retry class and latency without response bodies. Provider benchmarks need
actual request telemetry, independent acceptance, and the same task fixtures.
[NVIDIA NIM API reference](https://docs.nvidia.com/nim/large-language-models/reference/api-reference).

## Update and index checks

- The normal pipx launcher is an editable install of the canonical Nina checkout.
  Running it from `/private/tmp` reported `94cda06+local` and the canonical source.
  The separate VCS-channel fixture used a throwaway pipx environment and local Git
  upstream. The same-version update moved from `e890475` to `bf35c72`; a fresh
  interpreter imported a file present only in the second commit.
  [Direct URL metadata](https://packaging.python.org/en/latest/specifications/direct-url-data-structure/),
  [pip VCS support](https://pip.pypa.io/en/stable/topics/vcs-support/),
  [pipx CLI reference](https://pipx.pypa.io/stable/reference/cli.html).
- Run `python3 scripts/code_size.py --python` for the Python subtotal or omit
  `--python` for tracked source across the app. Add `--files` for individual
  counts. Physical lines include comments and blanks. Generated and untracked
  files are outside the count.
- CodeGraph 0.9.3 already existed on this Mac. Initialization indexed 135 files
  in 1.1 seconds and created a roughly 7.4 MB local index. A query for
  `perform_self_update` surfaced the implementation, test, and CLI import.
  `rg` found the exact implementation and call directly. Use
  `codegraph sync`, then `codegraph query perform_self_update -l 3` for a bounded
  relationship lookup. The index is workspace-local and ignored by Git.
  CodeGraph was evaluated as a developer tool. Its effect on Nina's tool calls
  and tokens has yet to be measured. [CodeGraph upstream](https://github.com/colbymchenry/codegraph).

## Voice relay

The sibling repo already implements microphone transport, wake/VAD, an MLX Whisper
adapter, Piper `en_GB-alba-medium`, and a broker inbox. The current pipeline still
sends accepted speech to its own model. Its broker can relay requests and accept
spoken responses, and the wake/broker tests passed 37 checks. The four STT
configuration tests passed with Metal available. No microphone or memory
benchmark ran.

The next voice change should connect the accepted transcript directly to one
explicitly selected conversation through the existing broker, preserving the
utterance and its ID. Speak that conversation's reply through the existing Piper
queue. Exercise one recorded turn end to end before changing the speech model.
For push-to-talk compare Parakeet TDT with Whisper; for incremental speech test
Nemotron Streaming. Compare transcript accuracy, first usable text, warm and
peak combined memory with Piper, and memory after silence. The existing
continuation note estimates about 1 GB with warm Whisper Medium. The requested
800 MB limit remains unverified for the combined process.
[Parakeet TDT model card](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3),
[Nemotron Streaming model card](https://huggingface.co/nvidia/nemotron-speech-streaming-en-0.6b).
