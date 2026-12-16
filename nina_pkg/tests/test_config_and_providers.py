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
from nina.providers import is_chat_model, resolve_model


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
            "nina.providers.discover_models",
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


if __name__ == "__main__":
    unittest.main()
