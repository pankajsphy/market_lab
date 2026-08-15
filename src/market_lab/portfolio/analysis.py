"""Portfolio analysis helpers.

Wraps the three moomoo anomaly skills (technical, capital, derivatives) and
exposes a convenience `analyse_portfolio` function that runs all three for
every position currently held in a PortfolioDB instance.
"""

from __future__ import annotations

import os
from typing import Dict, List, Optional

import pandas as pd

from market_lab.data import quote_provider as qp


# ---------------------------------------------------------------------------
# Futu symbol normalisation (ASX → AU., bare → US.)
# ---------------------------------------------------------------------------

def _to_futu_symbol(ticker: str) -> str:
    """Convert a portfolio ticker to a Futu-qualified symbol."""
    t = ticker.upper().strip()
    if t.startswith(("US.", "HK.", "SH.", "SZ.", "AU.")):
        return t
    if t.endswith(".AX"):
        return f"AU.{t[:-3]}"
    return f"US.{t}"


# ---------------------------------------------------------------------------
# Futu context helper
# ---------------------------------------------------------------------------

def _open_quote_ctx(host: Optional[str] = None, port: Optional[int] = None):
    status = qp.futu_connection_status()
    if not status.get("reachable"):
        raise ConnectionError(
            f"OpenD not reachable at {status['host']}:{status['port']}. "
            "Start OpenD and retry."
        )
    from futu import OpenQuoteContext
    h = host or os.getenv("FUTU_OPEND_HOST", "127.0.0.1")
    p = port or int(os.getenv("FUTU_OPEND_PORT", "11111"))
    return OpenQuoteContext(host=h, port=p)


# ---------------------------------------------------------------------------
# Individual anomaly fetchers
# ---------------------------------------------------------------------------

def get_technical_anomaly(
    futu_symbol: str,
    *,
    time_range: int = 7,
    indicator_filters: Optional[List[str]] = None,
    language_id: int = 2,
) -> pd.DataFrame:
    """Return technical-indicator anomaly data for one symbol."""
    from futu import RET_OK
    ctx = _open_quote_ctx()
    try:
        ret, data = ctx.get_technical_unusual(
            futu_symbol,
            time_range=time_range,
            indicator_filters=indicator_filters,
            language_id=language_id,
        )
    finally:
        ctx.close()
    if ret != RET_OK or data is None or getattr(data, "empty", True):
        return pd.DataFrame()
    df = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    df.insert(0, "ticker", futu_symbol)
    df.insert(1, "signal_type", "technical")
    return df


def get_capital_anomaly(
    futu_symbol: str,
    *,
    time_range: int = 7,
    analysis_dimensions: Optional[List[str]] = None,
    language_id: int = 2,
) -> pd.DataFrame:
    """Return capital-flow anomaly data for one symbol."""
    from futu import RET_OK
    ctx = _open_quote_ctx()
    try:
        ret, data = ctx.get_financial_unusual(
            futu_symbol,
            time_range=time_range,
            analysis_dimensions=analysis_dimensions,
            language_id=language_id,
        )
    finally:
        ctx.close()
    if ret != RET_OK or data is None or getattr(data, "empty", True):
        return pd.DataFrame()
    df = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    df.insert(0, "ticker", futu_symbol)
    df.insert(1, "signal_type", "capital")
    return df


def get_derivatives_anomaly(
    futu_symbol: str,
    *,
    time_range: int = 7,
    analysis_dimensions: Optional[List[str]] = None,
    language_id: int = 2,
) -> pd.DataFrame:
    """Return derivatives anomaly data for one symbol."""
    from futu import RET_OK
    ctx = _open_quote_ctx()
    try:
        ret, data = ctx.get_derivative_unusual(
            futu_symbol,
            time_range=time_range,
            analysis_dimensions=analysis_dimensions,
            language_id=language_id,
        )
    finally:
        ctx.close()
    if ret != RET_OK or data is None or getattr(data, "empty", True):
        return pd.DataFrame()
    df = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    df.insert(0, "ticker", futu_symbol)
    df.insert(1, "signal_type", "derivatives")
    return df


# ---------------------------------------------------------------------------
# Portfolio-level analysis
# ---------------------------------------------------------------------------

def analyse_positions(
    tickers: List[str],
    *,
    time_range: int = 7,
    signals: List[str] = ("technical", "capital", "derivatives"),
    language_id: int = 2,
) -> pd.DataFrame:
    """Run requested anomaly signals across a list of portfolio tickers.

    Args:
        tickers:     Portfolio ticker list, e.g. ["CBA.AX", "NAB.AX"].
        time_range:  Look-back window in natural days (default 7).
        signals:     Which anomaly types to fetch; subset of
                     {"technical", "capital", "derivatives"}.
        language_id: 0=简中, 1=繁中, 2=English, 4=Thai, 5=Japanese.

    Returns:
        A combined DataFrame with columns [ticker, signal_type, ...].
        Returns an empty DataFrame when OpenD is unreachable.
    """
    futu_symbols = {t: _to_futu_symbol(t) for t in tickers}

    # Validate connectivity once before looping.
    if not qp.futu_connection_status().get("reachable"):
        print("OpenD unreachable – skipping anomaly analysis.")
        return pd.DataFrame()

    frames: List[pd.DataFrame] = []

    for ticker, symbol in futu_symbols.items():
        print(f"  {ticker} ({symbol})", end="")
        try:
            if "technical" in signals:
                df = get_technical_anomaly(symbol, time_range=time_range, language_id=language_id)
                if not df.empty:
                    df["ticker"] = ticker
                    frames.append(df)

            if "capital" in signals:
                df = get_capital_anomaly(symbol, time_range=time_range, language_id=language_id)
                if not df.empty:
                    df["ticker"] = ticker
                    frames.append(df)

            if "derivatives" in signals:
                df = get_derivatives_anomaly(symbol, time_range=time_range, language_id=language_id)
                if not df.empty:
                    df["ticker"] = ticker
                    frames.append(df)

            print(" ✓")
        except Exception as exc:
            print(f" ✗ ({exc})")

    if not frames:
        return pd.DataFrame()

    combined = pd.concat(frames, ignore_index=True)
    # Bring ticker/signal_type to front regardless of how sub-DFs are ordered.
    front = [c for c in ("ticker", "signal_type") if c in combined.columns]
    rest = [c for c in combined.columns if c not in front]
    return combined[front + rest]


def analyse_portfolio(db, *, time_range: int = 7, signals=("technical", "capital", "derivatives"), language_id: int = 2) -> pd.DataFrame:
    """Convenience wrapper: read tickers from a PortfolioDB and run analysis.

    Args:
        db:          A PortfolioDB instance.
        time_range:  Look-back window in natural days.
        signals:     Anomaly types to check.
        language_id: Response language.

    Returns:
        Combined anomaly DataFrame or empty DataFrame.
    """
    positions = db.get_positions()
    if positions.empty:
        print("No positions found.")
        return pd.DataFrame()

    tickers = positions["ticker"].tolist()
    print(f"Analysing {len(tickers)} position(s) over the last {time_range} day(s)…")
    return analyse_positions(tickers, time_range=time_range, signals=signals, language_id=language_id)
