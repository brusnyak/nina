# Research Findings: Great Autonomous Engineering Agent CLI/TUI UI

Primary-source research on what makes a great autonomous engineering agent CLI/TUI UI, covering Hermes Agent, Claude Code, and general TUI best practices. Every claim cites its primary source (official docs page or source file).

## Primary sources consulted

| Area | Source | URL |
|------|--------|-----|
| Hermes CLI/TUI | Hermes docs — CLI Interface | https://hermesagent.com/docs/user-guide/cli |
| Hermes TUI | Hermes docs — TUI | https://hermesagent.com/docs/user-guide/tui |
| Hermes tools | Hermes docs — Tools & Toolsets | https://hermesagent.com/docs/user-guide/features/tools |
| Hermes personality | Hermes docs — Personality & SOUL.md | https://hermesagent.com/docs/user-guide/features/personality |
| Hermes skins/themes | Hermes docs — Skins & Themes | https://hermesagent.com/docs/user-guide/features/skins |
| Hermes source | `hermes_cli/main.py` (CLI entry) | https://raw.githubusercontent.com/NousResearch/hermes-agent/main/hermes_cli/main.py |
| Hermes TUI source | `hermes_cli/main_tui_launch.py` (TUI launcher) | https://github.com/NousResearch/hermes-agent/blob/main/hermes_cli/main_tui_launch.py |
| Claude Code architecture | Claude Code docs — How Claude Code works | https://docs.anthropic.com/en/docs/claude-code/how-claude-code-works |
| Claude Code interactive | Claude Code docs — Interactive mode | https://docs.anthropic.com/en/docs/claude-code/interactive-mode |
| Claude Code CLI reference | Claude Code docs — CLI reference | https://docs.anthropic.com/en/docs/claude-code/cli-reference |
| Claude Code sessions | Claude Code docs — Manage sessions | https://docs.anthropic.com/en/docs/claude-code/sessions |
| Claude Code best practices | Claude Code docs — Best practices | https://docs.anthropic.com/en/docs/claude-code/best-practices |
| Claude Code permissions | Claude Code docs — Configure permissions | https://docs.anthropic.com/en/docs/claude-code/permissions |
| Claude Code fullscreen | Claude Code docs — Fullscreen rendering | https://code.claude.com/docs/en/fullscreen.md |

## Executive summary (5 recommendations)

1. **Fixed composer + scrolling transcript in an alternate screen buffer** — Hermes' classic CLI prints everything into scrollback as plain rows (never width-dependent), while its TUI renders on the alternate screen with differential updates, a fixed composer at the bottom, and no scrollback clutter on quit. Claude Code's fullscreen mode does the same (fixed input box, only visible messages in the render tree). This is the core "nice TUI" pattern.
2. **Emoji-led tool rows with colored status glyphs** — Hermes renders each tool call as `┊ 💻 terminal \`ls -la\` (0.3s)` with `✗` in red on failure and a `│` diff block underneath; Claude Code shows one-line tool summaries plus a collapsible diff panel. Tool results should be clickable/collapsible.
3. **Explicit verification status** — Claude Code's agentic loop is gather → act → verify, with checkpoints (`Esc` twice to rewind), permission prompts ("Yes / Yes don't ask again / No"), and Stop hooks that block turn completion on exit code 2. Hermes shows a turn summary line `─ 15.0s · edited 1 file +4 -0 · read 2 files · 8:27 AM` plus `✗ [exit 1]` in red on failure.
4. **Slash-command palette + multiline editing** — Hermes: `/` opens an autocomplete dropdown (floating panel in TUI), `Alt+Enter`/`Ctrl+J`/`Shift+Enter` for newlines, `\` + Enter backslash continuation, `Ctrl+G`/`Ctrl+X Ctrl+E` to open `$EDITOR`. Claude Code mirrors these and adds `!` shell mode, `@` file mentions, `:` emoji shortcodes.
5. **Session model: persistent SQLite/JSONL transcripts, resume/fork/backtrack** — Hermes resumes from `~/.hermes/state.db` SQLite with lineage; Claude Code uses JSONL transcripts under `~/.claude/projects/`, with `--continue`, `--resume`, `--fork-session`, `/branch`, and `Esc Esc` rewind. Both persist across restarts.

---

## 1. Layout / structure

### Recommendation: split screen into banner, transcript, fixed composer, status line

**Hermes classic CLI (`modern` layout)** — a 40-column accent bar opens each user message/answer; reasoning blocks use a dim bar ending in `∴ Thought for 3s · <title>`; tool calls led by emoji (`📖 Read`, `💻 $`); `✗` in red on failure with exit code; `│` diff under edit rows; `☤` answer; `─` turn summary line (`15.0s · edited 1 file +4 -0 · read 2 files · 8:27 AM`). The composer's top rule carries live activity (spinner, what's running, elapsed time, streamed tokens) on the left and session title on the right; **no spinner row is printed into the scrollback**. A status line sits under the composer with model, context, cache hit, latency, tokens/s, background work, goal, duration, YOLO badge, and cwd+git branch on the left; right-hand side shows the keys that do something right now. Welcome banner shows model, terminal backend, cwd, available tools, installed skills at a glance.
> Source: https://hermesagent.com/docs/user-guide/cli (Layout styles, Status Bar)

**Hermes TUI** — alternate-screen rendering with differential updates (no flicker when streaming, no scrollback clutter on quit), native scrollback mode available via `--tui-native`, collapsible banner sections (Tools open; Skills/System Prompt/MCP Servers collapsed with `▸`/`▾` chevrons), live work dock above the status bar showing subagents + background processes, per-prompt elapsed time `⏱ 12s/3m 45s` live then frozen `⏲ 32s / 3m 45s` after completion.
> Source: https://hermesagent.com/docs/user-guide/tui (Why the TUI, Collapsible banner sections, Status line)

**Claude Code fullscreen** — draws on the terminal's alternate screen buffer like vim/htop, only renders currently visible messages (flat memory in long conversations), input box stays fixed at the bottom instead of moving as output streams in, mouse support (click-to-position, click-to-expand collapsed tool results, Cmd/Ctrl+click URL/file path, drag-to-select with auto-copy on release).
> Source: https://code.claude.com/docs/en/fullscreen.md (What changes, Use the mouse, Scroll the conversation)

**Concrete recommendation:** Render the transcript in an alternate-screen TUI with a fixed composer at the bottom, a status line beneath it, collapsible banner sections at startup, and an expandable live work dock. Keep spinner/activity out of the scrollback. Show per-turn elapsed time and cwd+git branch in the status line.

---

## 2. Turn separation

### Recommendation: clear per-turn delimiters with a summary line and stable glyphs

**Hermes** — each turn is visually separated: a 40-column accent bar opens the user message and answer; reasoning ends with `∴ Thought for 3s · <title>`; tool calls use emoji prefixes; the turn closes with a `─` summary line (`duration · files edited +/- · files read · time`). When streaming is off / classic layout, answers are boxed in panels. On resize, rows keep their wrapping (answers wrap between words; code blocks/tables/links print whole so mouse-copy gives original lines). `display.answer_wrap: terminal` opts into whole-line printing with terminal wrapping.
> Source: https://hermesagent.com/docs/user-guide/cli (Layout styles)

**Hermes multiline paste preview** — pasting a multi-line block echoes a compact single-line preview (`[pasted: 47 lines, 1,842 chars — press Enter to send]`) instead of dumping the whole payload into the scrollback; full content still sent.
> Source: https://hermesagent.com/docs/user-guide/cli (Multiline paste preview)

**Concrete recommendation:** Separate turns with accent bars + a trailing summary line (duration, files changed, timestamp). Wrap prose between words, print code blocks whole, and show a compact paste preview for multiline pastes rather than flooding scrollback.

---

## 3. Tool call visualization

### Recommendation: emoji-led tool rows, colored pass/fail glyphs, collapsible results, diff panels

**Hermes tool execution feed:**
```
┊ 💻 terminal `ls -la` (0.3s)
┊ 🔍 web_search (1.2s)
┊ 📄 web_extract (2.1s)
```
Thinking animation cycles faces (`◜`, `◠`, `✧`) with verbs. `display.tool_preview_length` caps preview chars (default 0 = no limit). `/verbose` cycles `off → new → all → verbose`. Tool emojis overridable per tool via skin `tool_emojis`; `tool_prefix` char (`┊`) prefixes tool output lines.
> Source: https://hermesagent.com/docs/user-guide/cli (Tool Progress Display, Tool Preview Length); https://hermesagent.com/docs/user-guide/features/skins (Colors, tool_prefix, tool_emojis)

**Hermes failure rendering:** `✗ $ pytest -q  0.4s [exit 1]` — red `✗` with exit code. A refused `skill_manage` write keeps its emoji and shows the reason dim (agent retries itself).
> Source: https://hermesagent.com/docs/user-guide/cli (Layout styles)

**Hermes tool result annotations** — signal deaths explained (e.g. exit `-9`/`137` → "terminated by signal 9: SIGKILL — often the kernel OOM killer"); UTF-16 files transcoded with a disclosure hint.
> Source: https://hermesagent.com/docs/user-guide/features/tools (Tool result annotations)

**Claude Code tool visualization** — transcript viewer (`Ctrl+O`) shows detailed tool usage with timestamp + model per assistant message; expands collapsed lines (MCP calls shown as one line `Called slack 3 times`). Fullscreen mode: click a collapsed tool result to expand it (tool call + result expand together); click underlined file paths to open beside the conversation (needs git repo, ≥110 columns). `/diff` opens a panel beside the conversation to watch changes accumulate.
> Source: https://code.claude.com/docs/en/interactive-mode.md (Transcript viewer); https://code.claude.com/docs/en/fullscreen.md (Use the mouse, View a file beside the conversation, Watch your changes in the diff panel)

**Claude Code permission prompt UI** — shows what Claude is about to do with options: Yes / Yes and don't ask again / Yes and switch to auto mode / No; Tab adds a comment to the answer. Approval rules saved to `.claude/settings.local.json` at git repo root (resolved through worktrees).
> Source: https://docs.anthropic.com/en/docs/claude-code/permissions (Permission system, Add a comment when you answer a permission prompt)

**Concrete recommendation:** Render tool calls as emoji-prefixed rows with duration, use red `✗` + exit code for failures and green for success, make tool results collapsible/clickable (expand call + result together), show file-path links that open beside the conversation, and provide a side diff panel for accumulated file changes. Surface signal-death explanations and encoding hints in tool results.

---

## 4. Verification status display

### Recommendation: explicit pass/fail per turn, checkpoints, approval prompts, Stop-hook-style gating

**Hermes turn summary:** `─ 15.0s · edited 1 file +4 -0 · read 2 files · 8:27 AM`. Failure row: `✗ $ pytest -q  0.4s [exit 1]` in red. Status bar shows model, context bar with color-coded thresholds (green <50%, yellow 50–80%, orange 80–95%, red ≥95%), cost, context compression count `🗜️ N`, active background tasks `▶ N`, duration, session title gold badge, YOLO warning `⚠ YOLO`.
> Source: https://hermesagent.com/docs/user-guide/cli (Layout styles, Status Bar)

**Hermes checkpoint/backtrack:** `Esc Esc` (double) opens transcript browser with latest prompt selected in reverse video; `←`/`h` and `→`/`l` pick older/newer prompt; `↑`/`↓` scroll; `Enter` puts selected prompt in composer and sending cuts the session back to just before it (nothing removed until sent); `f` forks a new session from before that prompt. `/busy` controls mid-turn redirect (`interrupt` default / `queue` / `steer`).
> Source: https://hermesagent.com/docs/user-guide/cli (Keybindings, Redirecting the Agent Mid-Turn)

**Claude Code agentic loop** — three phases: **gather context → take action → verify results**; Claude decides each step and course-corrects. You can interrupt at any point.
> Source: https://docs.anthropic.com/en/docs/claude-code/how-claude-code-works (The agentic loop)

**Claude Code checkpoints** — snapshots files Claude edits so you can restore them; `Esc` twice rewinds to a previous state. Separate from git; covers file changes only (not remote systems/APIs/deployments).
> Source: https://docs.anthropic.com/en/docs/claude-code/how-claude-code-works (Undo changes with checkpoints)

**Claude Code permission modes** — `default`(Manual): prompts before most edits/shell/network; `acceptEdits`: auto-accepts file edits + common fs commands; `plan`: explore then propose plan before work; `auto`: background classifier blocks risky actions; `dontAsk`: auto-denies prompted calls; `bypassPermissions`: skips prompts. Deny/ask/allow rules evaluated in order (deny → ask → allow).
> Source: https://docs.anthropic.com/en/docs/claude-code/permissions (Permission modes, Permission system)

**Claude Code Stop hook** — runs a script whenever Claude tries to end its turn; exit code 2 blocks the stop and sends stderr output back to Claude as the reason it can't finish. Used to enforce typecheck/test before completion.
> Source: https://docs.anthropic.com/en/docs/claude-code/best-practices (Enforce the check with a Stop hook)

**Concrete recommendation:** Show a per-turn pass/fail verification status (green check / red ✗ with exit code), a context-usage bar with color thresholds, cost/duration, and YOLO-style warning when auto-approve is on. Support checkpoint rewind (`Esc Esc`), plan mode (propose before acting), and a Stop-hook-style gate that blocks turn completion until a check passes.

---

## 5. Session / help model

### Recommendation: persistent transcripts, resume/fork/backtrack, categorized help overlay, session switcher

**Hermes sessions** — stored in SQLite `~/.hermes/state.db` (session metadata, message history, lineage across compressed/resumed sessions, FTS5 indexes). Resume: `hermes --continue`, `-c <title>`, `--resume <id>` or `<title>`, `--resume latest --in ./dir`. On exit, prints resume command with session ID, duration, message count. `/title` names a session; `hermes sessions list`/`rename`. Context compression summarizes middle turns preserving first 3 and last 20.
> Source: https://hermesagent.com/docs/user-guide/cli (Session Management, Session Storage, Context Compression)

**Hermes TUI session switcher** — `Ctrl+X` or `/resume` lists live TUI sessions; `↑`/`↓` select, `Enter` switches, `Ctrl+D` closes, `Ctrl+N` starts blank, `Ctrl+R` refreshes, `Esc` closes; `+new` row to dispatch a new session with optional model choice via `Tab`.
> Source: https://hermesagent.com/docs/user-guide/tui (Live session switcher)

**Hermes `/help`** — TUI renders it as an overlay with categorized commands, arrow-key navigable; classic CLI prints command list. `/skin` live-preview theme change as you browse.
> Source: https://hermesagent.com/docs/user-guide/tui (Slash commands table)

**Hermes background sessions** — `/bg <prompt>` spawns a separate agent session in a daemon thread (isolated conversation, same config, non-blocking); results appear as a boxed panel; `bell_on_complete` rings terminal bell.
> Source: https://hermesagent.com/docs/user-guide/cli (Background Sessions)

**Claude Code sessions** — JSONL transcripts under `~/.claude/projects/<project>/<session-id>.jsonl`, saved continuously. `--continue` reopens most recent in current dir; `--resume <id>`/`<name>`/`<transcript-path>`; `--fork-session` copies history into a new session ID leaving original unchanged; `/branch` copies transcript up to that point. Session picker: `↑`/`↓` navigate, `Enter` resume, `Space` preview, `Ctrl+R` rename, `/` search, `Ctrl+A` all projects, `Ctrl+W` all worktrees, `Ctrl+B` current branch, `Esc` exit. Sessions tied to directories; worktrees enable parallel sessions. Retention configurable (`cleanupPeriodDays`, default 30 days).
> Source: https://code.claude.com/docs/en/sessions.md (Resume a session, Use the session picker, Branch a session, Where transcripts are stored)

**Claude Code `/context`** — shows what is consuming context space. Auto-compaction summarizes; `CLAUDE.md` + compact instructions preserved.
> Source: https://docs.anthropic.com/en/docs/claude-code/how-claude-code-works (The context window, When context fills up)

**Concrete recommendation:** Persist transcripts to a local DB/JSONL, support `--continue`/`--resume`/`--fork-session`/`/branch`, show a resume command on exit, provide an arrow-navigable session picker with project/worktree filters, render `/help` as a categorized navigable overlay, and add a `/context`-style context-usage view.

---

## 6. Command palette / slash commands

### Recommendation: `/` palette with descriptions + floating panel, shell mode `!`, file mentions `@`, emoji `:`, editor binding `Ctrl+G`

**Hermes slash commands** — type `/` for autocomplete dropdown (TUI: floating panel with descriptions, not inline dropdown). Built-ins: `/help`, `/model`, `/tools`, `/skills browse`, `/bg`, `/btw`, `/skin`, `/voice`, `/reasoning`, `/title`, `/status`, `/context`, `/resume`, `/personality`, `/busy`, `/queue`, `/rewind`, `/compress`, `/stop`, `/approve`, `/answer`, `/discard`, `/yolo`, `/copy`. Commands case-insensitive. Skills auto-registered as slash commands (`/excalidraw`, `/github ...`). Quick commands (user-defined `type: exec`/`alias` in config.yaml) run shell commands without LLM.
> Source: https://hermesagent.com/docs/user-guide/cli (Slash Commands, Quick Commands, Skill Slash Commands, Personalities); https://hermesagent.com/docs/user-guide/tui (Slash commands table: `/help` overlay, `/model` modal picker grouped by provider with cost hints, `/skin` live preview, `/verbose details`, `/usage` rich panel, `/agents` observability overlay)

**Hermes multiline input** — `Alt+Enter`, `Ctrl+J`, or `Shift+Enter` for newline; `\` + Enter backslash continuation; `Ctrl+J` and backslash enabled by default (matching Claude Code / Codex / OpenCode). `Shift+Enter` only when terminal sends distinct sequence (Kitty protocol / modifyOtherKeys). `Ctrl+G` / `Ctrl+X Ctrl+E` opens `$EDITOR`; save-and-quit sends as prompt. `Ctrl+S` stashes draft (stack of drafts, `📌 N` badge); `Ctrl+C` clears draft or interrupts agent (double-press within 2s force exits); `Ctrl+D` exits on empty prompt; `Ctrl+Z` suspends (Unix); `Tab` accepts auto-suggestion ghost text or autocompletes slash commands; `!<command>` shell mode (zero model cost, not added to history, runs in session cwd, approvals still apply, non-zero exits shown as `! exited <code>`).
> Source: https://hermesagent.com/docs/user-guide/cli (Multi-line Input, Keybindings, `!` Shell Mode)

**Claude Code quick commands** — `/` at start = command or skill; `!` at start = shell mode (output added to session, Claude responds); `@` = file path mention with autocomplete (also suggests live sessions for cross-session messaging); `:` = emoji shortcode; `?` on empty input = toggle shortcut help panel. Multiline: `\` + Enter, `Option+Enter`, `Shift+Enter` (native in iTerm2/WezTerm/Ghostty/Kitty/Warp/Windows Terminal 1.25+), `Ctrl+J`. `Ctrl+G`/`Ctrl+X Ctrl+E` open editor; `Ctrl+S` stash/restore; `Ctrl+C` interrupt or clear input (double Esc clears draft + saves to history); `Ctrl+D` exit (2-press confirmation within 800ms).
> Source: https://docs.anthropic.com/en/docs/claude-code/interactive-mode.md (Quick commands, Multiline input, Keyboard shortcuts)

**Concrete recommendation:** Implement a `/` command palette (floating panel with descriptions + arrow navigation), case-insensitive commands, skill auto-registration, user-defined quick commands, `!` shell mode, `@` file mentions, `:` emoji shortcodes, `Alt+Enter`/`Ctrl+J`/`\`+Enter multiline, `Ctrl+G` editor binding, and `Ctrl+S` draft stash with a stack badge.

---

## 7. Visual polish (colors, borders, typography)

### Recommendation: skinnable color palette, bordered response box, branded prompt glyph, completion menu, monospace + Unicode glyphs

**Hermes skins** — separate personality (how it speaks) from skin (how it looks). Built-in skins: `default` (gold `#FFD700`/kawaii), `ares` (crimson/bronze), `mono` (all gray `#555555` borders, `#c9d1d9` text), `slate` (royal blue `#4169e1`), `daylight` (light theme), `warm-lightmode`, `poseidon`, `sisyphus`, `charizard`. Each has custom spinner verbs and ASCII-art banner. `/skin <name>` switches live; `display.skin` in config.yaml makes it permanent. Unknown skins fall back to `default`.
> Source: https://hermesagent.com/docs/user-guide/features/skins (Built-in skins, Change skins)

**Hermes skin color keys** — `banner_border` `#CD7F32`, `banner_title` `#FFD700`, `banner_accent` `#FFBF00`, `banner_dim` `#B8860B`, `banner_text` `#FFF8DC`, `ui_accent` `#FFBF00`, `ui_label` `#DAA520`, `ui_ok` `#4caf50` (green), `ui_error` `#ef5350` (red), `ui_warn` `#ffa726` (orange), `prompt` `#FFF8DC`, `input_rule` `#CD7F32`, `response_border` `#FFD700`, `session_label` `#DAA520`, `session_border` `#8B8682`, `status_bar_bg` `#1a1a2e`, `selection_bg` `#3a3a55`, completion menu bg/current/meta colors.
> Source: https://hermesagent.com/docs/user-guide/features/skins (Colors)

**Hermes spinner keys** — `waiting_faces`, `thinking_faces`, `thinking_verbs`, `wings` (left/right bracket pairs). Empty = hardcoded defaults from `display.py`.
> Source: https://hermesagent.com/docs/user-guide/features/skins (Spinner)

**Hermes branding keys** — `agent_name`, `welcome`, `goodbye`, `response_label` (` ☤ Hermes `), `prompt_symbol` (`❯`), `help_header`. `banner_logo`/`banner_hero` support Rich markup (`[bold #FFD700]text[/]`) for colored ASCII art.
> Source: https://hermesagent.com/docs/user-guide/features/skins (Branding)

**Hermes custom skin YAML** — files under `~/.hermes/skins/`, inherit missing values from `default`. Full template shown in docs. `customCSS` (32 KiB cap) for GUI surfaces only (ignored by CLI/TUI). Hermes Mod community visual skin editor (npx/pinokio) generates YAML + live preview.
> Source: https://hermesagent.com/docs/user-guide/features/skins (Custom skins, Hermes Mod)

**Claude Code visual polish** — fullscreen alternate-screen rendering eliminates flicker; mouse capture with copy-on-select (falls back to OSC 52 over SSH, tmux buffer, pbcopy/wl-copy/xclip); syntax highlighting toggle for code blocks (`Ctrl+T` in `/theme`); light-terminal auto-detection via `COLORFGBG`/OSC 11 probe; `CLAUDE_CODE_DISABLE_MOUSE=1` keeps flicker-free rendering with native terminal selection; `CLAUDE_CODE_ALT_SCREEN_FULL_REPAINT=1` for terminals that mis-render incremental writes (Windows Terminal/ConPTY).
> Source: https://code.claude.com/docs/en/fullscreen.md (Visual/theme, Keep native text selection, Troubleshooting); https://hermesagent.com/docs/user-guide/tui (Light-terminal detection)

**Concrete recommendation:** Provide a skinnable color palette (banner/ui/status colors with ok/warn/error semantics), a bordered response box with a branded label, a distinct prompt glyph, monospace typography with Unicode box-drawing/spinner glyphs, light/dark auto-detection, syntax highlighting for code blocks, and copy-on-select with OSC 52/tmux/pbcopy fallbacks. Expose all colors/glyphs as editable config (YAML) with live preview and inheritance from a base theme.

---

## Summary: how to apply to Nina

Nina's current CLI (`cli.py`) uses Rich `Panel` for the banner and plain `print` for turns. To reach a Hermes/Claude Code-grade TUI:

1. **Layout:** alternate-screen transcript + fixed bottom composer + status line beneath it; keep spinner/activity out of scrollback; collapsible banner sections (tools/skills/system prompt/MCP).
2. **Turn separation:** accent bar per turn + trailing `─` summary line (duration, files +/- , time); wrap prose between words, print code blocks whole, compact paste preview.
3. **Tool calls:** emoji-prefixed rows (`┊ 💻 terminal ...`), red `✗` + exit code on failure, green on success, collapsible/clickable results, side diff panel, signal-death + encoding annotations.
4. **Verification:** pass/fail per turn, context-usage color bar, cost/duration, YOLO badge, `Esc Esc` checkpoint rewind, plan mode, Stop-hook-style completion gate.
5. **Sessions:** local persistent transcript DB, `--continue`/`--resume`/`--fork-session`/`/branch`, resume command on exit, arrow-navigable session picker, `/context` usage view.
6. **Commands:** `/` palette with descriptions (floating panel in TUI), case-insensitive, skill auto-registration, user quick commands, `!` shell mode, `@` mentions, `:` emoji, `Alt+Enter`/`Ctrl+J`/`\` multiline, `Ctrl+G` editor, `Ctrl+S` stash stack.
7. **Visual polish:** skinnable color palette (banner/ui/ok/warn/error), bordered response box with branded label, prompt glyph `❯`, monospace + Unicode glyphs, light/dark auto-detect, syntax highlighting, copy-on-select with OSC 52/tmux/pbcopy fallback, editable YAML themes with base-theme inheritance.
