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

    def test_skill_sync_settings_and_jarvis_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = NinaVault(Path(tmp) / "vault.db")
            rules = vault.get_active_rules("cli")
            rule_ids = {r["id"] for r in rules}
            for expected in {
                "rule_jarvis_tone",
                "rule_do_the_work",
                "rule_verify_before_done",
                "rule_admit_uncertainty",
                "rule_no_main_push",
                "rule_no_escape",
                "rule_mentor_stance",
                "rule_self_edit_safety",
            }:
                self.assertIn(expected, rule_ids)

            skills_dir = Path(__file__).resolve().parents[1] / "nina" / "skills"
            added_first = vault.sync_skills_from_dir(skills_dir)
            self.assertGreaterEqual(added_first, 2)
            added_second = vault.sync_skills_from_dir(skills_dir)
            self.assertEqual(added_second, 0)
            sec = vault.get_skill_by_name("security_audit")
            self.assertIsNotNone(sec)

            self.assertIsNone(vault.get_setting("telegram_owner_chat_id"))
            vault.set_setting("telegram_owner_chat_id", "123456789")
            self.assertEqual(vault.get_setting("telegram_owner_chat_id"), "123456789")

    def test_vault_protocol_backlog_and_snapshot_roundtrip(self) -> None:
        from nina.vault import VaultStore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            v1 = NinaVault(root / "v1.db")
            self.assertIsInstance(v1, VaultStore)

            backlog = v1.list_backlog()
            ids = {item["id"] for item in backlog}
            self.assertIn("ticket_runway_litellm_proxy", ids)
            self.assertIn("ticket_hybrid_vector_kb", ids)

            v1.upsert_fact("lingonberry", "accent", "#A81C30")
            v1.add_message(session_id="snap_s1", role="user", surface="terminal", content="snapshot test")
            snap_path = root / "backup.json"
            snap = v1.export_snapshot(snap_path)
            self.assertTrue(snap_path.exists())
            self.assertGreaterEqual(snap["counts"]["facts"], 2)

            v2 = NinaVault(root / "v2.db")
            restored = v2.import_snapshot(snap_path)
            self.assertGreaterEqual(restored["messages"], 1)
            msgs = v2.get_recent_messages("snap_s1")
            self.assertEqual([m["content"] for m in msgs], ["snapshot test"])


if __name__ == "__main__":
    unittest.main()
