"""Tiny Markdown-to-terminal renderer (stdlib only). Headings, bold, inline code, bullets, fenced code, tables."""
from __future__ import annotations

import re

B, DIM, CODE, OFF = "\033[1m", "\033[2m", "\033[36m", "\033[0m"
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _inline(s: str, color: bool) -> str:
    s = re.sub(r"\*\*(.+?)\*\*", lambda m: f"{B}{m.group(1)}{OFF}" if color else m.group(1), s)
    s = re.sub(r"`([^`]+)`", lambda m: f"{CODE}{m.group(1)}{OFF}" if color else m.group(1), s)
    return s


def _table(rows: list[list[str]], color: bool) -> list[str]:
    widths = [max(len(r[i]) if i < len(r) else 0 for r in rows) for i in range(max(map(len, rows)))]
    out = []
    for n, r in enumerate(rows):
        cells = [(r[i] if i < len(r) else "").ljust(widths[i]) for i in range(len(widths))]
        line = "  ".join(cells).rstrip()
        out.append(f"{B}{line}{OFF}" if color and n == 0 else line)
    return out


def render_md(text: str, color: bool = True) -> str:
    out: list[str] = []
    in_code = False
    pending: list[list[str]] = []

    def flush() -> None:
        if pending:
            out.extend(_table([[_inline(c, False) for c in r] for r in pending], color))
            pending.clear()

    for line in text.splitlines():
        if line.strip().startswith("```"):
            flush()
            in_code = not in_code
            continue
        if in_code:
            out.append(f"{DIM}  {line}{OFF}" if color else "  " + line)
            continue
        if line.lstrip().startswith("|"):
            if not _TABLE_SEP.match(line):
                pending.append([c.strip() for c in line.strip().strip("|").split("|")])
            continue
        flush()
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            out.append(f"{B}{_inline(m.group(2), color)}{OFF}" if color else _inline(m.group(2), False))
            continue
        b = re.match(r"^(\s*)[-*]\s+(.*)$", line)
        if b:
            out.append(f"{b.group(1)}• {_inline(b.group(2), color)}")
            continue
        out.append(_inline(line, color))
    flush()
    return "\n".join(out)
