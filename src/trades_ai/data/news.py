"""News headlines for a ticker, with no API key required."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import httpx

from trades_ai.config import Settings


class NewsFeed:
    def __init__(self, settings: Settings, timeout: float = 5.0) -> None:
        self.settings = settings
        self.timeout = timeout

    def headlines(self, symbol: str, limit: int = 10) -> list[str]:
        """Return recent Yahoo Finance headlines. Empty list on any failure."""
        url = "https://feeds.finance.yahoo.com/rss/2.0/headline"
        params = {"s": symbol.replace("/", "-"), "region": "US", "lang": "en-US"}
        try:
            response = httpx.get(
                url, params=params, timeout=self.timeout, headers={"User-Agent": "Mozilla/5.0"}
            )
            response.raise_for_status()
            return self._parse(response.text, limit)
        except Exception:
            return []

    def _parse(self, xml_text: str, limit: int) -> list[str]:
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            return []
        titles = []
        for item in root.iter("item"):
            title = item.findtext("title")
            if title:
                titles.append(" ".join(re.sub(r"<[^>]+>", " ", title).split()))
            if len(titles) >= limit:
                break
        return titles
