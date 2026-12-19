from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from typing import Any

from .types import Tool

CORE: frozenset[str] = frozenset({"fs_read", "fs_glob", "fs_grep", "fs_patch", "fs_write", "run_command", "run_checks", "web_search", "web_fetch"})
META = "tool_search"
_WORD = re.compile(r"[a-z0-9]+")


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower().replace("_", " ")))


def declaration(t: Tool) -> dict[str, Any]:
    return {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.schema}}


class Registry:
    """Tools are data. Core tools are always declared; the rest are found with tool_search and loaded per session."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self.errors: list[str] = []

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def declarations(self, loaded: set[str]) -> list[dict[str, Any]]:
        want = CORE | {META} | loaded
        return [declaration(t) for n, t in self._tools.items() if n in want]

    def search(self, query: str, limit: int = 5) -> list[Tool]:
        noncore = [t for n, t in self._tools.items() if n not in CORE and n != META]
        q = _words(query)
        if not q:
            return noncore
        scored = []
        for t in noncore:
            hay = _words(t.name) | _words(t.description) | {w for tag in t.tags for w in _words(tag)}
            score = len(q & hay)
            if score:
                scored.append((score, t))
        scored.sort(key=lambda p: -p[0])
        return [t for _, t in scored[:limit]]

    def load_plugins(self, dirs: list[Path]) -> None:
        for d in dirs:
            if not d.is_dir():
                continue
            for f in sorted(d.glob("*.py")):
                try:
                    spec = importlib.util.spec_from_file_location(f"nina_plugin_{f.stem}", f)
                    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
                    spec.loader.exec_module(mod)  # type: ignore[union-attr]
                    for t in getattr(mod, "TOOLS", []):
                        self.register(t)
                except Exception as err:  # a broken plugin must not break the agent
                    self.errors.append(f"{f}: {type(err).__name__}: {err}")
