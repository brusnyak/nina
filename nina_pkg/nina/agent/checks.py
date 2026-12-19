"""Repo verification checks and configured external target probes (clean replacement for legacy.tools helpers)."""
from __future__ import annotations

import json
import shlex
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ..config import NinaConfig, mask_secrets
from ..core.keys import clean_env


def detect_project_check_cmd(base: Path) -> str | None:
    """Detect a safe single-command check for Python, Node/TS, Rust, or Go workspaces."""
    checks_file = base / ".nina" / "checks"
    if checks_file.is_file():
        lines = [ln.strip() for ln in checks_file.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        if lines:
            return lines[0]
    if (base / "tests").is_dir() or (base / "pyproject.toml").is_file() or (base / "pytest.ini").is_file():
        return None
    pkg_json = base / "package.json"
    if pkg_json.is_file():
        try:
            scripts = (json.loads(pkg_json.read_text(encoding="utf-8")).get("scripts") or {})
        except (OSError, ValueError):
            scripts = {}
        for name in ("lint", "typecheck", "test", "build"):
            if name in scripts:
                return f"npm run {name}"
    if (base / "Cargo.toml").is_file():
        return "cargo test"
    if (base / "go.mod").is_file():
        return "go test ./..."
    return None


def run_repo_checks(workdir: Path, include_tests: bool = True) -> dict[str, Any]:
    """Run compileall + pytest/unittest (+ optional JS/TS lint) checks inside a scrubbed environment."""
    base = workdir.resolve()
    pkg_dir = base / "nina_pkg" if (base / "nina_pkg").is_dir() else base
    safe_env = clean_env()

    try:
        compile_proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "compileall",
                "-q",
                "-x",
                r"(?:^|[\\/])(?:\.git|node_modules|\.venv|venv|dist|build)(?:[\\/]|$)",
                str(pkg_dir),
            ],
            cwd=str(base),
            env=safe_env,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "stage": "compileall", "stdout": "", "stderr": "compileall timed out after 20s."}

    if compile_proc.returncode != 0:
        return {
            "ok": False,
            "stage": "compileall",
            "stdout": compile_proc.stdout[-1500:],
            "stderr": compile_proc.stderr[-1500:],
        }

    tests_dir = pkg_dir / "tests"
    if include_tests and tests_dir.is_dir():
        try:
            test_proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", str(tests_dir)],
                cwd=str(pkg_dir),
                env=safe_env,
                capture_output=True,
                text=True,
                timeout=45,
            )
            if test_proc.returncode != 0 and "No module named pytest" in (test_proc.stderr or ""):
                test_proc = subprocess.run(
                    [sys.executable, "-m", "unittest", "discover", "-s", str(tests_dir)],
                    cwd=str(pkg_dir),
                    env=safe_env,
                    capture_output=True,
                    text=True,
                    timeout=45,
                )
        except subprocess.TimeoutExpired:
            return {"ok": False, "stage": "tests", "returncode": 124, "stdout": "", "stderr": "Test suite timed out after 45s."}
        return {
            "ok": test_proc.returncode == 0,
            "stage": "tests",
            "returncode": test_proc.returncode,
            "stdout": test_proc.stdout[-2000:],
            "stderr": test_proc.stderr[-2000:],
        }

    return {"ok": True, "stage": "compileall", "stdout": "Syntax check passed.", "stderr": ""}


def _configured_external_targets(cfg: NinaConfig) -> dict[str, dict[str, Any]]:
    targets: dict[str, dict[str, Any]] = {}
    extra = cfg.extra if isinstance(cfg.extra, dict) else {}
    for section in ("mcp_servers", "external_apps", "local_apps"):
        block = extra.get(section)
        if isinstance(block, dict):
            for name, spec in block.items():
                if isinstance(spec, dict):
                    merged = dict(spec)
                    merged.setdefault("transport", "mcp_stdio" if section == "mcp_servers" else "http")
                    targets[str(name)] = merged
    return targets


def _mcp_stdio_probe(spec: dict[str, Any], action: str, args: dict[str, Any]) -> dict[str, Any]:
    cmd = str(spec.get("command") or "").strip()
    if not cmd:
        return {"error": "MCP server config missing 'command'."}
    raw_args = spec.get("args")
    argv = [cmd] + ([str(a) for a in raw_args] if isinstance(raw_args, list) else [])

    init_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "nina-agent", "version": "0.4.0"},
            },
        }
    )
    init_notif = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
    act = (action or "tools/list").strip()
    if act == "tools/list":
        call_req = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    else:
        call_req = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": act, "arguments": args or {}},
            }
        )
    try:
        proc = subprocess.run(
            argv,
            input=f"{init_req}\n{init_notif}\n{call_req}\n",
            env=clean_env(),
            capture_output=True,
            text=True,
            timeout=20,
        )
    except FileNotFoundError:
        return {"error": f"MCP command `{cmd}` not found on PATH."}
    except subprocess.TimeoutExpired:
        return {"error": f"MCP stdio server `{cmd}` timed out after 20s."}

    responses: list[dict[str, Any]] = []
    for line in (proc.stdout or "").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            parsed = json.loads(s)
            if isinstance(parsed, dict):
                responses.append(parsed)
        except json.JSONDecodeError:
            continue
    for msg in reversed(responses):
        if msg.get("id") == 2:
            if "error" in msg:
                return {"error": mask_secrets(str(msg["error"]))}
            return {"result": msg.get("result")}
    return {
        "error": "No JSON-RPC response id=2 from MCP server.",
        "returncode": proc.returncode,
        "stderr": mask_secrets((proc.stderr or "")[-600:]),
    }


def external_call_target(cfg: NinaConfig, target: str, action: str = "", args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Probe a user-configured external MCP server, local HTTP API, or CLI app."""
    targets = _configured_external_targets(cfg)
    clean_target = target.strip()
    if clean_target in {"", "list"}:
        return {
            "configured": [
                {"name": k, "transport": v.get("transport"), "description": v.get("description", "")}
                for k, v in sorted(targets.items())
            ]
        }

    spec = targets.get(clean_target)
    if not spec:
        return {
            "error": f"External target '{clean_target}' is not configured in ~/.nina/config.yaml.",
            "available": sorted(targets.keys()),
        }

    transport = str(spec.get("transport") or "http").lower()
    payload_args = args or {}

    if transport == "mcp_stdio":
        return _mcp_stdio_probe(spec, action, payload_args)

    if transport == "http":
        base_url = str(spec.get("url") or "").strip().rstrip("/")
        if not base_url:
            return {"error": f"Target '{clean_target}' missing 'url'."}
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in {"http", "https"}:
            return {"error": "Only http/https URLs are allowed."}
        path_part = ("/" + action.lstrip("/")) if action.strip() else ""
        full_url = f"{base_url}{path_part}"
        method = str(spec.get("method") or ("POST" if payload_args else "GET")).upper()
        headers = {"Accept": "application/json", "User-Agent": "nina-external-client/0.4"}
        data = None
        if method in {"POST", "PUT", "PATCH"}:
            data = json.dumps(payload_args).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(full_url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15.0) as resp:
                raw = resp.read(200_000).decode("utf-8", errors="replace")
        except Exception as err:
            return {"error": mask_secrets(f"HTTP external_call failed for '{clean_target}': {err}")}
        try:
            return {"status": "ok", "url": full_url, "data": json.loads(raw)}
        except json.JSONDecodeError:
            return {"status": "ok", "url": full_url, "text": raw[:4000]}

    if transport == "cli":
        cmd = str(spec.get("command") or "").strip()
        if not cmd:
            return {"error": f"Target '{clean_target}' missing 'command'."}
        argv = [cmd]
        if isinstance(spec.get("args"), list):
            argv.extend(str(a) for a in spec["args"])
        if action.strip():
            argv.extend(shlex.split(action.strip()))
        for k, v in payload_args.items():
            argv.append(f"--{k}")
            argv.append(str(v))
        for tok in argv:
            if any(ch in tok for ch in "|&;<>$()`\\"):
                return {"error": f"Unsafe character in argument {tok!r}."}
        try:
            proc = subprocess.run(
                argv,
                cwd=str(cfg.resolved_workdir()),
                env=clean_env(),
                capture_output=True,
                text=True,
                timeout=25,
            )
        except FileNotFoundError:
            return {"error": f"External CLI command `{cmd}` not found on PATH."}
        except subprocess.TimeoutExpired:
            return {"error": f"External CLI command `{cmd}` timed out after 25s."}
        return {
            "returncode": proc.returncode,
            "stdout": mask_secrets(proc.stdout[-3000:]),
            "stderr": mask_secrets(proc.stderr[-1500:]),
        }

    return {"error": f"Unsupported external_call transport: {transport}"}
