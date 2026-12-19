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

from nina.agent.runner import HeadlessTurnResult
from nina.bridge import main as bridge_main
from nina.config import NinaConfig
from nina.core.tools_core import fs_write, run_command
from nina.core.types import ToolCtx
from nina.daemon import _fetch_watcher_snapshot
from nina.digest import parse_daily_digest, run_digest_ticket
from nina.gateway import dispatch_slash_command, normalize_webhook_envelope
from nina.providers import (
    _PROVIDER_COOLDOWNS,
    _should_failover,
    clear_provider_cooldowns,
    embed_text,
    get_provider_cooldowns,
    mark_provider_cooldown,
)
from nina.vault import NinaVault


class TestRunwayAndDigest(unittest.TestCase):
    def test_persisted_provider_cooldowns_survive_new_process_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"NINA_HOME": tmp}, clear=False):
                clear_provider_cooldowns()
                mark_provider_cooldown("anthropic", "HTTP 529 overloaded", seconds=45.0)

                _PROVIDER_COOLDOWNS.clear()

                persisted = get_provider_cooldowns()
                self.assertIn("anthropic", persisted)
                self.assertGreater(persisted["anthropic"]["remaining_s"], 10.0)
                self.assertIn("529", persisted["anthropic"]["reason"])

                clear_provider_cooldowns("anthropic")
                self.assertNotIn("anthropic", get_provider_cooldowns())

        self.assertTrue(_should_failover("Claude Code usage limit reached"))
        self.assertTrue(_should_failover("HTTP 529 overloaded"))
        self.assertTrue(_should_failover("credit balance is too low"))

    def test_fs_write_truncation_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = ToolCtx(workdir=root, loaded=set(), emit=lambda _e: None)
            target = root / "long_module.py"
            original = "\n".join(f"line_{i} = {i}" for i in range(80)) + "\n"
            target.write_text(original, encoding="utf-8")

            blocked = fs_write(ctx, {"path": "long_module.py", "content": "line_0 = 0\n"})
            self.assertFalse(blocked["ok"])
            self.assertIn("shrink it", blocked["error"])
            self.assertEqual(target.read_text(encoding="utf-8"), original)

    def test_run_command_executes_allowlisted_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = ToolCtx(workdir=root, loaded=set(), emit=lambda _e: None)
            res = run_command(ctx, {"cmd": "python3 -m unittest --help"})
            self.assertEqual(res["returncode"], 0)
            self.assertTrue(res["ok"])
            self.assertIn("usage:", res["output"].lower())

    def test_kb_ingest_and_hybrid_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = NinaVault(Path(tmp) / "vault.db")
            doc_text = (
                "LiteLLM router handles multi-provider failover across Anthropic, Gemini, and NVIDIA NIM.\n"
                "Postgres pgvector and LanceDB serve as future scale targets beyond local SQLite WAL."
            )
            res = vault.ingest_document(
                source="digest:test",
                title="Routing Architecture",
                text=doc_text,
                embed_fn=lambda chunk: [1.0, 0.0] if "litellm" in chunk.lower() else [0.0, 1.0],
            )
            self.assertGreaterEqual(res["chunks_added"], 1)

            bm25_hits = vault.search_kb("LiteLLM failover", limit=4)
            self.assertTrue(bm25_hits)
            self.assertEqual(bm25_hits[0]["match_mode"], "fts5_bm25")

            hybrid_hits = vault.search_kb("LiteLLM", limit=4, query_embedding=[1.0, 0.0])
            self.assertTrue(hybrid_hits)
            self.assertEqual(hybrid_hits[0]["match_mode"], "hybrid_rrf")

    def test_daily_digest_parse_dedup_and_run_ticket(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nina_home = Path(tmp) / ".nina"
            with patch.dict(os.environ, {"NINA_HOME": str(nina_home)}, clear=False):
                vault = NinaVault(nina_home / "vault.db")
                raw = (
                    "- Need to configure LiteLLM failover so Claude usage limits auto-switch.\n"
                    "- Must add Viber and WhatsApp webhook normalization to channel gateway.\n"
                )
                parsed = parse_daily_digest(raw, vault, title="Evening Notes", use_llm=False)
                self.assertEqual(parsed["mode"], "deterministic")
                self.assertGreaterEqual(len(parsed["tickets"]), 2)
                self.assertGreaterEqual(parsed["kb"]["chunks_added"], 1)

                parsed2 = parse_daily_digest(raw, vault, title="Evening Notes Repeat", use_llm=False)
                first_ids = {t["id"] for t in parsed["tickets"]}
                second_ids = {t["id"] for t in parsed2["tickets"]}
                self.assertEqual(first_ids, second_ids)

                target_id = parsed["tickets"][0]["id"]
                mock_turn = HeadlessTurnResult(
                    content="Verified LiteLLM routing configuration.",
                    reasoning_content="",
                    model="gemini-2.5-flash",
                    provider_used="gemini",
                    tier="weak",
                    stop="final",
                    verified=True,
                    verification_note="tests passed",
                    tools=[],
                    tokens_used=140,
                    duration_ms=250,
                )
                cfg = NinaConfig(provider="gemini", workdir=tmp)
                with patch("nina.digest.run_headless_turn", return_value=mock_turn):
                    run_out = run_digest_ticket(cfg, vault, ticket_id=target_id, workdir=Path(tmp))

                self.assertTrue(run_out["ok"])
                self.assertEqual(run_out["ticket"]["status"], "done")
                self.assertIn("tests passed", run_out["ticket"]["verification_evidence"])
                self.assertTrue(vault.list_checkpoints(limit=5))

    def test_webhook_normalization_slash_commands_and_snapshot_restore(self) -> None:
        viber_env = normalize_webhook_envelope(
            "viber",
            {"sender": {"id": "viber_user_7"}, "message": {"text": "/status"}},
        )
        self.assertEqual(viber_env.channel, "viber")
        self.assertEqual(viber_env.resolved_session_id(), "viber:viber_user_7")
        self.assertEqual(viber_env.text, "/status")

        wa_env = normalize_webhook_envelope(
            "whatsapp",
            {"From": "whatsapp:+15550102", "Body": "Check digest"},
        )
        self.assertEqual(wa_env.channel, "whatsapp")
        self.assertEqual(wa_env.resolved_session_id(), "whatsapp:whatsapp:+15550102")
        self.assertEqual(wa_env.text, "Check digest")

        with tempfile.TemporaryDirectory() as tmp:
            nina_home = Path(tmp) / ".nina"
            with patch.dict(os.environ, {"NINA_HOME": str(nina_home)}, clear=False):
                vault = NinaVault(nina_home / "vault.db")
                cfg = NinaConfig(provider="nim", workdir=tmp)

                res_digest = dispatch_slash_command(
                    "/digest - Build SQLite FTS5 knowledge retrieval tests.",
                    cfg=cfg,
                    vault=vault,
                )
                self.assertTrue(res_digest.handled and res_digest.ok)

                res_kb = dispatch_slash_command("/kb FTS5 knowledge", cfg=cfg, vault=vault)
                self.assertTrue(res_kb.handled and res_kb.ok)
                self.assertTrue(res_kb.data.get("chunks"))

                res_runway = dispatch_slash_command("/runway", cfg=cfg, vault=vault)
                self.assertTrue(res_runway.handled and res_runway.ok)
                self.assertIn("Runway Queue", res_runway.text)

                snap = vault.export_snapshot()
                snap_path = Path(snap["path"])
                self.assertTrue(snap_path.exists())

                res_restore = dispatch_slash_command(f"/restore {snap_path}", cfg=cfg, vault=vault)
                self.assertTrue(res_restore.handled and res_restore.ok)

                watcher_snap = _fetch_watcher_snapshot({"kind": "daily_checkin", "target": "vault:digests"}, Path(tmp))
                self.assertIsNotNone(watcher_snap)
                self.assertIn("Open Runway items", watcher_snap[0])

    def test_bridge_digest_kb_goals_and_cooldown_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nina_home = Path(tmp) / ".nina"
            with patch.dict(os.environ, {"NINA_HOME": str(nina_home)}, clear=False):
                rc1 = bridge_main(["digest-parse", "--text", "- Need to test bridge kb search.", "--no-llm"])
                self.assertEqual(rc1, 0)
                rc2 = bridge_main(["kb-search", "--query", "bridge"])
                self.assertEqual(rc2, 0)
                rc3 = bridge_main(["clear-cooldowns"])
                self.assertEqual(rc3, 0)

                buf_goals = io.StringIO()
                with redirect_stdout(buf_goals):
                    rc4 = bridge_main(["goal-add", "--title", "Verify tests", "--acceptance", "cmd: python3 --version", "--provenance", "owner"])
                self.assertEqual(rc4, 0)
                goals_payload = json.loads(buf_goals.getvalue())
                self.assertTrue(goals_payload["ok"])
                self.assertEqual(len(goals_payload["goals"]), 1)

                buf_cat = io.StringIO()
                with redirect_stdout(buf_cat):
                    rc5 = bridge_main(["models-catalog"])
                self.assertEqual(rc5, 0)
                self.assertIsInstance(json.loads(buf_cat.getvalue()), dict)

                vault = NinaVault(nina_home / "vault.db")
                snap = vault.export_snapshot()
                data = json.loads(Path(snap["path"]).read_text(encoding="utf-8"))
                self.assertEqual(data["schema_version"], 2)
                self.assertIn("digests", data["tables"])
                self.assertIn("kb_chunks", data["tables"])

    def test_perform_self_update_git_checkout_and_cli_version(self) -> None:
        import shutil
        import subprocess
        from nina import __version__
        from nina.cli import cmd_update, main as cli_main
        from nina.updater import perform_self_update

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--version"])
        self.assertEqual(rc, 0)
        self.assertIn(__version__, buf.getvalue())

        if not shutil.which("git"):
            return

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bare = root / "remote.git"
            seed = root / "seed"
            local = root / "local"
            subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
            subprocess.run(["git", "clone", str(bare), str(seed)], check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@nina.local"], cwd=str(seed), check=True)
            subprocess.run(["git", "config", "user.name", "Nina Test"], cwd=str(seed), check=True)

            pkg_dir = seed / "nina_pkg" / "nina"
            pkg_dir.mkdir(parents=True)
            (pkg_dir.parent / "pyproject.toml").write_text("[project]\nname = 'nina-agent'\n", encoding="utf-8")
            (pkg_dir / "__init__.py").write_text('__version__ = "0.4.0"\n', encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=str(seed), check=True)
            subprocess.run(["git", "commit", "-m", "initial"], cwd=str(seed), check=True, capture_output=True)
            subprocess.run(["git", "push", "origin", "HEAD"], cwd=str(seed), check=True, capture_output=True)

            subprocess.run(["git", "clone", str(bare), str(local)], check=True, capture_output=True)

            (pkg_dir / "marker.py").write_text("UPDATED_MARKER = True\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=str(seed), check=True)
            subprocess.run(["git", "commit", "-m", "update"], cwd=str(seed), check=True, capture_output=True)
            subprocess.run(["git", "push", "origin", "HEAD"], cwd=str(seed), check=True, capture_output=True)

            cfg = NinaConfig(workdir=str(local))
            with (
                patch("nina.updater.get_repo_root", return_value=None),
                patch("nina.updater._install_origin", return_value={"url": (local / "nina_pkg").as_uri(), "dir_info": {}}),
                patch("nina.updater._discover_local_repo") as discover,
                patch("nina.updater._is_editable_match", return_value=True),
                patch("nina.updater._read_installed_version", return_value="0.4.0"),
                patch.dict(os.environ, {"NINA_HOME": str(root / "nina-home"), "NINA_INSTALL_CHANNEL": ""}),
            ):
                res = perform_self_update(cfg)
            discover.assert_not_called()
            self.assertTrue(res["ok"])
            self.assertEqual(res["mode"], "git_checkout")
            self.assertTrue((local / "nina_pkg" / "nina" / "marker.py").is_file())
            self.assertTrue((root / "nina-home" / "install_meta.json").is_file())

        with patch("nina.cli._read_installed_version", return_value=__version__), patch(
            "nina.cli.perform_self_update",
            return_value={
                "ok": True,
                "mode": "git_checkout",
                "before_version": "0.3.2",
                "after_version": __version__,
                "output": "Fast-forward",
            },
        ):
            self.assertEqual(cmd_update(), 0)

    def test_pipx_main_channel_uses_main_spec_without_discovering_cwd(self) -> None:
        import subprocess
        from nina.updater import perform_self_update

        with (
            patch.dict(os.environ, {"NINA_INSTALL_CHANNEL": "main"}),
            patch("nina.updater._install_origin", return_value={}),
            patch("nina.updater.get_repo_root", return_value=None),
            patch("nina.updater.sys.executable", "/tmp/pipx/venvs/nina-agent/bin/python"),
            patch("nina.updater.shutil.which", return_value="/usr/bin/pipx"),
            patch("nina.updater._discover_local_repo", return_value=None) as discover,
            patch("nina.updater._load_install_meta", return_value={}),
            patch("nina.updater._save_install_meta"),
            patch("nina.updater._read_installed_version", return_value="0.4.1"),
            patch("nina.updater.get_version_info", return_value={"display": "0.4.1"}),
            patch("nina.updater.subprocess.run", return_value=subprocess.CompletedProcess([], 0)) as run,
        ):
            perform_self_update(NinaConfig())

        discover.assert_not_called()
        command = run.call_args.args[0]
        self.assertEqual(command[:3], ["/usr/bin/pipx", "install", "--force"])
        self.assertTrue(command[-1].startswith("nina-agent[tui] @ git+"))
        self.assertIn("@main", command[-1])

    def test_embed_text_and_kb_search_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"NINA_HOME": tmp, "GEMINI_API_KEY": "test-gem-key"}, clear=False):
                cfg = NinaConfig(provider="gemini", workdir=tmp)
                with patch(
                    "nina.providers._http_json",
                    return_value={"data": [{"embedding": [0.25, 0.75, 0.5]}]},
                ):
                    vec = embed_text(cfg, "hybrid pgvector retrieval", input_type="query")
                    self.assertEqual(vec, [0.25, 0.75, 0.5])

                with patch("nina.providers._http_json", side_effect=RuntimeError("offline")):
                    self.assertIsNone(embed_text(cfg, "offline test"))

                vault = NinaVault(Path(tmp) / "vault.db")
                vault.ingest_document(
                    source="digest:arch",
                    title="Postgres Runway Note",
                    text="Postgres pgvector handles long-term multi-surface vector recall.",
                )
                hits = vault.search_kb("Postgres pgvector recall", limit=3)
                self.assertTrue(hits)
                self.assertEqual(hits[0]["title"], "Postgres Runway Note")

    def test_run_digest_all_executes_queued_tickets(self) -> None:
        from nina.digest import run_digest_all

        with tempfile.TemporaryDirectory() as tmp:
            nina_home = Path(tmp) / ".nina"
            clean_env = dict(os.environ)
            clean_env["NINA_HOME"] = str(nina_home)
            with patch.dict(os.environ, clean_env, clear=True):
                vault = NinaVault(nina_home / "vault.db")
                parse_daily_digest(
                    "- Configure LiteLLM cooldown persistence.\n- Build multi-surface Viber gateway tests.\n",
                    vault,
                    title="Batch Test",
                    use_llm=False,
                )
                mock_turn = HeadlessTurnResult(
                    content="Verified batch ticket.",
                    reasoning_content="",
                    model="gemini-2.5-flash",
                    provider_used="gemini",
                    tier="weak",
                    stop="final",
                    verified=True,
                    verification_note="tests passed",
                    tools=[],
                    tokens_used=120,
                    duration_ms=150,
                )
                cfg = NinaConfig(provider="gemini", workdir=tmp)
                with patch("nina.digest.run_headless_turn", return_value=mock_turn):
                    batch = run_digest_all(cfg, vault, max_tickets=5, workdir=Path(tmp))
                self.assertTrue(batch["ok"])
                self.assertGreaterEqual(batch["completed"], 2)
                self.assertEqual(batch["blocked"], 0)


if __name__ == "__main__":
    unittest.main()
