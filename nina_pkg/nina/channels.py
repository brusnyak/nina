"""Multi-channel webhook signature verification and outbound message delivery for Nina."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.parse
import urllib.request
from typing import Any

from .telegram_bridge import TelegramBotBridge


def _header(headers: dict[str, str], name: str) -> str:
    target = name.lower()
    for k, v in headers.items():
        if str(k).lower() == target:
            return str(v).strip()
    return ""


def verify_webhook_signature(
    channel: str,
    headers: dict[str, str],
    raw_body: str,
    *,
    request_url: str = "",
    form_params: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Verify channel webhook signatures when the matching secret env var is configured.

    Returns {ok: bool, verified: bool, reason: str}. When the secret env var is unset,
    returns ok=True, verified=False so local development webhooks still work while reporting
    unverified state; when the secret IS configured, invalid/missing signatures return ok=False.
    """
    ch = channel.strip().lower()

    if ch == "telegram":
        secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
        if not secret:
            return {"ok": True, "verified": False, "reason": "TELEGRAM_WEBHOOK_SECRET unset"}
        got = _header(headers, "x-telegram-bot-api-secret-token")
        if got and hmac.compare_digest(got, secret):
            return {"ok": True, "verified": True, "reason": "telegram secret-token verified"}
        return {"ok": False, "verified": False, "reason": "Invalid X-Telegram-Bot-Api-Secret-Token"}

    if ch == "viber":
        token = os.environ.get("VIBER_AUTH_TOKEN", "").strip()
        if not token:
            return {"ok": True, "verified": False, "reason": "VIBER_AUTH_TOKEN unset"}
        got = _header(headers, "x-viber-content-signature").lower()
        expected = hmac.new(token.encode("utf-8"), raw_body.encode("utf-8"), hashlib.sha256).hexdigest().lower()
        if got and hmac.compare_digest(got, expected):
            return {"ok": True, "verified": True, "reason": "viber hmac-sha256 verified"}
        return {"ok": False, "verified": False, "reason": "Invalid X-Viber-Content-Signature"}

    if ch == "slack":
        secret = os.environ.get("SLACK_SIGNING_SECRET", "").strip()
        if not secret:
            return {"ok": True, "verified": False, "reason": "SLACK_SIGNING_SECRET unset"}
        ts = _header(headers, "x-slack-request-timestamp")
        sig = _header(headers, "x-slack-signature")
        if not ts or not sig:
            return {"ok": False, "verified": False, "reason": "Missing Slack signature headers"}
        try:
            ts_int = int(ts)
            if abs(time.time() - ts_int) > 300:
                return {"ok": False, "verified": False, "reason": "Stale Slack timestamp"}
        except ValueError:
            return {"ok": False, "verified": False, "reason": "Invalid Slack timestamp"}
        base = f"v0:{ts}:{raw_body}".encode("utf-8")
        expected = "v0=" + hmac.new(secret.encode("utf-8"), base, hashlib.sha256).hexdigest()
        if hmac.compare_digest(sig, expected):
            return {"ok": True, "verified": True, "reason": "slack v0 hmac-sha256 verified"}
        return {"ok": False, "verified": False, "reason": "Invalid X-Slack-Signature"}

    if ch in {"whatsapp", "sms"}:
        auth_token = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
        if auth_token:
            got = _header(headers, "x-twilio-signature")
            if not got:
                return {"ok": False, "verified": False, "reason": "Missing X-Twilio-Signature"}
            if not request_url:
                return {"ok": False, "verified": False, "reason": "Missing request_url for Twilio signature check"}
            params = form_params or {}
            data_str = request_url + "".join(f"{k}{params[k]}" for k in sorted(params.keys()))
            digest = hmac.new(auth_token.encode("utf-8"), data_str.encode("utf-8"), hashlib.sha1).digest()
            expected = base64.b64encode(digest).decode("ascii")
            if hmac.compare_digest(got, expected):
                return {"ok": True, "verified": True, "reason": "twilio hmac-sha1 verified"}
            return {"ok": False, "verified": False, "reason": "Invalid X-Twilio-Signature"}

    shared = os.environ.get("NINA_WEBHOOK_SECRET", "").strip()
    if shared:
        auth = _header(headers, "authorization")
        sig = _header(headers, "x-nina-signature").lower()
        if auth.lower().startswith("bearer ") and hmac.compare_digest(auth[7:].strip(), shared):
            return {"ok": True, "verified": True, "reason": "bearer webhook secret verified"}
        expected = hmac.new(shared.encode("utf-8"), raw_body.encode("utf-8"), hashlib.sha256).hexdigest().lower()
        if sig and hmac.compare_digest(sig, expected):
            return {"ok": True, "verified": True, "reason": "x-nina-signature hmac-sha256 verified"}
        return {"ok": False, "verified": False, "reason": "Invalid webhook authorization or signature"}

    return {"ok": True, "verified": False, "reason": "no channel webhook secret configured"}


def _http_post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float = 12.0) -> dict[str, Any]:
    req_headers = {"Content-Type": "application/json", "Accept": "application/json", **headers}
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=req_headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    try:
        return json.loads(raw) if raw.strip() else {"ok": True}
    except json.JSONDecodeError:
        return {"ok": True, "raw": raw[:400]}


def send_channel_reply(
    channel: str,
    peer_id: str,
    text: str,
    *,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send an outbound reply back to Telegram, Viber, WhatsApp/SMS (Twilio), Slack, or Discord."""
    ch = channel.strip().lower()
    clean_text = (text or "").strip()
    if not clean_text:
        return {"sent": False, "reason": "empty reply"}
    meta = metadata or {}

    if ch == "telegram":
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        if not token:
            return {"sent": False, "reason": "TELEGRAM_BOT_TOKEN unset"}
        TelegramBotBridge(token).send_reply(peer_id, clean_text[:3900])
        return {"sent": True, "channel": "telegram", "peer_id": peer_id}

    if ch == "viber":
        token = os.environ.get("VIBER_AUTH_TOKEN", "").strip()
        if not token:
            return {"sent": False, "reason": "VIBER_AUTH_TOKEN unset"}
        res = _http_post_json(
            "https://chatapi.viber.com/pa/send_message",
            {
                "receiver": peer_id,
                "min_api_version": 1,
                "sender": {"name": "Nina"},
                "type": "text",
                "text": clean_text[:7000],
            },
            {"X-Viber-Auth-Token": token},
        )
        ok = res.get("status", 0) == 0
        return {"sent": ok, "channel": "viber", "response": res}

    if ch in {"whatsapp", "sms"}:
        sid = os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
        tok = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
        from_num = os.environ.get("TWILIO_FROM_NUMBER", "").strip()
        if not (sid and tok and from_num):
            return {"sent": False, "reason": "TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_FROM_NUMBER unset"}
        to_addr = peer_id
        from_addr = from_num
        if ch == "whatsapp":
            if not to_addr.startswith("whatsapp:"):
                to_addr = f"whatsapp:{to_addr}"
            if not from_addr.startswith("whatsapp:"):
                from_addr = f"whatsapp:{from_addr}"
        body = urllib.parse.urlencode({"To": to_addr, "From": from_addr, "Body": clean_text[:1550]}).encode("utf-8")
        creds = base64.b64encode(f"{sid}:{tok}".encode("utf-8")).decode("ascii")
        req = urllib.request.Request(
            f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
            data=body,
            headers={
                "Authorization": f"Basic {creds}",
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=12.0) as resp:
            res = json.loads(resp.read().decode("utf-8", errors="replace"))
        return {"sent": True, "channel": ch, "sid": res.get("sid")}

    if ch == "slack":
        tok = os.environ.get("SLACK_BOT_TOKEN", "").strip()
        if not tok:
            return {"sent": False, "reason": "SLACK_BOT_TOKEN unset"}
        target_ch = str(meta.get("channel_id") or peer_id)
        payload: dict[str, Any] = {"channel": target_ch, "text": clean_text[:3900]}
        if meta.get("thread_ts"):
            payload["thread_ts"] = str(meta["thread_ts"])
        res = _http_post_json(
            "https://slack.com/api/chat.postMessage",
            payload,
            {"Authorization": f"Bearer {tok}"},
        )
        return {"sent": bool(res.get("ok")), "channel": "slack", "response": res}

    if ch == "discord":
        wh_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
        if wh_url:
            _http_post_json(wh_url, {"content": clean_text[:1950]}, {})
            return {"sent": True, "channel": "discord", "mode": "webhook"}
        bot_tok = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
        if not bot_tok:
            return {"sent": False, "reason": "DISCORD_WEBHOOK_URL / DISCORD_BOT_TOKEN unset"}
        res = _http_post_json(
            f"https://discord.com/api/v10/channels/{peer_id}/messages",
            {"content": clean_text[:1950]},
            {"Authorization": f"Bot {bot_tok}"},
        )
        return {"sent": bool(res.get("id")), "channel": "discord", "message_id": res.get("id")}

    return {"sent": False, "reason": f"outbound delivery not applicable for {ch}"}


def channels_status() -> dict[str, dict[str, Any]]:
    """Return non-secret readiness summary for every supported messaging surface."""
    return {
        "telegram": {
            "inbound_verified": bool(os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()),
            "outbound_ready": bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()),
        },
        "viber": {
            "inbound_verified": bool(os.environ.get("VIBER_AUTH_TOKEN", "").strip()),
            "outbound_ready": bool(os.environ.get("VIBER_AUTH_TOKEN", "").strip()),
        },
        "whatsapp": {
            "inbound_verified": bool(os.environ.get("TWILIO_AUTH_TOKEN", "").strip()),
            "outbound_ready": bool(
                os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
                and os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
                and os.environ.get("TWILIO_FROM_NUMBER", "").strip()
            ),
        },
        "sms": {
            "inbound_verified": bool(os.environ.get("TWILIO_AUTH_TOKEN", "").strip()),
            "outbound_ready": bool(
                os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
                and os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
                and os.environ.get("TWILIO_FROM_NUMBER", "").strip()
            ),
        },
        "slack": {
            "inbound_verified": bool(os.environ.get("SLACK_SIGNING_SECRET", "").strip()),
            "outbound_ready": bool(os.environ.get("SLACK_BOT_TOKEN", "").strip()),
        },
        "discord": {
            "inbound_verified": bool(os.environ.get("NINA_WEBHOOK_SECRET", "").strip()),
            "outbound_ready": bool(
                os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
                or os.environ.get("DISCORD_BOT_TOKEN", "").strip()
            ),
        },
    }
