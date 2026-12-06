import httpx
import pytest

from trades_ai.advisor.llm import Advice, Advisor
from trades_ai.config import Settings
from trades_ai.data.news import NewsFeed


@pytest.fixture
def settings():
    return Settings(mode="paper", equity=100000.0, advisor_enabled=True)


@pytest.fixture
def settings_with_llm():
    return Settings(
        mode="paper",
        equity=100000.0,
        advisor_enabled=True,
        llm_base_url="https://llm.example/v1",
        llm_api_key="test-key",
        llm_model="test-model",
    )


def test_keyword_veto_without_llm(settings):
    advice = Advisor(settings).review("AAPL", ["Trading halted pending news"], "breakout")
    assert advice.allow is False
    assert "halt" in advice.reason.lower()


def test_allows_clean_headlines_without_llm(settings):
    advice = Advisor(settings).review("AAPL", ["Apple unveils a new chip"], "breakout")
    assert advice.allow is True
    assert "rule-based" in advice.reason


def test_no_headlines_allows(settings):
    advice = Advisor(settings).review("AAPL", [], "breakout")
    assert advice.allow is True


@pytest.mark.parametrize(
    "headline",
    [
        "Company files for bankruptcy protection",
        "SEC opens fraud investigation",
        "Receives delisting notice",
        "Auditor raises going concern doubt",
    ],
)
def test_each_hazard_keyword_vetoes(settings, headline):
    assert Advisor(settings).review("XYZ", [headline], "breakout").allow is False


def test_llm_veto_is_parsed(settings_with_llm):
    def handler(request):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"allow": false, "reason": "class action lawsuit", "tags": ["legal"]}'
                        }
                    }
                ]
            },
        )

    advisor = Advisor(settings_with_llm, transport=httpx.MockTransport(handler))

    advice = advisor.review("AAPL", ["Lawsuit filed"], "breakout")

    assert advice.allow is False
    assert "lawsuit" in advice.reason
    assert advice.tags == ["legal"]


def test_llm_allow_is_parsed(settings_with_llm):
    def handler(request):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": '{"allow": true, "reason": "nothing material", "tags": []}'}}
                ]
            },
        )

    advisor = Advisor(settings_with_llm, transport=httpx.MockTransport(handler))

    advice = advisor.review("AAPL", ["Quiet day"], "breakout")

    assert advice.allow is True
    assert advice.reason == "nothing material"


def test_llm_error_fails_open(settings_with_llm):
    def handler(request):
        raise httpx.TimeoutException("timed out")

    advisor = Advisor(settings_with_llm, transport=httpx.MockTransport(handler))

    advice = advisor.review("AAPL", ["something"], "breakout")

    assert advice.allow is True
    assert "advisor_error" in advice.tags


def test_llm_unparseable_reply_fails_open(settings_with_llm):
    def handler(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "not json at all"}}]})

    advisor = Advisor(settings_with_llm, transport=httpx.MockTransport(handler))

    advice = advisor.review("AAPL", ["something"], "breakout")

    assert advice.allow is True
    assert "advisor_error" in advice.tags


def test_llm_http_error_fails_open(settings_with_llm):
    def handler(request):
        return httpx.Response(500, text="boom")

    advisor = Advisor(settings_with_llm, transport=httpx.MockTransport(handler))

    assert advisor.review("AAPL", ["something"], "breakout").allow is True


def test_news_feed_returns_empty_on_failure(settings, monkeypatch):
    def boom(*args, **kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx, "get", boom)

    assert NewsFeed(settings).headlines("AAPL") == []


def test_news_feed_parses_rss_titles(settings, monkeypatch):
    rss = """<?xml version="1.0"?><rss><channel>
    <item><title>Apple beats estimates</title></item>
    <item><title>Apple announces buyback</title></item>
    </channel></rss>"""

    class FakeResponse:
        text = rss
        status_code = 200

        def raise_for_status(self):
            return None

    monkeypatch.setattr(httpx, "get", lambda *a, **k: FakeResponse())

    headlines = NewsFeed(settings).headlines("AAPL", limit=5)

    assert headlines == ["Apple beats estimates", "Apple announces buyback"]

def test_a_string_false_is_not_treated_as_true(settings_with_llm):
    def handler(request):
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"allow": "false", "reason": "halted", "tags": ["legal"]}'}}]},
        )

    advisor = Advisor(settings_with_llm, transport=httpx.MockTransport(handler))

    assert advisor.review("AAPL", ["a quiet trading day"], "breakout").allow is False
