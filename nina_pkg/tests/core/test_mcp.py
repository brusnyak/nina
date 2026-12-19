import json
import sys

import pytest

from nina.core.mcp import MCPClient, MCPError
from nina.core.registry import Registry
from nina.core.types import ToolCtx
from nina.core.loop import _execute
from nina.core.llm import ToolCall

SERVER = r'''
import json, os, sys, time
ready = False
for line in sys.stdin:
    m = json.loads(line)
    method = m["method"]
    if method == "notifications/initialized":
        ready = True
        continue
    result = {}
    if method == "initialize":
        assert m["params"]["protocolVersion"] == "2025-06-18"
        result = {"protocolVersion": "2024-11-05", "capabilities": {}}
    elif method == "tools/list":
        assert ready
        result = {"tools": [{"name": n, "description": n, "inputSchema": {"type": "object"},
                             "annotations": {"readOnlyHint": n == "read"}} for n in ["read", "write"]]}
    elif method == "tools/call":
        a = m["params"]["arguments"]
        mode = a.get("mode")
        if mode == "stderr": print("private-test-value", file=sys.stderr, flush=True)
        if mode == "crash": sys.exit(1)
        if mode == "timeout": time.sleep(3)
        if mode == "bad":
            print("broken", flush=True)
            continue
        if mode == "huge": result = {"text": "x" * 200000}
        elif mode == "error":
            print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -1, "message": "failed"}}), flush=True)
            continue
        else: result = {"content": [{"text": os.getenv("MCP_TEST_SECRET", "")}], "keys": sorted(os.environ)}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": result}), flush=True)
'''


@pytest.fixture
def client(tmp_path, monkeypatch):
    script = tmp_path / "server.py"
    script.write_text(SERVER)
    monkeypatch.setenv("MCP_TEST_SECRET", "private-test-value")
    monkeypatch.setenv("UNRELATED_SECRET", "must-not-inherit")
    c = MCPClient([{"name": "fake", "command": sys.executable, "args": [str(script)],
                    "env_names": ["MCP_TEST_SECRET"]}], timeout=0.3)
    yield c
    c.close()


def test_protocol_and_environment(client):
    assert client.list_tools("fake")[0]["name"] == "read"
    assert client.servers["fake"].protocol == "2024-11-05"
    out = client.call("fake", "read", {})
    assert "private-test-value" not in json.dumps(out)
    assert "UNRELATED_SECRET" not in out["keys"]
    assert set(out["keys"]) <= {"PATH", "HOME", "MCP_TEST_SECRET", "LC_CTYPE", "__CF_USER_TEXT_ENCODING"}


@pytest.mark.parametrize("mode,match", [("error", "RPC"), ("crash", "closed"), ("timeout", "timeout"), ("bad", "JSON")])
def test_failures(client, mode, match):
    with pytest.raises(MCPError, match=match):
        client.call("fake", "read", {"mode": mode})


def test_huge_and_unknown(client):
    assert "truncated" in json.dumps(client.call("fake", "read", {"mode": "huge"}))
    with pytest.raises(MCPError, match="unknown tool"):
        client.call("fake", "missing", {})
    with pytest.raises(MCPError, match="unconfigured"):
        client.call("other", "read", {})


def test_registry_and_hook(client, tmp_path):
    reg = Registry()
    reg.load_mcp(client=client)
    assert not client.servers["fake"].process
    assert reg.search("read")[0].name == "mcp__fake__read"
    assert reg.get("mcp__fake__read").risk == "read"
    assert reg.get("mcp__fake__write").risk == "exec"
    ctx = ToolCtx(tmp_path, set(), lambda e: None)
    out = _execute(ToolCall("1", "mcp__fake__read", {}), reg, ctx, lambda n, a: (False, "denied"))
    assert out == {"ok": False, "error": "denied"}


def test_allowlist(client):
    client.servers["fake"].config["allow_tools"] = ["read"]
    assert [t["name"] for t in client.list_tools("fake")] == ["read"]
    with pytest.raises(MCPError, match="unknown tool"):
        client.call("fake", "write", {})


def test_config(tmp_path):
    from nina.config import read_mcp_servers
    (tmp_path / "config.yaml").write_text('mcp_servers:\n  - name: test\n    command: python3\n    args: []\n    env_names: []\n')
    assert read_mcp_servers(tmp_path)[0]["name"] == "test"
    with pytest.raises(ValueError):
        MCPClient([{"name": "bad", "command": "x", "env": {"TOKEN": "value"}}])


def test_spawn_environment_is_exact(client, monkeypatch):
    from unittest.mock import patch
    import subprocess
    original = subprocess.Popen
    with patch("nina.core.mcp.subprocess.Popen", wraps=original) as spawn:
        client.list_tools("fake")
        assert set(spawn.call_args.kwargs["env"]) <= {"PATH", "HOME", "MCP_TEST_SECRET"}


def test_disabled_and_validation():
    c = MCPClient([{"name": "off", "command": "missing", "enabled": False}])
    with pytest.raises(MCPError, match="unconfigured"):
        c.list_tools("off")
    c.close()
    with pytest.raises(ValueError):
        MCPClient([{"name": "bad", "command": "x", "enabled": "false"}])


def test_close_reaps_process(client):
    client.list_tools("fake")
    process = client.servers["fake"].process
    client.close()
    assert process.poll() is not None


def test_stderr_is_withheld(client, caplog):
    client.call("fake", "read", {"mode": "stderr"})
    assert "private-test-value" not in caplog.text
    assert "content withheld" in caplog.text
