"""Nina TUI — alternate-screen transcript, fixed composer, status line.

A Jarvis-style terminal interface for the autonomous agent. Verification is the
hero: every turn shows its pass/fail status, duration, and files touched. The
input stays pinned at the bottom; activity never floods the scrollback.

Design system: docs/research/nina-design-system.md (Lingonberry green/blue on
ink slate, no forced red, OKLCH-derived ramps, WCAG gates).
"""
from __future__ import annotations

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
    Window,
    WindowAlign,
)
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.styles import Style


# ---------------------------------------------------------------------------
# Design tokens (design-system.md, R2 hard constraint)
# ---------------------------------------------------------------------------

INK_BG = "#0B1014"      # page background
SURFACE = "#111921"     # panels / response boxes
TEXT = "#E8EEF3"        # body
MUTED = "#8FA3B4"       # labels / meta
ACCENT = "#1FB684"      # lingonberry mark / verified / primary
ACCENT_DIM = "#168A63"
SECONDARY = "#3B8EDF"   # links / info / secondary
OK = "#1FB684"          # verified pass
WARN = "#D9A400"        # amber
ERROR = "#C0504A"       # muted red — actual failures only
BORDER = "#2A3642"      # subtle section borders
INPUT_RULE = "#1FB684"  # composer rule line
SPINNER = "#3B8EDF"     # activity

# Lingonberry mark (minimalistic, no forced red, rendered as text glyphs in TUI).
MARK = "❍"  # berry glyph; colour = ACCENT


PACKAGED_STYLE = Style.from_dict({
    "page": f"bg:{INK_BG} fg:{TEXT}",
    "banner": f"bg:{SURFACE} fg:{TEXT} border:{ACCENT}",
    "banner_text": f"fg:{TEXT}",
    "banner_dim": f"fg:{MUTED}",
    "banner_mark": f"bold fg:{ACCENT}",
    "banner_secondary": f"fg:{SECONDARY}",
    "transcript": f"bg:{INK_BG} fg:{TEXT}",
    "turn_bar": f"fg:{ACCENT}",
    "turn_user": f"fg:{TEXT}",
    "tool_emoji": f"fg:{SECONDARY}",
    "tool_tok": f"fg:{MUTED}",
    "tool_dur": f"fg:{MUTED}",
    "ok": f"bold fg:{OK}",
    "ok_dim": f"fg:{OK}",
    "error": f"bold fg:{ERROR}",
    "error_dim": f"fg:{ERROR}",
    "warn": f"bold fg:{WARN}",
    "summary": f"bg:{SURFACE} fg:{MUTED}",
    "status": f"bg:{SURFACE} fg:{TEXT} border:{BORDER}",
    "status_dim": f"fg:{MUTED}",
    "input": f"bg:{SURFACE} fg:{TEXT} border:{ACCENT}",
    "input_text": f"fg:{TEXT}",
    "prompt": f"bold fg:{ACCENT}",
    "completion": f"bg:{ACCENT} fg:{INK_BG}",
    "completion_meta": f"bg:{SURFACE} fg:{MUTED}",
})


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _files_changed(res: Any) -> str:
    tools = getattr(res, "tools", None) or []
    writes = [
        t
        for t in tools
        if t.get("mode") in {"serial_write", "write"}
        or t.get("name") in {"fs_write", "fs_patch"}
    ]
    reads = [
        t
        for t in tools
        if t.get("name") in {"fs_read", "fs_glob", "fs_grep", "fs_symbols"}
    ]
    parts = []
    if writes:
        parts.append(f"edited {len(writes)}")
    if reads:
        parts.append(f"read {len(reads)}")
    return " · ".join(parts)


def _tool_row_emoji(name: str) -> str:
    emoji_map = {
        "fs_read": "📖",
        "fs_write": "✏️",
        "fs_patch": "🪛",
        "fs_glob": "🔍",
        "fs_grep": "🔎",
        "fs_symbols": "🧭",
        "vault_query": "🗄️",
        "vault_upsert_fact": "💾",
        "run_command": "💻",
        "run_checks": "✅",
        "rollback_edits": "⏪",
        "git_commit": "🌿",
        "github_inspect": "🐙",
        "github_ingest_issues": "📥",
        "web_search": "🌐",
        "web_fetch": "📄",
        "delegate_org_tickets": "📋",
        "propose_evolution": "🧬",
        "external_call": "🔌",
    }
    return emoji_map.get(name, "⚙️")


def _tool_output(t: dict[str, Any]) -> str:
    """Extract a one-line summary of tool output for collapsible rendering."""
    if not t.get("ok", False):
        err = t.get("error") or t.get("stderr") or ""
        return err.splitlines()[0][:80] if err else "failed"
    out = t.get("stdout") or ""
    if out.strip():
        return out.strip().splitlines()[0][:80]
    if t.get("content"):
        return str(t["content"]).strip().splitlines()[0][:80]
    return "ok"


# ---------------------------------------------------------------------------
# Turn rendering
# ---------------------------------------------------------------------------

def render_turn(res: Any, is_first: bool = False) -> list[tuple[str, str]]:
    """Render one assistant turn as a list of (style, text) fragments."""
    from .presenter import format_status_footer, format_tool_line, reasoning_excerpt

    frags: list[tuple[str, str]] = []

    if not is_first:
        frags.append(("fg:#2A3642", "\n" + "─" * 60 + "\n"))

    # Tool calls — crisp ✓ / ✗ duration lines
    tools = getattr(res, "tools", None) or []
    for t in tools:
        ok = t.get("ok", False)
        status_style = "fg:#1FB684 bold" if ok else "fg:#C0504A bold"
        frags.append((status_style, f"  {format_tool_line(t)}\n"))

    excerpt = reasoning_excerpt(getattr(res, "reasoning_content", "") or "", max_chars=200)
    if excerpt:
        frags.append(("fg:#8FA3B4 italic", f"  Thought: {excerpt}\n"))

    content = getattr(res, "content", "") or ""
    if content.strip():
        frags.append(("fg:#E8EEF3", f"\n{content}\n\n"))

    footer = format_status_footer(res, include_voc=True)
    ok_turn = bool(getattr(res, "verified", True))
    footer_style = "fg:#8FA3B4" if ok_turn else "fg:#C0504A"
    frags.append((footer_style, f"{footer}\n"))

    return frags


# ---------------------------------------------------------------------------
# TUI Application
# ---------------------------------------------------------------------------

class NinaTui:
    """Interactive Nina TUI."""

    def __init__(self, kernel: Any, vault: Any, session_id: str = "tui_main"):
        self.kernel = kernel
        self.vault = vault
        self.session_id = session_id
        self.frags: list[tuple[str, str]] = []
        self.input_buffer = Buffer(multiline=True)
        self.completer = _SlashCompleter()
        self._build_ui()

    # -- layout -----------------------------------------------------------

    def _build_ui(self) -> None:
        kb = KeyBindings()

        @kb.add("c-c")
        def _(event):
            event.app.exit()

        @kb.add("c-d")
        def _(event):
            if not self.input_buffer.text:
                event.app.exit()
            else:
                self.input_buffer.text = ""

        @kb.add("enter")
        def _(event):
            # Multiline: shift+enter = newline, enter = submit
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

        banner = Window(
            FormattedTextControl(self._render_banner),
            height=3,
            style=f"bg:{SURFACE} fg:{TEXT} border:{ACCENT}",
        )
        transcript = Window(
            FormattedTextControl(self._render_transcript),
            style=f"bg:{INK_BG} fg:{TEXT}",
        )
        status = Window(
            FormattedTextControl(self._render_status),
            height=1,
            style=f"bg:{SURFACE} fg:{TEXT} border:{BORDER}",
            align=WindowAlign.LEFT,
        )
        input_win = Window(
            BufferControl(buffer=self.input_buffer),
            height=1,
            style=f"bg:{SURFACE} fg:{TEXT} border:{ACCENT}",
        )

        self.layout = Layout(
            HSplit([banner, transcript, status, input_win]),
            focused_element=self.input_buffer,
        )
        self.key_bindings = kb
        self.show_help = False

    # -- rendering ---------------------------------------------------------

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
        return FormattedText([
            ("fg:#1FB684 bold", f"{MARK}  "),
            ("fg:#E8EEF3", f"Nina v{ver}"),
            ("fg:#8FA3B4", "  ·  standalone  ·  "),
            ("fg:#3B8EDF", f"{provider}/{model}"),
            ("fg:#8FA3B4", "   /help   /digest   /runway   /exit   F1 help"),
        ])

    def _render_transcript(self) -> FormattedText:
        return FormattedText(self.frags)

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
        return FormattedText([
            (
                "fg:#8FA3B4",
                f"nina · {prov}/{model} · {self.session_id} · {msg_count} msgs · "
                f"kb={stats.get('kb_chunks', 0)} · open={stats.get('open_backlog', 0)}"
                + (f" · cooldowns={cd_count}" if cd_count else "")
                + " · ",
            ),
            ("fg:#E8EEF3", f"{_now()}"),
        ])

    def _toggle_help(self) -> None:
        self.show_help = not self.show_help
        if self.show_help:
            from .gateway import SLASH_SPECS

            cmds = "\n".join(f"  {s['usage']:<22} {s['description']}" for s in SLASH_SPECS)
            help_text = (
                "\n"
                + "─" * 60 + "\n"
                "Nina TUI — key bindings\n"
                "──────────────────────────\n"
                "Enter        Submit message\n"
                "Shift+Enter  New line (multiline input)\n"
                "Esc+Enter    Submit message\n"
                "Tab          Command palette (/slash autocomplete)\n"
                "F1           Toggle this help\n"
                "Ctrl+C / Ctrl+D   Exit\n"
                f"\nSlash commands:\n{cmds}\n"
                + "─" * 60 + "\n"
            )
            self.frags.append(("banner_dim", help_text))
        self._app.invalidate()

    # -- input ------------------------------------------------------------

    def _submit(self) -> None:
        from .config import load_config
        from .gateway import dispatch_slash_command
        from .kernel import NinaKernel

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

        if text.startswith("/"):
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
                if slash_res.session_id and slash_res.session_id != self.session_id:
                    self.session_id = slash_res.session_id
                    self.kernel = NinaKernel(cfg, vault=self.vault, session_id=self.session_id)
                elif slash_res.cleared or text.startswith("/provider ") or text.startswith("/model "):
                    self.kernel = NinaKernel(load_config(), vault=self.vault, session_id=self.session_id)
                self.frags.append(("fg:#1FB684" if slash_res.ok else "fg:#C0504A", f"\n{slash_res.text}\n"))
                self._app.invalidate()
                return

        self._append_user(text)
        try:
            res = self.kernel.run_turn(text, surface="tui")
        except KeyboardInterrupt:
            self._append_nina("Interrupted — unverified edits rolled back, session preserved.")
            return
        except Exception as err:  # noqa: BLE001
            self._append_nina(f"Error: {err}")
            return
        self._append_nina(res)
        self._app.invalidate()

    def _append_user(self, text: str) -> None:
        self.frags.append(("fg:#2A3642", "\n" + "─" * 60 + "\n"))
        self.frags.append(("fg:#E8EEF3", f"you  {text}\n"))

    def _append_nina(self, res_or_text: Any) -> None:
        if isinstance(res_or_text, str):
            self.frags.append(("fg:#E8EEF3", f"nina  {_now()}\n"))
            self.frags.append(("fg:#E8EEF3", f"\n{res_or_text}\n"))
        else:
            self.frags.extend(render_turn(res_or_text, is_first=len(self.frags) == 0))

    def _run_doctor(self) -> None:
        from .cli import cmd_doctor

        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_doctor(ping_chat=True)
        out = buf.getvalue()
        self.frags.append(("banner_text", f"\n{out}\n"))

    # -- run --------------------------------------------------------------

    def run(self) -> int:
        self._app = Application(
            layout=self.layout,
            key_bindings=self.key_bindings,
            style=PACKAGED_STYLE,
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
            cmds = [s["cmd"] for s in SLASH_SPECS] + ["/exit"]
            for cmd in cmds:
                if cmd.startswith(text):
                    yield Completion(cmd, start_position=-len(text))
