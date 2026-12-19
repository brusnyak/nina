"""Tests for Nina CLI turn separation and rendering reliability.

Covers the spec in SPEC-nina-cli-reliability.md:
- each Nina reply is visually separated from the user turn and previous turns
- the model produces a substantive final answer after tool calls
- model reasoning content is exposed to the user
"""
from __future__ import annotations

import sys
import tempfile
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina import cli
from nina.config import NinaConfig
from nina.legacy.kernel import NinaKernel, _synthesize_from_tools
from nina.vault import NinaVault


# ---------------------------------------------------------------------------
# _render_turn: visual separation between turns
# ---------------------------------------------------------------------------

def _render(res: "cli.AgentTurnResult", is_first: bool = False) -> str:
    buf = StringIO()
    with redirect_stdout(buf):
        cli._render_turn(res, is_first=is_first)
    return buf.getvalue()


def _make_result(content: str, reasoning: str = "", tools: list | None = None,
                 is_first: bool = False) -> "cli.AgentTurnResult":
    from nina.legacy.kernel import AgentTurnResult
    return AgentTurnResult(
        content=content,
        reasoning_content=reasoning,
        voc=None,
        tools=tools or [],
        verified=True,
        verification_note="ok",
        rolled_back=[],
        proposed_ids=[],
        org_run=None,
        tokens_used=10,
        duration_ms=5,
        model="m",
    )


def test_render_turn_has_blank_line_separator_when_not_first():
    """A non-first turn must open with a blank line so it never runs into the previous turn."""
    res = _make_result("hello")
    out = _render(res, is_first=False)
    assert out.startswith("\n"), f"expected leading blank line separator, got: {out!r}"


def test_render_turn_no_blank_line_when_first():
    out = _render(_make_result("hello"), is_first=True)
    assert not out.startswith("\n"), f"first turn should not lead with blank line, got: {out!r}"


def test_render_turn_shows_thought_when_reasoning_present():
    res = _make_result("final answer", reasoning="I need to check the file first.")
    out = _render(res, is_first=True)
    assert "Thought:" in out, f"reasoning excerpt should be shown, got: {out!r}"


def test_render_turn_shows_nina_content():
    res = _make_result("The file defines x = 1.")
    out = _render(res, is_first=True)
    assert "The file defines x = 1." in out, f"content should be rendered, got: {out!r}"


def test_render_turn_has_nina_label():
    """Each Nina reply should carry an explicit 'nina' label so turns are never mistaken for user input."""
    res = _make_result("The file defines x = 1.")
    out = _render(res, is_first=True)
    assert "nina  " in out, f"expected 'nina' label before content, got: {out!r}"


# ---------------------------------------------------------------------------
# Synthesis: substantive answer after tools, not "Completed."
# ---------------------------------------------------------------------------

GLOB_CALL = [{"id": "c1", "type": "function", "name": "fs_glob",
              "arguments": {"pattern": "*.py"},
              "function": {"name": "fs_glob", "arguments": "{}"}}]


def _resp(content: str, calls: list | None = None, reasoning: str = "") -> dict:
    return {
        "model": "m",
        "content": content,
        "reasoning_content": reasoning,
        "tool_calls": calls or [],
        "usage": {"total_tokens": 10},
        "raw_message": {"role": "assistant", "content": content},
    }


def _fake_chat(seq: list):
    calls = []

    def fake(_cfg, _msgs, **kw):
        calls.append(1)
        return seq[len(calls) - 1]
    return fake, calls


def test_run_turn_uses_model_synthesis_answer():
    """When the model returns real content during synthesis, Nina uses it (not a tool-count stub)."""
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as vtmp:
        root = Path(tmp)
        (root / "a.py").write_text("x = 1\n", encoding="utf-8")
        cfg = NinaConfig(provider="nim", model="m", max_steps=6)
        kernel = NinaKernel(cfg, vault=NinaVault(Path(vtmp) / "v.db"), workdir=root, session_id="t_synth")
        fake, calls = _fake_chat([
            _resp("", GLOB_CALL),                                     # step 1: tool call
            _resp("a.py defines x = 1. It is a single-assignment stub."),  # step 2: synthesis answer
        ])
        with patch("nina.legacy.kernel.chat_completion", side_effect=fake):
            res = kernel.run_turn("What does a.py define?")
        assert res.content == "a.py defines x = 1. It is a single-assignment stub.", res.content
        assert "Completed." not in res.content
        assert len(calls) == 2, f"expected 2 calls (tool + synthesis), got {len(calls)}"


def test_run_turn_falls_back_when_synthesis_empty():
    """When synthesis returns empty content, Nina must not answer 'Completed.' — use tool-based fallback."""
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as vtmp:
        root = Path(tmp)
        (root / "a.py").write_text("x = 1\n", encoding="utf-8")
        cfg = NinaConfig(provider="nim", model="m", max_steps=6)
        kernel = NinaKernel(cfg, vault=NinaVault(Path(vtmp) / "v.db"), workdir=root, session_id="t_fallback")
        fake, calls = _fake_chat([
            _resp("", GLOB_CALL),                                     # step 1: tool call
            _resp(""),                                                # step 2: synthesis returns empty
        ])
        with patch("nina.legacy.kernel.chat_completion", side_effect=fake):
            res = kernel.run_turn("What does a.py define?")
        assert res.content, f"content must be non-empty after fallback, got: {res.content!r}"
        assert res.content != "Completed.", "must not fall back to 'Completed.'"
        assert "fs_glob" in res.content or "read" in res.content.lower() or "Done" in res.content, \
            f"fallback should reference tool results, got: {res.content!r}"


def test_run_turn_exposes_reasoning_content():
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as vtmp:
        root = Path(tmp)
        (root / "a.py").write_text("x = 1\n", encoding="utf-8")
        cfg = NinaConfig(provider="nim", model="m", max_steps=4)
        kernel = NinaKernel(cfg, vault=NinaVault(Path(vtmp) / "v.db"), workdir=root, session_id="t_reason")
        fake, calls = _fake_chat([
            _resp("a.py defines x = 1.", reasoning="I read the file and confirmed it defines x = 1."),
        ])
        with patch("nina.legacy.kernel.chat_completion", side_effect=fake):
            res = kernel.run_turn("What does a.py define?")
        assert res.reasoning_content == "I read the file and confirmed it defines x = 1.", res.reasoning_content


def test_synthesize_from_tools_is_non_empty():
    trace = [{"name": "fs_glob", "ok": True, "mode": "parallel_read"},
             {"name": "fs_read", "ok": True, "mode": "serial_read"}]
    text = _synthesize_from_tools(trace)
    assert text, "fallback must be non-empty"
    assert "Done" in text
    assert "2 read(s)" in text


def test_synthesize_from_tools_includes_targets():
    """Fallback answer should name the files/tools touched, not just counts."""
    trace = [
        {"name": "fs_glob", "ok": True, "mode": "parallel_read", "target": "*.py"},
        {"name": "fs_read", "ok": True, "mode": "serial_read", "target": "shop/pricing.py"},
        {"name": "fs_write", "ok": True, "mode": "serial_write", "target": "shop/pricing.py"},
    ]
    text = _synthesize_from_tools(trace)
    assert "shop/pricing.py" in text, f"fallback should name touched files, got: {text!r}"
    assert "*.py" in text
    assert "2 read(s), 1 write(s)" in text
