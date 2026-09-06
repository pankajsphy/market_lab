"""Sentiment is context, never evidence -- so the tests that matter most are
the ones proving it cannot break anything and cannot overstate itself."""

from datetime import datetime

import pytest

from market_lab.data import news_client
from market_lab.data.news_client import MoomooConnector, _is_substantive, _parse_epoch
from market_lab.data.sentiment import _classify, _label, sentiment_snapshot


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200

    def json(self):
        return self._payload


@pytest.fixture
def connector(monkeypatch):
    """A connector whose availability probe doesn't hit the network."""
    monkeypatch.setattr(MoomooConnector, "_check_api", lambda self: True)
    monkeypatch.setattr(news_client.time, "sleep", lambda *_: None)
    return MoomooConnector(cache_dir="/tmp/market_lab_test_cache")


def _feed(*descriptions):
    return _FakeResponse({
        "code": 0,
        "data": [
            {"id": str(i), "title": "", "desc": d, "publish_time": "1788066574", "url": ""}
            for i, d in enumerate(descriptions)
        ],
    })


# ---------------------------------------------------------------------------
# Post hygiene
# ---------------------------------------------------------------------------


def test_filler_posts_are_dropped_before_anything_is_counted():
    """A wall of rockets must not read as bullish conviction."""
    assert not _is_substantive("🚀🚀🚀")
    assert not _is_substantive("to the moon")
    assert not _is_substantive("nice")
    assert _is_substantive("AI demand is accelerating and margins look solid")


def test_publish_time_handles_seconds_and_milliseconds():
    assert _parse_epoch("1788066574") == _parse_epoch(1788066574000)
    assert _parse_epoch("not a number") == datetime.min


def test_html_entities_are_decoded_not_just_tags_stripped(connector):
    """The feed double-escapes non-ASCII; without unescaping, a CJK post
    reaches the scorer as a string of digits."""
    assert connector._strip_html("<p>&#33521;&#20255;&#36798; &amp; co</p>") == "英伟达 & co"


def test_low_quality_posts_never_reach_the_caller(connector, monkeypatch):
    monkeypatch.setattr(
        news_client.requests, "get",
        lambda *a, **k: _feed("🚀🚀🚀", "to the moon", "Earnings beat on strong data centre demand"),
    )

    posts = connector.fetch_community_posts("NVDA")

    assert len(posts) == 1
    assert "data centre" in posts[0].text


def test_an_upstream_error_code_yields_no_posts(connector, monkeypatch):
    monkeypatch.setattr(news_client.requests, "get",
                        lambda *a, **k: _FakeResponse({"code": 1, "message": "nope", "data": []}))

    assert connector.fetch_community_posts("NVDA") == []


def test_a_raising_request_yields_no_posts_rather_than_an_exception(connector, monkeypatch):
    def boom(*a, **k):
        raise ConnectionError("network down")

    monkeypatch.setattr(news_client.requests, "get", boom)

    assert connector.fetch_community_posts("NVDA") == []


# ---------------------------------------------------------------------------
# Classification and the aggregate label
# ---------------------------------------------------------------------------


def test_classify_reads_directional_cues():
    assert _classify("Shares surge on a strong earnings beat") == "bullish"
    assert _classify("Stock plunges after the guidance cut") == "bearish"
    assert _classify("The company filed its quarterly report today") == "neutral"


def test_mixed_needs_both_sides_strong_and_close():
    assert _label(40.0, 35.0) == "mixed"
    assert _label(40.0, 20.0) == "bullish"


def test_weak_evidence_on_both_sides_is_neutral_not_a_lean():
    """A 5-vs-3 split out of a mostly-unclassified sample is noise; calling it
    bullish would read as a signal it is not."""
    assert _label(4.8, 3.2) == "neutral"
    assert _label(0.0, 0.0) == "neutral"


def test_a_clear_majority_is_directional():
    assert _label(66.7, 0.0) == "bullish"
    assert _label(10.0, 60.0) == "bearish"


# ---------------------------------------------------------------------------
# The snapshot contract
# ---------------------------------------------------------------------------


def test_snapshot_counts_posts_and_articles(connector, monkeypatch):
    monkeypatch.setattr(
        connector, "fetch_community_posts",
        lambda ticker, size=30, timeout=10: [
            news_client.MoomooCommunityPost("1", "", "Shares surge on a strong beat", datetime(2026, 8, 30), ""),
            news_client.MoomooCommunityPost("2", "", "Guidance cut sends the stock lower", datetime(2026, 8, 30), ""),
        ],
    )
    monkeypatch.setattr(
        connector, "fetch_news",
        lambda *a, **k: [news_client.MoomooNewsItem("n1", "Quarterly filing", datetime(2026, 8, 30), "", 1)],
    )

    snapshot = sentiment_snapshot("NVDA", connector=connector)

    assert snapshot.available
    assert (snapshot.post_count, snapshot.news_count) == (2, 1)
    # Each share is rounded to 1dp for display, so thirds sum to 99.9, not 100.
    assert snapshot.bull_pct + snapshot.bear_pct + snapshot.neutral_pct == pytest.approx(100.0, abs=0.2)
    assert snapshot.top_headlines == ["Quarterly filing"]


def test_a_failing_feed_degrades_rather_than_raising(connector, monkeypatch):
    def boom(*a, **k):
        raise ConnectionError("network down")

    monkeypatch.setattr(connector, "fetch_community_posts", boom)

    snapshot = sentiment_snapshot("NVDA", connector=connector)

    assert snapshot.available is False
    assert snapshot.label == "unavailable"
    assert "community feed failed" in snapshot.note


def test_nothing_found_is_unavailable_not_a_neutral_reading(connector, monkeypatch):
    """Reporting "neutral, 0 posts" would look like a measurement of calm."""
    monkeypatch.setattr(connector, "fetch_community_posts", lambda *a, **k: [])
    monkeypatch.setattr(connector, "fetch_news", lambda *a, **k: [])

    snapshot = sentiment_snapshot("NVDA", connector=connector)

    assert snapshot.available is False
    assert snapshot.note == "no posts or articles found"


def test_missing_news_does_not_stop_a_community_reading(connector, monkeypatch):
    """Articles are context; their absence is not a failure."""
    monkeypatch.setattr(
        connector, "fetch_community_posts",
        lambda *a, **k: [news_client.MoomooCommunityPost("1", "", "Shares surge on a strong beat",
                                                         datetime(2026, 8, 30), "")],
    )

    def boom(*a, **k):
        raise ConnectionError("news down")

    monkeypatch.setattr(connector, "fetch_news", boom)

    snapshot = sentiment_snapshot("NVDA", connector=connector)

    assert snapshot.available
    assert snapshot.news_count == 0
    assert snapshot.post_count == 1
