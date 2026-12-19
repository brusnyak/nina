import os
import tempfile
import unittest
from unittest.mock import patch

from nina.config import NinaConfig, load_config
from nina.gateway import dispatch_slash_command
from nina.theme import THEMES, cycle_theme, get_theme, normalize_theme_name
from nina.vault import NinaVault


class TestThemeSystem(unittest.TestCase):
    def test_theme_retrieval_and_normalization(self):
        night = get_theme("night")
        self.assertEqual(night.name, "night")
        self.assertTrue(night.is_dark)
        self.assertEqual(night.accent, "#1FB684")

        day = get_theme("light")
        self.assertEqual(day.name, "day")
        self.assertFalse(day.is_dark)
        self.assertEqual(day.accent, "#059669")

        warm = get_theme("warm")
        self.assertEqual(warm.name, "warm")
        self.assertTrue(warm.is_dark)

        # Unknown falls back to night
        fallback = get_theme("unknown_theme")
        self.assertEqual(fallback.name, "night")

    def test_cycle_theme(self):
        self.assertEqual(cycle_theme("night"), "day")
        self.assertEqual(cycle_theme("day"), "warm")
        self.assertEqual(cycle_theme("warm"), "night")

    def test_theme_slash_command_dispatch(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"NINA_HOME": home}))
        cfg = NinaConfig(theme="night")
        vault = NinaVault()

        # Cycle theme via bare /theme
        res = dispatch_slash_command("/theme", cfg=cfg, vault=vault, surface="terminal")
        self.assertTrue(res.handled)
        self.assertTrue(res.ok)
        self.assertEqual(res.title, "theme")
        self.assertEqual(res.data.get("theme"), "day")

        # Explicit /theme night
        res2 = dispatch_slash_command("/theme night", cfg=cfg, vault=vault, surface="terminal")
        self.assertTrue(res2.handled)
        self.assertTrue(res2.ok)
        self.assertEqual(res2.data.get("theme"), "night")

        # Explicit /theme warm
        res3 = dispatch_slash_command("/theme warm", cfg=cfg, vault=vault, surface="terminal")
        self.assertTrue(res3.handled)
        self.assertTrue(res3.ok)
        self.assertEqual(res3.data.get("theme"), "warm")
        self.assertEqual(load_config().theme, "warm")

    def test_ansi_tokens_non_empty(self):
        night = get_theme("night")
        self.assertTrue(night.ansi_accent.startswith("\033["))
        self.assertTrue(night.ansi_ok.startswith("\033["))
        self.assertTrue(night.ansi_error.startswith("\033["))
        self.assertEqual(night.ansi_reset, "\033[0m")


if __name__ == "__main__":
    unittest.main()
