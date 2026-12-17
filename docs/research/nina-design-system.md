# Nina Design System — TUI rework

**Status:** implemented (`nina_pkg/nina/theme.py`, `nina_pkg/nina/tui.py`, `src/index.css`)  
**Themes:** Night (`#0B1014` ink slate), Day (`#F8FAFC` clean slate), Warm (`#1F1D1B` sepia) — switchable via `/theme` or `F2`  
**Brand:** Lingonberry (`❍` mark in emerald `#1FB684` + clear blue `#3B8EDF` secondary)  
**Constraint:** NO forced red — red (`#C0504A` / `#DC2626`) reserved strictly for failures and rollbacks; live `/` command drawer + full-bleed `Dimension(weight=1)` transcript + pinned composer & status bar.

---

## 1. Subject & brief

**Subject:** Nina — a Jarvis-style autonomous engineering agent CLI/TUI. Single-tenant, BYOK, runs on your hardware, verifies every mutation, never pushes/deploys without approval.  
**Audience:** the owner (a technical user who wants terse, truthful, mentor-like output).  
**Primary job:** show what Nina did, what she verified, and what's left — at a glance, scannable, easy on the eyes during long sessions.  
**Differentiation vs Claude/Hermes:** Nina is not a chat clone with a stranded input at the bottom. She's a dev agent with a verification gate. The UI should make the *verification* the hero, not the conversation.

---

## 2. Design system (HARD constraint — R2)

### Palette — Lingonberry green/blue (D1), OKLCH ramp, no forced red

| Role | Token | Hex | Use |
|------|-------|-----|-----|
| bg page | `--nina-bg` | `#0B1014` (ink slate) | page background, easy on eyes |
| surface card | `--nina-surface` | `#111921` | panels, response boxes |
| text primary | `--nina-text` | `#E8EEF3` | body |
| text secondary | `--nina-text-muted` | `#8FA3B4` | labels, meta |
| accent (lingonberry mark) | `--nina-accent` | `#1FB684` (emerald green) | logo mark, CTA, primary actions |
| accent dim | `--nina-accent-dim` | `#168A63` | hover/active |
| secondary | `--nina-secondary` | `#3B8EDF` (clear blue) | links, info, secondary actions |
| ok | `--nina-ok` | `#1FB684` | verified pass |
| warn | `--nina-warn` | `#D9A400` | amber (not red) |
| error | `--nina-error` | `#C0504A` | muted red — only for actual failures, never decorative |
| border | `--nina-border` | `#2A3642` | subtle section borders |
| input rule | `--nina-input-rule` | `#1FB684` | composer rule line |
| spinner | `--nina-spinner` | `#3B8EDF` | activity |

Rationale: emerald green + clear blue on ink slate. Green = verified/ok (the thing Nina does most). Blue = info/secondary. Red reserved strictly for failures (muted `C0504A`, never bright). No cream, no terracotta, no acid green — none of the frontend-design AI clichés.

### Type

- Display/brand: one face — `Inter` (system-ui fallback), used for the Lingonberry mark and section labels.
- Body/mono: `Menlo`/`Monaco`/`monospace` for tool output, code, durations — everything technical stays mono so it copies cleanly.
- Type scale follows The Elements of Typographic Style; line length < 80 chars for prose; code blocks print whole.

### Layout (alternate-screen TUI)

```
┌─────────────────────────────────────────────────────────────┐  banner (collapsible: tools/skills/MCP)
│  ☤  Nina  ·  standalone  ·  nemotron-3.5-super-vl-120b-a12b  │
├─────────────────────────────────────────────────────────────┤  transcript (scrollable alternate screen)
│  ┊ 📖 fs_read kernel.py 1-60  (0.9s)                         │
│  ┊ 💻 run_checks  (4.2s)                                      │
│  ✓ Verified · 24 tests · 8.7s · 11:24 AM                      │  ← turn summary line
│                                                              │
│  ┊ 🔍 github_inspect brusnyak/nina  (1.1s)                   │
│  ✗ [exit 128] · sandbox denied                                │  ← failure row, red ✗
│                                                              │
│  you  Self-dev task 1: ...                                    │  ← user turn, accent bar
├─────────────────────────────────────────────────────────────┤  status line (fixed)
│  model=nemotron · ctx 12% · cost $0.00 · YOLO off · cwd nina │
└─────────────────────────────────────────────────────────────┘  composer (fixed bottom, ❯ prompt)
```

### Composition rules (frontend-design anti-cliché check)

- No cream background, no acid-green single accent, no hairline-rule broadsheet, no identical rounded SaaS cards, no tracked ALL-CAPS eyebrow labels, no `→` appended to buttons, no monospace-for-small-data-labels default, no fade-and-slide-up on every section.
- One memorable element: the Lingonberry mark (emerald + blue) in the banner + response box label. Everything else quiet and disciplined.
- Structural devices (borders, dividers) encode information, not decoration.

### Logo — Lingonberry mark (minimalistic, nice and dicey, no forced red)

A 24×24 SVG mark: a single berry circle (emerald green `#1FB684`) with a small blue leaf/stem (`#3B8EDF`), drawn as clean geometric shapes — no gradients, no photorealism, no initials, no emoji, no text-only substitute. Renders in the banner (`☤ Nina` → `❍ Nina` mark) and as the response-box brand label. Minimum size 20px. Mono version: all `#E8EEF3`.

SVG sketch (to be rendered and screenshot-judged):
```svg
<svg viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
  <circle cx="13" cy="13" r="5" fill="#1FB684"/>        <!-- berry body -->
  <path d="M13 8a3 3 0 0 1 3 3" stroke="#3B8EDF" stroke-width="2" stroke-linecap="round"/>  <!-- stem -->
  <path d="M16 12a1 1 0 0 1-1 1 1 1 0 0 1-1-1" fill="#3B8EDF"/>  <!-- leaf -->
</svg>
```

---

## 3. Per-turn rendering spec

| Element | Render |
|---------|--------|
| User turn | Accent bar (40 cols) + `you  <line>` + `❯` |
| Tool call | `┊ <emoji> <tool> <args> (<duration>s)` |
| Tool success | green ✓ |
| Tool failure | red ✗ + exit code |
| Verification | `✓ Verified · 24 tests · 8.7s · 11:24 AM` (─ summary line) |
| Context bar | color thresholds green <50% / yellow 50–80% / orange 80–95% / red ≥95% |
| YOLO | `⚠ YOLO` badge only when auto-approve on |

---

## 4. Acceptance / judge criteria (design-critic)

- BETTER vs old plain `print` UI: brand mark present, verification hero'd, status line scannable, no red-on-eyes decoration.
- Brand-fidelity: real Lingonberry mark renders (not initials/emoji/generic SVG), palette is green/blue/ink (not red).
- WCAG: body text 4.5:1 vs bg; UI borders 3:1; error text 4.5:1 on surface.
- No AI-design clichés from frontend-design §"AI-generated design clusters."

---

## 5. Output

Report to `pages/reports/<date>-nina-tui-design.md` (`type:: [[report]]`, `area:: [[Ops]]`): verdict, chosen direction, contrast min, report path. Return ≤5 lines to caller.
