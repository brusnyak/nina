from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina.config import (
    NinaConfig,
    get_api_key_for_provider,
    load_config,
    save_config,
    save_env_key,
)
from nina.legacy.providers import is_chat_model, resolve_model


class TestConfigAndProviders(unittest.TestCase):
    def test_config_roundtrip_and_env_alias(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nina_home = Path(tmp) / ".nina"
            with patch.dict(os.environ, {"NINA_HOME": str(nina_home)}, clear=True):
                save_env_key("NIM_API_KEY", "nvapi-test-token-123456")
                key = get_api_key_for_provider("nim")
                self.assertEqual(key, "nvapi-test-token-123456")

                cfg = NinaConfig(provider="nim", model="", workdir=tmp, evi_threshold=0.55)
                save_config(cfg)
                loaded = load_config()
                self.assertEqual(loaded.provider, "nim")
                self.assertEqual(loaded.model, "")
                self.assertEqual(loaded.workdir, tmp)
                self.assertAlmostEqual(loaded.evi_threshold, 0.55)

    def test_placeholder_key_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch("nina.config.Path.cwd", return_value=Path(tmp)),
                patch.dict(
                    os.environ,
                    {"NINA_HOME": tmp, "NVIDIA_API_KEY": "MY_NVIDIA_API_KEY"},
                    clear=True,
                ),
            ):
                self.assertIsNone(get_api_key_for_provider("nim"))

    def test_chat_model_filtering(self) -> None:
        self.assertFalse(is_chat_model("nvidia/llama-3.1-nemotron-safety-guard-8b-v3"))
        self.assertFalse(is_chat_model("nvidia/nemotron-3.5-embed-1b"))
        self.assertFalse(is_chat_model("bigcode/starcoder2-15b"))
        self.assertFalse(is_chat_model("fastino/gliner2-pii"))
        self.assertFalse(is_chat_model("nvidia/ai-synthetic-video-detector"))
        self.assertTrue(is_chat_model("nvidia/nemotron-3.5-lightning-30b-a3b"))
        self.assertTrue(is_chat_model("nvidia/nemotron-3.5-super-vl-120b-a12b"))
        self.assertTrue(is_chat_model("nvidia/nemotron-3-ultra-550b-a55b"))

    def test_resolve_model_prefers_tier_default(self) -> None:
        cfg = NinaConfig(provider="nim", model="")
        with patch(
            "nina.legacy.providers.discover_models",
            return_value=[
                "google/gemma-3-12b-it",
                "nvidia/nemotron-3.5-lightning-30b-a3b",
                "nvidia/nemotron-3.5-super-vl-120b-a12b",
            ],
        ):
            self.assertEqual(
                resolve_model(cfg, thinking_level="low"),
                "nvidia/nemotron-3.5-lightning-30b-a3b",
            )
            self.assertEqual(
                resolve_model(cfg, thinking_level="high"),
                "nvidia/nemotron-3.5-super-vl-120b-a12b",
            )

    def test_nested_external_app_config_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nina_home = Path(tmp) / ".nina"
            with patch.dict(os.environ, {"NINA_HOME": str(nina_home)}, clear=True):
                cfg = NinaConfig(
                    provider="nim",
                    workdir=tmp,
                    extra={
                        "mcp_servers": {
                            "vision_mac": {
                                "command": "python3",
                                "args": ["-m", "vision_mcp"],
                                "description": "Local Mac vision MCP server",
                            }
                        },
                        "external_apps": {
                            "vision_http": {
                                "transport": "http",
                                "url": "http://127.0.0.1:9123",
                                "description": "Local vision HTTP API",
                            }
                        },
                    },
                )
                save_config(cfg)
                loaded = load_config()
                self.assertIn("mcp_servers", loaded.extra)
                self.assertEqual(loaded.extra["mcp_servers"]["vision_mac"]["command"], "python3")
                self.assertEqual(loaded.extra["mcp_servers"]["vision_mac"]["args"], ["-m", "vision_mcp"])
                self.assertEqual(loaded.extra["external_apps"]["vision_http"]["url"], "http://127.0.0.1:9123")

    def test_http_retries_and_error_guards(self) -> None:
        import io
        import json
        import urllib.error
        from nina.legacy.providers import _http_json, chat_completion

        class _OkResp:
            def __init__(self, body: str) -> None:
                self._body = body.encode("utf-8")

            def read(self) -> bytes:
                return self._body

            def __enter__(self) -> "_OkResp":
                return self

            def __exit__(self, *_a: object) -> None:
                return None

        err_429 = urllib.error.HTTPError(
            "https://example.com/v1/models", 429, "Too Many Requests", {"Retry-After": "0.1"}, io.BytesIO(b"rate limit")
        )
        attempts = [err_429, _OkResp(json.dumps({"ok": True}))]

        def fake_open(_req, timeout=30.0):
            nxt = attempts.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt

        with patch("nina.legacy.providers.urllib.request.urlopen", side_effect=fake_open), patch("nina.legacy.providers.time.sleep"):
            out = _http_json("https://example.com/v1/models", max_retries=2)
            self.assertEqual(out, {"ok": True})

        cfg = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b")
        with (
            patch("nina.legacy.providers.get_api_key_for_provider", return_value="nvapi-test-key"),
            patch("nina.legacy.providers._http_json", return_value={"choices": []}),
        ):
            with self.assertRaises(RuntimeError):
                chat_completion(cfg, [{"role": "user", "content": "hi"}], allow_failover=False)

    def tearDown(self) -> None:
        from nina.legacy.providers import clear_provider_cooldowns

        clear_provider_cooldowns()

    def test_provider_failover_and_cooldown_circuit_breaker(self) -> None:
        from nina.legacy.providers import (
            chat_completion,
            clear_provider_cooldowns,
            is_provider_in_cooldown,
        )

        clear_provider_cooldowns()
        cfg = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b")
        called_providers: list[str] = []

        def fake_key(prov: str) -> str | None:
            if prov in {"nim", "gemini"}:
                return f"key-{prov}"
            return None

        def fake_single(cand_cfg, _msgs, **_kwargs):
            called_providers.append(cand_cfg.provider)
            if cand_cfg.provider == "nim":
                raise RuntimeError("HTTP 429 rate limit")
            return {
                "provider": cand_cfg.provider,
                "model": "gemini-2.5-flash",
                "content": "Recovered via Gemini.",
                "reasoning_content": "",
                "tool_calls": [],
                "usage": {"total_tokens": 12},
                "raw_message": {"role": "assistant", "content": "Recovered via Gemini."},
            }

        with (
            patch("nina.legacy.providers.get_api_key_for_provider", side_effect=fake_key),
            patch("nina.legacy.providers._chat_completion_single", side_effect=fake_single),
        ):
            res1 = chat_completion(cfg, [{"role": "user", "content": "ping"}], cooldown_seconds=30.0)
            self.assertEqual(res1["provider"], "gemini")
            self.assertEqual(res1.get("fallback_from"), "nim")
            self.assertTrue(is_provider_in_cooldown("nim"))
            self.assertEqual(called_providers, ["nim", "gemini"])

            called_providers.clear()
            res2 = chat_completion(cfg, [{"role": "user", "content": "ping2"}], cooldown_seconds=30.0)
            self.assertEqual(res2["provider"], "gemini")
            # NIM must be skipped while in cooldown
            self.assertEqual(called_providers, ["gemini"])


if __name__ == "__main__":
    unittest.main()
