"""Discord alerts: the phone buzzes when the bot does something or breaks.

A channel webhook is the whole configuration: one URL, nothing to register and
no bot account to invite. The URL itself is the credential, so it lives in a
Fly secret and never in the repo.
"""

from __future__ import annotations

import httpx

from trades_ai.config import Settings

# Discord rejects message content over 2000 characters.
MAX_MESSAGE_CHARS = 1900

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


class DiscordNotifier:
    def __init__(
        self, settings: Settings, transport: httpx.BaseTransport | None = None, timeout: float = 8.0
    ) -> None:
        self.settings = settings
        self.transport = transport
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        return bool(self.settings.discord_webhook_url)

    def send(self, text: str) -> bool:
        """Send a message. Returns False on any failure; never raises."""
        if not self.enabled:
            return False
        if len(text) > MAX_MESSAGE_CHARS:
            text = text[: MAX_MESSAGE_CHARS - 3] + "..."
        payload = {
            "content": text,
            # Symbol names are ours, but a reason string could contain "@everyone".
            # An alert must never ping the whole server.
            "allowed_mentions": {"parse": []},
        }
        try:
            with httpx.Client(transport=self.transport, timeout=self.timeout) as client:
                response = client.post(self.settings.discord_webhook_url, json=payload)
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
