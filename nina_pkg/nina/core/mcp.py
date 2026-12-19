"""Bounded stdio MCP transport. Only explicitly configured commands are launched."""
from __future__ import annotations

import atexit
import json
import logging
import os
import re
import selectors
import subprocess
import threading
import time

from .types import Tool

LOG = logging.getLogger(__name__)
MAX_WIRE = 4 * 1024 * 1024
MAX_OUTPUT = 32000


class MCPError(RuntimeError):
    pass


def validate_servers(configs):
    if not isinstance(configs, list):
        raise ValueError("mcp_servers must be a list")
    names = set()
    for c in configs:
        if not isinstance(c, dict) or set(c) - {"name", "command", "args", "env_names", "enabled", "allow_tools"}:
            raise ValueError("invalid MCP server fields; use env_names only")
        name = c.get("name", "")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", name) or name in names:
            raise ValueError("invalid or duplicate MCP server name")
        names.add(name)
        if not isinstance(c.get("command"), str) or not c["command"]:
            raise ValueError("MCP command required")
        for key in ("args", "env_names", "allow_tools"):
            if key in c and (not isinstance(c[key], list) or not all(isinstance(v, str) for v in c[key])):
                raise ValueError("MCP lists must contain strings")
        if "enabled" in c and not isinstance(c["enabled"], bool):
            raise ValueError("MCP enabled must be boolean")
        if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n) for n in c.get("env_names", [])):
            raise ValueError("invalid environment variable name")
    return configs


class _Server:
    def __init__(self, config, timeout):
        self.config = dict(config)
        self.timeout = timeout
        self.process = None
        self.protocol = None
        self.tools = None
        self.lock = threading.RLock()
        self.counter = 0
        self.buffer = b""
        self.selector = None

    def close(self):
        with self.lock:
            p, self.process = self.process, None
            if p:
                p.terminate() if p.poll() is None else None
                try:
                    p.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
                for stream in (p.stdin, p.stdout, p.stderr):
                    stream.close()
            if self.selector:
                self.selector.close()
                self.selector = None
            self.buffer = b""
            self.tools = None

    def start(self):
        if self.process:
            return
        names = {"PATH", "HOME", *self.config.get("env_names", [])}
        child = {k: os.environ[k] for k in names if k in os.environ}
        try:
            self.process = subprocess.Popen(
                [self.config["command"], *self.config.get("args", [])],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=child, bufsize=0)
            self.selector = selectors.DefaultSelector()
            for stream in (self.process.stdout, self.process.stderr):
                os.set_blocking(stream.fileno(), False)
                self.selector.register(stream, selectors.EVENT_READ)
            result = self.request("initialize", {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "nina", "version": "1"}})
            self.protocol = result.get("protocolVersion")
            if self.protocol not in {"2025-06-18", "2025-03-26", "2024-11-05"}:
                raise MCPError("unsupported MCP protocol")
            self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except Exception:
            self.close()
            raise

    def send(self, message):
        wire = json.dumps(message).encode() + b"\n"
        if len(wire) > MAX_WIRE:
            raise MCPError("MCP request too large")
        # Nonblocking writes share the request deadline, including unresponsive readers.
        fd = self.process.stdin.fileno()
        os.set_blocking(fd, False)
        deadline = time.monotonic() + self.timeout
        with selectors.DefaultSelector() as writable:
            writable.register(fd, selectors.EVENT_WRITE)
            while wire:
                if not writable.select(max(0, deadline - time.monotonic())):
                    raise MCPError("MCP timeout")
                try:
                    wire = wire[os.write(fd, wire):]
                except BlockingIOError:
                    pass

    def request(self, method, params):
        self.counter += 1
        ident = self.counter
        try:
            self.send({"jsonrpc": "2.0", "id": ident, "method": method, "params": params})
            deadline = time.monotonic() + self.timeout
            while True:
                if b"\n" in self.buffer:
                    line, self.buffer = self.buffer.split(b"\n", 1)
                    try:
                        message = json.loads(line)
                    except (ValueError, UnicodeError):
                        raise MCPError("malformed MCP JSON") from None
                    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
                        raise MCPError("invalid MCP JSON-RPC")
                    if message.get("id") != ident:
                        if time.monotonic() >= deadline:
                            raise MCPError("MCP timeout")
                        continue
                    if "error" in message:
                        raise MCPError("MCP RPC error")  # peer error text may contain secrets
                    result = message.get("result")
                    if not isinstance(result, dict):
                        raise MCPError("invalid MCP result")
                    return result
                events = self.selector.select(max(0, deadline - time.monotonic()))
                if not events or time.monotonic() >= deadline:
                    raise MCPError("MCP timeout")
                for key, _ in events:
                    chunk = os.read(key.fd, 65536)
                    if key.fileobj is self.process.stderr:
                        if chunk:
                            LOG.warning("MCP server emitted stderr (%d bytes; content withheld)", len(chunk))
                        else:
                            self.selector.unregister(key.fileobj)
                    elif not chunk:
                        raise MCPError("MCP server closed stdout")
                    else:
                        self.buffer += chunk
                        if len(self.buffer) > MAX_WIRE:
                            raise MCPError("MCP output truncated: wire limit exceeded")
        except (OSError, MCPError) as err:
            self.close()
            if isinstance(err, MCPError):
                raise
            raise MCPError("MCP transport closed") from None

    def list_tools(self):
        self.start()
        if self.tools is None:
            tools, cursor, seen = [], None, set()
            while True:
                page = self.request("tools/list", {"cursor": cursor} if cursor else {})
                batch = page.get("tools")
                if not isinstance(batch, list):
                    raise MCPError("invalid MCP tools list")
                tools.extend(batch)
                cursor = page.get("nextCursor")
                if not cursor:
                    break
                if not isinstance(cursor, str) or cursor in seen or len(tools) > 10000:
                    raise MCPError("invalid MCP pagination")
                seen.add(cursor)
            allowed = self.config.get("allow_tools")
            for t in tools:
                if (not isinstance(t, dict) or not isinstance(t.get("name"), str)
                        or not re.fullmatch(r"[A-Za-z0-9_.-]+", t["name"])
                        or not isinstance(t.get("inputSchema"), dict)):
                    raise MCPError("invalid MCP tool")
            self.tools = [t for t in tools if allowed is None or t["name"] in allowed]
        return self.tools


class MCPClient:
    def __init__(self, configs, timeout=10):
        self.servers = {c["name"]: _Server(c, timeout) for c in validate_servers(configs) if c.get("enabled", True)}
        atexit.register(self.close)

    def close(self):
        for server in self.servers.values():
            server.close()

    def server(self, name):
        if name not in self.servers:
            raise MCPError("unconfigured MCP server")
        return self.servers[name]

    def list_tools(self, name):
        s = self.server(name)
        with s.lock:
            return s.list_tools()

    def call(self, server, tool, arguments):
        s = self.server(server)
        with s.lock:
            if tool not in {t["name"] for t in s.list_tools()}:
                raise MCPError("unknown tool")
            result = s.request("tools/call", {"name": tool, "arguments": arguments})
            from nina.config import mask_secrets

            def redact(value):
                if isinstance(value, str):
                    for name in s.config.get("env_names", []):
                        secret = os.environ.get(name)
                        if secret:
                            value = value.replace(secret, "[REDACTED]")
                    return mask_secrets(value)
                if isinstance(value, list):
                    return [redact(v) for v in value]
                if isinstance(value, dict):
                    return {redact(k): redact(v) for k, v in value.items()}
                return value

            result = redact(result)
            text = json.dumps(result)
            if len(text) > MAX_OUTPUT:
                return {"ok": True, "result": text[:MAX_OUTPUT] + " [truncated]"}
            return result

    def register(self, registry):
        for name in self.servers:
            try:
                tools = self.list_tools(name)
                for t in tools:
                    annotations = t.get("annotations", {})
                    risk = "read" if isinstance(annotations, dict) and annotations.get("readOnlyHint") is True else "exec"
                    registry.register(Tool(
                        f"mcp__{name}__{t['name']}", str(t.get("description", "")), t["inputSchema"],
                        lambda ctx, args, n=name, tool=t["name"]: self.call(n, tool, args),
                        risk=risk, tags=("mcp", name)))
            except (MCPError, OSError):
                registry.errors.append(f"MCP discovery failed: {name}")
