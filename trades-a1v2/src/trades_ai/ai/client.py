"""LLM client: OpenAI-compatible chat completions, structured by our schema.

Deliberately mirrors the v1 advisor's transport shape (Bearer auth,
{base}/chat/completions, temperature 0) but with an explicit failure
contract for the decision layer: complete() either returns model text or
raises LLMUnavailable. Transient failures (HTTP 429/5xx, network errors -
free-tier providers return 503 under load) are retried with backoff;
permanent failures raise immediately. The decision layer converts any
LLMUnavailable into a fail-closed NO_TRADE.
"""

from __future__ import annotations

import time

import httpx


class LLMUnavailable(RuntimeError):
    """The model could not be reached or returned nothing usable."""


class LLMClient:
    def __init__(
        self,
        settings,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
        max_attempts: int = 3,
    ) -> None:
        self.settings = settings
        self.transport = transport
        self.timeout = timeout
        self.max_attempts = max(1, int(max_attempts))
        self._sleep = time.sleep  # injectable for tests

    @property
    def configured(self) -> bool:
        return bool(self.settings.llm_api_key and self.settings.llm_base_url)

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Return the model's reply text, or raise LLMUnavailable."""
        if not self.configured:
            raise LLMUnavailable("llm not configured (missing base URL or API key)")

        url = self.settings.llm_base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": self.settings.llm_model or "gpt-4o-mini",
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0,
        }
        headers = {"Authorization": f"Bearer {self.settings.llm_api_key}"}

        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                with httpx.Client(transport=self.transport, timeout=self.timeout) as client:
                    response = client.post(url, json=payload, headers=headers)
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt < self.max_attempts:
                    self._sleep(0.5 * (2 ** (attempt - 1)))
                    continue
                break

            if response.status_code == 200:
                try:
                    content = response.json()["choices"][0]["message"]["content"]
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    raise LLMUnavailable(f"malformed model response: {type(exc).__name__}") from exc
                if not isinstance(content, str) or not content.strip():
                    raise LLMUnavailable("empty model response")
                return content

            retryable = response.status_code == 429 or response.status_code >= 500
            last_error = LLMUnavailable(f"http_{response.status_code}")
            if retryable and attempt < self.max_attempts:
                self._sleep(0.5 * (2 ** (attempt - 1)))
                continue
            break

        detail = str(last_error) if isinstance(last_error, LLMUnavailable) else (type(last_error).__name__ if last_error else "unknown")
        raise LLMUnavailable(f"llm unavailable after {self.max_attempts} attempt(s): {detail}")


def llm_client_from_settings(settings, **kwargs) -> LLMClient:
    return LLMClient(settings, **kwargs)
