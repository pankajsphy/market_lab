#!/usr/bin/env python3
"""Resilient quote helpers for moomoo/futu with graceful fallback behavior."""

from __future__ import annotations

import csv
import os
import socket
from io import StringIO
from typing import Dict, List, Optional

import requests


def _futu_endpoint() -> tuple[str, int]:
    """FUTU_OPEND_HOST/PORT when set; otherwise whichever OpenD is up (data.gateway)."""
    if os.getenv("FUTU_OPEND_PORT"):
        return os.getenv("FUTU_OPEND_HOST", "127.0.0.1"), int(os.environ["FUTU_OPEND_PORT"])
    from market_lab.data.gateway import quote_endpoint

    return quote_endpoint()


def futu_connection_status() -> Dict[str, object]:
    host, port = _futu_endpoint()
    return {
        "host": host,
        "port": port,
        "reachable": _is_port_open(host, port),
    }


def _is_port_open(host: str, port: int, timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _futu_symbol_candidates(ticker: str) -> List[str]:
    t = ticker.upper().strip()
    if t.startswith(("US.", "HK.", "SH.", "SZ.", "AU.")):
        return [t]
    if t.endswith(".AX"):
        return [f"AU.{t[:-3]}"]
    return [f"AU.{t}", f"US.{t}"]


def _extract_price_from_df(df) -> Optional[float]:
    if df is None or getattr(df, "empty", False):
        return None
    for col in ("last_price", "cur_price", "nominal_price"):
        if col in df.columns:
            val = df.iloc[0][col]
            try:
                if val is not None:
                    return float(val)
            except Exception:
                pass
    return None


def fetch_prices_futu(tickers: List[str], host: Optional[str] = None, port: Optional[int] = None) -> Dict[str, Optional[float]]:
    prices: Dict[str, Optional[float]] = {t: None for t in tickers}
    if not host or not port:
        host, port = _futu_endpoint()

    if not _is_port_open(host, port):
        return prices

    from futu import OpenQuoteContext, RET_OK

    quote_ctx = None
    try:
        quote_ctx = OpenQuoteContext(host=host, port=port)
        for ticker in tickers:
            for candidate in _futu_symbol_candidates(ticker):
                ret, data = quote_ctx.get_market_snapshot([candidate])
                if ret != RET_OK or data is None or getattr(data, "empty", False):
                    ret, data = quote_ctx.get_stock_quote([candidate])
                if ret != RET_OK:
                    continue
                price = _extract_price_from_df(data)
                if price is not None:
                    prices[ticker] = price
                    break
        return prices
    except Exception:
        return prices
    finally:
        if quote_ctx is not None:
            quote_ctx.close()


def _stooq_symbol(ticker: str) -> str:
    t = ticker.upper().strip()
    if t.endswith(".AX"):
        return t[:-3].lower() + ".au"
    if "." not in t:
        return t.lower() + ".us"
    return t.lower()


def fetch_prices_stooq(tickers: List[str], timeout: int = 10) -> Dict[str, Optional[float]]:
    prices: Dict[str, Optional[float]] = {t: None for t in tickers}
    for ticker in tickers:
        response = requests.get(
            "https://stooq.com/q/l/",
            params={"s": _stooq_symbol(ticker), "f": "sd2t2ohlcv", "h": "", "e": "csv"},
            timeout=timeout,
        )
        if response.status_code != 200:
            continue
        reader = csv.DictReader(StringIO(response.text))
        row = next(reader, None)
        if not row:
            continue
        close_raw = row.get("Close")
        if close_raw and close_raw != "N/D":
            try:
                prices[ticker] = float(close_raw)
            except ValueError:
                pass
    return prices


def fetch_prices_yfinance(tickers: List[str]) -> Dict[str, Optional[float]]:
    prices: Dict[str, Optional[float]] = {t: None for t in tickers}
    try:
        import yfinance as yf
    except Exception:
        return prices

    for ticker in tickers:
        candidates = [ticker] if ticker.upper().endswith(".AX") else [f"{ticker}.AX", ticker]
        for symbol in candidates:
            try:
                info = yf.Ticker(symbol).fast_info
                for key in ("lastPrice", "regularMarketPrice", "previousClose"):
                    val = info.get(key)
                    if val is not None:
                        prices[ticker] = float(val)
                        break
                if prices[ticker] is not None:
                    break
            except Exception:
                continue
    return prices


def fetch_prices_resilient(tickers: List[str]) -> Dict[str, Optional[float]]:
    prices = fetch_prices_futu(tickers)

    unresolved = [t for t, p in prices.items() if p is None]
    if unresolved:
        prices.update(fetch_prices_yfinance(unresolved))

    unresolved = [t for t, p in prices.items() if p is None]
    if unresolved:
        prices.update(fetch_prices_stooq(unresolved))

    return prices
