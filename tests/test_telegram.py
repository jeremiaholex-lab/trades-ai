import httpx
import pytest

from trades_ai.config import Settings
from trades_ai.notify.telegram import TelegramNotifier


@pytest.fixture
def settings():
    return Settings(
        mode="paper",
        equity=100000.0,
        telegram_token="123:abc",
        telegram_chat_id="999",
    )


def test_disabled_without_credentials():
    n = TelegramNotifier(Settings(mode="paper"))
    assert n.enabled is False
    assert n.send("hello") is False


def test_send_posts_to_the_bot_api(settings):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = request.read().decode()
        return httpx.Response(200, json={"ok": True})

    n = TelegramNotifier(settings, transport=httpx.MockTransport(handler))

    assert n.send("cycle ok") is True
    assert "123:abc" in seen["url"]
    assert "/sendMessage" in seen["url"]
    assert "999" in seen["body"]
    assert "cycle ok" in seen["body"]


def test_send_failure_never_raises(settings):
    def handler(request):
        return httpx.Response(500, text="boom")

    n = TelegramNotifier(settings, transport=httpx.MockTransport(handler))

    assert n.send("x") is False


def test_timeout_never_raises(settings):
    def handler(request):
        raise httpx.TimeoutException("slow")

    n = TelegramNotifier(settings, transport=httpx.MockTransport(handler))

    assert n.send("x") is False


def test_long_messages_are_truncated(settings):
    seen = {}

    def handler(request):
        import json

        seen["body"] = json.loads(request.read().decode())
        return httpx.Response(200, json={"ok": True})

    n = TelegramNotifier(settings, transport=httpx.MockTransport(handler))
    n.send("x" * 10000)

    assert len(seen["body"]["text"]) <= 4000
    assert seen["body"]["text"].endswith("...")


def test_cycle_message_lists_what_happened(settings):
    n = TelegramNotifier(settings)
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
