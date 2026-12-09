"""LLM client: success shape, retry on transient 503, fail-fast on 400,
network-error exhaustion, unconfigured guard. All via MockTransport."""

import httpx
import pytest

from trades_ai.ai.client import LLMClient, LLMUnavailable
from trades_ai.config import Settings


def _settings(**kw):
    base = dict(llm_base_url="https://example.test/v1", llm_api_key="test-key", llm_model="test-model")
    base.update(kw)
    return Settings(**base)


def _ok(text="hello"):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


def test_success_posts_openai_shape():
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["auth"] = request.headers.get("Authorization")
        import json as _json

        seen["payload"] = _json.loads(request.content)
        return _ok("world")

    client = LLMClient(_settings(), transport=httpx.MockTransport(handler))
    assert client.complete("sys", "user") == "world"
    assert seen["path"] == "/v1/chat/completions"
    assert seen["auth"] == "Bearer test-key"
    assert seen["payload"]["model"] == "test-model"
    assert seen["payload"]["temperature"] == 0


def test_retry_on_transient_503_then_success():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, text="overloaded")
        return _ok("recovered")

    client = LLMClient(_settings(), transport=httpx.MockTransport(handler), max_attempts=3)
    client._sleep = lambda s: None
    assert client.complete("sys", "user") == "recovered"
    assert calls["n"] == 2


def test_no_retry_on_400():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(400, text="bad request")

    client = LLMClient(_settings(), transport=httpx.MockTransport(handler), max_attempts=3)
    client._sleep = lambda s: None
    with pytest.raises(LLMUnavailable) as excinfo:
        client.complete("sys", "user")
    assert calls["n"] == 1
    assert "http_400" in str(excinfo.value)


def test_network_error_exhausts_attempts():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        raise httpx.ConnectTimeout("timed out")

    client = LLMClient(_settings(), transport=httpx.MockTransport(handler), max_attempts=2)
    client._sleep = lambda s: None
    with pytest.raises(LLMUnavailable):
        client.complete("sys", "user")
    assert calls["n"] == 2


def test_unconfigured_raises_without_request():
    called = {"hit": False}

    def handler(request):
        called["hit"] = True
        return _ok()

    client = LLMClient(Settings(), transport=httpx.MockTransport(handler))
    assert client.configured is False
    with pytest.raises(LLMUnavailable):
        client.complete("sys", "user")
    assert called["hit"] is False


def test_malformed_success_response_raises():
    def handler(request):
        return httpx.Response(200, json={"unexpected": True})

    client = LLMClient(_settings(), transport=httpx.MockTransport(handler))
    with pytest.raises(LLMUnavailable):
        client.complete("sys", "user")
