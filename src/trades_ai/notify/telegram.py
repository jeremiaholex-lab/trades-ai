"""Telegram alerts: the phone buzzes when the bot does something or breaks."""

from __future__ import annotations

import httpx

from trades_ai.config import Settings

MAX_MESSAGE_CHARS = 3900

# Only things worth waking you for. Market-closed chatter and routine vetoes stay
# in the journal, not on your phone.
NOTIFY_PREFIXES = (
    "submitted",
    "exited",
    "order failed",
    "WARNING",
    "error",
    "halted",
    "reconciled",
)


class TelegramNotifier:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None, timeout: float = 8.0) -> None:
        self.settings = settings
        self.transport = transport
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        return bool(self.settings.telegram_token and self.settings.telegram_chat_id)

    def send(self, text: str) -> bool:
        """Send a message. Returns False on any failure; never raises."""
        if not self.enabled:
            return False
        if len(text) > MAX_MESSAGE_CHARS:
            text = text[: MAX_MESSAGE_CHARS - 3] + "..."
        url = f"https://api.telegram.org/bot{self.settings.telegram_token}/sendMessage"
        payload = {
            "chat_id": self.settings.telegram_chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        try:
            with httpx.Client(transport=self.transport, timeout=self.timeout) as client:
                response = client.post(url, json=payload)
                response.raise_for_status()
            return True
        except Exception:
            # An alert that fails must never take the bot down with it.
            return False

    def format_cycle(self, actions: list[str], when: str) -> str:
        interesting = [a for a in actions if self._worth_sending(a)]
        if not interesting:
            return ""
        lines = [f"trades-ai {self.settings.mode} - {when}"]
        lines += [f"- {a}" for a in interesting[:20]]
        return "\n".join(lines)

    def should_notify(self, actions: list[str]) -> bool:
        return any(self._worth_sending(a) for a in actions)

    @staticmethod
    def _worth_sending(action: str) -> bool:
        lowered = action.lower()
        return any(lowered.startswith(prefix.lower()) for prefix in NOTIFY_PREFIXES)
