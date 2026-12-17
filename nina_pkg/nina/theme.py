"""Nina Theme System — Lingonberry green/blue OKLCH-derived Day/Night themes.

Specs: docs/research/nina-design-system.md
Hard constraint: No forced red, emerald green accent, clear blue secondary.
Supports prompt_toolkit styles, ANSI 24-bit/256-color escapes for REPL, and web token exports.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any


def _hex_to_rgb(hex_code: str) -> tuple[int, int, int]:
    clean = hex_code.lstrip("#")
    if len(clean) == 3:
        clean = "".join(c * 2 for c in clean)
    return int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16)


def _ansi_fg(hex_code: str) -> str:
    r, g, b = _hex_to_rgb(hex_code)
    return f"\033[38;2;{r};{g};{b}m"


def _ansi_bg(hex_code: str) -> str:
    r, g, b = _hex_to_rgb(hex_code)
    return f"\033[48;2;{r};{g};{b}m"


@dataclass(frozen=True)
class Theme:
    name: str
    display_name: str
    is_dark: bool

    # Hex tokens
    bg: str
    surface: str
    text: str
    muted: str
    accent: str
    accent_dim: str
    secondary: str
    ok: str
    warn: str
    error: str
    border: str
    input_rule: str
    spinner: str

    def to_prompt_toolkit_style(self) -> Any:
        try:
            from prompt_toolkit.styles import Style

            return Style.from_dict(
                {
                    "page": f"bg:{self.bg} fg:{self.text}",
                    "banner": f"bg:{self.surface} fg:{self.text}",
                    "banner_text": f"bold fg:{self.text}",
                    "banner_dim": f"fg:{self.muted}",
                    "banner_mark": f"bold fg:{self.accent}",
                    "banner_secondary": f"fg:{self.secondary}",
                    "transcript": f"bg:{self.bg} fg:{self.text}",
                    "welcome_title": f"bold fg:{self.accent}",
                    "welcome_key": f"bold fg:{self.secondary}",
                    "turn_rule": f"fg:{self.border}",
                    "input_rule": f"fg:{self.input_rule}",
                    "user_bar": f"bold fg:{self.accent}",
                    "turn_user_label": f"bold fg:{self.accent}",
                    "turn_user": f"bold fg:{self.text}",
                    "tool_emoji": f"fg:{self.secondary}",
                    "tool_name": f"fg:{self.text}",
                    "tool_target": f"fg:{self.secondary}",
                    "tool_dur": f"fg:{self.muted}",
                    "tool_ok": f"bold fg:{self.ok}",
                    "tool_error": f"bold fg:{self.error}",
                    "ok": f"bold fg:{self.ok}",
                    "ok_dim": f"fg:{self.ok}",
                    "error": f"bold fg:{self.error}",
                    "warn": f"bold fg:{self.warn}",
                    "thought": f"italic fg:{self.muted}",
                    "md_heading": f"bold fg:{self.secondary}",
                    "md_bold": f"bold fg:{self.text}",
                    "md_code": f"bg:{self.surface} fg:{self.secondary}",
                    "code_block": f"bg:{self.surface} fg:{self.text}",
                    "code_fence": f"fg:{self.muted}",
                    "diff_add": f"fg:{self.ok}",
                    "diff_del": f"fg:{self.error}",
                    "summary": f"bg:{self.surface} fg:{self.muted}",
                    "status": f"bg:{self.surface} fg:{self.muted}",
                    "status_text": f"fg:{self.text}",
                    "status_dim": f"fg:{self.muted}",
                    "status_accent": f"bold fg:{self.accent}",
                    "status_badge": f"bg:{self.ok} fg:{self.bg} bold",
                    "status_busy": f"bg:{self.secondary} fg:{self.bg} bold",
                    "input": f"bg:{self.surface} fg:{self.text}",
                    "input_text": f"bg:{self.surface} fg:{self.text}",
                    "prompt": f"bold bg:{self.surface} fg:{self.accent}",
                    "palette_bg": f"bg:{self.surface} fg:{self.text}",
                    "palette_sel": f"bg:{self.accent} fg:{self.bg} bold",
                    "palette_sel_dim": f"bg:{self.accent} fg:{self.bg}",
                    "palette_cmd": f"bold fg:{self.accent}",
                    "palette_arg": f"fg:{self.secondary}",
                    "palette_desc": f"fg:{self.muted}",
                    "completion": f"bg:{self.accent} fg:{self.bg} bold",
                    "completion_meta": f"bg:{self.surface} fg:{self.muted}",
                }
            )
        except ImportError:
            return None

    # ANSI escapes for plain CLI / REPL output
    @property
    def ansi_reset(self) -> str:
        return "\033[0m"

    @property
    def ansi_bold(self) -> str:
        return "\033[1m"

    @property
    def ansi_dim(self) -> str:
        return "\033[2m"

    @property
    def ansi_text(self) -> str:
        return _ansi_fg(self.text)

    @property
    def ansi_muted(self) -> str:
        return _ansi_fg(self.muted)

    @property
    def ansi_accent(self) -> str:
        return _ansi_fg(self.accent)

    @property
    def ansi_secondary(self) -> str:
        return _ansi_fg(self.secondary)

    @property
    def ansi_ok(self) -> str:
        return _ansi_fg(self.ok)

    @property
    def ansi_warn(self) -> str:
        return _ansi_fg(self.warn)

    @property
    def ansi_error(self) -> str:
        return _ansi_fg(self.error)

    @property
    def ansi_border(self) -> str:
        return _ansi_fg(self.border)


# ---------------------------------------------------------------------------
# Pre-defined palettes
# ---------------------------------------------------------------------------

THEME_NIGHT = Theme(
    name="night",
    display_name="Night (Ink Slate)",
    is_dark=True,
    bg="#0B1014",
    surface="#111921",
    text="#E8EEF3",
    muted="#8FA3B4",
    accent="#1FB684",       # Lingonberry emerald
    accent_dim="#168A63",
    secondary="#3B8EDF",    # Clear blue
    ok="#1FB684",
    warn="#D9A400",        # Amber
    error="#C0504A",       # Muted red strictly for failures
    border="#2A3642",
    input_rule="#1FB684",
    spinner="#3B8EDF",
)

THEME_DAY = Theme(
    name="day",
    display_name="Day (Clean Slate)",
    is_dark=False,
    bg="#F8FAFC",
    surface="#EDF2F7",
    text="#0F172A",
    muted="#64748B",
    accent="#059669",       # Rich emerald
    accent_dim="#047857",
    secondary="#2563EB",    # Royal cobalt blue
    ok="#059669",
    warn="#D97706",        # Deep amber
    error="#DC2626",       # Clean red for actual failures
    border="#CBD5E1",
    input_rule="#059669",
    spinner="#2563EB",
)

THEME_WARM = Theme(
    name="warm",
    display_name="Warm (Sepia)",
    is_dark=True,
    bg="#1F1D1B",
    surface="#282522",
    text="#EDE6DC",
    muted="#9E9486",
    accent="#D97706",
    accent_dim="#B45309",
    secondary="#38BDF8",
    ok="#10B981",
    warn="#F59E0B",
    error="#EF4444",
    border="#3D3833",
    input_rule="#D97706",
    spinner="#F59E0B",
)

THEMES: dict[str, Theme] = {
    "night": THEME_NIGHT,
    "day": THEME_DAY,
    "warm": THEME_WARM,
}


def normalize_theme_name(raw: str | None) -> str:
    cand = (raw or "").strip().lower()
    if cand in {"day", "light", "white", "bright"}:
        return "day"
    if cand in {"warm", "sepia", "amber"}:
        return "warm"
    if cand in {"night", "dark", "ink", "black"}:
        return "night"
    return "night"


def get_theme(name: str | None = None) -> Theme:
    norm = normalize_theme_name(name)
    return THEMES.get(norm, THEME_NIGHT)


def cycle_theme(current_name: str | None) -> str:
    curr = normalize_theme_name(current_name)
    if curr == "night":
        return "day"
    if curr == "day":
        return "warm"
    return "night"
