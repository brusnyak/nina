from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina.vault import NinaVault, sanitize_fts_query


class TestVault(unittest.TestCase):
    def test_temporal_supersession_and_fts_sanitization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = NinaVault(Path(tmp) / "vault.db")
            first = vault.upsert_fact("nina", "default_provider", "gemini")
            second = vault.upsert_fact("nina", "default_provider", "nim")
            self.assertEqual(second["supersedes_id"], first["id"])

            # Tricky query characters must not crash FTS5 MATCH
            expr = sanitize_fts_query("nina/default-provider? AND OR NOT *")
            self.assertIn('"nina"', expr)
            active = vault.query_active("nina/default-provider? AND OR NOT *")
            objects = [f["object"] for f in active]
            self.assertIn("nim", objects)
            self.assertNotIn("gemini", objects)

            # History query includes superseded fact
            hist = vault.query_active("default_provider", include_history=True)
            self.assertEqual(len([h for h in hist if h["predicate"] == "default_provider"]), 2)

            # Delete must keep FTS5 triggers healthy
            self.assertTrue(vault.delete_fact(int(second["id"])))
            after_del = vault.query_active("default_provider")
            self.assertFalse(any(f["id"] == second["id"] for f in after_del))

    def test_proposals_and_session_messages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = NinaVault(Path(tmp) / "vault.db")
            prop = vault.add_proposal(
                target_type="rule",
                title="Prefer Surgical Patches",
                rationale="Minimize diff noise",
                expected_delta="-1 turn",
                proposed_value="Always use fs_patch for existing files.",
            )
            self.assertIsNotNone(prop)
            res = vault.resolve_proposal(prop["id"], "approved")
            self.assertTrue(res["applied"])
            titles = [r["title"] for r in vault.get_active_rules("cli")]
            self.assertIn("Prefer Surgical Patches", titles)

            vault.add_message(session_id="s1", role="user", surface="cli", content="hi")
            vault.add_message(session_id="s1", role="assistant", surface="cli", content="hello")
            msgs = vault.get_recent_messages("s1")
            self.assertEqual([m["content"] for m in msgs], ["hi", "hello"])
            vault.clear_session("s1")
            self.assertEqual(vault.get_recent_messages("s1"), [])


if __name__ == "__main__":
    unittest.main()
