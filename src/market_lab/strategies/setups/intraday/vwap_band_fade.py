"""Session VWAP band fade.

`indicators.vwap_bands(reset_period="D")` is the session-resetting VWAP with
volume-weighted standard-deviation bands. A close outside the upper band is
price stretched well above the session's own volume-weighted average, and the
fade is the bet that it reverts toward it. The level is the band price at that
bar, so the entry is a return to the band rather than a chase of the extension.

Deliberately not the anchored variant (`anchored_vwap_bands`), which
accumulates from one fixed point across every session -- a multi-day mean is
not what an intraday fade is measured against.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.indicators import vwap_bands
from market_lab.core.sessions import split_into_sessions
from market_lab.strategies.trade_level import TradeLevel


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    std_mult: float = 2.0,
    warmup_bars: int = 4,
    max_per_session: int = 2,
) -> list[TradeLevel]:
    """Detect VWAP band fades.

    Args:
        df: intraday OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        std_mult: band width in volume-weighted standard deviations.
        warmup_bars: ignore the first bars of each session, where the running
            standard deviation is computed from a handful of bars and the
            bands are meaninglessly tight.
        max_per_session: cap the levels one session can contribute, so a
            single trending day riding the band doesn't dominate the sample.

    Returns:
        One TradeLevel per qualifying stretch, priced at the band and directed
        back toward VWAP.
    """
    if len(df) < 2:
        return []

    bands = vwap_bands(df["high"], df["low"], df["close"], df["volume"], std_mult=std_mult, reset_period="D")
    positions = {date: i for i, date in enumerate(df.index)}

    levels: list[TradeLevel] = []
    for session in split_into_sessions(df):
        sdf = session.df
        emitted = 0
        for timestamp, bar in sdf.iloc[warmup_bars:].iterrows():
            if emitted >= max_per_session:
                break

            row = bands.loc[timestamp]
            if pd.isna(row["upper"]) or pd.isna(row["lower"]) or row["std"] <= 0:
                continue

            close = float(bar["close"])
            if close > row["upper"]:
                price, direction = float(row["upper"]), "short"
            elif close < row["lower"]:
                price, direction = float(row["lower"]), "long"
            else:
                continue

            bar_atr = atr.iloc[positions[timestamp]]
            if pd.isna(bar_atr) or bar_atr <= 0:
                continue

            levels.append(
                TradeLevel(
                    timestamp=timestamp,
                    price=price,
                    direction=direction,
                    setup_kind="vwap_band_fade",
                    window_start=sdf.index[0],
                    window_end=timestamp,
                    metadata={
                        "session_date": str(session.date),
                        "vwap": float(row["vwap"]),
                        "band_std_mult": std_mult,
                        "stretch_atr": abs(close - float(row["vwap"])) / bar_atr,
                    },
                )
            )
            emitted += 1

    return levels
