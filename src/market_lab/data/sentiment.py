"""One tone reading per ticker, from Moomoo news articles and community posts.

Deliberately kept out of every measured number in this repo. A hit rate is
computed over months or years of bars; a sentiment snapshot describes the last
few hours of chatter. They are not the same kind of evidence, and letting the
second one weight the first would quietly corrupt the only column here that is
actually measured. So this is a report field: printed beside a trade idea,
never an input to one.

Scoring is a small explicit lexicon, on purpose:

- it is **deterministic and dependency-free**, so it is testable offline and
  gives the same answer twice. (`news_client._score_sentiment` reaches for
  vaderSentiment and TextBlob, neither of which is a declared dependency of
  this project -- when they are absent, which is the normal case today, it
  silently returns NaN.)
- it is **crude, and says so**. For an actual reading of what people are
  arguing about, the `moomoo-comment-sentiment` skill classifies each post
  with a language model. This exists to put a one-line tone marker next to a
  backtest without a model call, not to replace that.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from market_lab.data.news_client import MoomooConnector

# Cue words, from the bullish/bearish lists the moomoo-comment-sentiment skill
# documents. Matched as whole words against lowercased text.
_BULLISH = {
    "rally", "rallies", "surge", "surges", "soar", "soars", "jump", "jumps",
    "gain", "gains", "beat", "beats", "upgrade", "upgraded", "outperform",
    "breakout", "bullish", "buy", "long", "upside", "growth", "strong",
    "record", "profit", "profits", "raise", "raised", "boost", "boosted",
    "momentum", "accelerating", "demand", "expansion", "dip", "undervalued",
    "rebound", "recovery", "optimistic", "moon", "calls",
}
_BEARISH = {
    "fall", "falls", "drop", "drops", "plunge", "plunges", "slump", "sink",
    "sinks", "loss", "losses", "miss", "misses", "downgrade", "downgraded",
    "underperform", "bearish", "sell", "short", "downside", "weak", "weakness",
    "decline", "declines", "cut", "cuts", "warn", "warns", "warning", "risk",
    "risks", "concern", "concerns", "overvalued", "bubble", "crash", "selloff",
    "lawsuit", "probe", "investigation", "dilution", "layoffs", "puts",
}

# The vendor skill's own aggregate rule, adopted verbatim: `mixed` when
# neither side leads by 15 points and both hold at least 25%.
_MIXED_GAP = 15.0
_MIXED_FLOOR = 25.0
# ...plus its "weak directional evidence -> neutral" case. A crude lexicon
# leaves most posts unclassified, so a 5%-vs-3% split is noise, not a lean,
# and calling it "bullish" would read as a signal it is not.
_DIRECTIONAL_FLOOR = 25.0


@dataclass(frozen=True)
class SentimentSnapshot:
    ticker: str
    label: str  # "bullish" | "bearish" | "neutral" | "mixed" | "unavailable"
    bull_pct: float
    bear_pct: float
    neutral_pct: float
    post_count: int
    news_count: int
    earliest: datetime | None = None
    latest: datetime | None = None
    top_headlines: list[str] = field(default_factory=list)
    available: bool = True
    note: str = ""


def _classify(text: str) -> str:
    words = set(re.findall(r"[a-z']+", (text or "").lower()))
    bullish = len(words & _BULLISH)
    bearish = len(words & _BEARISH)
    if bullish > bearish:
        return "bullish"
    if bearish > bullish:
        return "bearish"
    return "neutral"


def _label(bull_pct: float, bear_pct: float) -> str:
    """The aggregate label: `mixed` when both sides are strong and close,
    `neutral` when neither is strong at all, otherwise the leading side."""
    if abs(bull_pct - bear_pct) < _MIXED_GAP and bull_pct >= _MIXED_FLOOR and bear_pct >= _MIXED_FLOOR:
        return "mixed"
    if max(bull_pct, bear_pct) < _DIRECTIONAL_FLOOR:
        return "neutral"
    if bull_pct > bear_pct:
        return "bullish"
    if bear_pct > bull_pct:
        return "bearish"
    return "neutral"


def _unavailable(ticker: str, note: str) -> SentimentSnapshot:
    return SentimentSnapshot(
        ticker=ticker, label="unavailable", bull_pct=0.0, bear_pct=0.0, neutral_pct=0.0,
        post_count=0, news_count=0, available=False, note=note,
    )


def sentiment_snapshot(
    ticker: str,
    *,
    size: int = 30,
    timeout: int = 10,
    news_days: int = 7,
    connector: MoomooConnector | None = None,
) -> SentimentSnapshot:
    """Community and news tone for `ticker`, right now.

    Merges `/stock_feed` (what people are saying) with `/news_search` (what
    was published). Community posts carry the sentiment count -- they are the
    opinions -- while article headlines are scored alongside them and also
    returned as `top_headlines` for context.

    Never raises. Any failure -- endpoint down, no network, nothing found --
    comes back as `available=False` with a note, because a news API being
    unreachable must not be able to break a backtest.
    """
    try:
        connector = connector or MoomooConnector()
    except Exception as exc:
        return _unavailable(ticker, f"connector unavailable: {exc}")

    try:
        posts = connector.fetch_community_posts(ticker, size=size, timeout=timeout)
    except Exception as exc:
        return _unavailable(ticker, f"community feed failed: {exc}")

    articles = []
    try:
        end = datetime.now()
        articles = connector.fetch_news(
            ticker,
            start_date=(end - timedelta(days=news_days)).strftime("%Y-%m-%d"),
            end_date=end.strftime("%Y-%m-%d"),
            size=size,
        )
    except Exception:
        pass  # articles are context; their absence is not a failure

    scored = [f"{p.title} {p.text}" for p in posts] + [a.title for a in articles]
    if not scored:
        return _unavailable(ticker, "no posts or articles found")

    labels = [_classify(text) for text in scored]
    total = len(labels)
    bull_pct = 100.0 * labels.count("bullish") / total
    bear_pct = 100.0 * labels.count("bearish") / total
    neutral_pct = 100.0 * labels.count("neutral") / total

    stamps = [p.publish_time for p in posts if p.publish_time != datetime.min]
    stamps += [a.publish_time for a in articles]

    return SentimentSnapshot(
        ticker=ticker,
        label=_label(bull_pct, bear_pct),
        bull_pct=round(bull_pct, 1),
        bear_pct=round(bear_pct, 1),
        neutral_pct=round(neutral_pct, 1),
        post_count=len(posts),
        news_count=len(articles),
        earliest=min(stamps) if stamps else None,
        latest=max(stamps) if stamps else None,
        top_headlines=[a.title for a in articles[:5]],
        available=True,
        note="keyword-lexicon scoring -- indicative only; use the moomoo-comment-sentiment skill for a real read",
    )
