import json

import httpx
import pytest

from trades_ai.config import Settings
from trades_ai.notify.discord import DiscordNotifier

WEBHOOK = "https://discord.com/api/webhooks/123/token"


@pytest.fixture
def settings():
    return Settings(mode="paper", equity=100000.0, discord_webhook_url=WEBHOOK)


def test_disabled_without_a_webhook_url():
    n = DiscordNotifier(Settings(mode="paper"))
    assert n.enabled is False
    assert n.send("hello") is False


def test_send_posts_to_the_webhook(settings):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.read().decode())
        return httpx.Response(204)

    n = DiscordNotifier(settings, transport=httpx.MockTransport(handler))

    assert n.send("cycle ok") is True
    assert seen["url"] == WEBHOOK
    assert seen["body"]["content"] == "cycle ok"


def test_send_never_pings_the_server(settings):
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.read().decode())
        return httpx.Response(204)

    n = DiscordNotifier(settings, transport=httpx.MockTransport(handler))
    n.send("@everyone the bot bought AAPL")

    # A reason string must never turn an alert into an @everyone.
    assert seen["body"]["allowed_mentions"] == {"parse": []}


def test_send_failure_never_raises(settings):
    def handler(request):
        return httpx.Response(500, text="boom")

    n = DiscordNotifier(settings, transport=httpx.MockTransport(handler))

    assert n.send("x") is False


def test_timeout_never_raises(settings):
    def handler(request):
        raise httpx.TimeoutException("slow")

    n = DiscordNotifier(settings, transport=httpx.MockTransport(handler))

    assert n.send("x") is False


def test_long_messages_fit_discords_limit(settings):
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.read().decode())
        return httpx.Response(204)

    n = DiscordNotifier(settings, transport=httpx.MockTransport(handler))
    n.send("x" * 10000)

    assert len(seen["body"]["content"]) <= 1900
    assert seen["body"]["content"].endswith("...")


def test_cycle_message_lists_what_happened(settings):
    n = DiscordNotifier(settings)
    text = n.format_cycle(
        [
            "submitted AAPL qty=13 stop=140.0",
            "stock market closed: stock signals and exits skipped",
            "WARNING BTC/USD: crypto position has no recorded stop",
        ],
        when="2026-12-06 15:00",
    )

    assert "2026-12-06 15:00" in text
    assert "AAPL" in text
    assert "WARNING" in text
    assert "market closed" not in text
