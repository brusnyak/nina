from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina.config import NinaConfig
from nina.legacy.kernel import NinaKernel
from nina.legacy.tui import (
    NinaTui,
    filter_slash_commands,
    render_markdown_fragments,
    render_tool_fragments,
)
from nina.vault import NinaVault


class _FakeLoop:
    def __init__(self) -> None:
        self.callbacks: list[object] = []

    def is_running(self) -> bool:
        return True

    def call_soon_threadsafe(self, fn) -> None:
        self.callbacks.append(fn)
        fn()


class _FakeApp:
    def __init__(self) -> None:
        self.loop = _FakeLoop()
        self.invalidated = 0
        self.style = None

    def invalidate(self) -> None:
        self.invalidated += 1

    def exit(self) -> None:
        return None


class TestTuiAndUpdater(unittest.TestCase):
    def test_no_textual_call_from_thread_in_tui(self) -> None:
        src = (Path(__file__).resolve().parents[1] / "nina" / "legacy" / "tui.py").read_text(encoding="utf-8")
        self.assertNotIn("call_from_thread", src)

    def test_slash_command_filtering_and_markdown_rendering(self) -> None:
        all_cmds = filter_slash_commands("/", limit=50)
        self.assertTrue(any(c["cmd"] == "/theme" for c in all_cmds))
        self.assertTrue(any(c["cmd"] == "/new" for c in all_cmds))

        th = filter_slash_commands("/th")
        self.assertEqual(th[0]["cmd"], "/theme")

        md = render_markdown_fragments("# Title\n- item `code` **bold**\n```diff\n+added\n-removed\n```")
        styles = [s for s, _ in md]
        self.assertIn("class:md_heading", styles)
        self.assertIn("class:md_code", styles)
        self.assertIn("class:md_bold", styles)
        self.assertIn("class:diff_add", styles)
        self.assertIn("class:diff_del", styles)

        tool_frags = render_tool_fragments({"name": "fs_read", "target": "cli.py:1-50", "duration_ms": 12, "ok": True})
        joined = "".join(t for _, t in tool_frags)
        self.assertIn("✓ fs_read cli.py:1-50 (12ms)", joined)

    def test_tui_worker_schedules_via_loop_without_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b", workdir=tmp)
            kernel = NinaKernel(cfg, vault=vault, workdir=root, session_id="t_tui_worker")
            tui = NinaTui(kernel, vault, session_id="t_tui_worker")
            tui._app = _FakeApp()
            tui.input_buffer = SimpleNamespace(text="hi")

            fake_reply = {
                "provider": "nim",
                "model": cfg.model,
                "content": "Ready.",
                "reasoning_content": "",
                "tool_calls": [],
                "usage": {"total_tokens": 5},
                "raw_message": {"role": "assistant", "content": "Ready."},
            }

            with patch("nina.legacy.kernel.chat_completion", return_value=fake_reply):
                tui._submit()
                if tui.worker_thread is not None:
                    tui.worker_thread.join(timeout=5.0)

            self.assertFalse(tui.busy)
            rendered = "".join(txt for _, txt in tui.frags)
            self.assertIn("you  hi", rendered)
            self.assertIn("Ready.", rendered)
            self.assertGreaterEqual(len(tui._app.loop.callbacks), 2)

            # /new switches session and populates welcome fragments cleanly
            tui.input_buffer.text = "/new fresh_sess"
            tui._submit()
            self.assertEqual(tui.session_id, "fresh_sess")
            new_rendered = "".join(txt for _, txt in tui.frags)
            self.assertIn("Quick start", new_rendered)
            self.assertIn("fresh_sess", new_rendered)

    def test_npm_update_flow_and_opencode_style_output(self) -> None:
        import re
        from nina.cli import cmd_update
        from nina.updater import perform_self_update

        cfg = NinaConfig()
        with (
            patch("nina.updater.shutil.which", return_value="/usr/local/bin/npm"),
            patch("nina.updater._npm_latest_version", return_value="0.4.1"),
            patch("nina.updater.__version__", "0.4.1"),
        ):
            res = perform_self_update(cfg, method_override="npm")
            self.assertTrue(res["ok"])
            self.assertEqual(res["mode"], "npm")
            self.assertTrue(res["already_up_to_date"])

        buf = io.StringIO()
        with (
            patch(
                "nina.cli.perform_self_update",
                return_value={
                    "ok": True,
                    "mode": "npm",
                    "before_version": "0.4.0",
                    "after_version": "0.4.1",
                    "already_up_to_date": False,
                },
            ),
            patch("nina.cli.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="nina 0.4.1", stderr="")),
            redirect_stdout(buf),
        ):
            rc = cmd_update(method="npm")

        self.assertEqual(rc, 0)
        plain = re.sub(r"\x1b\[[0-9;]*m", "", buf.getvalue())
        self.assertIn("Upgrade", plain)
        self.assertIn("Using method: npm", plain)
        self.assertIn("From 0.4.0 → 0.4.1", plain)
        self.assertIn("Upgrade complete", plain)

    def test_tui_heavy_slash_command_runs_async_and_manifest_versions_match(self) -> None:
        import json
        import re

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b", workdir=tmp)
            kernel = NinaKernel(cfg, vault=vault, workdir=root, session_id="t_heavy_slash")
            tui = NinaTui(kernel, vault, session_id="t_heavy_slash")
            tui._app = _FakeApp()
            tui.input_buffer = SimpleNamespace(text="/checks")

            from nina.gateway import SlashResult

            with patch(
                "nina.gateway.dispatch_slash_command",
                return_value=SlashResult(handled=True, ok=True, title="checks", text="Checks (tests): PASS"),
            ):
                tui._submit()
                if tui.worker_thread is not None:
                    tui.worker_thread.join(timeout=5.0)

            self.assertFalse(tui.busy)
            rendered = "".join(txt for _, txt in tui.frags)
            self.assertIn("Checks (tests): PASS", rendered)

        repo = Path(__file__).resolve().parents[2]
        init_file = repo / "nina_pkg" / "nina" / "__init__.py"
        root_toml = repo / "pyproject.toml"
        pkg_toml = repo / "nina_pkg" / "pyproject.toml"
        npm_json = repo / "npm" / "package.json"
        if all(p.is_file() for p in (init_file, root_toml, pkg_toml, npm_json)):
            init_ver = re.search(r'__version__\s*=\s*"([^"]+)"', init_file.read_text(encoding="utf-8")).group(1)
            root_ver = re.search(r'(?m)^version\s*=\s*"([^"]+)"', root_toml.read_text(encoding="utf-8")).group(1)
            pkg_ver = re.search(r'(?m)^version\s*=\s*"([^"]+)"', pkg_toml.read_text(encoding="utf-8")).group(1)
            npm_ver = json.loads(npm_json.read_text(encoding="utf-8"))["version"]
            self.assertEqual({init_ver, root_ver, pkg_ver, npm_ver}, {init_ver})


if __name__ == "__main__":
    unittest.main()
