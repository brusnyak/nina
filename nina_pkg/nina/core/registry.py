from __future__ import annotations

import importlib.util, re
from pathlib import Path
from typing import Any
from .types import Tool

CORE: frozenset[str] = frozenset({"fs_read", "fs_glob", "fs_grep", "fs_patch", "fs_write", "run_command", "run_checks", "web_search", "web_fetch", "todo"})
META = "tool_search"
_WORD = re.compile(r"[a-z0-9]+")
_words = lambda text: set(_WORD.findall(text.lower().replace("_", " ")))
declaration = lambda t: {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.schema}}


class Registry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}; self.errors: list[str] = []; self._mcp = None

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        if name.startswith("mcp__"): self._discover_mcp()
        return self._tools.get(name)

    def declarations(self, loaded: set[str]) -> list[dict[str, Any]]:
        want = CORE | {META} | loaded
        return [declaration(t) for n, t in self._tools.items() if n in want]

    def search(self, query: str, limit: int = 5) -> list[Tool]:
        self._discover_mcp()
        noncore = [t for n, t in self._tools.items() if n not in CORE and n != META]
        if not (q := _words(query)): return noncore
        scored = sorted(
            ((len(q & (_words(t.name) | _words(t.description) | {w for tag in t.tags for w in _words(tag)})), t) for t in noncore),
            key=lambda p: -p[0],
        )
        return [t for s, t in scored if s][:limit]

    def load_plugins(self, dirs: list[Path]) -> None:
        for d in dirs:
            if not d.is_dir(): continue
            for f in sorted(d.glob("*.py")):
                try:
                    spec = importlib.util.spec_from_file_location(f"nina_plugin_{f.stem}", f)
                    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
                    spec.loader.exec_module(mod)  # type: ignore[union-attr]
                    for t in getattr(mod, "TOOLS", []): self.register(t)
                except Exception as err: self.errors.append(f"{f}: {type(err).__name__}: {err}")

    def load_mcp(self, home=None, *, client=None) -> None:
        from ..agent.mcp import MCPClient
        from nina.config import read_mcp_servers
        self._mcp = client if client is not None else MCPClient(read_mcp_servers(home))

    def _discover_mcp(self) -> None:
        if self._mcp is not None:
            client, self._mcp = self._mcp, None
            client.register(self)
