from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina.bridge import main as bridge_main
from nina.config import NinaConfig
from nina.daemon import run_pulse_sweep
from nina.legacy.kernel import NinaKernel
from nina.legacy.tools import tool_web_fetch, tool_web_search, validate_public_url
from nina.vault import NinaVault


class _FakeHttpResponse:
    def __init__(self, body: str, url: str = "https://example.com/page", ctype: str = "text/html") -> None:
        self._body = body.encode("utf-8")
        self._url = url
        self.headers = {"Content-Type": ctype}

    def read(self, _n: int = -1) -> bytes:
        return self._body

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> "_FakeHttpResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        return None


class TestDaemonAndBridge(unittest.TestCase):
    def test_pulse_sweep_local_failure_dispatches_and_logs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = NinaVault(Path(tmp) / "vault.db")
            for w in vault.list_watchers():
                if w["kind"] != "local_checks":
                    vault.toggle_watcher(w["id"])

            cfg = NinaConfig(workdir=tmp, evi_threshold=0.45)

            with patch(
                "nina.daemon.run_repo_checks",
                return_value={"ok": False, "stage": "unittest", "stderr": "1 test failed"},
            ):
                logs = run_pulse_sweep(cfg, vault, force=True, notify_telegram=False)

            self.assertEqual(len(logs), 1)
            self.assertTrue(bool(logs[0]["dispatched"]))
            self.assertGreater(logs[0]["evi_score"], cfg.evi_threshold)

            msgs = vault.get_recent_messages("cli_main", limit=10)
            self.assertTrue(any(m["role"] == "system_alert" for m in msgs))

    def test_pulse_sweep_unchanged_ok_is_suppressed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = NinaVault(Path(tmp) / "vault.db")
            for w in vault.list_watchers():
                if w["kind"] != "local_checks":
                    vault.toggle_watcher(w["id"])

            cfg = NinaConfig(workdir=tmp, evi_threshold=0.45)
            with patch(
                "nina.daemon.run_repo_checks",
                return_value={"ok": True, "stage": "unittest", "stdout": "OK"},
            ), patch("nina.daemon.get_api_key_for_provider", return_value=""):
                first = run_pulse_sweep(cfg, vault, force=True, notify_telegram=False)
                second = run_pulse_sweep(cfg, vault, force=True, notify_telegram=False)

            self.assertEqual(len(first), 1)
            self.assertEqual(len(second), 1)
            self.assertFalse(bool(second[0]["dispatched"]))
            self.assertLess(second[0]["evi_score"], 0.0)

    def test_bridge_state_and_clear_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_home = os.environ.get("NINA_HOME")
            os.environ["NINA_HOME"] = tmp
            try:
                vault = NinaVault()
                vault.add_message(session_id="test_sess", role="user", surface="cli", content="hello")
                self.assertTrue(any(s["session_id"] == "test_sess" for s in vault.list_sessions()))

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = bridge_main(["state"])
                self.assertEqual(rc, 0)
                data = json.loads(buf.getvalue())
                self.assertIn("sessions", data)

                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    rc2 = bridge_main(["clear-session", "--session", "test_sess"])
                self.assertEqual(rc2, 0)
                self.assertEqual(NinaVault().get_recent_messages("test_sess"), [])
            finally:
                if old_home is None:
                    os.environ.pop("NINA_HOME", None)
                else:
                    os.environ["NINA_HOME"] = old_home

    def test_web_tools_ssrf_and_extraction(self) -> None:
        for bad_url in [
            "http://localhost:3000/secret",
            "http://127.0.0.1:8080",
            "http://169.254.169.254/latest/meta-data/",
            "file:///etc/passwd",
        ]:
            with self.assertRaises(ValueError):
                validate_public_url(bad_url)

        ddg_html = (
            '<div class="result"><a class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fdocs">Example Docs</a>'
            '<a class="result__snippet">Official documentation summary.</a></div>'
        )
        with patch("nina.legacy.tools.urllib.request.urlopen", return_value=_FakeHttpResponse(ddg_html)):
            res = tool_web_search("example docs", max_results=3)
            self.assertEqual(len(res["results"]), 1)
            self.assertEqual(res["results"][0]["url"], "https://example.com/docs")

        sample_html = "<html><head><title>Nina Docs</title><script>evil()</script></head><body><p>Hello web!</p></body></html>"
        with patch("nina.legacy.tools.validate_public_url", side_effect=lambda u: u):
            with patch("nina.legacy.tools.urllib.request.build_opener") as mock_opener:
                mock_opener.return_value.open.return_value = _FakeHttpResponse(sample_html)
                fetched = tool_web_fetch("https://example.com/page")
                self.assertEqual(fetched["title"], "Nina Docs")
                self.assertIn("Hello web!", fetched["content"])
                self.assertNotIn("evil()", fetched["content"])

    def test_kernel_ctrl_c_interrupt_rolls_back_unverified_edits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "app.py"
            target.write_text("x = 1\n", encoding="utf-8")
            vault = NinaVault(Path(tmp) / "vault.db")
            cfg = NinaConfig(workdir=tmp)
            kernel = NinaKernel(cfg, vault=vault, workdir=Path(tmp), session_id="ctrlc_test")

            calls = [
                {
                    "model": "mock",
                    "usage": {"total_tokens": 20},
                    "content": "",
                    "raw_message": {"role": "assistant", "content": ""},
                    "tool_calls": [
                        {
                            "id": "c1",
                            "name": "fs_write",
                            "arguments": {"path": "app.py", "content": "x = 999\n"},
                        }
                    ],
                }
            ]

            def fake_chat(*_args: object, **_kwargs: object):
                if calls:
                    return calls.pop(0)
                raise KeyboardInterrupt()

            with patch("nina.legacy.kernel.chat_completion", side_effect=fake_chat):
                with self.assertRaises(KeyboardInterrupt):
                    kernel.run_turn("edit app.py")

            self.assertEqual(target.read_text(encoding="utf-8"), "x = 1\n")

    def test_telegram_allowlist_chunking_commands_and_daemon_owner_fallback(self) -> None:
        from nina.cli import build_telegram_handlers
        from nina.telegram_bridge import TelegramBotBridge, _chunk_text

        chunks = _chunk_text("line\n" * 1200, limit=4000)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c) <= 4000 for c in chunks))

        tg = TelegramBotBridge("fake-token", allowed_chat_ids="1001, 2002")
        self.assertTrue(tg.is_chat_allowed(1001))
        self.assertTrue(tg.is_chat_allowed("2002"))
        self.assertFalse(tg.is_chat_allowed(9999))

        with tempfile.TemporaryDirectory() as tmp:
            vault = NinaVault(Path(tmp) / "vault.db")
            for w in vault.list_watchers():
                if w["kind"] != "local_checks":
                    vault.toggle_watcher(w["id"])
            cfg = NinaConfig(workdir=tmp, evi_threshold=0.45)
            handle_msg, handle_cb = build_telegram_handlers(cfg, vault)

            help_txt, emoji, _ = handle_msg(555111, 1, "/help")
            self.assertIn("/pulse", help_txt)
            self.assertEqual(emoji, "👍")
            self.assertEqual(vault.get_setting("telegram_owner_chat_id"), "555111")

            status_txt, _, _ = handle_msg(555111, 2, "/status")
            self.assertIn("Provider:", status_txt)

            self.assertEqual(handle_cb("daemon:ack"), "Alert acknowledged.")

            sent_calls: list[tuple[str, dict]] = []

            def fake_tg_call(self_tg, method: str, payload=None, timeout: float = 35.0):
                sent_calls.append((method, payload or {}))
                return {"message_id": 1}

            with (
                patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "fake-tg", "TELEGRAM_CHAT_ID": ""}, clear=False),
                patch("nina.daemon.run_repo_checks", return_value={"ok": False, "stage": "unittest", "stderr": "fail"}),
                patch("nina.telegram_bridge.TelegramBotBridge._call", fake_tg_call),
            ):
                run_pulse_sweep(cfg, vault, force=True, notify_telegram=True)

            self.assertTrue(any(m == "sendMessage" and str(p.get("chat_id")) == "555111" for m, p in sent_calls))
            msg_payload = next(p for m, p in sent_calls if m == "sendMessage")
            self.assertIn("reply_markup", msg_payload)

    def test_pulse_sweep_isolates_failing_watcher(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = NinaVault(Path(tmp) / "vault.db")
            cfg = NinaConfig(workdir=tmp, evi_threshold=0.45)

            def flaky_snap(watcher, _workdir):
                if watcher["kind"] != "local_checks":
                    raise RuntimeError("Watcher network error")
                return ("LOCAL_FAIL:unittest:broken", None, True)

            with patch("nina.daemon._fetch_watcher_snapshot", side_effect=flaky_snap):
                logs = run_pulse_sweep(cfg, vault, force=True, notify_telegram=False)

            self.assertEqual(len(logs), 1)
            self.assertTrue(bool(logs[0]["dispatched"]))

    def test_gateway_envelope_and_bridge_backup_backlog(self) -> None:
        from nina.gateway import ChannelEnvelope, dispatch_envelope

        with tempfile.TemporaryDirectory() as tmp:
            old_home = os.environ.get("NINA_HOME")
            os.environ["NINA_HOME"] = tmp
            try:
                vault = NinaVault()
                cfg = NinaConfig(workdir=tmp, provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b")
                env = ChannelEnvelope(channel="sms", peer_id="+15550001111", text="Hello Nina")
                self.assertEqual(env.resolved_session_id(), "sms:+15550001111")

                fake_reply = {
                    "provider": "nim",
                    "model": cfg.model,
                    "content": "Ready.",
                    "reasoning_content": "",
                    "tool_calls": [],
                    "usage": {"total_tokens": 8},
                    "raw_message": {"role": "assistant", "content": "Ready."},
                }
                with patch("nina.legacy.kernel.chat_completion", return_value=fake_reply):
                    res = dispatch_envelope(env, cfg=cfg, vault=vault)
                self.assertEqual(res.content, "Ready.")
                msgs = vault.get_recent_messages("sms:+15550001111")
                self.assertEqual(msgs[0]["surface"], "sms")

                buf_backlog = io.StringIO()
                with redirect_stdout(buf_backlog):
                    self.assertEqual(bridge_main(["backlog"]), 0)
                backlog_data = json.loads(buf_backlog.getvalue())
                self.assertGreaterEqual(len(backlog_data["backlog"]), 3)

                buf_backup = io.StringIO()
                with redirect_stdout(buf_backup):
                    self.assertEqual(bridge_main(["backup"]), 0)
                backup_data = json.loads(buf_backup.getvalue())
                self.assertTrue(backup_data["ok"])
                self.assertTrue(Path(backup_data["path"]).exists())
            finally:
                if old_home is None:
                    os.environ.pop("NINA_HOME", None)
                else:
                    os.environ["NINA_HOME"] = old_home

    def test_universal_presenter_and_multi_surface_slash_commands(self) -> None:
        from nina.cli import build_telegram_handlers
        from nina.gateway import dispatch_slash_command
        from nina.presenter import format_duration, format_status_footer, format_telegram_turn

        self.assertEqual(format_duration(850), "850ms")
        self.assertEqual(format_duration(3100), "3s")
        self.assertEqual(format_duration(112_000), "1m52s")

        turn_dict = {
            "content": "Checked 2 files.",
            "reasoning_content": "Inspecting module symbols first before replying.",
            "model": "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "provider_used": "gemini",
            "fallback_from": "nim",
            "verified": True,
            "tools": [{"name": "fs_read", "duration_ms": 14, "ok": True}],
            "tokens_used": 1240,
            "duration_ms": 3000,
            "voc": {"tier": "LOW"},
        }
        footer = format_status_footer(turn_dict, clock="22:41")
        self.assertIn("◇ nvidia/nemotron-3.5-super-vl-120b-a12b via gemini (failover from nim) in 3s", footer)
        self.assertIn("✓ verified", footer)
        self.assertIn("1 tool", footer)
        self.assertIn("1,240 tok", footer)
        self.assertIn("22:41", footer)

        tg_text = format_telegram_turn(turn_dict)
        self.assertIn("✓ fs_read (14ms)", tg_text)
        self.assertIn("Thought: Inspecting module symbols", tg_text)
        self.assertIn("Checked 2 files.", tg_text)
        self.assertIn("◇ nvidia/nemotron-3.5-super-vl-120b-a12b via gemini", tg_text)

        with tempfile.TemporaryDirectory() as tmp:
            vault = NinaVault(Path(tmp) / "vault.db")
            cfg = NinaConfig(workdir=tmp, provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b")

            for surf in ("cli", "tui", "telegram", "sms"):
                r_vault = dispatch_slash_command("/vault", cfg=cfg, vault=vault, surface=surf, session_id=f"{surf}:1")
                self.assertTrue(r_vault.handled)
                self.assertIn("Facts:", r_vault.text)

                r_backlog = dispatch_slash_command("/backlog", cfg=cfg, vault=vault, surface=surf, session_id=f"{surf}:1")
                self.assertTrue(r_backlog.handled)
                self.assertIn("Research & Integration Backlog", r_backlog.text)

            handle_msg, _ = build_telegram_handlers(cfg, vault)
            tg_backlog, emoji_b, _ = handle_msg(777, 1, "/backlog")
            self.assertIn("Research & Integration Backlog", tg_backlog)
            self.assertEqual(emoji_b, "👍")

            fake_reply = {
                "provider": "nim",
                "model": cfg.model,
                "content": "Done.",
                "reasoning_content": "Quick check.",
                "tool_calls": [],
                "usage": {"total_tokens": 42},
                "raw_message": {"role": "assistant", "content": "Done."},
            }
            with patch("nina.legacy.kernel.chat_completion", return_value=fake_reply):
                tg_reply, emoji_r, _ = handle_msg(777, 2, "say hi")
            self.assertIn("Done.", tg_reply)
            self.assertIn("◇ nvidia/nemotron-3.5-lightning-30b-a3b via nvidia", tg_reply)
            self.assertIn("42 tok", tg_reply)
            self.assertEqual(emoji_r, "👍")

    def test_bridge_turn_stream_emits_ndjson_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_home = os.environ.get("NINA_HOME")
            os.environ["NINA_HOME"] = tmp
            try:
                (Path(tmp) / "hello.txt").write_text("hi\n", encoding="utf-8")
                step = 0

                def fake_chat(_cfg, _msgs, **_kwargs):
                    nonlocal step
                    step += 1
                    if step == 1:
                        return {
                            "provider": "nim",
                            "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
                            "content": "",
                            "reasoning_content": "",
                            "tool_calls": [
                                {
                                    "id": "c1",
                                    "type": "function",
                                    "name": "fs_glob",
                                    "arguments": {"pattern": "*.txt"},
                                }
                            ],
                            "usage": {"total_tokens": 10},
                            "raw_message": {"role": "assistant", "content": None, "tool_calls": []},
                        }
                    return {
                        "provider": "nim",
                        "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
                        "content": "Found hello.txt.",
                        "reasoning_content": "",
                        "tool_calls": [],
                        "usage": {"total_tokens": 15},
                        "raw_message": {"role": "assistant", "content": "Found hello.txt."},
                    }

                buf = io.StringIO()
                with (
                    patch.dict(os.environ, {"NINA_WORKDIR": tmp}, clear=False),
                    patch("nina.legacy.kernel.chat_completion", side_effect=fake_chat),
                    redirect_stdout(buf),
                ):
                    rc = bridge_main(["turn", "--prompt", "find txt", "--stream"])

                self.assertEqual(rc, 0)
                events = [json.loads(line) for line in buf.getvalue().splitlines() if line.strip()]
                types = [ev["type"] for ev in events]
                self.assertIn("status", types)
                self.assertIn("tool", types)
                self.assertEqual(types[-1], "result")
                self.assertEqual(events[-1]["data"]["content"], "Found hello.txt.")
            finally:
                if old_home is None:
                    os.environ.pop("NINA_HOME", None)
                else:
                    os.environ["NINA_HOME"] = old_home


if __name__ == "__main__":
    unittest.main()
