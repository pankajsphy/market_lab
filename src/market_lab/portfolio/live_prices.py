from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Dict, List, Optional

import pandas as pd

from market_lab.data import quote_provider
from market_lab.data.router import OhlcvTimeoutError, get_ohlcv_with_timeout

logger = logging.getLogger(__name__)

fetch_prices_resilient = quote_provider.fetch_prices_resilient
custom_futu_connection_status = quote_provider.futu_connection_status

# Deliberately fetching daily OHLCV (`data.router.get_ohlcv`) rather than a
# live Futu/OpenD quote subscription for both functions below: end-of-day
# closes are precise enough for a portfolio summary (not a real-time
# trading view), and this dashboard has already hit repeated OpenD
# hang/timeout issues on the live-quote path -- OHLCV is the
# already-proven-reliable route.
_PRICE_FETCH_TIMEOUT_SECONDS = 15
_PRICE_FETCH_MAX_WORKERS = 8


def fetch_live_prices(tickers: List[str], timeout: int = 10) -> Dict[str, Optional[float]]:
    del timeout  # Handled internally by the custom provider chain.
    normalized = [str(t).strip().upper() for t in tickers]
    return fetch_prices_resilient(normalized)


def get_connection_status() -> Dict[str, object]:
    return custom_futu_connection_status()


@dataclass(kw_only=True)
class LastAndPrevClose:
    last: Optional[float]
    prev_close: Optional[float]


def _lower_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(c).lower() for c in df.columns]
    return df


def _fetch_daily_closes(ticker: str, lookback_days: int) -> Optional[pd.Series]:
    try:
        df = get_ohlcv_with_timeout(
            ticker, ktype="daily", lookback_days=lookback_days, timeout_seconds=_PRICE_FETCH_TIMEOUT_SECONDS
        )
    except OhlcvTimeoutError:
        return None
    except RuntimeError as exc:  # a gateway refusal for one ticker, e.g. its rate limit
        logger.warning("daily closes unavailable for %s: %s", ticker, exc)
        return None
    if df is None or df.empty:
        return None
    df = _lower_columns(df)
    if "close" not in df.columns:
        return None
    return df["close"].dropna()


def fetch_last_and_prev_close(tickers: List[str]) -> Dict[str, LastAndPrevClose]:
    """Last close and the close before it, per ticker -- what "Day Change"
    needs. Fetched concurrently, each bounded by its own timeout, so one
    stuck symbol can't hold up the rest of the portfolio.

    A ticker with no data, or fewer than 2 daily bars in the lookback
    window (e.g. it only just started trading), gets `None` for whichever
    side it's missing -- as does one whose fetch the gateway refuses, so a
    single bad symbol renders as a missing price, not a failed page.
    """
    normalized = [str(t).strip().upper() for t in tickers]
    if not normalized:
        return {}

    with ThreadPoolExecutor(max_workers=min(_PRICE_FETCH_MAX_WORKERS, len(normalized))) as pool:
        closes_by_ticker = dict(zip(normalized, pool.map(lambda t: _fetch_daily_closes(t, 10), normalized)))

    result: Dict[str, LastAndPrevClose] = {}
    for ticker, closes in closes_by_ticker.items():
        if closes is None or closes.empty:
            result[ticker] = LastAndPrevClose(last=None, prev_close=None)
            continue
        last = float(closes.iloc[-1])
        prev_close = float(closes.iloc[-2]) if len(closes) >= 2 else None
        result[ticker] = LastAndPrevClose(last=last, prev_close=prev_close)
    return result


def fetch_price_history(tickers: List[str], start: str, end: str) -> Dict[str, pd.Series]:
    """Daily close series per ticker over `[start, end]` (ISO dates) --
    what the performance chart's day-by-day ledger replay prices holdings
    against. Fetched concurrently with the same per-ticker timeout
    bounding as `fetch_last_and_prev_close`.

    A ticker whose fetch fails or times out is simply omitted from the
    result rather than raising -- `ledger.compute_portfolio_value_series`
    already treats a missing series as "contributes 0 for that date".
    """
    normalized = [str(t).strip().upper() for t in tickers]
    if not normalized:
        return {}

    start_date = pd.Timestamp(start).date()
    end_date = pd.Timestamp(end).date()
    lookback_days = max((end_date - start_date).days + 1, 1)

    def _fetch(ticker: str) -> Optional[pd.Series]:
        try:
            df = get_ohlcv_with_timeout(
                ticker, ktype="daily", lookback_days=lookback_days, end=end_date,
                timeout_seconds=_PRICE_FETCH_TIMEOUT_SECONDS,
            )
        except OhlcvTimeoutError:
            return None
        except RuntimeError as exc:
            logger.warning("price history unavailable for %s: %s", ticker, exc)
            return None
        if df is None or df.empty:
            return None
        df = _lower_columns(df)
        if "close" not in df.columns:
            return None
        return df["close"].dropna()

    with ThreadPoolExecutor(max_workers=min(_PRICE_FETCH_MAX_WORKERS, len(normalized))) as pool:
        series_by_ticker = dict(zip(normalized, pool.map(_fetch, normalized)))

    return {ticker: series for ticker, series in series_by_ticker.items() if series is not None}
