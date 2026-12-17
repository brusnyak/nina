"""Nina TUI — alternate-screen transcript, fixed composer, responsive live status.

A Jarvis-style terminal interface for the autonomous engineering agent.
Verification is the hero: every turn shows its pass/fail status, duration, and files touched.
Non-blocking worker threads ensure prompt submission is instant, tool calls stream in real-time,
and the UI stays responsive throughout 1m+ reasoning/tool turns.

Design system: docs/research/nina-design-system.md
Theme support: Day (Light), Night (Dark ink slate), Warm (Sepia).
"""
from __future__ import annotations

import threading
from datetime import datetime
from typing import Any

from prompt_toolkit import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.enums import EditingMode
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import (
    HSplit,
    Layout,
    VSplit,
    Window,
    WindowAlign,
)
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl

from .theme import cycle_theme, get_theme, normalize_theme_name


# Lingonberry mark glyph (emerald green berry mark)
MARK = "❍"


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def render_turn(
    res: Any,
    is_first: bool = False,
    skip_tools: bool = False,
) -> list[tuple[str, str]]:
    """Render one assistant turn as a list of (style, text) fragments."""
    from .presenter import format_status_footer, format_tool_line, reasoning_excerpt

    frags: list[tuple[str, str]] = []

    if not is_first:
        frags.append(("class:turn_rule", "\n" + "─" * 68 + "\n"))

    # Tool calls — crisp ✓ / ✗ duration lines (if not already streamed live)
    if not skip_tools:
        tools = getattr(res, "tools", None) or []
        for t in tools:
            ok = t.get("ok", False)
            status_style = "class:tool_ok" if ok else "class:tool_error"
            frags.append((status_style, f"  {format_tool_line(t)}\n"))

    excerpt = reasoning_excerpt(getattr(res, "reasoning_content", "") or "", max_chars=220)
    if excerpt:
        frags.append(("class:thought", f"  Thought: {excerpt}\n"))

    content = getattr(res, "content", "") or ""
    if content.strip():
        frags.append(("class:page", f"\n{content.strip()}\n\n"))

    footer = format_status_footer(res, include_voc=True)
    ok_turn = bool(getattr(res, "verified", True))
    footer_style = "class:status_dim" if ok_turn else "class:error"
    frags.append((footer_style, f"{footer}\n"))

    return frags


class NinaTui:
    """Interactive, responsive Nina TUI with non-blocking execution and Day/Night themes."""

    def __init__(self, kernel: Any, vault: Any, session_id: str = "cli_main"):
        self.kernel = kernel
        self.vault = vault
        self.session_id = session_id
        self.theme = get_theme(getattr(self.kernel.cfg, "theme", "night"))

        self.frags: list[tuple[str, str]] = []
        self.input_buffer = Buffer(multiline=True)
        self.completer = _SlashCompleter()

        self.busy = False
        self.active_status = ""
        self.worker_thread: threading.Thread | None = None
        self._cancel_event: threading.Event | None = None
        self._interrupted = False

        self._load_session_history()
        self._build_ui()

    def _load_session_history(self, limit: int = 10) -> None:
        try:
            msgs = self.vault.get_recent_messages(self.session_id, limit=limit)
        except Exception:
            msgs = []
        if not msgs:
            return
        self.frags.append(("class:banner_dim", f"\n[Loaded {len(msgs)} recent message(s) from session '{self.session_id}']\n"))
        for msg in msgs:
            role = msg.get("role")
            content = (msg.get("content") or "").strip()
            if not content:
                continue
            if role == "user":
                self._append_user(content)
            elif role == "assistant":
                self.frags.append(("class:page", f"{content}\n"))

    def _build_ui(self) -> None:
        kb = KeyBindings()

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

        @kb.add("enter")
        def _(event):
            # Shift+Enter inserts newline; Enter submits
            if event.data and getattr(event.data, "shift", False):
                self.input_buffer.insert_text("\n")
            else:
                self._submit()

        @kb.add("escape", "enter")
        def _(event):
            self._submit()

        @kb.add("f1")
        def _(event):
            self._toggle_help()

        @kb.add("f2")
        def _(event):
            self._cycle_theme_direct()

        @kb.add("tab")
        def _(event):
            buf = event.current_buffer
            txt = buf.text
            if txt.startswith("/") and " " not in txt:
                import os as _os
                from .gateway import SLASH_SPECS

                cmds = sorted({s["cmd"] for s in SLASH_SPECS} | {"/exit", "/theme"})
                matches = [c for c in cmds if c.startswith(txt)]
                if len(matches) == 1:
                    buf.text = matches[0] + " "
                    buf.cursor_position = len(buf.text)
                elif len(matches) > 1:
                    prefix = _os.path.commonprefix(matches)
                    if len(prefix) > len(txt):
                        buf.text = prefix
                        buf.cursor_position = len(buf.text)
                    else:
                        self.frags.append(("class:banner_dim", "\n  " + "  ".join(matches) + "\n"))
                        self._app.invalidate()

        # Top Banner (compact 2-line, clean Lingonberry styling)
        banner = Window(
            FormattedTextControl(self._render_banner),
            height=2,
            style="class:banner",
        )

        # Main scrollable transcript
        transcript = Window(
            FormattedTextControl(self._render_transcript),
            style="class:transcript",
            wrap_lines=True,
        )

        # Thin rule separating transcript from composer
        composer_rule = Window(
            FormattedTextControl(lambda: FormattedText([("class:turn_rule", "─" * 80)])),
            height=1,
            style="class:page",
        )

        # Composer row: Prompt glyph on left + multiline input buffer
        prompt_glyph = Window(
            FormattedTextControl(lambda: FormattedText([("class:prompt", "❯ ")])),
            width=2,
            style="class:input",
        )
        input_win = Window(
            BufferControl(buffer=self.input_buffer),
            style="class:input_text",
            height=1,
        )
        composer_row = VSplit([prompt_glyph, input_win], height=1)

        # Bottom statusline (fixed at the very bottom)
        status = Window(
            FormattedTextControl(self._render_status),
            height=1,
            style="class:status",
            align=WindowAlign.LEFT,
        )

        self.layout = Layout(
            HSplit([banner, transcript, composer_rule, composer_row, status]),
            focused_element=self.input_buffer,
        )
        self.key_bindings = kb
        self.show_help = False

    # -- Rendering --------------------------------------------------------

    def _render_banner(self) -> FormattedText:
        from . import get_version_info
        from .config import load_config

        ver = get_version_info()["display"]
        try:
            cfg = load_config()
            model = cfg.model or "auto"
            provider = cfg.provider
        except Exception:
            model = "auto"
            provider = "?"

        theme_label = self.theme.name
        return FormattedText([
            ("class:banner_mark", f"{MARK} "),
            ("class:banner_text", f"Nina v{ver}"),
            ("class:banner_dim", "  ·  standalone  ·  "),
            ("class:banner_secondary", f"{provider}/{model}"),
            ("class:banner_dim", f"  ·  session={self.session_id}  ·  theme={theme_label}\n"),
            ("class:banner_dim", "   /help   /theme   /status   /digest   /runway   /exit   F1 help   F2 theme"),
        ])

    def _render_transcript(self) -> FormattedText:
        frags = list(self.frags)
        if self.busy:
            status_text = self.active_status or "Thinking..."
            frags.append(("class:tool_emoji", f"\n  ◇ {status_text}...\n"))
        return FormattedText(frags)

    def _render_status(self) -> FormattedText:
        from .config import load_config
        from .providers import get_provider_cooldowns

        try:
            cfg = load_config()
            model = cfg.model or "auto"
            prov = cfg.provider
        except Exception:
            model = "?"
            prov = "?"

        stats = self.vault.stats()
        cd_count = len(get_provider_cooldowns())
        msg_count = len(self.vault.get_recent_messages(self.session_id, limit=50))
        mode_badge = ("class:status_badge", " BUSY ") if self.busy else ("class:status_badge", " READY ")

        return FormattedText([
            mode_badge,
            (
                "class:status_dim",
                f"  nina · {prov}/{model} · {self.session_id} · {msg_count} msgs · "
                f"kb={stats.get('kb_chunks', 0)} · open={stats.get('open_backlog', 0)}"
                + (f" · cooldowns={cd_count}" if cd_count else "")
                + f" · theme:{self.theme.name} · ",
            ),
            ("class:status_text", f"{_now()}"),
        ])

    def _toggle_help(self) -> None:
        self.show_help = not self.show_help
        if self.show_help:
            from .gateway import SLASH_SPECS

            cmds = "\n".join(f"  {s['usage']:<24} {s['description']}" for s in SLASH_SPECS)
            help_text = (
                "\n"
                + "─" * 68 + "\n"
                "Nina TUI — Keyboard shortcuts & Universal commands\n"
                "───────────────────────────────────────────────────\n"
                "Enter          Submit message / instruction\n"
                "Shift+Enter    New line in composer (multiline)\n"
                "Esc+Enter      Submit message\n"
                "Tab            Slash command auto-completion\n"
                "F1             Toggle this help\n"
                "F2             Cycle Day / Night / Warm theme\n"
                "Ctrl+C         Cancel running turn / clear input / exit\n"
                "Ctrl+D         Exit when composer is empty\n"
                f"\nCommands:\n{cmds}\n"
                + "─" * 68 + "\n"
            )
            self.frags.append(("class:banner_dim", help_text))
        self._app.invalidate()

    def _cycle_theme_direct(self) -> None:
        from .config import load_config, save_config

        next_name = cycle_theme(self.theme.name)
        self.theme = get_theme(next_name)
        cfg = load_config()
        cfg.theme = next_name
        save_config(cfg)
        self.kernel.cfg.theme = next_name
        self._app.style = self.theme.to_prompt_toolkit_style()
        self.frags.append(("class:ok", f"\n[theme] Switched to {self.theme.display_name}.\n"))
        self._app.invalidate()

    # -- User Input & Execution -------------------------------------------

    def _interrupt_turn(self) -> None:
        if not self.busy:
            return
        self._interrupted = True
        if self._cancel_event is not None:
            self._cancel_event.set()
        self.busy = False
        self.active_status = ""
        self.frags.append(("class:warn", "\n[Interrupted turn via Ctrl+C — cancelling & rolling back unverified edits]\n"))
        self._app.invalidate()

    def _submit(self) -> None:
        if self.busy:
            return

        text = self.input_buffer.text.strip()
        self.input_buffer.text = ""
        if not text:
            return

        if text in {"/exit", "/quit", "exit", "quit"}:
            self._app.exit()
            return

        if text == "/clear":
            self.vault.clear_session(self.session_id)
            self.frags = []
            self._app.invalidate()
            return

        # Handle slash commands
        if text.startswith("/"):
            self._handle_slash(text)
            return

        # Regular agent instruction
        self._append_user(text)
        self.busy = True
        self.active_status = "Thinking"
        self._interrupted = False
        cancel_ev = threading.Event()
        self._cancel_event = cancel_ev
        self._app.invalidate()

        def worker():
            streamed_tools: list[dict[str, Any]] = []

            def on_status_cb(msg: str):
                if self._interrupted or cancel_ev.is_set():
                    return

                def _apply():
                    if self._interrupted or cancel_ev.is_set():
                        return
                    self.active_status = msg
                    self._app.invalidate()

                self._app.call_from_thread(_apply)

            def on_tool_cb(trace: dict[str, Any]):
                if self._interrupted or cancel_ev.is_set():
                    return

                def _apply():
                    if self._interrupted or cancel_ev.is_set():
                        return
                    from .presenter import format_tool_line

                    streamed_tools.append(trace)
                    ok = trace.get("ok", False)
                    status_style = "class:tool_ok" if ok else "class:tool_error"
                    self.frags.append((status_style, f"  {format_tool_line(trace)}\n"))
                    self._app.invalidate()

                self._app.call_from_thread(_apply)

            try:
                res = self.kernel.run_turn(
                    text,
                    surface="tui",
                    on_status=on_status_cb,
                    on_tool_finish=on_tool_cb,
                    cancel_event=cancel_ev,
                )
                if self._interrupted or cancel_ev.is_set():
                    return

                def _done():
                    self.busy = False
                    self.active_status = ""
                    if self._cancel_event is cancel_ev:
                        self._cancel_event = None
                    # Render final turn; skip tools because they were already streamed in real-time
                    self.frags.extend(render_turn(res, is_first=False, skip_tools=bool(streamed_tools)))
                    self._app.invalidate()

                self._app.call_from_thread(_done)
            except KeyboardInterrupt:
                def _aborted():
                    already = self._interrupted
                    self.busy = False
                    self.active_status = ""
                    if self._cancel_event is cancel_ev:
                        self._cancel_event = None
                    if not already:
                        self.frags.append(("class:warn", "\nTurn interrupted (Ctrl+C).\n"))
                    self._app.invalidate()

                self._app.call_from_thread(_aborted)
            except Exception as err:  # noqa: BLE001
                def _err():
                    self.busy = False
                    self.active_status = ""
                    if self._cancel_event is cancel_ev:
                        self._cancel_event = None
                    self.frags.append(("class:error", f"\nError: {err}\n"))
                    self._app.invalidate()

                self._app.call_from_thread(_err)

        t = threading.Thread(target=worker, daemon=True)
        self.worker_thread = t
        t.start()

    def _handle_slash(self, text: str) -> None:
        from .config import load_config
        from .gateway import dispatch_slash_command
        from .kernel import NinaKernel

        self._append_user(text)
        cfg = load_config()

        slash_res = dispatch_slash_command(
            text,
            cfg=cfg,
            vault=self.vault,
            surface="tui",
            session_id=self.session_id,
        )

        if slash_res.handled:
            if slash_res.data.get("theme"):
                new_theme_name = slash_res.data["theme"]
                self.theme = get_theme(new_theme_name)
                self.kernel.cfg.theme = new_theme_name
                self._app.style = self.theme.to_prompt_toolkit_style()

            if slash_res.session_id and slash_res.session_id != self.session_id:
                self.session_id = slash_res.session_id
                self.kernel = NinaKernel(cfg, vault=self.vault, session_id=self.session_id)
                self.frags = []
                self._load_session_history()
            elif slash_res.cleared or text.startswith("/provider ") or text.startswith("/model "):
                self.kernel = NinaKernel(load_config(), vault=self.vault, session_id=self.session_id)

            style_tag = "class:ok" if slash_res.ok else "class:error"
            self.frags.append((style_tag, f"\n{slash_res.text}\n"))
            self._app.invalidate()
            return

        # If slash command was unhandled, explain concisely without invoking LLM
        self.frags.append(("class:warn", f"\nUnknown command '{text}'. Type /help for available commands.\n"))
        self._app.invalidate()

    def _append_user(self, text: str) -> None:
        self.frags.append(("class:turn_rule", "\n" + "─" * 68 + "\n"))
        self.frags.append(("class:turn_user_label", "you  "))
        self.frags.append(("class:turn_user", f"{text}\n\n"))

    def run(self) -> int:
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


# ---------------------------------------------------------------------------
# Slash command completer
# ---------------------------------------------------------------------------

class _SlashCompleter(Completer):
    def get_completions(self, document, complete_event):
        from .gateway import SLASH_SPECS

        text = document.text_before_cursor
        if text.startswith("/"):
            cmds = [s["cmd"] for s in SLASH_SPECS] + ["/exit", "/theme"]
            for cmd in sorted(set(cmds)):
                if cmd.startswith(text):
                    yield Completion(cmd, start_position=-len(text))
