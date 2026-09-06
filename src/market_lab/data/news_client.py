"""
Moomoo news and sentiment connector.

Uses the public Moomoo news search HTTP API (https://ai-news-search.moomoo.com)
to fetch stock-specific news articles, score their sentiment, and produce
daily feature rows that can be joined into the training pipeline.

No Futu OpenD gateway required.
"""

import html
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd
import numpy as np
import requests


_BASE_URL = "https://ai-news-search.moomoo.com"
_HEADERS = {"User-Agent": "moomoo-news-search/0.0.2 (Skill)"}

# Posts that carry no view. Filtering these before counting is what stops a
# wall of "🚀🚀🚀" and "to the moon" from reading as bullish conviction.
_FILLER = {
    "moon", "buy", "sell", "hold", "nice", "lol", "wow", "ok", "okay",
    "up", "down", "yes", "no", "good", "bad", "same", "lmao", "hmm", "thanks",
    "rocket", "yolo", "lets", "go", "come", "on", "wtf", "omg", "haha",
}
# Stripped before the filler test, so "to the moon" is judged on "moon" alone
# rather than surviving on the word "the".
_STOPWORDS = {"a", "an", "and", "the", "to", "is", "it", "this", "that", "of", "for", "in", "im", "i"}
_MIN_SUBSTANTIVE_WORDS = 3


def _parse_epoch(value) -> datetime:
    """A Moomoo `publish_time` as a datetime -- seconds or milliseconds.

    The API returns it as a string on the feed endpoint and an int on others,
    in seconds normally but occasionally in milliseconds; the vendor skill
    documents the >1e12 test used here.
    """
    try:
        ts = float(value)
    except (TypeError, ValueError):
        return datetime.min
    if ts > 1e12:
        ts /= 1000
    try:
        return datetime.fromtimestamp(ts)
    except (OverflowError, OSError, ValueError):
        return datetime.min


def _is_substantive(text: str) -> bool:
    """Whether a post says anything at all.

    A post has to be more than a handful of words *and* have at least one word
    that is neither filler nor a stopword -- "to the moon" fails on the second
    test even though it passes the first.
    """
    cleaned = re.sub(r"[^\w\s]", " ", (text or "")).strip().lower()
    words = [w for w in cleaned.split() if w]
    if len(words) < _MIN_SUBSTANTIVE_WORDS:
        return False
    return bool(set(words) - _FILLER - _STOPWORDS)


@dataclass
class MoomooNewsItem:
    """A single news article from the Moomoo news API."""
    news_id: str
    title: str
    publish_time: datetime
    url: str
    news_type: int  # 1=news, 2=notice, 3=research


@dataclass
class MoomooCommunityPost:
    """A single retail-community post from the Moomoo stock feed.

    A different thing from a news article and worth keeping separate: an
    article is something that happened, a post is somebody's opinion about it.
    """
    post_id: str
    title: str
    text: str
    publish_time: datetime
    url: str


class MoomooConnector:
    """
    Fetches stock news from Moomoo's public HTTP API and produces
    per-day sentiment feature rows for use in the ML pipeline.

    Cache is stored under scripts/outputs/moomoo_cache/ (gitignored) as
    parquet files, relative to the repo root -- not next to this module,
    since `data/` is a library location, not a place for runtime artifacts.
    No Futu OpenD gateway required.
    """

    def __init__(self, cache_dir: Optional[str] = None, request_delay: float = 0.3):
        default_cache = Path(__file__).resolve().parents[3] / "scripts" / "outputs" / "moomoo_cache"
        self.cache_dir = Path(cache_dir or default_cache)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.request_delay = request_delay
        self.is_available = self._check_api()

    def _check_api(self) -> bool:
        try:
            resp = requests.get(
                f"{_BASE_URL}/news_search",
                params={"keyword": "NAB", "size": 1, "news_type": 1, "lang": "en"},
                headers=_HEADERS,
                timeout=8,
            )
            # code 0 = success with results; treat any 200 as available (code 1 = empty result, still OK)
            return resp.status_code == 200
        except Exception as e:
            print(f"⚠️  Moomoo news API unavailable: {e}")
            return False

    def _strip_html(self, text: str) -> str:
        """Tags removed and HTML entities decoded.

        The community feed double-escapes non-ASCII ("&#33521;" for a CJK
        character), so unescaping is not cosmetic -- without it a Chinese-
        language post reaches the sentiment scorer as a string of digits.
        """
        return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()

    def _normalize_ticker(self, ticker: str) -> str:
        company_hints = {
            "NAB.AX": "National Australia Bank NAB",
            "CBA.AX": "Commonwealth Bank Australia CBA",
            "WBC.AX": "Westpac WBC",
            "ANZ.AX": "ANZ Bank Australia",
            "MQG.AX": "Macquarie Group MQG",
            "TLS.AX": "Telstra TLS",
            "BHP.AX": "BHP Group",
            "RIO.AX": "Rio Tinto RIO",
        }
        return company_hints.get(ticker, ticker.replace(".AX", ""))

    def fetch_news(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
        size: int = 50,
        news_types: Optional[List[int]] = None,
    ) -> List[MoomooNewsItem]:
        """
        Fetch news articles for a ticker between start_date and end_date.

        Args:
            ticker: e.g. 'NAB.AX'
            start_date: 'YYYY-MM-DD'
            end_date: 'YYYY-MM-DD'
            size: max articles per news_type (capped at 50)
            news_types: list of types; default [1, 2] (news + notices)

        Returns:
            List of MoomooNewsItem filtered to the date window.
        """
        if news_types is None:
            news_types = [1, 2]

        keyword = self._normalize_ticker(ticker)
        start_dt = datetime.strptime(start_date, "%Y-%m-%d")
        end_dt = datetime.strptime(end_date, "%Y-%m-%d").replace(hour=23, minute=59, second=59)

        articles: List[MoomooNewsItem] = []
        for news_type in news_types:
            try:
                resp = requests.get(
                    f"{_BASE_URL}/news_search",
                    params={
                        "keyword": keyword,
                        "size": min(size, 50),
                        "news_type": news_type,
                        "lang": "en",
                        "sort_type": 2,
                    },
                    headers=_HEADERS,
                    timeout=10,
                )
                data = resp.json()
                if data.get("code") != 0:
                    continue

                for item in data.get("data", []):
                    ts = int(item.get("publish_time", 0))
                    pub_dt = datetime.fromtimestamp(ts) if ts > 1e9 else datetime.fromtimestamp(ts / 1000)
                    if start_dt <= pub_dt <= end_dt:
                        articles.append(MoomooNewsItem(
                            news_id=item.get("news_id", ""),
                            title=self._strip_html(item.get("title", "")),
                            publish_time=pub_dt,
                            url=item.get("url", ""),
                            news_type=news_type,
                        ))

                time.sleep(self.request_delay)
            except Exception as e:
                print(f"  ⚠️  Error fetching news_type={news_type} for {ticker}: {e}")

        return articles

    def fetch_community_posts(
        self,
        ticker: str,
        size: int = 30,
        timeout: int = 10,
    ) -> List[MoomooCommunityPost]:
        """Recent community/feed posts for `ticker`, newest first.

        Covers the half of this API `fetch_news` does not: `/news_search`
        returns published articles, `/stock_feed` returns what retail traders
        are saying about them. Verified against the live endpoint.

        Low-quality posts (emoji-only, pure filler, near-empty text) are
        dropped here rather than by the caller, so every consumer counts the
        same population -- the same mandatory filtering step the
        `moomoo-comment-sentiment` skill specifies.

        Args:
            ticker: e.g. 'NVDA' or 'NAB.AX'; normalised the same way as news.
            size: posts to request, clamped to the API's 1-50.
        """
        try:
            resp = requests.get(
                f"{_BASE_URL}/stock_feed",
                params={"keyword": self._normalize_ticker(ticker), "size": max(1, min(size, 50))},
                headers={"User-Agent": "moomoo-comment-sentiment/0.0.2 (Skill)"},
                timeout=timeout,
            )
            data = resp.json()
        except Exception as e:
            print(f"⚠️  Moomoo community feed unavailable: {e}")
            return []

        if data.get("code") != 0:
            return []

        posts: List[MoomooCommunityPost] = []
        for item in data.get("data", []) or []:
            title = self._strip_html(item.get("title", ""))
            text = self._strip_html(item.get("desc", ""))
            if not _is_substantive(f"{title} {text}"):
                continue

            posts.append(MoomooCommunityPost(
                post_id=str(item.get("id", "")),
                title=title,
                text=text,
                publish_time=_parse_epoch(item.get("publish_time")),
                url=item.get("url", ""),
            ))

        time.sleep(self.request_delay)
        return posts

    def _score_sentiment(self, articles: List[MoomooNewsItem]) -> Dict[str, float]:
        """Score sentiment on a list of articles using VADER + TextBlob."""
        if not articles:
            return {
                "moomoo_article_count": 0,
                "moomoo_avg_sentiment": np.nan,
                "moomoo_sentiment_std": np.nan,
                "moomoo_bullish_ratio": np.nan,
                "moomoo_vader_avg": np.nan,
                "moomoo_notice_count": 0,
            }

        try:
            from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer  # type: ignore
            from textblob import TextBlob  # type: ignore
        except ImportError:
            return {
                "moomoo_article_count": len(articles),
                "moomoo_avg_sentiment": np.nan,
                "moomoo_sentiment_std": np.nan,
                "moomoo_bullish_ratio": np.nan,
                "moomoo_vader_avg": np.nan,
                "moomoo_notice_count": sum(1 for a in articles if a.news_type == 2),
            }

        vader = SentimentIntensityAnalyzer()
        scores = []
        vader_scores = []
        for art in articles:
            v = vader.polarity_scores(art.title)["compound"]
            tb = float(TextBlob(art.title).sentiment.polarity)
            scores.append((v + tb) / 2)
            vader_scores.append(v)

        scores_arr = np.array(scores)
        return {
            "moomoo_article_count": len(articles),
            "moomoo_avg_sentiment": float(np.mean(scores_arr)),
            "moomoo_sentiment_std": float(np.std(scores_arr)),
            "moomoo_bullish_ratio": float(np.mean(scores_arr > 0.05)),
            "moomoo_vader_avg": float(np.mean(vader_scores)),
            "moomoo_notice_count": sum(1 for a in articles if a.news_type == 2),
        }

    def _get_cache_path(self, ticker: str) -> Path:
        return self.cache_dir / f"{ticker.replace('.', '_')}_daily_features.parquet"

    def _load_cache(self, ticker: str) -> Optional[pd.DataFrame]:
        path = self._get_cache_path(ticker)
        if not path.exists():
            return None
        try:
            return pd.read_parquet(path)
        except Exception:
            return None

    def _save_cache(self, ticker: str, df: pd.DataFrame):
        try:
            existing = self._load_cache(ticker)
            if existing is not None:
                df = pd.concat([existing, df]).drop_duplicates(subset=["ticker", "date"], keep="last")
            df.to_parquet(self._get_cache_path(ticker), index=False)
        except Exception as e:
            print(f"  ⚠️  Cache write error for {ticker}: {e}")

    def fetch_daily_features(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
        use_cache: bool = True,
        window_days: int = 2,
    ) -> pd.DataFrame:
        """
        Build one feature row per calendar date in [start_date, end_date].

        For each date, fetches all articles published in a ±window_days window
        and scores their aggregate sentiment.

        Columns: ticker, date, moomoo_article_count, moomoo_avg_sentiment,
                 moomoo_sentiment_std, moomoo_bullish_ratio, moomoo_vader_avg,
                 moomoo_notice_count
        """
        if not self.is_available:
            nan_row = {
                "moomoo_article_count": 0,
                "moomoo_avg_sentiment": np.nan,
                "moomoo_sentiment_std": np.nan,
                "moomoo_bullish_ratio": np.nan,
                "moomoo_vader_avg": np.nan,
                "moomoo_notice_count": 0,
            }
            return pd.DataFrame([
                {"ticker": ticker, "date": d.strftime("%Y-%m-%d"), **nan_row}
                for d in pd.date_range(start=start_date, end=end_date, freq="D")
            ])

        if use_cache:
            cached = self._load_cache(ticker)
            if cached is not None:
                all_dates = {d.strftime("%Y-%m-%d") for d in pd.date_range(start_date, end_date)}
                if all_dates.issubset(set(cached["date"])):
                    mask = (cached["date"] >= start_date) & (cached["date"] <= end_date)
                    return cached[mask].reset_index(drop=True)

        # Fetch a broad window covering the full range + buffer
        fetch_start = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=window_days)).strftime("%Y-%m-%d")
        fetch_end = (datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=window_days)).strftime("%Y-%m-%d")
        all_articles = self.fetch_news(ticker, fetch_start, fetch_end, size=50)

        rows = []
        for date in pd.date_range(start=start_date, end=end_date, freq="D"):
            date_str = date.strftime("%Y-%m-%d")
            win_start = (date - timedelta(days=window_days)).to_pydatetime().replace(tzinfo=None)
            win_end = (date + timedelta(days=window_days)).to_pydatetime().replace(tzinfo=None)
            window_articles = [a for a in all_articles if win_start <= a.publish_time <= win_end]
            rows.append({"ticker": ticker, "date": date_str, **self._score_sentiment(window_articles)})

        df = pd.DataFrame(rows)
        if use_cache and not df.empty:
            self._save_cache(ticker, df)
        return df

    def fetch_batch_features(
        self,
        tickers: List[str],
        start_date: str,
        end_date: str,
        use_cache: bool = True,
        window_days: int = 2,
    ) -> pd.DataFrame:
        """
        Fetch daily Moomoo features for multiple tickers.

        Returns combined DataFrame keyed by (ticker, date).
        """
        results = []
        for ticker in tickers:
            print(f"  Fetching Moomoo features for {ticker}...")
            try:
                df = self.fetch_daily_features(ticker, start_date, end_date, use_cache=use_cache, window_days=window_days)
                results.append(df)
            except Exception as e:
                print(f"  ⚠️  Error fetching {ticker}: {e}")
        return pd.concat(results, ignore_index=True) if results else pd.DataFrame()
