"""News digest: point-in-time headlines + deterministic hazard tags.

Pure core (digest_headlines) is what replay/evaluation uses: items dated
after as_of are dropped, so a historical digest cannot contain news that
did not exist yet. Headline text is DATA for downstream consumers - it is
never executed as instructions, and hazard detection here is the same
keyword rule set the v1 advisor uses, applied before any model sees text.

Live adapter (digest_from_feed) wraps the v1 NewsFeed, which returns bare
title strings; those are stamped with the fetch time (their knowledge time).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from trades_ai.advisor.llm import HAZARD_KEYWORDS


@dataclass(frozen=True)
class DigestHeadline:
    text: str
    source: str
    timestamp: str | None


@dataclass(frozen=True)
class NewsDigest:
    symbol: str
    as_of: str | None
    headlines: tuple[DigestHeadline, ...]
    hazard_tags: tuple[str, ...]
    has_hazard: bool


def _parse_ts(value) -> pd.Timestamp | None:
    if value is None:
        return None
    if isinstance(value, DigestHeadline):
        value = value.timestamp
    try:
        ts = pd.Timestamp(value)
    except (ValueError, TypeError):
        return None
    if ts is None or pd.isna(ts):
        return None
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return ts


def _as_iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _normalize(item, default_ts) -> tuple[DigestHeadline, pd.Timestamp | None] | None:
    if isinstance(item, DigestHeadline):
        return item, _parse_ts(item.timestamp)
    if isinstance(item, str):
        return DigestHeadline(text=item, source="unknown", timestamp=default_ts), _parse_ts(default_ts)
    if isinstance(item, dict):
        text = item.get("headline") or item.get("title") or item.get("text") or ""
        text = " ".join(str(text).split())
        if not text:
            return None
        ts_raw = item.get("timestamp") or item.get("published_at") or item.get("datetime") or default_ts
        return DigestHeadline(text=text, source=str(item.get("source", "unknown")), timestamp=_as_iso(ts_raw) if not isinstance(ts_raw, str) else ts_raw), _parse_ts(ts_raw)
    # object with attributes (e.g. a feed item type from another module)
    text = getattr(item, "headline", None) or getattr(item, "title", None) or getattr(item, "text", None) or ""
    text = " ".join(str(text).split())
    if not text:
        return None
    ts_raw = getattr(item, "timestamp", None) or getattr(item, "published_at", None) or default_ts
    return DigestHeadline(text=text, source=str(getattr(item, "source", "unknown")), timestamp=_as_iso(ts_raw) if not isinstance(ts_raw, str) else ts_raw), _parse_ts(ts_raw)


def digest_headlines(symbol: str, items, as_of=None, limit: int = 15) -> NewsDigest:
    """Pure digest. Items may be strings, dicts, DigestHeadlines, or objects
    with headline/title/text attributes. Only items at or before as_of
    (when both timestamps are known) are kept; newest first."""
    cutoff = _parse_ts(as_of) if as_of is not None else None
    normalized: list[tuple[DigestHeadline, pd.Timestamp | None]] = []
    for item in items or []:
        out = _normalize(item, as_of)
        if out is None:
            continue
        headline, ts = out
        if cutoff is not None and ts is not None and ts > cutoff:
            continue
        normalized.append((headline, ts))

    dated = sorted(
        normalized,
        key=lambda pair: (pair[1] is None, -(pair[1].timestamp() if pair[1] is not None else 0.0)),
    )
    kept = tuple(h for h, _ in dated[:limit])

    joined = " ".join(h.text for h in kept).lower()
    tags = tuple(sorted(kw for kw in HAZARD_KEYWORDS if kw in joined))
    return NewsDigest(
        symbol=symbol,
        as_of=_as_iso(as_of),
        headlines=kept,
        hazard_tags=tags,
        has_hazard=bool(tags),
    )


def digest_from_feed(feed, symbol: str, as_of=None, limit: int = 15) -> NewsDigest:
    """Live adapter over a v1-style NewsFeed (headlines() -> list[str]).
    Valid only for as_of ~= now: the feed returns current headlines, stamped
    here with the fetch/knowledge time. Historical replay must use
    digest_headlines with dated items instead."""
    titles = feed.headlines(symbol, limit=limit)
    items = [{"headline": t, "source": "yahoo_finance_rss", "timestamp": as_of} for t in titles]
    return digest_headlines(symbol, items, as_of=as_of, limit=limit)
