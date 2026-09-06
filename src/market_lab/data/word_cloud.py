"""Term frequencies over a ticker's recent news and community chatter.

What a stock's coverage is *about*, as a ranked list of terms with weights --
the input to a word cloud. Two windows: "daily" (today's items) and "weekly"
(the trailing seven days), because the interesting comparison is usually
between them: a term that is heavy today but light over the week is the new
thing, and that is the one worth reading.

**Cached on disk, and the cache is the point.** These endpoints only return a
recent window, so yesterday's chatter is unrecoverable once it ages out. Each
build appends to a per-ticker archive of raw items keyed by id, and clouds are
computed from the archive rather than from the live response. Run it daily and
the weekly window becomes real history instead of whatever the API still
remembers.

The cache lives under `scripts/outputs/wordcloud/` (gitignored, like the rest
of `scripts/outputs`).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

CACHE_DIR = Path(__file__).resolve().parents[3] / "scripts" / "outputs" / "wordcloud"

# How long a computed cloud stays fresh. News moves in hours, not minutes, and
# rebuilding hits a rate-limited endpoint.
CLOUD_TTL_SECONDS = 3600.0

# Terms carrying no information about *this* ticker: English function words,
# plus the market-news boilerplate that would otherwise dominate every cloud
# ("shares", "stock", "market", "reports"). Kept explicit rather than pulled
# from a stopword package -- the finance half is the half that matters and no
# general list contains it.
_STOPWORDS = {
    # function words
    "a", "about", "after", "again", "all", "also", "am", "an", "and", "any", "are",
    "as", "at", "be", "been", "before", "being", "below", "between", "both", "but",
    "by", "can", "did", "do", "does", "doing", "down", "during", "each", "few",
    "for", "from", "further", "had", "has", "have", "having", "he", "her", "here",
    "hers", "him", "his", "how", "i", "if", "in", "into", "is", "it", "its", "just",
    "me", "more", "most", "my", "no", "nor", "not", "now", "of", "off", "on", "once",
    "only", "or", "other", "our", "out", "over", "own", "same", "she", "should",
    "so", "some", "such", "than", "that", "the", "their", "them", "then", "there",
    "these", "they", "this", "those", "through", "to", "too", "under", "until",
    "up", "very", "was", "we", "were", "what", "when", "where", "which", "while",
    "who", "why", "will", "with", "would", "you", "your",
    # market boilerplate
    "share", "shares", "stock", "stocks", "market", "markets", "trading", "trade",
    "traded", "investor", "investors", "company", "companies", "report", "reports",
    "reported", "says", "said", "new", "news", "today", "week", "day", "year",
    "asx", "nasdaq", "nyse", "ltd", "limited", "inc", "corp", "plc", "group",
    "price", "prices", "update", "updates", "announces", "announced",
}

_TOKEN = re.compile(r"[A-Za-z][A-Za-z'&-]{2,}")


@dataclass
class CloudTerm:
    term: str
    count: int
    # 0..1, relative to the heaviest term -- what a renderer scales type size
    # by, so the caller never has to know the raw counts.
    weight: float


@dataclass
class WordCloud:
    ticker: str
    period: str                 # "daily" | "weekly"
    start: str                  # ISO date, inclusive
    end: str                    # ISO date, inclusive
    documents: int              # headlines + posts the terms came from
    terms: list[CloudTerm] = field(default_factory=list)
    generated_at: str = ""
    # True when the cloud was built from the archive alone because the live
    # endpoints were unreachable. The cloud is still real, just not refreshed.
    stale_sources: bool = False


def _archive_path(ticker: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", ticker.upper())
    return CACHE_DIR / f"{safe}.items.json"


def _cloud_path(ticker: str, period: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", ticker.upper())
    return CACHE_DIR / f"{safe}.{period}.cloud.json"


def _load_archive(ticker: str) -> dict[str, dict]:
    path = _archive_path(ticker)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        logger.warning("word_cloud: unreadable archive %s, starting over", path)
        return {}


def _save_archive(ticker: str, items: dict[str, dict]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        _archive_path(ticker).write_text(json.dumps(items, indent=0))
    except OSError:
        logger.exception("word_cloud: could not write archive for %s", ticker)


def _fetch_items(ticker: str, *, days: int, timeout: float) -> tuple[list[dict], bool]:
    """Live headlines and community posts, as `{id, date, text}` records.

    Returns `(items, reachable)`. `reachable` is False when the endpoints did
    not answer -- distinct from answering with nothing, because the caller
    must not report a network failure as a quiet news week.
    """
    from market_lab.data.news_client import MoomooConnector
    from market_lab.data.router import run_with_timeout

    end = dt.date.today()
    start = end - dt.timedelta(days=days)

    def _work():
        # Construction probes the endpoint, so it belongs inside the budget.
        connector = MoomooConnector()
        if not connector.is_available:
            return None
        found: list[dict] = []
        for item in connector.fetch_news(ticker, start.isoformat(), end.isoformat(), size=60):
            found.append({
                "id": f"news:{getattr(item, 'news_id', '')}",
                "date": str(getattr(item, "publish_time", ""))[:10],
                "text": getattr(item, "title", "") or "",
            })
        try:
            for post in connector.fetch_community_posts(ticker, size=40):
                title = (getattr(post, "title", "") or "").strip()
                body = (getattr(post, "text", "") or "").strip()
                # Community posts routinely repeat the whole post as the
                # title, so concatenating both double-counts every term in
                # every post -- inflating chatter terms 2x against headlines.
                # Keep the longer when one contains the other.
                if title and body and (title in body or body in title):
                    text = body if len(body) >= len(title) else title
                else:
                    text = f"{title} {body}".strip()
                found.append({
                    "id": f"post:{getattr(post, 'post_id', '')}",
                    "date": str(getattr(post, "publish_time", ""))[:10],
                    "text": text,
                })
        except Exception:
            # Community posts are the softer half -- losing them shouldn't
            # cost the headlines already collected.
            logger.warning("word_cloud: community posts failed for %s", ticker)
        return found

    try:
        result = run_with_timeout(_work, timeout_seconds=timeout)
    except Exception as exc:
        logger.warning("word_cloud: sources unreachable for %s: %s", ticker, exc)
        return [], False
    if result is None:
        return [], False
    return result, True


def _count(items: list[dict], ticker: str) -> Counter:
    # The ticker itself and its root appear in nearly every item about it and
    # would swamp the cloud.
    root = ticker.upper().split(".")[0].lower()
    counts: Counter = Counter()
    for item in items:
        for match in _TOKEN.findall(item.get("text", "")):
            term = match.lower().strip("'-&")
            if len(term) < 3 or term in _STOPWORDS or term == root:
                continue
            counts[term] += 1
    return counts


def build_word_cloud(
    ticker: str,
    period: str = "daily",
    *,
    top_n: int = 40,
    timeout: float = 12.0,
    refresh: bool = True,
) -> WordCloud:
    """Term frequencies for `ticker` over the daily or weekly window.

    Args:
        period: "daily" (today) or "weekly" (trailing 7 days).
        refresh: fetch the live sources first. False builds from the archive
            alone -- what the cached API route serves on a hit, and what makes
            the cloud usable while the news service is down.
    """
    if period not in ("daily", "weekly"):
        raise ValueError(f"period must be 'daily' or 'weekly', got {period!r}")

    days = 1 if period == "daily" else 7
    reachable = True

    archive = _load_archive(ticker)
    if refresh:
        fetched, reachable = _fetch_items(ticker, days=7, timeout=timeout)
        if fetched:
            # Keyed by id, so re-fetching the same headline tomorrow doesn't
            # double-count it -- and so the archive keeps items the endpoint
            # has since dropped.
            for item in fetched:
                if item.get("id") and item.get("text"):
                    archive[item["id"]] = item
            _save_archive(ticker, archive)

    end = dt.date.today()
    start = end - dt.timedelta(days=days - 1)
    window = [
        item for item in archive.values()
        if item.get("date") and start.isoformat() <= item["date"] <= end.isoformat()
    ]

    counts = _count(window, ticker)
    top = counts.most_common(top_n)
    heaviest = top[0][1] if top else 1
    cloud = WordCloud(
        ticker=ticker.upper(),
        period=period,
        start=start.isoformat(),
        end=end.isoformat(),
        documents=len(window),
        terms=[CloudTerm(term=t, count=c, weight=round(c / heaviest, 3)) for t, c in top],
        generated_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        stale_sources=not reachable,
    )

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        _cloud_path(ticker, period).write_text(json.dumps(asdict(cloud), indent=2))
    except OSError:
        logger.exception("word_cloud: could not cache cloud for %s", ticker)
    return cloud


def cached_word_cloud(ticker: str, period: str = "daily") -> WordCloud | None:
    """The last cloud written for this ticker/period, if still fresh."""
    import time

    path = _cloud_path(ticker, period)
    if not path.exists():
        return None
    if time.time() - path.stat().st_mtime > CLOUD_TTL_SECONDS:
        return None
    try:
        raw = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    raw["terms"] = [CloudTerm(**t) for t in raw.get("terms", [])]
    return WordCloud(**raw)


def archive_size(ticker: str) -> int:
    """How many distinct items have accumulated for this ticker."""
    return len(_load_archive(ticker))
