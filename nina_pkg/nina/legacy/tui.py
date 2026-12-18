"""Nina TUI — full-screen Lingonberry interface modeled on OpenCode / Claude Code / Crush.

Features:
- Full-bleed HSplit layout (`Dimension(weight=1)` transcript, pinned top bar & bottom composer)
- Thread-safe UI updates via `app.loop.call_soon_threadsafe(...)` (zero stderr traceback leaks)
- Live docked `/` command suggestion drawer with ↑/↓ selection, Tab completion, and Enter execution
- Welcome/quick-start card on empty/new sessions + live animated spinner & elapsed timer
- Real-time tool trace streaming with targets (`path:start-end`, command, query) + Markdown rendering
- True Day / Night / Warm Lingonberry palette support (`F2` or `/theme`)
"""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime
from typing import Any, Callable

from ..theme import cycle_theme, get_theme

MARK = "❍"
SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
_INLINE_MD_RE = re.compile(r"(`[^`\n]+`|\*\*[^*\n]+\*\*)")


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def get_slash_commands() -> list[dict[str, Any]]:
    """Return canonical slash commands including TUI-local controls."""
    from ..gateway import SLASH_SPECS

    specs = [dict(s) for s in SLASH_SPECS]
    seen = {s["cmd"] for s in specs}
    if "/exit" not in seen:
        specs.append({"cmd": "/exit", "usage": "/exit", "description": "Exit Nina TUI", "takes_arg": False})
    return specs


def filter_slash_commands(raw_input: str, limit: int = 8) -> list[dict[str, Any]]:
    """Filter slash commands by prefix first, then substring/description match."""
    text = (raw_input or "").strip().lower()
    if not text.startswith("/"):
        return []
    head = text.split()[0]
    specs = get_slash_commands()
    if head == "/":
        return specs[:limit]
    needle = head[1:]
    prefix_hits = [s for s in specs if s["cmd"].lower().startswith(head)]
    other_hits = [
        s
        for s in specs
        if s not in prefix_hits
        and (needle in s["cmd"].lower() or needle in s.get("description", "").lower())
    ]
    return (prefix_hits + other_hits)[:limit]


def _render_inline_md(line: str, base_style: str = "class:page") -> list[tuple[str, str]]:
    frags: list[tuple[str, str]] = []
    pos = 0
    for m in _INLINE_MD_RE.finditer(line):
        if m.start() > pos:
            frags.append((base_style, line[pos : m.start()]))
        tok = m.group(0)
        if tok.startswith("`") and tok.endswith("`"):
            frags.append(("class:md_code", f" {tok[1:-1]} "))
        elif tok.startswith("**") and tok.endswith("**"):
            frags.append(("class:md_bold", tok[2:-2]))
        else:
            frags.append((base_style, tok))
        pos = m.end()
    if pos < len(line):
        frags.append((base_style, line[pos:]))
    return frags


def render_markdown_fragments(text: str) -> list[tuple[str, str]]:
    """Render concise markdown (headings, bullets, inline code/bold, code fences, diffs)."""
    frags: list[tuple[str, str]] = []
    in_code = False
    for raw_line in (text or "").strip().splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            lang = stripped[3:].strip()
            label = f"  ── {lang} ──\n" if (in_code and lang) else "  ────────────\n"
            frags.append(("class:code_fence", label))
            continue
        if in_code:
            if raw_line.startswith("+") and not raw_line.startswith("+++"):
                frags.append(("class:diff_add", f"  {raw_line}\n"))
            elif raw_line.startswith("-") and not raw_line.startswith("---"):
                frags.append(("class:diff_del", f"  {raw_line}\n"))
            else:
                frags.append(("class:code_block", f"  {raw_line}\n"))
            continue
        if stripped.startswith("### ") or stripped.startswith("## ") or stripped.startswith("# "):
            heading = stripped.lstrip("#").strip()
            frags.append(("class:md_heading", f"{heading}\n"))
            continue
        if stripped.startswith("- ") or stripped.startswith("* "):
            frags.append(("class:banner_mark", "  • "))
            frags.extend(_render_inline_md(stripped[2:], base_style="class:page"))
            frags.append(("class:page", "\n"))
            continue
        frags.extend(_render_inline_md(raw_line, base_style="class:page"))
        frags.append(("class:page", "\n"))
    return frags


def render_tool_fragments(trace: dict[str, Any]) -> list[tuple[str, str]]:
    """Format one streamed/completed tool trace with Lingonberry semantic colors."""
    from ..presenter import format_duration

    ok = bool(trace.get("ok", False))
    name = str(trace.get("name") or "tool")
    target = str(trace.get("target") or "").strip()
    dur = format_duration(int(trace.get("duration_ms") or 0))
    frags: list[tuple[str, str]] = [
        ("class:tool_ok" if ok else "class:tool_error", "  ✓ " if ok else "  ✗ "),
        ("class:tool_name", name),
    ]
    if target:
        frags.append(("class:tool_target", f" {target}"))
    frags.append(("class:tool_dur", f" ({dur})\n"))
    return frags


def render_turn(
    res: Any,
    is_first: bool = False,
    skip_tools: bool = False,
) -> list[tuple[str, str]]:
    """Render one assistant turn as a list of (style, text) fragments."""
    from ..presenter import format_status_footer, reasoning_excerpt

    frags: list[tuple[str, str]] = []

    if not is_first and not skip_tools:
        frags.append(("class:turn_rule", "\n"))

    if not skip_tools:
        tools = getattr(res, "tools", None) or []
        for t in tools:
            frags.extend(render_tool_fragments(t))

    excerpt = reasoning_excerpt(getattr(res, "reasoning_content", "") or "", max_chars=220)
    if excerpt:
        frags.append(("class:thought", f"  Thought: {excerpt}\n"))

    rolled = getattr(res, "rolled_back", None) or []
    if rolled:
        frags.append(("class:error", f"  ✗ rolled back: {', '.join(rolled)}\n"))

    content = getattr(res, "content", "") or ""
    if content.strip():
        frags.append(("class:page", "\n"))
        frags.extend(render_markdown_fragments(content))
        frags.append(("class:page", "\n"))

    footer = format_status_footer(res, include_voc=True)
    ok_turn = bool(getattr(res, "verified", True))
    footer_style = "class:status_dim" if ok_turn else "class:error"
    frags.append((footer_style, f"{footer}\n"))

    return frags


class NinaTui:
    """Interactive, non-blocking Nina TUI with live command palette and Day/Night themes."""

    def __init__(self, kernel: Any, vault: Any, session_id: str = "cli_main"):
        self.kernel = kernel
        self.vault = vault
        self.session_id = session_id
        self.theme = get_theme(getattr(self.kernel.cfg, "theme", "night"))

        self.frags: list[tuple[str, str]] = []
        self.busy = False
        self.active_status = ""
        self.busy_started_at = 0.0
        self._spinner_idx = 0
        self.worker_thread: threading.Thread | None = None
        self._cancel_event: threading.Event | None = None
        self._interrupted = False

        self._stream_lock = threading.Lock()
        self._stream_pending: list[str] = []
        self._stream_flush_scheduled = False
        self._streaming_text = ""

        self._confirm_lock = threading.Lock()
        self._pending_confirm: dict[str, Any] | None = None

        self._palette_idx = 0
        self._palette_dismissed = False
        self._auto_scroll = True
        self._prompt_history: list[str] = []
        self._history_idx = -1

        self.input_buffer: Any = None
        self._transcript_window: Any = None
        self._app: Any = None
        self.show_help = False

        self._load_session_history()

    # -- Headless helpers (testable without prompt_toolkit) ---------------

    def _schedule_ui(self, fn: Callable[[], None]) -> None:
        """Schedule a UI mutation safely on prompt_toolkit's asyncio loop."""
        app = getattr(self, "_app", None)
        if app is None:
            return
        loop = getattr(app, "loop", None)
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(fn)
        else:
            try:
                fn()
            except Exception:
                pass

    def _invalidate_ui(self) -> None:
        app = getattr(self, "_app", None)
        if app is not None:
            try:
                app.invalidate()
            except Exception:
                pass

    def _load_session_history(self, limit: int = 10) -> None:
        try:
            msgs = self.vault.get_recent_messages(self.session_id, limit=limit)
        except Exception:
            msgs = []
        if not msgs:
            return
        self.frags.append(
            ("class:banner_dim", f"\n[Resumed session '{self.session_id}' · {len(msgs)} recent message(s)]\n")
        )
        for msg in msgs:
            role = msg.get("role")
            content = (msg.get("content") or "").strip()
            if not content:
                continue
            if role == "user":
                self._append_user(content)
            elif role == "assistant":
                self.frags.extend(render_markdown_fragments(content))
                self.frags.append(("class:page", "\n"))

    def _build_welcome_fragments(self) -> list[tuple[str, str]]:
        from .. import get_version_info
        from ..config import load_config

        ver = get_version_info()["display"]
        try:
            cfg = load_config()
            provider = cfg.provider
            model = cfg.model or "auto (chat-filtered)"
        except Exception:
            provider = getattr(self.kernel.cfg, "provider", "nim")
            model = getattr(self.kernel.cfg, "model", "") or "auto"

        try:
            stats = self.vault.stats()
        except Exception:
            stats = {}

        cwd_str = str(getattr(self.kernel, "workdir", "."))
        frags: list[tuple[str, str]] = [
            ("class:page", "\n"),
            ("class:welcome_title", f"  {MARK} Nina v{ver}"),
            ("class:banner_dim", f"  ·  {self.theme.display_name}  ·  session={self.session_id}\n"),
            ("class:banner_dim", f"    workdir   {cwd_str}\n"),
            ("class:banner_dim", f"    provider  {provider}  ·  model={model}\n"),
            (
                "class:banner_dim",
                f"    vault     {stats.get('active_facts', 0)} facts · {stats.get('rules', 0)} rules · "
                f"{stats.get('kb_chunks', 0)} kb · {stats.get('open_backlog', 0)} open tasks\n\n",
            ),
            ("class:banner_text", "  Quick start\n"),
            ("class:banner_dim", "    • Ask any coding/research question and press "),
            ("class:welcome_key", "Enter"),
            ("class:banner_dim", " ("),
            ("class:welcome_key", "Shift+Enter"),
            ("class:banner_dim", " for newline)\n"),
            ("class:banner_dim", "    • Type "),
            ("class:welcome_key", "/"),
            ("class:banner_dim", " for live command suggestions ("),
            ("class:welcome_key", "↑/↓"),
            ("class:banner_dim", " select · "),
            ("class:welcome_key", "Tab"),
            ("class:banner_dim", " complete · "),
            ("class:welcome_key", "F2"),
            ("class:banner_dim", " cycle theme)\n\n"),
            ("class:banner_text", "  Popular commands\n"),
            ("class:palette_cmd", "    /doctor   "),
            ("class:banner_dim", "Verify API keys, models & tests    "),
            ("class:palette_cmd", "/status   "),
            ("class:banner_dim", "Provider, model & cooldowns\n"),
            ("class:palette_cmd", "    /model    "),
            ("class:banner_dim", "Switch live chat model             "),
            ("class:palette_cmd", "/theme    "),
            ("class:banner_dim", "Switch Night / Day / Warm\n"),
            ("class:palette_cmd", "    /new      "),
            ("class:banner_dim", "Start a fresh session              "),
            ("class:palette_cmd", "/sessions "),
            ("class:banner_dim", "List or resume sessions\n"),
            ("class:turn_rule", "\n  " + "─" * 64 + "\n"),
        ]
        return frags

    def _current_palette_matches(self) -> list[dict[str, Any]]:
        if self.input_buffer is None or self._palette_dismissed or self.busy:
            return []
        txt = self.input_buffer.text
        if not txt.startswith("/") or "\n" in txt or " " in txt:
            return []
        return filter_slash_commands(txt, limit=8)

    def _should_show_palette(self) -> bool:
        return bool(self._current_palette_matches())

    def _palette_height(self) -> int:
        matches = self._current_palette_matches()
        if not matches:
            return 0
        # matches + 1 footer hint row
        return min(10, len(matches) + 1)

    # -- prompt_toolkit UI construction ----------------------------------

    def _build_ui(self) -> None:
        from prompt_toolkit.buffer import Buffer
        from prompt_toolkit.filters import Condition
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.layout import (
            ConditionalContainer,
            HSplit,
            Layout,
            VSplit,
            Window,
            WindowAlign,
        )
        from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
        from prompt_toolkit.layout.dimension import Dimension
        from prompt_toolkit.layout.processors import AfterInput, ConditionalProcessor

        def _on_text_changed(_buf: Any) -> None:
            self._palette_dismissed = False
            matches = self._current_palette_matches()
            if matches:
                self._palette_idx = max(0, min(self._palette_idx, len(matches) - 1))
            else:
                self._palette_idx = 0

        self.input_buffer = Buffer(multiline=True, on_text_changed=_on_text_changed)

        kb = KeyBindings()
        is_confirming = Condition(lambda: self._pending_confirm is not None)

        @kb.add("y", filter=is_confirming, eager=True)
        def _(_event):
            self._resolve_confirm("once")

        @kb.add("a", filter=is_confirming, eager=True)
        def _(_event):
            self._resolve_confirm("always")

        @kb.add("n", filter=is_confirming, eager=True)
        def _(_event):
            self._resolve_confirm("deny")

        @kb.add("c-c")
        def _(event):
            if self.busy:
                self._interrupt_turn()
            elif not self.input_buffer.text:
                event.app.exit()
            else:
                self.input_buffer.text = ""

        @kb.add("c-d")
        def _(event):
            if not self.input_buffer.text and not self.busy:
                event.app.exit()
            else:
                self.input_buffer.text = ""

        @kb.add("escape")
        def _(_event):
            if self._pending_confirm is not None:
                self._resolve_confirm("deny")
                return
            if self._should_show_palette():
                self._palette_dismissed = True
                self._invalidate_ui()

        @kb.add("up")
        def _(event):
            matches = self._current_palette_matches()
            if matches:
                self._palette_idx = (self._palette_idx - 1) % len(matches)
                self._invalidate_ui()
                return
            buf = event.current_buffer
            if "\n" not in buf.text and self._prompt_history:
                self._history_idx = min(len(self._prompt_history) - 1, self._history_idx + 1)
                buf.text = self._prompt_history[self._history_idx]
                buf.cursor_position = len(buf.text)
                return
            buf.cursor_up()

        @kb.add("down")
        def _(event):
            matches = self._current_palette_matches()
            if matches:
                self._palette_idx = (self._palette_idx + 1) % len(matches)
                self._invalidate_ui()
                return
            buf = event.current_buffer
            if "\n" not in buf.text and self._history_idx >= 0:
                self._history_idx -= 1
                buf.text = "" if self._history_idx < 0 else self._prompt_history[self._history_idx]
                buf.cursor_position = len(buf.text)
                return
            buf.cursor_down()

        @kb.add("tab")
        def _(event):
            buf = event.current_buffer
            matches = self._current_palette_matches()
            if matches:
                picked = matches[max(0, min(self._palette_idx, len(matches) - 1))]
                suffix = " " if picked.get("takes_arg") else ""
                buf.text = picked["cmd"] + suffix
                buf.cursor_position = len(buf.text)
                self._invalidate_ui()

        @kb.add("enter")
        def _(event):
            if event.data and getattr(event.data, "shift", False):
                self.input_buffer.insert_text("\n")
                return
            matches = self._current_palette_matches()
            if matches:
                picked = matches[max(0, min(self._palette_idx, len(matches) - 1))]
                typed = self.input_buffer.text.strip()
                if picked.get("takes_arg") and typed != picked["cmd"]:
                    self.input_buffer.text = picked["cmd"] + " "
                    self.input_buffer.cursor_position = len(self.input_buffer.text)
                    self._invalidate_ui()
                    return
                self.input_buffer.text = picked["cmd"]
            self._submit()

        @kb.add("escape", "enter")
        def _(_event):
            self.input_buffer.insert_text("\n")

        @kb.add("pageup")
        def _(_event):
            if self._transcript_window is not None:
                self._auto_scroll = False
                self._transcript_window.vertical_scroll = max(
                    0, self._transcript_window.vertical_scroll - 8
                )
                self._invalidate_ui()

        @kb.add("pagedown")
        def _(_event):
            if self._transcript_window is not None:
                self._transcript_window.vertical_scroll += 8
                self._invalidate_ui()

        @kb.add("end")
        def _(event):
            if self.input_buffer.text:
                event.current_buffer.cursor_position = len(self.input_buffer.text)
            else:
                self._auto_scroll = True
                self._invalidate_ui()

        @kb.add("f1")
        def _(_event):
            self._toggle_help()

        @kb.add("f2")
        def _(_event):
            self._cycle_theme_direct()

        @kb.add("c-l")
        def _(_event):
            if not self.busy:
                self.vault.clear_session(self.session_id)
                self.frags = []
                self._auto_scroll = True
                self._invalidate_ui()

        # 1. Top compact header bar
        banner = Window(
            FormattedTextControl(self._render_banner),
            height=1,
            style="class:banner",
        )
        banner_rule = Window(height=1, char="─", style="class:turn_rule")

        # 2. Full-height scrollable transcript (Dimension(weight=1) prevents centered void!)
        self._transcript_window = Window(
            FormattedTextControl(self._render_transcript, focusable=False),
            height=Dimension(weight=1),
            style="class:transcript",
            wrap_lines=True,
            always_hide_cursor=True,
        )

        # 3. Live docked `/` command suggestions drawer
        command_drawer = ConditionalContainer(
            content=Window(
                FormattedTextControl(self._render_command_drawer),
                height=self._palette_height,
                style="class:palette_bg",
                wrap_lines=False,
            ),
            filter=Condition(self._should_show_palette),
        )

        # 4. Full-width bordered composer
        composer_top_rule = Window(height=1, char="─", style="class:input_rule")
        prompt_glyph = Window(
            FormattedTextControl(lambda: [("class:prompt", " ❯ ")]),
            width=3,
            style="class:input",
        )
        placeholder_proc = ConditionalProcessor(
            AfterInput(
                lambda: [
                    (
                        "class:banner_dim",
                        "Working..." if self.busy else "Ask Nina anything, or type / for commands...",
                    )
                ]
            ),
            filter=Condition(lambda: not self.input_buffer.text),
        )
        input_win = Window(
            BufferControl(buffer=self.input_buffer, input_processors=[placeholder_proc]),
            style="class:input_text",
            height=Dimension(min=1, max=5),
            wrap_lines=True,
        )
        composer_row = VSplit([prompt_glyph, input_win], style="class:input")
        composer_bot_rule = Window(height=1, char="─", style="class:turn_rule")

        # 5. Pinned bottom status bar
        status = Window(
            FormattedTextControl(self._render_status),
            height=1,
            style="class:status",
            align=WindowAlign.LEFT,
        )

        self.layout = Layout(
            HSplit(
                [
                    banner,
                    banner_rule,
                    self._transcript_window,
                    command_drawer,
                    composer_top_rule,
                    composer_row,
                    composer_bot_rule,
                    status,
                ]
            ),
            focused_element=self.input_buffer,
        )
        self.key_bindings = kb

    # -- Rendering --------------------------------------------------------

    def _render_banner(self) -> list[tuple[str, str]]:
        from .. import get_version_info
        from ..config import load_config

        ver = get_version_info()["display"]
        try:
            cfg = load_config()
            model = cfg.model or "auto"
            provider = cfg.provider
        except Exception:
            model = "auto"
            provider = getattr(self.kernel.cfg, "provider", "nim")

        return [
            ("class:banner_mark", f" {MARK} "),
            ("class:banner_text", f"Nina v{ver}"),
            ("class:banner_dim", "  ·  "),
            ("class:banner_secondary", f"{provider}/{model}"),
            ("class:banner_dim", f"  ·  session={self.session_id}  ·  theme={self.theme.name}"),
            ("class:banner_dim", "  ·  /help   F1 help   F2 theme"),
        ]

    def _render_transcript(self) -> list[tuple[str, str]]:
        frags = list(self.frags) if self.frags else self._build_welcome_fragments()
        if self.busy:
            if self._streaming_text.strip():
                frags.append(("class:page", "\n"))
                frags.extend(render_markdown_fragments(self._streaming_text))
            with self._confirm_lock:
                pending = dict(self._pending_confirm) if self._pending_confirm is not None else None
            if pending is not None:
                tool_lbl = str(pending.get("tool") or "tool")
                target_lbl = str(pending.get("target") or "").strip()
                header = f"{tool_lbl} {target_lbl}".strip()
                frags.append(("class:warn", f"\n  [approve?] {header}\n"))
                frags.append(("class:welcome_key", "  [y]"))
                frags.append(("class:banner_dim", " allow once  ·  "))
                frags.append(("class:welcome_key", "[a]"))
                frags.append(("class:banner_dim", " allow for this turn  ·  "))
                frags.append(("class:welcome_key", "[n / Esc]"))
                frags.append(("class:banner_dim", " deny\n"))
            frame = SPINNER_FRAMES[self._spinner_idx % len(SPINNER_FRAMES)]
            elapsed = max(0.0, time.monotonic() - self.busy_started_at) if self.busy_started_at else 0.0
            status_text = self.active_status or "Thinking"
            frags.append(("class:tool_emoji", f"\n  {frame} {status_text} ({elapsed:.1f}s) · Ctrl+C to cancel\n"))
        if self._auto_scroll:
            frags.append(("[SetCursorPosition]", ""))
        return frags

    def _render_command_drawer(self) -> list[tuple[str, str]]:
        matches = self._current_palette_matches()
        if not matches:
            return []
        sel = max(0, min(self._palette_idx, len(matches) - 1))
        frags: list[tuple[str, str]] = []
        for idx, item in enumerate(matches):
            is_sel = idx == sel
            usage = item.get("usage", item["cmd"])
            desc = item.get("description", "")
            prefix = " ▸ " if is_sel else "   "
            row_left = f"{prefix}{usage:<26} "
            if is_sel:
                frags.append(("class:palette_sel", row_left))
                frags.append(("class:palette_sel_dim", f"{desc}\n"))
            else:
                frags.append(("class:palette_cmd", f"{prefix}{item['cmd']:<11}"))
                arg_part = usage[len(item["cmd"]) :].strip()
                frags.append(("class:palette_arg", f" {arg_part:<14} "))
                frags.append(("class:palette_desc", f"{desc}\n"))
        frags.append(
            (
                "class:banner_dim",
                "   ↑/↓ navigate  ·  Tab complete  ·  Enter run  ·  Esc dismiss\n",
            )
        )
        return frags

    def _render_status(self) -> list[tuple[str, str]]:
        from ..config import load_config
        from .providers import get_provider_cooldowns

        try:
            cfg = load_config()
            model = cfg.model or "auto"
            prov = cfg.provider
            mode_str = getattr(cfg, "approval_mode", "auto") or "auto"
        except Exception:
            model = "?"
            prov = "?"
            mode_str = getattr(self.kernel.cfg, "approval_mode", "auto") or "auto"

        stats = self.vault.stats()
        cd_count = len(get_provider_cooldowns())
        msg_count = len(self.vault.get_recent_messages(self.session_id, limit=50))
        if self.busy:
            elapsed = max(0.0, time.monotonic() - self.busy_started_at) if self.busy_started_at else 0.0
            mode_badge = ("class:status_busy", f" BUSY {elapsed:.0f}s ")
        else:
            mode_badge = ("class:status_badge", " READY ")

        return [
            mode_badge,
            (
                "class:status_dim",
                f"  {prov}/{model} · mode:{mode_str} · {self.session_id} · {msg_count} msgs · "
                f"kb={stats.get('kb_chunks', 0)} · open={stats.get('open_backlog', 0)}"
                + (f" · cooldowns={cd_count}" if cd_count else "")
                + f" · theme:{self.theme.name} · Ctrl+L clear · ",
            ),
            ("class:status_text", _now()),
        ]

    def _toggle_help(self) -> None:
        self.show_help = not self.show_help
        if self.show_help:
            cmds = "\n".join(f"  {s['usage']:<24} {s['description']}" for s in get_slash_commands())
            help_text = (
                "\n"
                + "  " + "─" * 64 + "\n"
                "  Nina TUI — Shortcuts & Universal Commands\n"
                "  ─────────────────────────────────────────\n"
                "  Enter          Submit message or selected /command\n"
                "  Shift+Enter    Insert newline (multiline prompt)\n"
                "  ↑ / ↓          Browse / command palette or prompt history\n"
                "  Tab            Autocomplete selected / command\n"
                "  PageUp/Down    Scroll transcript (End jumps to bottom)\n"
                "  F1             Show this help\n"
                "  F2             Cycle Night / Day / Warm theme\n"
                "  Ctrl+L         Clear transcript & active session\n"
                "  Ctrl+C         Cancel active turn (with rollback) / clear / exit\n"
                f"\n  Commands:\n{cmds}\n"
                + "  " + "─" * 64 + "\n"
            )
            self.frags.append(("class:banner_dim", help_text))
            self._auto_scroll = True
        self._invalidate_ui()

    def _cycle_theme_direct(self) -> None:
        from ..config import load_config, save_config

        next_name = cycle_theme(self.theme.name)
        self.theme = get_theme(next_name)
        cfg = load_config()
        cfg.theme = next_name
        save_config(cfg)
        self.kernel.cfg.theme = next_name
        if self._app is not None:
            self._app.style = self.theme.to_prompt_toolkit_style()
        self.frags.append(("class:ok", f"\n[theme] Switched to {self.theme.display_name}.\n"))
        self._auto_scroll = True
        self._invalidate_ui()

    # -- User Input & Execution -------------------------------------------

    def _resolve_confirm(self, decision: str) -> None:
        with self._confirm_lock:
            pending = self._pending_confirm
            if pending is None:
                return
            pending["decision"] = decision
            ev = pending.get("event")
            self._pending_confirm = None
        if ev is not None:
            ev.set()
        self._invalidate_ui()

    def _clear_stream_state(self) -> None:
        with self._stream_lock:
            self._stream_pending.clear()
            self._stream_flush_scheduled = False
        self._streaming_text = ""

    def _interrupt_turn(self) -> None:
        if not self.busy:
            return
        self._interrupted = True
        if self._cancel_event is not None:
            self._cancel_event.set()
        self._resolve_confirm("deny")
        self._clear_stream_state()
        self.busy = False
        self.active_status = ""
        self.frags.append(
            ("class:warn", "\n[Interrupted via Ctrl+C — cancelling & rolling back unverified edits]\n")
        )
        self._auto_scroll = True
        self._invalidate_ui()

    def _start_spinner_loop(self, cancel_ev: threading.Event) -> None:
        def _tick() -> None:
            while self.busy and not self._interrupted and not cancel_ev.is_set():
                self._spinner_idx = (self._spinner_idx + 1) % len(SPINNER_FRAMES)
                self._schedule_ui(self._invalidate_ui)
                time.sleep(0.12)

        threading.Thread(target=_tick, daemon=True).start()

    def _submit(self) -> None:
        if self.busy or self.input_buffer is None:
            return

        text = self.input_buffer.text.strip()
        self.input_buffer.text = ""
        self._palette_dismissed = False
        self._palette_idx = 0
        self._history_idx = -1
        if not text:
            return

        if not self._prompt_history or self._prompt_history[0] != text:
            self._prompt_history.insert(0, text)
            del self._prompt_history[50:]

        if text in {"/exit", "/quit", "exit", "quit"}:
            if self._app is not None:
                self._app.exit()
            return

        if text == "/clear":
            self.vault.clear_session(self.session_id)
            self.frags = []
            self._auto_scroll = True
            self._invalidate_ui()
            return

        if text.startswith("/"):
            self._handle_slash(text)
            return

        # Regular agent instruction
        self._append_user(text)
        self._clear_stream_state()
        self.busy = True
        self.active_status = "Thinking"
        self.busy_started_at = time.monotonic()
        self._spinner_idx = 0
        self._interrupted = False
        self._auto_scroll = True
        cancel_ev = threading.Event()
        self._cancel_event = cancel_ev
        self._invalidate_ui()
        self._start_spinner_loop(cancel_ev)

        def worker() -> None:
            streamed_tools: list[dict[str, Any]] = []

            def _flush_stream() -> None:
                with self._stream_lock:
                    chunk = "".join(self._stream_pending)
                    self._stream_pending.clear()
                    self._stream_flush_scheduled = False
                if self._interrupted or cancel_ev.is_set() or not chunk:
                    return
                self._streaming_text += chunk
                self._auto_scroll = True
                self._invalidate_ui()

            def on_token_cb(delta: str) -> None:
                if self._interrupted or cancel_ev.is_set() or not delta:
                    return
                with self._stream_lock:
                    self._stream_pending.append(delta)
                    should_schedule = not self._stream_flush_scheduled
                    self._stream_flush_scheduled = True
                if should_schedule:
                    self._schedule_ui(_flush_stream)

            def on_status_cb(msg: str) -> None:
                if self._interrupted or cancel_ev.is_set():
                    return

                def _apply() -> None:
                    if self._interrupted or cancel_ev.is_set():
                        return
                    self.active_status = msg
                    self._invalidate_ui()

                self._schedule_ui(_apply)

            def on_tool_cb(trace: dict[str, Any]) -> None:
                if self._interrupted or cancel_ev.is_set():
                    return

                def _apply() -> None:
                    if self._interrupted or cancel_ev.is_set():
                        return
                    self._clear_stream_state()
                    streamed_tools.append(trace)
                    self.frags.extend(render_tool_fragments(trace))
                    self._auto_scroll = True
                    self._invalidate_ui()

                self._schedule_ui(_apply)

            def on_confirm_cb(req: dict[str, Any]) -> str:
                if self._interrupted or cancel_ev.is_set():
                    raise KeyboardInterrupt("Cancelled by user")
                ev = threading.Event()
                holder: dict[str, Any] = {
                    "tool": str(req.get("tool") or "tool"),
                    "target": str(req.get("target") or ""),
                    "event": ev,
                    "decision": "deny",
                }
                with self._confirm_lock:
                    self._pending_confirm = holder
                self._schedule_ui(self._invalidate_ui)
                while not ev.wait(0.08):
                    if self._interrupted or cancel_ev.is_set():
                        with self._confirm_lock:
                            if self._pending_confirm is holder:
                                self._pending_confirm = None
                        self._schedule_ui(self._invalidate_ui)
                        raise KeyboardInterrupt("Cancelled by user")
                return str(holder.get("decision") or "deny")

            try:
                res = self.kernel.run_turn(
                    text,
                    surface="tui",
                    on_status=on_status_cb,
                    on_tool_finish=on_tool_cb,
                    on_token=on_token_cb,
                    on_confirm=on_confirm_cb,
                    approval_mode=getattr(self.kernel.cfg, "approval_mode", "auto"),
                    cancel_event=cancel_ev,
                )
                if self._interrupted or cancel_ev.is_set():
                    return

                def _done() -> None:
                    self._clear_stream_state()
                    self.busy = False
                    self.active_status = ""
                    if self._cancel_event is cancel_ev:
                        self._cancel_event = None
                    self.frags.extend(render_turn(res, is_first=False, skip_tools=bool(streamed_tools)))
                    self._auto_scroll = True
                    self._invalidate_ui()

                self._schedule_ui(_done)
            except KeyboardInterrupt:
                def _aborted() -> None:
                    if self._cancel_event is not None and self._cancel_event is not cancel_ev:
                        return
                    self._clear_stream_state()
                    already = self._interrupted
                    self.busy = False
                    self.active_status = ""
                    if self._cancel_event is cancel_ev:
                        self._cancel_event = None
                    if not already:
                        self.frags.append(("class:warn", "\nTurn interrupted (Ctrl+C).\n"))
                    self._auto_scroll = True
                    self._invalidate_ui()

                self._schedule_ui(_aborted)
            except BaseException as err:  # noqa: BLE001
                from ..config import mask_secrets

                safe_err = mask_secrets(str(err))

                def _err() -> None:
                    if self._cancel_event is not None and self._cancel_event is not cancel_ev:
                        return
                    self._clear_stream_state()
                    self.busy = False
                    self.active_status = ""
                    if self._cancel_event is cancel_ev:
                        self._cancel_event = None
                    self.frags.append(("class:error", f"\nError: {safe_err}\n"))
                    self._auto_scroll = True
                    self._invalidate_ui()

                self._schedule_ui(_err)

        t = threading.Thread(target=worker, daemon=True)
        self.worker_thread = t
        t.start()

    def _apply_slash_result(self, text: str, slash_res: Any, cfg: Any) -> None:
        from ..config import load_config
        from .kernel import NinaKernel

        if slash_res.handled:
            if slash_res.data.get("theme"):
                new_theme_name = slash_res.data["theme"]
                self.theme = get_theme(new_theme_name)
                self.kernel.cfg.theme = new_theme_name
                if self._app is not None:
                    self._app.style = self.theme.to_prompt_toolkit_style()

            if slash_res.data.get("approval_mode"):
                self.kernel.cfg.approval_mode = slash_res.data["approval_mode"]

            if slash_res.session_id and slash_res.session_id != self.session_id:
                self.session_id = slash_res.session_id
                self.kernel = NinaKernel(cfg, vault=self.vault, session_id=self.session_id)
                self.frags = []
                self._load_session_history()
                if not self.frags:
                    self.frags = self._build_welcome_fragments()
            elif slash_res.cleared:
                self.frags = self._build_welcome_fragments()
            elif text.startswith("/provider ") or text.startswith("/model "):
                self.kernel = NinaKernel(load_config(), vault=self.vault, session_id=self.session_id)

            style_tag = "class:ok" if slash_res.ok else "class:error"
            self.frags.append((style_tag, f"\n{slash_res.text}\n"))
            self._auto_scroll = True
            self._invalidate_ui()
            return

        self.frags.append(
            ("class:warn", f"\nUnknown command '{text}'. Type / for suggestions or /help.\n")
        )
        self._auto_scroll = True
        self._invalidate_ui()

    def _handle_slash(self, text: str) -> None:
        from ..config import load_config, mask_secrets
        from ..gateway import dispatch_slash_command

        clean = text.strip()
        if clean == "/help":
            self._append_user(text)
            self._toggle_help()
            return

        self._append_user(text)
        cfg = load_config()
        cmd_head = clean.split()[0].lower() if clean else ""
        heavy_cmds = {"/doctor", "/checks", "/test", "/eval", "/pulse", "/digest", "/kb", "/mcp", "/model"}

        if cmd_head in heavy_cmds:
            self.busy = True
            self.active_status = f"Running {cmd_head}"
            self.busy_started_at = time.monotonic()
            self._spinner_idx = 0
            self._interrupted = False
            self._auto_scroll = True
            cancel_ev = threading.Event()
            self._cancel_event = cancel_ev
            self._invalidate_ui()
            self._start_spinner_loop(cancel_ev)

            def _slash_worker() -> None:
                try:
                    slash_res = dispatch_slash_command(
                        text,
                        cfg=cfg,
                        vault=self.vault,
                        surface="tui",
                        session_id=self.session_id,
                    )

                    def _finish() -> None:
                        if self._interrupted or cancel_ev.is_set():
                            return
                        self.busy = False
                        self.active_status = ""
                        if self._cancel_event is cancel_ev:
                            self._cancel_event = None
                        self._apply_slash_result(text, slash_res, cfg)

                    self._schedule_ui(_finish)
                except BaseException as err:  # noqa: BLE001
                    safe_err = mask_secrets(str(err))

                    def _fail() -> None:
                        if self._cancel_event is not None and self._cancel_event is not cancel_ev:
                            return
                        self.busy = False
                        self.active_status = ""
                        if self._cancel_event is cancel_ev:
                            self._cancel_event = None
                        self.frags.append(("class:error", f"\n{cmd_head} error: {safe_err}\n"))
                        self._auto_scroll = True
                        self._invalidate_ui()

                    self._schedule_ui(_fail)

            t = threading.Thread(target=_slash_worker, daemon=True)
            self.worker_thread = t
            t.start()
            return

        slash_res = dispatch_slash_command(
            text,
            cfg=cfg,
            vault=self.vault,
            surface="tui",
            session_id=self.session_id,
        )
        self._apply_slash_result(text, slash_res, cfg)

    def _append_user(self, text: str) -> None:
        self.frags.append(("class:turn_rule", "\n" + "  " + "─" * 64 + "\n"))
        self.frags.append(("class:user_bar", "  ▎ "))
        self.frags.append(("class:turn_user_label", "you  "))
        self.frags.append(("class:turn_user", f"{text}\n\n"))

    def run(self) -> int:
        from prompt_toolkit import Application
        from prompt_toolkit.enums import EditingMode

        if self.input_buffer is None:
            self._build_ui()

        self._app = Application(
            layout=self.layout,
            key_bindings=self.key_bindings,
            style=self.theme.to_prompt_toolkit_style(),
            full_screen=True,
            editing_mode=EditingMode.EMACS,
            mouse_support=True,
        )
        self._app.run()
        return 0
