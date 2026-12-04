"""Find the splits and consolidations behind the tickers in the ledger.

A consolidation changes every share count overnight while the trades keep
their old ones: ZIP.AX's 1-for-5 on 23 Nov 2026 left the ledger holding five
times the shares the broker did, valued at the new price. `PortfolioDB.splits`
records each action and `PortfolioDB.apply_splits` restates the earlier trades;
this module fills that table from yfinance's split history so the next one is
picked up without anyone noticing it first.

Only actions that happened while a ticker was held matter -- after its first
trade, up to today -- and an entry somebody made by hand is never overwritten
by the feed. yfinance is the source because it covers ASX listings, which
moomoo's corporate-action endpoint does not on this account ("Unsupported
quote market").
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date

import pandas as pd

from .contracts import parse_option_symbol
from .db import PortfolioDB

logger = logging.getLogger(__name__)

SYNC_EVERY_SECONDS = 12 * 3600
_last_sync = 0.0
_sync_lock = threading.Lock()


def _yf_splits(ticker: str) -> pd.Series:
    import yfinance as yf

    return yf.Ticker(ticker).splits


def stock_tickers(trades: pd.DataFrame) -> dict[str, str]:
    """Each share ticker in `trades` with its first trade date; option contracts are skipped."""
    out: dict[str, str] = {}
    for ticker, part in trades.groupby(trades["ticker"].str.upper()):
        if parse_option_symbol(ticker.split(".", 1)[-1]) is not None:
            continue
        out[ticker] = str(part["trade_date"].min())
    return out


def sync_from_yfinance(db: PortfolioDB, fetch=None, today: date | None = None) -> list[dict]:
    """Record every split yfinance knows for a traded ticker since its first trade. Returns what was added."""
    today = today or date.today()
    fetch = fetch or _yf_splits     # looked up at call time, so tests can stub the module seam
    existing = {(r.ticker, r.ex_date): r.source for r in db.list_splits().itertuples()}
    added: list[dict] = []
    for ticker, first in stock_tickers(db.list_trades()).items():
        try:
            series = fetch(ticker)
        except Exception:
            logger.exception("splits: yfinance lookup failed for %s", ticker)
            continue
        if series is None or len(series) == 0:
            continue
        for stamp, ratio in series.items():
            ex_date = pd.Timestamp(stamp).strftime("%Y-%m-%d")
            if not (first < ex_date <= today.isoformat()) or not ratio or ratio <= 0 or ratio == 1:
                continue
            if existing.get((ticker, ex_date)) == "manual":
                continue
            if (ticker, ex_date) in existing:
                continue
            note = describe(float(ratio))
            db.upsert_split(ticker=ticker, ex_date=ex_date, ratio=float(ratio), source="yfinance", note=note)
            added.append({"ticker": ticker, "ex_date": ex_date, "ratio": float(ratio), "note": note})
            logger.info("splits: recorded %s %s for %s", note, ex_date, ticker)
    return added


def describe(ratio: float) -> str:
    """0.2 -> '1-for-5 consolidation'; 2.0 -> '2-for-1 split'."""
    if ratio < 1:
        n = 1 / ratio
        return f"1-for-{n:g} consolidation" if abs(n - round(n)) < 1e-6 else f"{ratio:g}-for-1 consolidation"
    return f"{ratio:g}-for-1 split"


def sync_in_background(db: PortfolioDB) -> None:
    """Start a sync at most every SYNC_EVERY_SECONDS, without blocking the caller."""
    global _last_sync
    with _sync_lock:
        if time.monotonic() - _last_sync < SYNC_EVERY_SECONDS and _last_sync:
            return
        _last_sync = time.monotonic()

    def run() -> None:
        try:
            sync_from_yfinance(db)
        except Exception:
            logger.exception("splits: background sync failed")

    threading.Thread(target=run, name="split-sync", daemon=True).start()
