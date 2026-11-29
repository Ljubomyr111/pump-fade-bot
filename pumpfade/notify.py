"""Optional Telegram notifications."""
from __future__ import annotations

import logging

import requests

log = logging.getLogger(__name__)


class Notifier:
    def __init__(self, cfg) -> None:
        self.token = cfg.secrets.get("TELEGRAM_BOT_TOKEN")
        self.chat = cfg.secrets.get("TELEGRAM_CHAT_ID")
        self.on = bool(cfg.telegram and self.token and self.chat)

    def send(self, text: str) -> None:
        if not self.on:
            return
        try:
            requests.post(f"https://api.telegram.org/bot{self.token}/sendMessage",
                          json={"chat_id": self.chat, "text": text[:4000]}, timeout=15)
        except Exception as exc:
            log.warning("telegram failed: %s", exc)
