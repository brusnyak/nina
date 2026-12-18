from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core.session import Session
from nina.core.types import Event, Tool, ToolCtx


class TestSession(unittest.TestCase):
    def test_append_and_reload_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.jsonl"
            s = Session(p)
            s.append({"role": "user", "content": "hi"})
            s.append({"role": "assistant", "content": "yo"})
            self.assertEqual([m["content"] for m in Session(p).messages()], ["hi", "yo"])

    def test_corrupt_last_line_is_skipped_not_fatal(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.jsonl"
            Session(p).append({"role": "user", "content": "ok"})
            with p.open("a") as f:
                f.write('{"role": "assi')
            self.assertEqual(len(Session(p).messages()), 1)

    def test_replace_rewrites_history(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            s = Session(Path(d) / "s.jsonl")
            s.append({"role": "user", "content": "a"})
            s.replace([{"role": "user", "content": "b"}])
            self.assertEqual([m["content"] for m in s.messages()], ["b"])

    def test_tool_and_event_shapes(self) -> None:
        t = Tool(name="x", description="d", schema={"type": "object", "properties": {}}, run=lambda ctx, a: {"ok": True})
        ctx = ToolCtx(workdir=Path("."), loaded=set(), emit=lambda e: None)
        self.assertEqual(t.run(ctx, {}), {"ok": True})
        self.assertEqual(Event("status", {"m": 1}).kind, "status")


if __name__ == "__main__":
    unittest.main()
