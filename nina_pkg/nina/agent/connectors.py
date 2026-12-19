"""Executable connector tools for configured external apps & presets (secret-safe, stdlib only)."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from ..config import NinaConfig, load_config, mask_secrets
from ..core.types import Tool, ToolCtx
from ..presets import MCP_PRESETS, probe_connectors


def _post_json(url: str, payload: dict[str, Any], headers: dict[str, str] | None = None, timeout: float = 20.0) -> dict[str, Any]:
    req_headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "NinaAgent/1.0"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(64_000).decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as err:
        raw = err.read(16_000).decode("utf-8", errors="replace")
        return {"ok": False, "status": err.code, "error": mask_secrets(raw[:400])}
    except (OSError, urllib.error.URLError, ValueError) as err:
        return {"ok": False, "error": mask_secrets(f"{type(err).__name__}: {err}")[:300]}
    try:
        data = json.loads(raw)
        return {"ok": 200 <= status < 300, "status": status, "data": data}
    except ValueError:
        return {"ok": 200 <= status < 300, "status": status, "text": mask_secrets(raw[:4000])}


def _get_json(url: str, headers: dict[str, str] | None = None, timeout: float = 15.0) -> dict[str, Any]:
    req_headers = {"Accept": "application/json", "User-Agent": "NinaAgent/1.0"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(64_000).decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as err:
        raw = err.read(16_000).decode("utf-8", errors="replace")
        return {"ok": False, "status": err.code, "error": mask_secrets(raw[:400])}
    except (OSError, urllib.error.URLError, ValueError) as err:
        return {"ok": False, "error": mask_secrets(f"{type(err).__name__}: {err}")[:300]}
    try:
        return {"ok": 200 <= status < 300, "status": status, "data": json.loads(raw)}
    except ValueError:
        return {"ok": 200 <= status < 300, "status": status, "text": mask_secrets(raw[:4000])}


def _ollama_call(_ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    cfg = load_config()
    extra = cfg.extra if isinstance(cfg.extra, dict) else {}
    ext = (extra.get("external_apps") or {}).get("ollama") if isinstance(extra.get("external_apps"), dict) else None
    base = str((ext or {}).get("url") or os.environ.get("OLLAMA_HOST") or "http://localhost:11434/api").rstrip("/")
    if not base.endswith("/api"):
        base = base + "/api"
    action = str(a.get("action") or "tags").strip().lower()
    if action == "tags":
        return _get_json(f"{base}/tags")
    if action == "generate":
        model = str(a.get("model") or "llama3.2").strip()
        prompt = str(a.get("prompt") or "").strip()
        if not prompt:
            return {"ok": False, "error": "prompt is required for action='generate'"}
        return _post_json(f"{base}/generate", {"model": model, "prompt": prompt, "stream": False}, timeout=45.0)
    return {"ok": False, "error": "action must be 'tags' or 'generate'"}


def _slack_post(_ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    text = str(a.get("text") or "").strip()
    if not text:
        return {"ok": False, "error": "text is required"}
    webhook_url = os.environ.get("SLACK_WEBHOOK_URL", "").strip()
    if webhook_url:
        parsed = urllib.parse.urlsplit(webhook_url)
        if parsed.scheme != "https" or not (parsed.hostname or "").endswith("slack.com"):
            return {"ok": False, "error": "SLACK_WEBHOOK_URL must be an https://*.slack.com URL"}
        return _post_json(webhook_url, {"text": text[:3500]})
    token = os.environ.get("SLACK_BOT_TOKEN", "").strip()
    channel = str(a.get("channel") or os.environ.get("SLACK_DEFAULT_CHANNEL") or "").strip()
    if not token:
        return {"ok": False, "error": "SLACK_WEBHOOK_URL or SLACK_BOT_TOKEN is required"}
    if not channel:
        return {"ok": False, "error": "channel (or SLACK_DEFAULT_CHANNEL) is required with SLACK_BOT_TOKEN"}
    return _post_json(
        "https://slack.com/api/chat.postMessage",
        {"channel": channel, "text": text[:3500]},
        headers={"Authorization": f"Bearer {token}"},
    )


def _github_call(_ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    repo = str(a.get("repo") or "").strip()
    if not repo or "/" not in repo or ".." in repo:
        return {"ok": False, "error": "repo must be 'owner/name'"}
    kind = str(a.get("kind") or "issues").strip().lower()
    if kind not in {"issues", "pulls", "commits", "releases", "repo"}:
        return {"ok": False, "error": "kind must be one of: issues, pulls, commits, releases, repo"}
    suffix = "" if kind == "repo" else f"/{kind}?per_page=10"
    url = f"https://api.github.com/repos/{repo}{suffix}"
    headers = {"Accept": "application/vnd.github+json"}
    if tok := os.environ.get("GITHUB_TOKEN", "").strip():
        headers["Authorization"] = f"Bearer {tok}"
    return _get_json(url, headers=headers)


def connector_tools(cfg: NinaConfig | None = None) -> list[Tool]:
    """Build executable tools for connectors + status inspection."""
    S = {"type": "string"}
    tools: list[Tool] = [
        Tool(
            "connector_status",
            "Inspect configured MCP servers, external connectors, and API readiness (secret-safe).",
            {"type": "object", "properties": {}, "required": []},
            lambda _ctx, _a: {"ok": True, "connectors": probe_connectors(cfg or load_config()), "presets": sorted(MCP_PRESETS)},
            "read",
            ("connectors", "mcp", "integrations", "status"),
        ),
        Tool(
            "connector_github",
            "Inspect GitHub repo metadata, issues, PRs, commits, or releases (uses GITHUB_TOKEN if set).",
            {"type": "object", "properties": {"repo": S, "kind": S}, "required": ["repo"]},
            _github_call,
            "read",
            ("github", "issues", "prs", "releases", "connector"),
        ),
        Tool(
            "connector_ollama",
            "Call local Ollama HTTP API (action='tags' to list local models, or action='generate' with model + prompt).",
            {"type": "object", "properties": {"action": S, "model": S, "prompt": S}, "required": ["action"]},
            _ollama_call,
            "exec",
            ("ollama", "local", "llm", "connector"),
        ),
        Tool(
            "connector_slack",
            "Send a notification message to Slack via SLACK_WEBHOOK_URL or SLACK_BOT_TOKEN + channel.",
            {"type": "object", "properties": {"text": S, "channel": S}, "required": ["text"]},
            _slack_post,
            "exec",
            ("slack", "notify", "message", "webhook", "connector"),
        ),
    ]
    return tools
