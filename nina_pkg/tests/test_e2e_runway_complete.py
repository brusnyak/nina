from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina.bridge import main as bridge_main
from nina.channels import channels_status, send_channel_reply, verify_webhook_signature
from nina.cli import main as cli_main
from nina.config import NinaConfig, load_config
from nina.gateway import dispatch_slash_command, normalize_webhook_envelope
from nina.presets import install_preset, list_presets
from nina.service import render_service_manifest, service_status
from nina.storage_backends import (
    detect_kb_backends,
    migrate_vault_to_postgres,
    reindex_kb_embeddings,
)
from nina.legacy.tools import ToolContext, execute_tool
from nina.vault import NinaVault


class TestE2ERunwayComplete(unittest.TestCase):
    def test_webhook_signatures_and_outbound_delivery(self) -> None:
        raw = json.dumps({"sender": {"id": "viber_42"}, "message": {"text": "/status"}})
        viber_token = "viber-secret-tok"
        sig = hmac.new(viber_token.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()

        with patch.dict(os.environ, {"VIBER_AUTH_TOKEN": viber_token}, clear=False):
            ok_res = verify_webhook_signature("viber", {"X-Viber-Content-Signature": sig}, raw)
            self.assertTrue(ok_res["ok"] and ok_res["verified"])

            bad_res = verify_webhook_signature("viber", {"X-Viber-Content-Signature": "deadbeef"}, raw)
            self.assertFalse(bad_res["ok"])

        slack_secret = "slack-sign-secret"
        ts = str(int(time.time()))
        slack_body = json.dumps({"type": "url_verification", "challenge": "nina_challenge_123"})
        slack_sig = "v0=" + hmac.new(
            slack_secret.encode("utf-8"), f"v0:{ts}:{slack_body}".encode("utf-8"), hashlib.sha256
        ).hexdigest()
        with patch.dict(os.environ, {"SLACK_SIGNING_SECRET": slack_secret}, clear=False):
            self.assertTrue(
                verify_webhook_signature(
                    "slack",
                    {"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": slack_sig},
                    slack_body,
                )["verified"]
            )
            self.assertFalse(
                verify_webhook_signature(
                    "slack",
                    {"X-Slack-Request-Timestamp": "100", "X-Slack-Signature": slack_sig},
                    slack_body,
                )["ok"]
            )

        twilio_tok = "twilio-auth-123"
        req_url = "https://example.com/api/webhook/whatsapp"
        params = {"Body": "/help", "From": "whatsapp:+15550199"}
        data_str = req_url + "".join(f"{k}{params[k]}" for k in sorted(params))
        tw_sig = base64.b64encode(
            hmac.new(twilio_tok.encode("utf-8"), data_str.encode("utf-8"), hashlib.sha1).digest()
        ).decode("ascii")
        with patch.dict(os.environ, {"TWILIO_AUTH_TOKEN": twilio_tok}, clear=False):
            self.assertTrue(
                verify_webhook_signature(
                    "whatsapp",
                    {"X-Twilio-Signature": tw_sig},
                    json.dumps(params),
                    request_url=req_url,
                    form_params=params,
                )["verified"]
            )

        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "tg-sec"}, clear=False):
            self.assertTrue(
                verify_webhook_signature("telegram", {"X-Telegram-Bot-Api-Secret-Token": "tg-sec"}, "{}")["verified"]
            )
            self.assertFalse(
                verify_webhook_signature("telegram", {"X-Telegram-Bot-Api-Secret-Token": "wrong"}, "{}")["ok"]
            )

        # Bridge webhook E2E with Viber signature + mocked outbound reply
        with tempfile.TemporaryDirectory() as tmp:
            nina_home = Path(tmp) / ".nina"
            mock_resp = MagicMock()
            mock_resp.__enter__.return_value.read.return_value = json.dumps({"status": 0}).encode("utf-8")
            with patch.dict(os.environ, {"NINA_HOME": str(nina_home), "VIBER_AUTH_TOKEN": viber_token}, clear=False):
                with patch("urllib.request.urlopen", return_value=mock_resp):
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        rc = bridge_main(
                            [
                                "webhook",
                                "--channel",
                                "viber",
                                "--raw-body",
                                raw,
                                "--headers-json",
                                json.dumps({"X-Viber-Content-Signature": sig}),
                                "--send-reply",
                            ]
                        )
                    self.assertEqual(rc, 0)
                    parsed = json.loads(buf.getvalue())
                    self.assertTrue(parsed["ok"])
                    self.assertTrue(parsed["signature"]["verified"])
                    self.assertTrue(parsed["outbound"]["sent"])

                out_slack = send_channel_reply("slack", "U123", "hello", metadata={"channel_id": "C999"})
                self.assertFalse(out_slack["sent"])
                self.assertIn("SLACK", out_slack["reason"])
                self.assertTrue(channels_status()["viber"]["outbound_ready"])

        slack_env = normalize_webhook_envelope(
            "slack",
            {"event": {"user": "U77", "channel": "C11", "text": "hello nina", "thread_ts": "123.45"}},
        )
        self.assertEqual(slack_env.resolved_session_id(), "slack:U77")
        self.assertEqual(slack_env.metadata["channel_id"], "C11")

    def test_postgres_migration_and_kb_reindex(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nina_home = Path(tmp) / ".nina"
            with patch.dict(
                os.environ,
                {"NINA_HOME": str(nina_home), "GEMINI_API_KEY": "test-key"},
                clear=False,
            ):
                os.environ.pop("NINA_NO_NET", None)
                vault = NinaVault(nina_home / "vault.db")
                vault.ingest_document(
                    source="digest:scale",
                    title="Postgres Scale Note",
                    text="PGVector HNSW indexing enables hybrid semantic + tsvector search at scale.",
                )
                self.assertEqual(len(vault.list_kb_chunks_missing_embeddings()), 1)

                cfg = NinaConfig(provider="gemini", workdir=tmp)
                with patch("nina.storage_backends.embed_text", return_value=[0.1, 0.2, 0.3]):
                    reidx = reindex_kb_embeddings(vault, cfg, limit=10)
                self.assertTrue(reidx["ok"])
                self.assertEqual(reidx["updated"], 1)
                self.assertEqual(len(vault.list_kb_chunks_missing_embeddings()), 0)

                mig = migrate_vault_to_postgres(vault, sql_only=True)
                self.assertTrue(mig["ok"])
                sql_text = Path(mig["sql_path"]).read_text(encoding="utf-8")
                self.assertIn("CREATE EXTENSION IF NOT EXISTS vector;", sql_text)
                self.assertIn("INSERT INTO kb_chunks", sql_text)
                self.assertIn("::vector", sql_text)

                backends = detect_kb_backends()
                self.assertTrue(backends["sqlite_fts5"])

    def test_mcp_presets_skills_and_service_manifests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nina_home = Path(tmp) / ".nina"
            with patch.dict(os.environ, {"NINA_HOME": str(nina_home)}, clear=False):
                cfg = load_config()
                presets = list_presets(cfg)
                self.assertTrue(any(p["name"] == "github" and not p["installed"] for p in presets))

                res = install_preset("github", cfg)
                self.assertTrue(res["ok"] and not res["already_installed"])
                reloaded = load_config()
                self.assertIn("github", reloaded.extra.get("mcp_servers", {}))

                slash_res = dispatch_slash_command("/mcp add fetch", cfg=reloaded, vault=NinaVault(nina_home / "vault.db"))
                self.assertTrue(slash_res.handled and slash_res.ok)
                self.assertIn("fetch", slash_res.text)

                # Verify new domain skills are present & loadable
                vault = NinaVault(nina_home / "vault.db")
                ctx = ToolContext(workdir=Path(tmp), vault=vault, cfg=reloaded)
                sk = execute_tool("skill_load", {"name": "research-synthesis"}, ctx)["output"]
                self.assertIn("Research Synthesis Skill", sk.get("content", ""))
                sk2 = execute_tool("skill_load", {"name": "personal-ops"}, ctx)["output"]
                self.assertIn("Personal Ops", sk2.get("content", ""))

                linux_svc = render_service_manifest(interval_seconds=180, platform_name="linux", nina_home=nina_home)
                self.assertIn("ExecStart=", linux_svc["content"])
                self.assertIn("--interval 180", linux_svc["content"])

                mac_svc = render_service_manifest(interval_seconds=180, platform_name="darwin", nina_home=nina_home)
                self.assertIn("dev.nina.daemon", mac_svc["content"])
                self.assertIn("<string>180</string>", mac_svc["content"])

                self.assertIn("platform", service_status())
                self.assertEqual(cli_main(["channels"]), 0)
                self.assertEqual(cli_main(["mcp", "list"]), 0)
                self.assertEqual(cli_main(["service", "status"]), 0)
                self.assertEqual(cli_main(["migrate", "--sql-only"]), 0)

                state_buf = io.StringIO()
                with redirect_stdout(state_buf):
                    rc_state = bridge_main(["state"])
                self.assertEqual(rc_state, 0)
                st = json.loads(state_buf.getvalue())
                self.assertIn("channels", st)
                self.assertIn("kb_backends", st)
                self.assertIn("service", st)


if __name__ == "__main__":
    unittest.main()
