from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.agent.mcp import MCPClient, MCPError
from nina.core.llm import ToolCall
from nina.core.loop import _execute
from nina.core.registry import Registry
from nina.core.types import ToolCtx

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


class TestMCP(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        script = self.tmp_path / "server.py"
        script.write_text(SERVER)
        self._env_patch = patch.dict(
            os.environ,
            {"MCP_TEST_SECRET": "private-test-value", "UNRELATED_SECRET": "must-not-inherit"},
            clear=False,
        )
        self._env_patch.start()
        self.client = MCPClient(
            [{"name": "fake", "command": sys.executable, "args": [str(script)], "env_names": ["MCP_TEST_SECRET"]}],
            timeout=0.3,
        )

    def tearDown(self):
        self.client.close()
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_protocol_and_environment(self):
        self.assertEqual(self.client.list_tools("fake")[0]["name"], "read")
        self.assertEqual(self.client.servers["fake"].protocol, "2024-11-05")
        out = self.client.call("fake", "read", {})
        self.assertNotIn("private-test-value", json.dumps(out))
        self.assertNotIn("UNRELATED_SECRET", out["keys"])
        self.assertTrue(set(out["keys"]) <= {"PATH", "HOME", "MCP_TEST_SECRET", "LC_CTYPE", "__CF_USER_TEXT_ENCODING"})

    def test_failures(self):
        for mode, match in [("error", "RPC"), ("crash", "closed"), ("timeout", "timeout"), ("bad", "JSON")]:
            with self.subTest(mode=mode), self.assertRaisesRegex(MCPError, match):
                self.client.call("fake", "read", {"mode": mode})

    def test_huge_and_unknown(self):
        self.assertIn("truncated", json.dumps(self.client.call("fake", "read", {"mode": "huge"})))
        with self.assertRaisesRegex(MCPError, "unknown tool"):
            self.client.call("fake", "missing", {})
        with self.assertRaisesRegex(MCPError, "unconfigured"):
            self.client.call("other", "read", {})

    def test_registry_and_hook(self):
        reg = Registry()
        reg.load_mcp(client=self.client)
        self.assertFalse(self.client.servers["fake"].process)
        self.assertEqual(reg.search("read")[0].name, "mcp__fake__read")
        self.assertEqual(reg.get("mcp__fake__read").risk, "read")
        self.assertEqual(reg.get("mcp__fake__write").risk, "exec")
        ctx = ToolCtx(self.tmp_path, set(), lambda e: None)
        out = _execute(ToolCall("1", "mcp__fake__read", {}), reg, ctx, lambda n, a: (False, "denied"))
        self.assertEqual(out, {"ok": False, "error": "denied"})

    def test_allowlist(self):
        self.client.servers["fake"].config["allow_tools"] = ["read"]
        self.assertEqual([t["name"] for t in self.client.list_tools("fake")], ["read"])
        with self.assertRaisesRegex(MCPError, "unknown tool"):
            self.client.call("fake", "write", {})

    def test_config(self):
        from nina.config import read_mcp_servers

        (self.tmp_path / "config.yaml").write_text(
            "mcp_servers:\n  - name: test\n    command: python3\n    args: []\n    env_names: []\n"
        )
        self.assertEqual(read_mcp_servers(self.tmp_path)[0]["name"], "test")
        with self.assertRaises(ValueError):
            MCPClient([{"name": "bad", "command": "x", "env": {"TOKEN": "value"}}])

    def test_spawn_environment_is_exact(self):
        original = subprocess.Popen
        with patch("nina.agent.mcp.subprocess.Popen", wraps=original) as spawn:
            self.client.list_tools("fake")
            self.assertTrue(set(spawn.call_args.kwargs["env"]) <= {"PATH", "HOME", "MCP_TEST_SECRET"})

    def test_disabled_and_validation(self):
        c = MCPClient([{"name": "off", "command": "missing", "enabled": False}])
        with self.assertRaisesRegex(MCPError, "unconfigured"):
            c.list_tools("off")
        c.close()
        with self.assertRaises(ValueError):
            MCPClient([{"name": "bad", "command": "x", "enabled": "false"}])

    def test_close_reaps_process(self):
        self.client.list_tools("fake")
        process = self.client.servers["fake"].process
        self.client.close()
        self.assertIsNotNone(process.poll())

    def test_stderr_is_withheld(self):
        with self.assertLogs("nina.agent.mcp", level="WARNING") as cm:
            self.client.call("fake", "read", {"mode": "stderr"})
        joined = "\n".join(cm.output)
        self.assertNotIn("private-test-value", joined)
        self.assertIn("content withheld", joined)


if __name__ == "__main__":
    unittest.main()
