"""Curated MCP server and external app presets for Nina (`nina mcp list|add|test` and `/mcp`)."""
from __future__ import annotations

from typing import Any

from .config import NinaConfig, save_config

MCP_PRESETS: dict[str, dict[str, Any]] = {
    "github": {
        "section": "mcp_servers",
        "description": "GitHub repository, issues, and PR inspection via npx MCP server",
        "spec": {
            "transport": "mcp_stdio",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-github"],
            "description": "GitHub MCP server (uses GITHUB_TOKEN)",
        },
        "env_hint": "GITHUB_TOKEN",
    },
    "filesystem": {
        "section": "mcp_servers",
        "description": "Scoped filesystem read/list access via official MCP server",
        "spec": {
            "transport": "mcp_stdio",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
            "description": "Workspace-scoped filesystem MCP server",
        },
        "env_hint": "",
    },
    "fetch": {
        "section": "mcp_servers",
        "description": "Clean Markdown web page fetcher via uvx mcp-server-fetch",
        "spec": {
            "transport": "mcp_stdio",
            "command": "uvx",
            "args": ["mcp-server-fetch"],
            "description": "HTTP-to-Markdown MCP fetch server",
        },
        "env_hint": "",
    },
    "sqlite": {
        "section": "mcp_servers",
        "description": "Direct SQLite read/query access to local databases via uvx mcp-server-sqlite",
        "spec": {
            "transport": "mcp_stdio",
            "command": "uvx",
            "args": ["mcp-server-sqlite", "--db-path", "~/.nina/vault.db"],
            "description": "SQLite MCP query server",
        },
        "env_hint": "",
    },
    "memory": {
        "section": "mcp_servers",
        "description": "Persistent knowledge graph MCP server",
        "spec": {
            "transport": "mcp_stdio",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-memory"],
            "description": "Graph memory MCP server",
        },
        "env_hint": "",
    },
    "ollama": {
        "section": "external_apps",
        "description": "Local Ollama HTTP API on localhost:11434",
        "spec": {
            "transport": "http",
            "url": "http://localhost:11434/api",
            "description": "Local Ollama runtime",
        },
        "env_hint": "",
    },
}


def list_presets(cfg: NinaConfig) -> list[dict[str, Any]]:
    extra = cfg.extra if isinstance(cfg.extra, dict) else {}
    out: list[dict[str, Any]] = []
    for name, meta in sorted(MCP_PRESETS.items()):
        section = str(meta["section"])
        block = extra.get(section)
        installed = isinstance(block, dict) and name in block
        out.append(
            {
                "name": name,
                "section": section,
                "description": meta["description"],
                "installed": installed,
                "env_hint": meta["env_hint"],
                "command": meta["spec"].get("command") or meta["spec"].get("url", ""),
            }
        )
    return out


def install_preset(name: str, cfg: NinaConfig, *, overwrite: bool = False) -> dict[str, Any]:
    key = name.strip().lower()
    if key not in MCP_PRESETS:
        return {
            "ok": False,
            "error": f"Unknown preset '{name}'. Available: {', '.join(sorted(MCP_PRESETS))}",
        }
    meta = MCP_PRESETS[key]
    section = str(meta["section"])
    if not isinstance(cfg.extra, dict):
        cfg.extra = {}
    block = cfg.extra.get(section)
    if not isinstance(block, dict):
        block = {}
        cfg.extra[section] = block

    if key in block and not overwrite:
        return {
            "ok": True,
            "already_installed": True,
            "name": key,
            "section": section,
            "spec": block[key],
        }

    block[key] = dict(meta["spec"])
    save_config(cfg)
    return {
        "ok": True,
        "already_installed": False,
        "name": key,
        "section": section,
        "spec": block[key],
        "env_hint": meta["env_hint"],
    }
