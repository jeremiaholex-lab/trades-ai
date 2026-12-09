"""News digest: hazard tagging, point-in-time filtering, feed adapter."""

from trades_ai.tools.news_digest import digest_from_feed, digest_headlines


def test_hazard_tags_detected():
    digest = digest_headlines(
        "XYZ",
        [
            {"headline": "XYZ halts trading amid bankruptcy fears", "source": "feed", "timestamp": "2026-01-01T10:00:00+00:00"},
            {"headline": "Analysts see steady quarter for XYZ", "source": "feed", "timestamp": "2026-01-01T11:00:00+00:00"},
        ],
    )
    assert digest.has_hazard is True
    assert "halt" in digest.hazard_tags
    assert "bankrupt" in digest.hazard_tags
    assert len(digest.headlines) == 2
    # newest first
    assert digest.headlines[0].text.startswith("Analysts")


def test_benign_news_has_no_hazard():
    digest = digest_headlines("SPY", ["Stocks steady in quiet midweek trading"])
    assert digest.has_hazard is False
    assert digest.hazard_tags == ()
    assert digest.headlines[0].source == "unknown"


def test_point_in_time_future_headlines_excluded():
    items = [
        {"headline": "Old benign item", "timestamp": "2026-01-01T00:00:00+00:00"},
        {"headline": "Future fraud probe headline", "timestamp": "2026-06-01T00:00:00+00:00"},
    ]
    digest = digest_headlines("XYZ", items, as_of="2026-02-01T00:00:00+00:00")
    assert [h.text for h in digest.headlines] == ["Old benign item"]
    assert digest.has_hazard is False  # the future 'fraud' item must not leak in


def test_deterministic_output():
    items = [
        {"headline": "B item", "timestamp": "2026-01-02T00:00:00+00:00"},
        {"headline": "A item", "timestamp": "2026-01-01T00:00:00+00:00"},
    ]
    assert digest_headlines("SPY", items) == digest_headlines("SPY", list(reversed(items)))


def test_limit_applies_after_sorting():
    items = [
        {"headline": f"Item {i}", "timestamp": f"2026-01-{i + 1:02d}T00:00:00+00:00"}
        for i in range(9)
    ]
    digest = digest_headlines("SPY", items, limit=3)
    assert [h.text for h in digest.headlines] == ["Item 8", "Item 7", "Item 6"]


class _FakeFeed:
    def headlines(self, symbol, limit=10):
        assert symbol == "SPY"
        return ["Fed holds rates steady"][:limit]


def test_digest_from_feed_adapter():
    digest = digest_from_feed(_FakeFeed(), "SPY", as_of="2026-01-03T00:00:00+00:00")
    assert digest.headlines[0].source == "yahoo_finance_rss"
    assert digest.headlines[0].timestamp == "2026-01-03T00:00:00+00:00"
    assert digest.has_hazard is False
