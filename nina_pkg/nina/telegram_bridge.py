"""Real Telegram Bot API bridge with setMessageReaction, reply_parameters, and inline confirmation keyboards."""
from __future__ import annotations

import json
import os
import time
import urllib.request
from typing import Any, Callable


def _parse_allowed_chats(raw: str | None = None) -> frozenset[str]:
    text = raw if raw is not None else os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS", "")
    return frozenset(part.strip() for part in text.split(",") if part.strip())


def _chunk_text(text: str, limit: int = 4000) -> list[str]:
    clean = (text or "").strip() or "Done."
    if len(clean) <= limit:
        return [clean]
    chunks: list[str] = []
    remaining = clean
    while remaining:
        if len(remaining) <= limit:
            chunks.append(remaining)
            break
        split_at = remaining.rfind("\n", 0, limit)
        if split_at < limit // 2:
            split_at = remaining.rfind(" ", 0, limit)
        if split_at < limit // 2:
            split_at = limit
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    return [c for c in chunks if c]


class TelegramBotBridge:
    def __init__(self, token: str | None = None, allowed_chat_ids: str | None = None) -> None:
        self.token = (token or os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
        if not self.token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN is not set. Run `nina setup` to configure it.")
        self.base_url = f"https://api.telegram.org/bot{self.token}"
        self.allowed_chat_ids = _parse_allowed_chats(allowed_chat_ids)

    def is_chat_allowed(self, chat_id: int | str) -> bool:
        if not self.allowed_chat_ids:
            return True
        return str(chat_id).strip() in self.allowed_chat_ids

    def _call(self, method: str, payload: dict[str, Any] | None = None, timeout: float = 35.0) -> Any:
        data = json.dumps(payload or {}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/{method}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
        if not parsed.get("ok"):
            raise RuntimeError(f"Telegram API error ({method}): {parsed}")
        return parsed.get("result")

    def get_me(self) -> dict[str, Any]:
        return self._call("getMe", timeout=10.0)

    def set_reaction(self, chat_id: int | str, message_id: int, emoji: str = "👀") -> None:
        try:
            self._call(
                "setMessageReaction",
                {
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "reaction": [{"type": "emoji", "emoji": emoji}],
                    "is_big": False,
                },
                timeout=8.0,
            )
        except Exception:
            pass

    def send_chat_action(self, chat_id: int | str, action: str = "typing") -> None:
        try:
            self._call("sendChatAction", {"chat_id": chat_id, "action": action}, timeout=6.0)
        except Exception:
            pass

    def send_reply(
        self,
        chat_id: int | str,
        text: str,
        reply_to_message_id: int | None = None,
        inline_keyboard: list[list[dict[str, str]]] | None = None,
    ) -> dict[str, Any]:
        chunks = _chunk_text(text, limit=4000)
        last_res: dict[str, Any] = {}
        for idx, chunk in enumerate(chunks):
            payload: dict[str, Any] = {"chat_id": chat_id, "text": chunk}
            if idx == 0 and reply_to_message_id is not None:
                payload["reply_parameters"] = {
                    "message_id": reply_to_message_id,
                    "allow_sending_without_reply": True,
                }
            if idx == len(chunks) - 1 and inline_keyboard:
                payload["reply_markup"] = {"inline_keyboard": inline_keyboard}
            last_res = self._call("sendMessage", payload)
        return last_res

    def answer_callback(self, callback_id: str, text: str) -> None:
        try:
            self._call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})
        except Exception:
            pass

    def poll_forever(
        self,
        on_message: Callable[[int | str, int, str], tuple[str, str, list[list[dict[str, str]]] | None]],
        on_callback: Callable[[str], str] | None = None,
    ) -> None:
        offset = 0
        me = self.get_me()
        allow_info = f"allowlist={len(self.allowed_chat_ids)} chat(s)" if self.allowed_chat_ids else "open chat"
        print(f"Telegram bridge active as @{me.get('username', 'nina_bot')} ({allow_info}). Ctrl+C to stop.")
        while True:
            try:
                updates = self._call("getUpdates", {"offset": offset, "timeout": 25}, timeout=35.0) or []
                for upd in updates:
                    offset = int(upd["update_id"]) + 1
                    if "callback_query" in upd and on_callback:
                        cq = upd["callback_query"]
                        msg = cq.get("message") or {}
                        cb_chat_id = msg.get("chat", {}).get("id")
                        if cb_chat_id is not None and not self.is_chat_allowed(cb_chat_id):
                            self.answer_callback(str(cq["id"]), "Unauthorized chat.")
                            continue
                        res_text = on_callback(str(cq.get("data", "")))
                        self.answer_callback(str(cq["id"]), res_text[:180])
                        if cb_chat_id:
                            self.send_reply(cb_chat_id, res_text, msg.get("message_id"))
                    elif "message" in upd:
                        msg = upd["message"]
                        text = str(msg.get("text") or "").strip()
                        if not text:
                            continue
                        chat_id = msg["chat"]["id"]
                        msg_id = int(msg["message_id"])
                        if not self.is_chat_allowed(chat_id):
                            self.send_reply(chat_id, "Unauthorized chat. Add this chat ID to TELEGRAM_ALLOWED_CHAT_IDS.", msg_id)
                            continue
                        self.set_reaction(chat_id, msg_id, "👀")
                        self.send_chat_action(chat_id, "typing")
                        reply_text, done_emoji, keyboard = on_message(chat_id, msg_id, text)
                        self.set_reaction(chat_id, msg_id, done_emoji or "👍")
                        self.send_reply(chat_id, reply_text, msg_id, keyboard)
            except KeyboardInterrupt:
                break
            except Exception as err:
                print(f"[telegram poll retry] {err}")
                time.sleep(2.0)
