"""api_call: authenticated HTTP to services the owner has allowlisted (local app APIs, SaaS REST), stdlib only.

web_fetch stays the anonymous public-web GET. This is the other half of "reach any app": POST/PUT/PATCH/DELETE with JSON,
secrets by env-var NAME only (never values in args or output), host allowlist, bounded response. It is an exec-risk tool,
so every call goes through before_tool.

Allowlist: NINA_API_HOSTS (comma list of host or host:port) plus <NINA_HOME>/api_hosts.json (a JSON list). Loopback is NOT
implicitly allowed: a local app must be listed so the owner chose it."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .keys import KEY_NAME, redact
from .types import Tool, ToolCtx

METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"}
MAX_BYTES = 20_000
TIMEOUT = 20.0
_HEADER = re.compile(r"^[A-Za-z0-9-]{1,64}$")


def allowed_hosts() -> set[str]:
    hosts = {h.strip().lower() for h in os.environ.get("NINA_API_HOSTS", "").split(",") if h.strip()}
    home = Path(os.environ.get("NINA_HOME") or Path.home() / ".nina")
    try:
        data = json.loads((home / "api_hosts.json").read_text(encoding="utf-8"))
        if isinstance(data, list):
            hosts |= {str(h).strip().lower() for h in data if str(h).strip()}
    except (OSError, ValueError):
        pass
    return hosts


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # a redirect could carry the credential to another host
        return None


def api_call(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    method = str(a.get("method", "GET")).upper()
    if method not in METHODS:
        return {"ok": False, "error": f"method must be one of {sorted(METHODS)}"}
    url = str(a.get("url", ""))
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return {"ok": False, "error": "invalid URL"}
    if p.scheme not in ("http", "https") or not p.hostname:
        return {"ok": False, "error": "url must be http(s)://host[:port]/path"}
    netloc = p.netloc.lower().rsplit("@", 1)[-1]
    allow = allowed_hosts()
    if netloc not in allow and (p.hostname or "").lower() not in allow:
        return {"ok": False, "error": f"host '{netloc}' is not allowlisted. Ask the owner to add it to NINA_API_HOSTS or ~/.nina/api_hosts.json",
                "allowed": sorted(allow)}
    headers = {"User-Agent": "NinaAgent/1.0", "Accept": "application/json, text/plain;q=0.8, */*;q=0.5"}
    for k, v in (a.get("headers") or {}).items():
        if not _HEADER.match(str(k)) or str(k).lower() in {"authorization", "cookie", "host"}:
            return {"ok": False, "error": f"header '{k}' not allowed; use auth_env for credentials"}
        headers[str(k)] = str(v)[:500]
    env_name = str(a.get("auth_env") or "")
    if env_name:
        if not KEY_NAME.match(env_name) or not os.environ.get(env_name):
            return {"ok": False, "error": f"auth_env '{env_name}' is not set or not a credential variable name"}
        headers["Authorization"] = f"{str(a.get('auth_scheme') or 'Bearer')} {os.environ[env_name]}"
    body = None
    if a.get("json") is not None:
        body = json.dumps(a["json"]).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=float(a.get("timeout") or TIMEOUT)) as r:
            status, raw, ctype = r.status, r.read(MAX_BYTES + 1), r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        status, raw, ctype = e.code, e.read(MAX_BYTES + 1), e.headers.get("Content-Type", "")
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"ok": False, "error": redact(f"{type(e).__name__}: {e}")[:300]}
    text = redact(raw[:MAX_BYTES].decode(errors="replace"))
    out: dict[str, Any] = {"ok": 200 <= status < 300, "status": status, "content_type": ctype, "truncated": len(raw) > MAX_BYTES}
    if "json" in ctype:
        try:
            out["json"] = json.loads(text)
            return out
        except ValueError:
            pass
    out["body"] = text
    return out


def api_tool() -> Tool:
    return Tool("api_call",
                "Call an allowlisted HTTP API (local app or service). method, url, optional json body, headers, and auth_env = NAME of an "
                "environment variable holding the token (never paste secrets). Non-GET calls change state: say what you will change first.",
                {"type": "object", "properties": {"method": {"type": "string"}, "url": {"type": "string"}, "json": {"type": "object"},
                 "headers": {"type": "object"}, "auth_env": {"type": "string"}, "auth_scheme": {"type": "string"}, "timeout": {"type": "integer"}},
                 "required": ["url"]}, api_call, "exec", ("api", "http", "rest", "app", "service"))
