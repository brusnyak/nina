"""Standalone key handling: no dependency on any personal secret manager.

Sources, in priority order: the process environment (anything can fill it: export, direnv, fnox, 1Password CLI, a service
manager), then `<home>/keys.env` (KEY=VALUE lines, must be mode 0600). Values are never printed, traced or passed to child
processes."""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path

KEY_NAME = re.compile(r"(NIM_\d+|NVIDIA_API_KEY|OPENROUTER_API_KEY|OPENAI_API_KEY|ANTHROPIC_API_KEY|GOOGLE_STUDIO_API|GEMINI_API_KEY|GROQ_API_KEY|[A-Z0-9_]*(?:API_KEY|_TOKEN|_SECRET))$")
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def load_key_file(home: Path) -> str | None:
    """Merge `<home>/keys.env` into os.environ without overriding existing variables. Returns a warning or None."""
    f = Path(home) / "keys.env"
    try:
        st = f.stat()
    except OSError:
        return None
    if st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        return f"ignored {f}: it must be readable by you only (chmod 0600)"
    try:
        text = f.read_text(encoding="utf-8")
    except OSError as e:
        return f"cannot read {f}: {e.strerror}"
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        m = _LINE.match(line)
        if not m or not KEY_NAME.match(m.group(1)):
            continue
        val = m.group(2)
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
            val = val[1:-1]
        if val:
            os.environ.setdefault(m.group(1), val)
    return None


def secret_values() -> list[str]:
    return sorted({v for k, v in os.environ.items() if KEY_NAME.match(k) and len(v.strip()) >= 8}, key=len, reverse=True)


def redact(text: str) -> str:
    for v in secret_values():
        text = text.replace(v, "***")
    return text


def clean_env() -> dict[str, str]:
    """Environment for child processes: everything except credential variables."""
    return {k: v for k, v in os.environ.items() if not KEY_NAME.match(k)}
