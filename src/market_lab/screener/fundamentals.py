"""Fundamentals fetch (market cap, float, EPS, avg $ volume) via yfinance.

One consistent source for both NASDAQ and ASX tickers, even though OHLCV
routing differs between the two markets (see market_lab.data.router) --
fundamentals don't need to since yfinance covers both.

Parquet-cached with a TTL (these don't change intraday, no need to refetch
every run) and ThreadPoolExecutor-parallelized -- the same pattern
asx/model_training.py already uses (_resolve_max_workers/_map_ticker_jobs)
for "run the same per-ticker fetch over a list of symbols" workloads.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from pathlib import Path

import pandas as pd
import yfinance as yf

from market_lab.screener.universe import UniverseTicker

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CACHE_PATH = REPO_ROOT / "scripts" / "outputs" / "screener_cache" / "fundamentals.parquet"
DEFAULT_TTL_DAYS = 7
DEFAULT_MAX_WORKERS = 8


@dataclass
class Fundamentals:
    ticker: str
    market: str
    price: float | None
    market_cap: float | None
    float_shares: float | None
    shares_outstanding: float | None
    trailing_eps: float | None
    forward_eps: float | None
    sector: str | None
    avg_dollar_volume_30d: float | None
    fetched_at: str
    error: str | None = None


def _fetch_one(ut: UniverseTicker) -> Fundamentals:
    now = pd.Timestamp.now(tz="UTC").isoformat()
    try:
        yft = yf.Ticker(ut.ticker)
        info = yft.info or {}
        hist = yft.history(period="1mo", interval="1d")
        avg_dollar_vol = None
        if not hist.empty and "Close" in hist and "Volume" in hist:
            avg_dollar_vol = float((hist["Close"] * hist["Volume"]).mean())

        return Fundamentals(
            ticker=ut.ticker,
            market=ut.market,
            price=info.get("currentPrice") or info.get("regularMarketPrice"),
            market_cap=info.get("marketCap"),
            float_shares=info.get("floatShares"),
            shares_outstanding=info.get("sharesOutstanding"),
            trailing_eps=info.get("trailingEps"),
            forward_eps=info.get("forwardEps"),
            sector=info.get("sector"),
            avg_dollar_volume_30d=avg_dollar_vol,
            fetched_at=now,
        )
    except Exception as exc:  # yfinance raises a variety of exception types per-ticker
        return Fundamentals(
            ticker=ut.ticker, market=ut.market, price=None, market_cap=None, float_shares=None,
            shares_outstanding=None, trailing_eps=None, forward_eps=None, sector=None,
            avg_dollar_volume_30d=None, fetched_at=now, error=str(exc),
        )


def _resolve_max_workers(item_count: int, max_workers: int) -> int:
    return max(1, min(max_workers, item_count))


def _load_cache(cache_path: Path) -> pd.DataFrame:
    if not cache_path.exists():
        return pd.DataFrame(columns=[f.name for f in Fundamentals.__dataclass_fields__.values()])
    return pd.read_parquet(cache_path)


def fetch_many(
    tickers: list[UniverseTicker],
    *,
    cache_path: Path = DEFAULT_CACHE_PATH,
    ttl_days: int = DEFAULT_TTL_DAYS,
    max_workers: int = DEFAULT_MAX_WORKERS,
    force_refresh: bool = False,
) -> pd.DataFrame:
    """Fetch fundamentals for every ticker, reusing cached rows still within
    `ttl_days` unless `force_refresh` is set.

    Returns:
        DataFrame with one row per ticker (Fundamentals' fields), including
        rows where `error` is set (fetch failed) -- callers filter those out
        explicitly rather than have them silently vanish.
    """
    cache_path = Path(cache_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cached = _load_cache(cache_path)

    fresh_cached: dict[str, dict] = {}
    if not force_refresh and not cached.empty:
        cutoff = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=ttl_days)
        fetched_at_parsed = pd.to_datetime(cached["fetched_at"], utc=True, errors="coerce")
        still_fresh = cached[(fetched_at_parsed >= cutoff) & cached["error"].isna()]
        # Keep fetched_at as the original string (not the parsed Timestamp used
        # only for the cutoff comparison) so it stays the same dtype as newly
        # fetched rows' fetched_at -- mixing str and Timestamp in one column
        # makes to_parquet() below fail.
        fresh_cached = {row["ticker"]: row.to_dict() for _, row in still_fresh.iterrows()}

    to_fetch = [ut for ut in tickers if ut.ticker not in fresh_cached]
    fetched_rows: list[dict] = []

    if to_fetch:
        workers = _resolve_max_workers(len(to_fetch), max_workers)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_fetch_one, ut): ut for ut in to_fetch}
            for future in as_completed(futures):
                fetched_rows.append(asdict(future.result()))

    all_rows = list(fresh_cached.values()) + fetched_rows
    result = pd.DataFrame(all_rows)

    # Persist the merged cache (fresh reused rows + newly fetched rows) so
    # the next run within ttl_days doesn't refetch anything in this list.
    if not result.empty:
        merged = pd.concat([cached[~cached["ticker"].isin([r["ticker"] for r in all_rows])], result], ignore_index=True)
        merged.to_parquet(cache_path, index=False)

    return result
