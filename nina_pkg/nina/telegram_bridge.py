"""Real Telegram Bot API bridge with setMessageReaction, reply_parameters, and inline confirmation keyboards."""
from __future__ import annotations

import json
import os
import time
import urllib.request
from typing import Any, Callable


class TelegramBotBridge:
    def __init__(self, token: str | None = None) -> None:
        self.token = (token or os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
        if not self.token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN is not set. Run `nina setup` to configure it.")
        self.base_url = f"https://api.telegram.org/bot{self.token}"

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

    def send_reply(
        self,
        chat_id: int | str,
        text: str,
        reply_to_message_id: int | None = None,
        inline_keyboard: list[list[dict[str, str]]] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text[:4000]}
        if reply_to_message_id is not None:
            payload["reply_parameters"] = {
                "message_id": reply_to_message_id,
                "allow_sending_without_reply": True,
            }
        if inline_keyboard:
            payload["reply_markup"] = {"inline_keyboard": inline_keyboard}
        return self._call("sendMessage", payload)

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
        print(f"Telegram bridge active as @{me.get('username', 'nina_bot')}. Ctrl+C to stop.")
        while True:
            try:
                updates = self._call("getUpdates", {"offset": offset, "timeout": 25}, timeout=35.0) or []
                for upd in updates:
                    offset = int(upd["update_id"]) + 1
                    if "callback_query" in upd and on_callback:
                        cq = upd["callback_query"]
                        msg = cq.get("message") or {}
                        res_text = on_callback(str(cq.get("data", "")))
                        self.answer_callback(str(cq["id"]), res_text[:180])
                        if msg.get("chat", {}).get("id"):
                            self.send_reply(msg["chat"]["id"], res_text, msg.get("message_id"))
                    elif "message" in upd:
                        msg = upd["message"]
                        text = str(msg.get("text") or "").strip()
                        if not text:
                            continue
                        chat_id = msg["chat"]["id"]
                        msg_id = int(msg["message_id"])
                        self.set_reaction(chat_id, msg_id, "👀")
                        reply_text, done_emoji, keyboard = on_message(chat_id, msg_id, text)
                        self.set_reaction(chat_id, msg_id, done_emoji or "👍")
                        self.send_reply(chat_id, reply_text, msg_id, keyboard)
            except KeyboardInterrupt:
                break
            except Exception as err:
                print(f"[telegram poll retry] {err}")
                time.sleep(2.0)
