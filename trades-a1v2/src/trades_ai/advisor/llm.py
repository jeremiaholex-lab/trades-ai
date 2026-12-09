"""AI advisor: reads the news and can veto a trade. It never invents one.

Failure policy: the advisor fails OPEN. If the model is unreachable, a trade
still goes to the risk manager, which fails CLOSED. Losing the advisor must
never make the bot trade more than it otherwise would, and must never stop
the risk check from running.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import httpx

from trades_ai.config import Settings

HAZARD_KEYWORDS = (
    "halt",
    "bankrupt",
    "fraud",
    "delist",
    "going concern",
    "investigation",
    "sec probe",
    "class action",
)

SYSTEM_PROMPT = (
    "You are a risk filter for a trading bot. You see recent news headlines for a "
    "ticker and the technical signal that wants to buy it. Decide only whether the "
    "news makes the trade clearly dangerous right now (trading halt, bankruptcy, "
    "fraud, delisting, going-concern doubt, major investigation). Do not forecast "
    "prices. Reply with JSON only: "
    '{"allow": true|false, "reason": "<one sentence>", "tags": ["<short tag>"]}'
)


@dataclass
class Advice:
    allow: bool
    reason: str
    tags: list[str] = field(default_factory=list)


def _as_bool(value) -> bool:
    """A model that answers "false" must mean no, not truthy-string yes."""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "1", "allow")
    return bool(value)


def summarize_events(events) -> str:
    """One deterministic paragraph describing a pile of journal events."""
    from collections import Counter

    # Heartbeats are liveness, not activity: counting them would bury the signal
    # in a report that is supposed to explain decisions.
    # ai_decision has its own report section; counting it here would just echo it.
    kinds = Counter(e.kind for e in events if e.kind not in ("heartbeat", "ai_decision"))
    if not kinds:
        return "No activity to summarize."
    parts = [f"{count} {kind}" for kind, count in sorted(kinds.items())]
    vetoes = [e for e in events if e.kind == "veto"]
    summary = "Activity: " + ", ".join(parts) + "."
    if vetoes:
        sample = "; ".join(f"{e.symbol}: {e.reason}" for e in vetoes[:3])
        summary += f" Advisor vetoes: {sample}."
    return summary


class Advisor:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None, timeout: float = 8.0) -> None:
        self.settings = settings
        self.transport = transport
        self.timeout = timeout

    @property
    def llm_configured(self) -> bool:
        return bool(self.settings.llm_api_key and self.settings.llm_base_url)

    def review(self, symbol: str, headlines: list[str], signal_reason: str) -> Advice:
        if not headlines:
            return Advice(allow=True, reason="rule-based: no headlines", tags=[])

        keyword_advice = self._keyword_review(headlines)
        if keyword_advice is not None:
            return keyword_advice

        if not self.llm_configured:
            return Advice(allow=True, reason="rule-based: no hazards", tags=[])

        return self._llm_review(symbol, headlines, signal_reason)

    def summarize(self, events) -> str:
        """One paragraph for the daily report. Deterministic, no model needed."""
        return summarize_events(events)

    # --- internals -----------------------------------------------------

    def _keyword_review(self, headlines: list[str]) -> Advice | None:
        lowered = " ".join(headlines).lower()
        for keyword in HAZARD_KEYWORDS:
            if keyword in lowered:
                return Advice(
                    allow=False,
                    reason=f"rule-based veto: news mentions {keyword!r}",
                    tags=["rule_veto", keyword],
                )
        return None

    def _llm_review(self, symbol: str, headlines: list[str], signal_reason: str) -> Advice:
        user_prompt = (
            f"Ticker: {symbol}\n"
            f"Technical signal: {signal_reason}\n"
            "Headlines:\n" + "\n".join(f"- {h}" for h in headlines[:15])
        )
        payload = {
            "model": self.settings.llm_model or "gpt-4o-mini",
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0,
        }
        url = self.settings.llm_base_url.rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {self.settings.llm_api_key}"}

        try:
            with httpx.Client(transport=self.transport, timeout=self.timeout) as client:
                response = client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                content = response.json()["choices"][0]["message"]["content"]
            parsed = json.loads(content)
            return Advice(
                allow=_as_bool(parsed.get("allow")),
                reason=str(parsed.get("reason", "")),
                tags=[str(t) for t in parsed.get("tags", [])],
            )
        except Exception as exc:  # fail open, loudly, and keep the risk check alive
            return Advice(
                allow=True,
                reason=f"advisor unavailable: {type(exc).__name__}",
                tags=["advisor_error"],
            )
