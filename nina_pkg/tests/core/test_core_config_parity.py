from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.config import PROVIDER_DEFAULTS, core_home, core_runtime_settings
from nina.core.__main__ import main
from nina.core.llm import Reply, llm_from_env


class FakeLLM:
    def chat(self, messages, tools, on_text=None):
        if on_text:
            on_text("pong")
        return Reply(text="pong", raw={"role": "assistant", "content": "pong"}, usage={"total_tokens": 3})


class TestCoreConfigParity(unittest.TestCase):
    def test_home_defaults_to_nina_home_env(self) -> None:
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"NINA_HOME": home}):
            self.assertEqual(core_home(None), Path(home))
            self.assertEqual(core_home("/tmp/explicit"), Path("/tmp/explicit"))

    def test_config_yaml_sets_provider_model_and_base_url(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            (root / "config.yaml").write_text(
                'model:\n  provider: "openrouter"\n  default: "openai/gpt-test"\n  base_url: ""\n',
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"NINA_BASE_URL": "", "NINA_MODEL": ""}), \
                 patch.dict(os.environ, {}, clear=False):
                for k in ("NIM_1", "NVIDIA_API_KEY", "OPENROUTER_API_KEY"):
                    os.environ.pop(k, None)
                rt = core_runtime_settings(root)
        self.assertEqual(rt["provider"], "openrouter")
        self.assertEqual(rt["model"], "openai/gpt-test")
        self.assertEqual(rt["base_url"], PROVIDER_DEFAULTS["openrouter"]["base_url"])
        self.assertEqual(rt["key_env"], "OPENROUTER_API_KEY")

    def test_home_env_file_is_loaded_and_provider_keys_do_not_mix(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            (root / ".env").write_text('OPENROUTER_API_KEY="sk-test"\n', encoding="utf-8")
            (root / "config.yaml").write_text('model:\n  provider: "openrouter"\n  default: "m"\n', encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                rt = core_runtime_settings(root)
                llm = llm_from_env("m", key_env=rt["key_env"], base_url=rt["base_url"], alt_envs=rt["alt_envs"])
        self.assertEqual(llm._pool.keys, ["sk-test"])
        self.assertEqual(llm.base_url, PROVIDER_DEFAULTS["openrouter"]["base_url"])

    def test_gemini_keys_pool_alt_env_only(self) -> None:
        with patch.dict(os.environ, {"GEMINI_API_KEY": "g1", "GOOGLE_API_KEY": "g2", "NIM_1": "n1"}, clear=True):
            llm = llm_from_env("m", key_env="GEMINI_API_KEY", base_url="http://x/v1", alt_envs=("GOOGLE_API_KEY",))
        self.assertEqual(llm._pool.keys, ["g1", "g2"])

    def test_core_main_uses_home_config_model_and_provider(self) -> None:
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as workdir:
            root = Path(home)
            (root / "config.yaml").write_text(
                'model:\n  provider: "openrouter"\n  default: "configured-model"\n  base_url: ""\n',
                encoding="utf-8",
            )
            seen: dict[str, object] = {}

            def fake_llm(model=None, key_env="NVIDIA_API_KEY", base_url=None, alt_envs=()):
                seen.update(model=model, key_env=key_env, base_url=base_url, alt_envs=alt_envs)
                return FakeLLM()

            buf = io.StringIO()
            with patch.dict(os.environ, {"NINA_MODEL": "", "NINA_BASE_URL": ""}), \
                 patch("nina.core.__main__.llm_from_env", side_effect=fake_llm), redirect_stdout(buf):
                rc = main(["-p", "ping", "--workdir", workdir, "--home", home])
        self.assertEqual(rc, 0)
        self.assertIn("pong", buf.getvalue())
        self.assertEqual(seen["model"], "configured-model")
        self.assertEqual(seen["key_env"], "OPENROUTER_API_KEY")
        self.assertEqual(seen["base_url"], PROVIDER_DEFAULTS["openrouter"]["base_url"])


if __name__ == "__main__":
    unittest.main()
