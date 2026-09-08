"""Orchestrates the full weekend screener run:

    universe.load_universe()
      -> fundamentals.fetch_many()
      -> filters.apply_filters()
      -> per-ticker OHLCV (data.router.get_ohlcv) + scoring.score_ticker()
         (parallelized, same ThreadPoolExecutor pattern as fundamentals.py
         and asx/model_training.py)
      -> ranked top-K

Each ticker's OHLCV fetch and scoring runs independently and tolerates
failure (a bad symbol or a routing hiccup drops that one ticker, not the
whole run) -- consistent with fundamentals.py's per-ticker error handling.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

import pandas as pd

from market_lab.data.router import get_ohlcv
from market_lab.screener.filters import FundamentalFilters, apply_filters
from market_lab.screener.fundamentals import DEFAULT_CACHE_PATH, DEFAULT_TTL_DAYS, fetch_many
from market_lab.screener.scoring import ScoreBreakdown, ScoreWeights, score_ticker
from market_lab.screener.universe import DEFAULT_UNIVERSE_CONFIG, UniverseTicker, load_universe

DEFAULT_LOOKBACK_DAYS = 380  # ~1 year of daily bars, plus warm-up room for indicators


@dataclass
class ScreenerResult:
    ticker: str
    market: str
    score: ScoreBreakdown
    fundamentals_row: dict
    watchlist: bool = False


def _score_one(ut: UniverseTicker, weights: ScoreWeights, lookback_days: int) -> ScreenerResult | None:
    try:
        df = get_ohlcv(ut.ticker, ktype="daily", lookback_days=lookback_days)
    except Exception:
        return None
    if df is None or df.empty or len(df) < 20:
        return None

    df.columns = [str(c).lower() for c in df.columns]
    try:
        score = score_ticker(df, weights)
    except Exception:
        return None

    return ScreenerResult(ticker=ut.ticker, market=ut.market, score=score, fundamentals_row={}, watchlist=ut.bypass_filters)


def run_screener(
    *,
    universe_config: str = DEFAULT_UNIVERSE_CONFIG,
    filters: FundamentalFilters = FundamentalFilters(),
    weights: ScoreWeights = ScoreWeights(),
    top_k: int = 20,
    universe_limit: int | None = None,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    max_workers: int = 8,
    fundamentals_cache_path=DEFAULT_CACHE_PATH,
    fundamentals_ttl_days: int = DEFAULT_TTL_DAYS,
    force_refresh_fundamentals: bool = False,
) -> list[ScreenerResult]:
    """Run the full screener pipeline and return the top-K results, ranked
    by score descending.

    Args:
        universe_limit: if given, only fetches fundamentals for and scores
            the first N tickers in the resolved universe -- useful for a
            bounded, fast smoke-test run before trusting a full-scale one.

    Watchlist tickers (universe.UniverseTicker.bypass_filters=True, i.e.
    everything in the ASX watchlist CSV) are always included in the
    returned list even if their score falls outside the top-K cutoff --
    `top_k` still bounds how many *non-watchlist* results are returned.
    """
    universe = load_universe(universe_config)
    if universe_limit is not None:
        universe = universe[:universe_limit]
    fundamentals_df = fetch_many(
        universe, cache_path=fundamentals_cache_path, ttl_days=fundamentals_ttl_days,
        max_workers=max_workers, force_refresh=force_refresh_fundamentals,
    )
    passing = apply_filters(fundamentals_df, filters)
    passing_tickers = {row["ticker"] for _, row in passing.iterrows()}
    # Watchlist tickers (bypass_filters=True) are hand-picked and stay tracked
    # regardless of fundamentals -- pass/fail on quality thresholds doesn't
    # drop them, only removing them from the watchlist file does.
    bypass_tickers = {ut.ticker for ut in universe if ut.bypass_filters}
    tickers_to_score = passing_tickers | bypass_tickers
    fundamentals_by_ticker = {
        row["ticker"]: row.to_dict() for _, row in fundamentals_df.iterrows() if row["ticker"] in tickers_to_score
    }

    to_score = [ut for ut in universe if ut.ticker in tickers_to_score]

    results: list[ScreenerResult] = []
    workers = max(1, min(max_workers, len(to_score))) if to_score else 1
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_score_one, ut, weights, lookback_days): ut for ut in to_score}
        for future in as_completed(futures):
            result = future.result()
            if result is not None:
                result.fundamentals_row = fundamentals_by_ticker.get(result.ticker, {})
                results.append(result)

    results.sort(key=lambda r: r.score.total, reverse=True)

    # A watchlist ticker is meant to stay tracked until removed from the
    # watchlist file -- a low score on any given weekend shouldn't silently
    # bump it out of a top-K cutoff the way an ordinary candidate would be.
    top_results = results[:top_k]
    kept_tickers = {r.ticker for r in top_results}
    watchlist_overflow = [r for r in results if r.watchlist and r.ticker not in kept_tickers]
    final = top_results + watchlist_overflow
    final.sort(key=lambda r: r.score.total, reverse=True)
    return final


def results_to_dataframe(results: list[ScreenerResult]) -> pd.DataFrame:
    """Flatten ScreenerResults into a table suitable for the UI/CLI/db."""
    rows = []
    for r in results:
        rows.append({
            "ticker": r.ticker,
            "market": r.market,
            "score": r.score.total,
            "trend_bias": r.score.trend_bias,
            "trend_points": r.score.trend_points,
            "n_active_long_levels": len(r.score.active_long_levels),
            "confluence_points": r.score.confluence_points,
            "profile_shape": r.score.profile_shape,
            "value_area_position": r.score.value_area_position,
            "value_area_points": r.score.value_area_points,
            "rsi": r.score.rsi,
            "rsi_points": r.score.rsi_points,
            "divergence": r.score.divergence,
            "divergence_points": r.score.divergence_points,
            "price": r.fundamentals_row.get("price"),
            "market_cap": r.fundamentals_row.get("market_cap"),
            "sector": r.fundamentals_row.get("sector"),
            "watchlist": r.watchlist,
        })
    return pd.DataFrame(rows)
