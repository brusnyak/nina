"""Interactive CLI composer: Tab autocomplete, Shift+Enter multiline, paste collapse, and dual-mode Ctrl+C."""
from __future__ import annotations

import os
import re
import select
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..core import models
from ..guard import _iter_repo_files
from .commands import COMMANDS, TIERS
from .persona import SOUL_PRESETS

PASTE_MIN_LINES, PASTE_MIN_CHARS = 4, 600
_SHIFT_ENTER_SEQS = ("\x1b[13;2u", "\x1b[27;2;13~", "\x1b\r", "\x1b\n")


def _common_prefix(items: list[str]) -> str:
    if not items:
        return ""
    first = items[0]
    for i, ch in enumerate(first):
        if any(i >= len(s) or s[i] != ch for s in items[1:]):
            return first[:i]
    return first


class CompletionEngine:
    """Context-aware completions for slash commands, dynamic arguments, @files, and words."""

    def __init__(self, workdir: Path, home: Path, history: list[str] | None = None) -> None:
        self.workdir = Path(workdir).resolve()
        self.home = Path(home)
        self.history = history if history is not None else []
        self._files_cache: tuple[float, list[str]] = (0.0, [])

    def _workspace_files(self) -> list[str]:
        import time

        now = time.monotonic()
        ts, cached = self._files_cache
        if cached and (now - ts) < 10.0:
            return cached
        try:
            files = _iter_repo_files(self.workdir)[:600]
        except Exception:
            files = []
        self._files_cache = (now, files)
        return files

    def _session_names(self) -> list[str]:
        d = self.home / "sessions"
        if not d.is_dir():
            return []
        try:
            return sorted(p.stem for p in d.glob("*.jsonl"))[:50]
        except OSError:
            return []

    def _arg_candidates(self, cmd: str, prefix: str) -> list[str]:
        low = prefix.lower()
        if cmd == "model":
            cat = models.load_catalog(self.home)
            opts = ["auto", *sorted((cat.get("models") or {}).keys())]
        elif cmd == "tier":
            opts = [*TIERS, "auto"]
        elif cmd in {"session", "resume"}:
            opts = self._session_names()
        elif cmd == "provider":
            opts = ["nim", "gemini", "openrouter", "litellm", "anthropic", "openai_compatible"]
        elif cmd == "theme":
            opts = ["night", "day", "warm"]
        elif cmd == "approve":
            opts = ["auto", "prompt", "plan"]
        elif cmd == "env":
            opts = ["refresh"]
        elif cmd == "connectors":
            opts = ["--json"]
        elif cmd == "soul":
            opts = ["show", "reset", *(f"preset {p}" for p in sorted(SOUL_PRESETS))]
        elif cmd == "mcp":
            opts = ["list", "add", "test"]
        else:
            return []
        return [o for o in opts if o.lower().startswith(low)]

    def complete(self, text: str, cursor: int | None = None) -> tuple[str, int, list[str]]:
        """Return (new_text, new_cursor, candidates) for the token immediately before cursor."""
        pos = len(text) if cursor is None else max(0, min(len(text), cursor))
        before = text[:pos]
        after = text[pos:]

        # Slash command or argument completion on single-line prompt starting with '/'
        if before.startswith("/") and "\n" not in before:
            if " " not in before:
                prefix = before[1:].lower()
                matches = [f"/{name}" for name in sorted(COMMANDS) if name.startswith(prefix)]
                if not matches:
                    return text, pos, []
                if len(matches) == 1:
                    rep = matches[0]
                    return rep + after, len(rep), matches
                cp = _common_prefix(matches)
                if len(cp) > len(before):
                    return cp + after, len(cp), matches
                return text, pos, matches
            cmd_part, rest = before[1:].split(" ", 1)
            cmd = cmd_part.lower()
            arg_prefix = rest.lstrip(" ")
            matches = self._arg_candidates(cmd, arg_prefix)
            if not matches:
                return text, pos, []
            head = f"/{cmd_part} "
            if len(matches) == 1:
                rep = head + matches[0]
                return rep + after, len(rep), matches
            cp = _common_prefix(matches)
            if len(cp) > len(arg_prefix):
                rep = head + cp
                return rep + after, len(rep), matches
            return text, pos, matches

        # @file path or word token completion
        m = re.search(r"(@?[\w./-]*)$", before)
        token = m.group(1) if m else ""
        if not token:
            return text, pos, []
        start = pos - len(token)

        if token.startswith("@"):
            needle = token[1:].lower()
            files = self._workspace_files()
            matches = [f"@{f}" for f in files if needle in f.lower()][:25]
        elif "/" in token or "." in token:
            needle = token.lower()
            files = self._workspace_files()
            matches = [f for f in files if f.lower().startswith(needle) or needle in f.lower()][:25]
        else:
            needle = token.lower()
            if len(needle) < 2:
                return text, pos, []
            vocab: list[str] = []
            seen: set[str] = set()
            for f in self._workspace_files():
                stem = Path(f).name
                if stem.lower().startswith(needle) and stem not in seen:
                    seen.add(stem)
                    vocab.append(stem)
            for item in reversed(self.history[-40:]):
                for w in re.findall(r"[A-Za-z_][A-Za-z0-9_-]{2,}", item):
                    if w.lower().startswith(needle) and w not in seen and w.lower() != needle:
                        seen.add(w)
                        vocab.append(w)
            matches = vocab[:20]

        if not matches:
            return text, pos, []
        if len(matches) == 1:
            rep = matches[0]
            return before[:start] + rep + after, start + len(rep), matches
        cp = _common_prefix(matches)
        if len(cp) > len(token):
            return before[:start] + cp + after, start + len(cp), matches
        return text, pos, matches


@dataclass
class ComposerState:
    buffer: str = ""
    cursor: int = 0
    history: list[str] = field(default_factory=list)
    history_idx: int = -1
    draft_stash: str = ""
    completions: list[str] = field(default_factory=list)
    preferred_col: int | None = None

    def insert_text(self, text: str) -> None:
        self.completions = []
        self.preferred_col = None
        self.buffer = self.buffer[: self.cursor] + text + self.buffer[self.cursor :]
        self.cursor += len(text)

    def newline(self) -> None:
        self.insert_text("\n")

    def backspace(self) -> None:
        self.completions = []
        self.preferred_col = None
        if self.cursor > 0:
            self.buffer = self.buffer[: self.cursor - 1] + self.buffer[self.cursor :]
            self.cursor -= 1

    def delete_char(self) -> None:
        self.completions = []
        self.preferred_col = None
        if self.cursor < len(self.buffer):
            self.buffer = self.buffer[: self.cursor] + self.buffer[self.cursor + 1 :]

    def kill_to_start(self) -> None:
        self.completions = []
        self.preferred_col = None
        nl = self.buffer.rfind("\n", 0, self.cursor)
        cut = nl + 1 if nl != -1 else 0
        self.buffer = self.buffer[:cut] + self.buffer[self.cursor :]
        self.cursor = cut

    def delete_word(self) -> None:
        self.completions = []
        self.preferred_col = None
        before = self.buffer[: self.cursor]
        new_before = re.sub(r"\S+\s*$", "", before)
        self.buffer = new_before + self.buffer[self.cursor :]
        self.cursor = len(new_before)

    def move_left(self) -> None:
        self.preferred_col = None
        self.cursor = max(0, self.cursor - 1)

    def move_right(self) -> None:
        self.preferred_col = None
        self.cursor = min(len(self.buffer), self.cursor + 1)

    def move_home(self) -> None:
        self.preferred_col = None
        nl = self.buffer.rfind("\n", 0, self.cursor)
        self.cursor = nl + 1 if nl != -1 else 0

    def move_end(self) -> None:
        self.preferred_col = None
        nl = self.buffer.find("\n", self.cursor)
        self.cursor = nl if nl != -1 else len(self.buffer)

    def move_history_up(self) -> None:
        if not self.history:
            return
        self.preferred_col = None
        if self.history_idx == -1:
            self.draft_stash = self.buffer
        self.history_idx = min(len(self.history) - 1, self.history_idx + 1)
        self.buffer = self.history[len(self.history) - 1 - self.history_idx]
        self.cursor = len(self.buffer)

    def move_history_down(self) -> None:
        if self.history_idx == -1:
            return
        self.preferred_col = None
        self.history_idx -= 1
        self.buffer = self.draft_stash if self.history_idx == -1 else self.history[len(self.history) - 1 - self.history_idx]
        self.cursor = len(self.buffer)

    def move_up(self) -> None:
        if "\n" not in self.buffer:
            self.move_history_up()
            return
        pre = self.buffer[: self.cursor].split("\n")
        if len(pre) <= 1:
            self.move_history_up()
            return
        if self.preferred_col is None:
            self.preferred_col = len(pre[-1])
        lines = self.buffer.split("\n")
        target_row = len(pre) - 2
        offset = sum(len(lines[i]) + 1 for i in range(target_row))
        self.cursor = offset + min(self.preferred_col, len(lines[target_row]))

    def move_down(self) -> None:
        if "\n" not in self.buffer:
            self.move_history_down()
            return
        pre = self.buffer[: self.cursor].split("\n")
        lines = self.buffer.split("\n")
        row_idx = len(pre) - 1
        if row_idx >= len(lines) - 1:
            self.move_history_down()
            return
        if self.preferred_col is None:
            self.preferred_col = len(pre[-1])
        target_row = row_idx + 1
        offset = sum(len(lines[i]) + 1 for i in range(target_row))
        self.cursor = offset + min(self.preferred_col, len(lines[target_row]))

    def handle_ctrl_c(self) -> str:
        """Clear active completion menu or current draft buffer without exiting REPL."""
        if self.completions:
            self.completions = []
            return "cleared_completions"
        if self.buffer:
            self.buffer = ""
            self.cursor = 0
            self.history_idx = -1
            return "cleared_draft"
        return "noop"

    def complete(self, engine: CompletionEngine) -> list[str]:
        new_buf, new_cur, cands = engine.complete(self.buffer, self.cursor)
        self.buffer = new_buf
        self.cursor = new_cur
        self.completions = cands if len(cands) > 1 else []
        return cands


def _display_width(s: str) -> int:
    return sum(
        0 if unicodedata.combining(ch) else 2 if unicodedata.east_asian_width(ch) in "WF" else 1
        for ch in s.expandtabs(8)
    )


def _collapse_paste(raw_text: str) -> tuple[str, bool, int, int]:
    cleaned = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = cleaned.split("\n")
    if len(lines) >= PASTE_MIN_LINES or len(cleaned) >= PASTE_MIN_CHARS:
        return cleaned, True, len(lines), len(cleaned)
    return cleaned, False, len(lines), len(cleaned)


def _read_esc_seq(fd: int) -> str:
    seq = "\x1b"
    while select.select([fd], [], [], 0.015)[0]:
        ch = os.read(fd, 1).decode("utf-8", errors="replace")
        if not ch:
            break
        seq += ch
        # Stop at standard CSI/SS3 final byte or paste marker end
        if len(seq) >= 3 and seq[1] == "[" and (("@" <= ch <= "~") or ch == "u") and not seq.endswith("[200~"):
            break
        if seq == "\x1b[200~":
            break
    return seq


def _read_bracketed_paste(fd: int) -> str:
    buf = b""
    marker = b"\x1b[201~"
    while True:
        if marker in buf:
            return buf.split(marker, 1)[0].decode("utf-8", errors="replace")
        if not select.select([fd], [], [], 2.0)[0]:
            break
        chunk = os.read(fd, 4096)
        if not chunk:
            break
        buf += chunk
    return buf.decode("utf-8", errors="replace")


def read_composer_message(
    prompt_label: str,
    completer: CompletionEngine,
    history: list[str],
) -> str:
    """Read a prompt with Shift+Enter multiline, Tab completion, bracketed paste, and safe Ctrl+C."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return input(prompt_label)
    try:
        import termios
        import tty
    except ImportError:
        return input(prompt_label)

    fd = sys.stdin.fileno()
    old_attrs = termios.tcgetattr(fd)
    state = ComposerState(history=history)
    last_cursor_row = 1
    last_total_rows = 1

    def render() -> None:
        nonlocal last_cursor_row, last_total_rows
        plain_label = re.sub(r"\x1b\[[0-9;]*m", "", prompt_label).split("\n")[-1]
        cont_label = " " * _display_width(plain_label)
        cols = max(20, os.get_terminal_size().columns or 80)
        lines = state.buffer.split("\n")
        if last_cursor_row > 1:
            sys.stdout.write(f"\x1b[{last_cursor_row - 1}A")
        sys.stdout.write("\r\x1b[J")
        out_parts: list[str] = []
        for idx, ln in enumerate(lines):
            prefix = prompt_label if idx == 0 else f"\033[2m{cont_label}\033[0m"
            out_parts.append(f"{prefix}{ln}")
        if state.completions:
            hint = "  " + "  ".join(state.completions[:8])
            if len(state.completions) > 8:
                hint += f"  (+{len(state.completions) - 8} more)"
            out_parts.append(f"\033[2m{hint[:cols - 1]}\033[0m")
        rendered = "\n".join(out_parts)
        sys.stdout.write(rendered)

        pre_lines = state.buffer[: state.cursor].split("\n")
        ci = len(pre_lines) - 1
        cursor_row = 1
        cursor_col = 0
        total_rows = 0
        for idx, ln in enumerate(lines):
            p_w = _display_width(plain_label) if idx == 0 else _display_width(cont_label)
            line_rows = max(1, -(-(p_w + _display_width(ln)) // cols))
            if idx < ci:
                cursor_row += line_rows
            elif idx == ci:
                cur_w = p_w + _display_width(pre_lines[-1])
                cursor_row += cur_w // cols
                cursor_col = cur_w % cols
            total_rows += line_rows
        if state.completions:
            total_rows += 1
        up = max(0, total_rows - cursor_row)
        if up > 0:
            sys.stdout.write(f"\x1b[{up}A")
        sys.stdout.write("\r" + (f"\x1b[{cursor_col}C" if cursor_col > 0 else ""))
        sys.stdout.flush()
        last_cursor_row = cursor_row
        last_total_rows = total_rows

    try:
        # Enable bracketed paste and xterm modifyOtherKeys / CSI-u hints where supported.
        sys.stdout.write("\x1b[?2004h\x1b[>4;2m")
        sys.stdout.flush()
        tty.setraw(fd)
        render()
        while True:
            ch_b = os.read(fd, 1)
            if not ch_b:
                raise EOFError
            ch = ch_b.decode("utf-8", errors="replace")
            if ch == "\x03":  # Ctrl+C
                action = state.handle_ctrl_c()
                if action == "noop":
                    down = max(0, last_total_rows - last_cursor_row)
                    if down > 0:
                        sys.stdout.write(f"\x1b[{down}B")
                    sys.stdout.write("\r\n\033[2m(draft empty — use /exit or Ctrl+D to quit)\033[0m\r\n")
                    sys.stdout.flush()
                    last_cursor_row = 1
                    last_total_rows = 1
                render()
                continue
            if ch == "\x04":  # Ctrl+D
                if not state.buffer:
                    down = max(0, last_total_rows - last_cursor_row)
                    if down > 0:
                        sys.stdout.write(f"\x1b[{down}B")
                    sys.stdout.write("\r\n")
                    sys.stdout.flush()
                    raise EOFError
                state.delete_char()
                render()
                continue
            if ch in ("\r", "\n"):
                if state.buffer.endswith("\\"):
                    state.backspace()
                    state.newline()
                    render()
                    continue
                down = max(0, last_total_rows - last_cursor_row)
                if down > 0:
                    sys.stdout.write(f"\x1b[{down}B")
                sys.stdout.write("\r\n")
                sys.stdout.flush()
                return state.buffer.strip("\n")
            if ch == "\t":
                state.complete(completer)
                render()
                continue
            if ch in ("\x7f", "\x08"):
                state.backspace()
                render()
                continue
            if ch == "\x15":  # Ctrl+U
                state.kill_to_start()
                render()
                continue
            if ch == "\x17":  # Ctrl+W
                state.delete_word()
                render()
                continue
            if ch == "\x01":  # Ctrl+A
                state.move_home()
                render()
                continue
            if ch == "\x05":  # Ctrl+E
                state.move_end()
                render()
                continue
            if ch == "\x1b":
                seq = _read_esc_seq(fd)
                if seq == "\x1b[200~":
                    pasted = _read_bracketed_paste(fd)
                    text, collapsed, n_lines, n_chars = _collapse_paste(pasted)
                    state.insert_text(text)
                    if collapsed:
                        sys.stdout.write(f"\r\n\033[2m[pasted {n_lines} lines · {n_chars} chars]\033[0m\r\n")
                        sys.stdout.flush()
                        last_cursor_row = 1
                        last_total_rows = 1
                elif seq in _SHIFT_ENTER_SEQS:
                    state.newline()
                elif seq == "\x1b[A":
                    state.move_up()
                elif seq == "\x1b[B":
                    state.move_down()
                elif seq == "\x1b[C":
                    state.move_right()
                elif seq == "\x1b[D":
                    state.move_left()
                elif seq in ("\x1b[H", "\x1b[1~"):
                    state.move_home()
                elif seq in ("\x1b[F", "\x1b[4~"):
                    state.move_end()
                elif seq == "\x1b[3~":
                    state.delete_char()
                render()
                continue
            # Handle multi-byte UTF-8 input safely
            if ord(ch_b) >= 0xC0:
                needed = 1 if ord(ch_b) < 0xE0 else 2 if ord(ch_b) < 0xF0 else 3
                rest = os.read(fd, needed)
                ch = (ch_b + rest).decode("utf-8", errors="replace")
            if ch >= " ":
                state.insert_text(ch)
                render()
    finally:
        try:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)
            sys.stdout.write("\x1b[?2004l\x1b[>4;0m")
            sys.stdout.flush()
        except Exception:
            pass
