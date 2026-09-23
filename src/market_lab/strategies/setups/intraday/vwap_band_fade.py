"""Session VWAP band fade.

`indicators.vwap_bands(reset_period="D")` is the session-resetting VWAP with
volume-weighted standard-deviation bands. A close outside the upper band is
price stretched well above the session's own volume-weighted average, and the
fade is the bet that it reverts toward it. The level is the band price at that
bar, so the entry is a return to the band rather than a chase of the extension.

Deliberately not the anchored variant (`anchored_vwap_bands`), which
accumulates from one fixed point across every session -- a multi-day mean is
not what an intraday fade is measured against.

`trigger` selects between two readings of the same band, and the distinction
is the one BigBeluga's "Session VWAP Profile & Candle Delta" draws:

- `"close_outside"` (the default) is an *extension* -- the bar closed beyond
  the band and the fade bets on reversion.
- `"failed_probe"` is a *rejection* -- the bar traded beyond the band and
  closed back inside it, which is the script's `upperSignal`/`lowerSignal`
  and, verb for verb, `initial_balance_failure`'s rule with the initial
  balance swapped for a VWAP envelope.

The default stays `"close_outside"` because every stored measurement of this
setup is a measurement of that rule -- `setup_stats` has no column recording
which detector produced a row, so flipping the default would silently
redefine 6,169 existing trades. Same reasoning as `min_momentum_atr` on
`opening_range_break_retest`.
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
    trigger: str = "close_outside",
    min_probe_atr_mult: float = 0.0,
    cooldown_bars: int = 0,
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
        trigger: `"close_outside"` (default) or `"failed_probe"` -- see the
            module docstring. The default is load-bearing for comparability
            with every stored measurement.
        min_probe_atr_mult: for `"failed_probe"` only, how far beyond the
            band the bar must trade before the rejection counts. Borrowed
            from `initial_balance_failure`: without it, a one-tick poke
            counts as a rejected extension. The Pine script has no such
            filter at all.
        cooldown_bars: minimum bars between emitted levels. The script's
            `(bar_index - lastSignalBar) >= 10`. Distinct from
            `max_per_session`, which caps a session's count but does not
            space the levels out within it.

    Returns:
        One TradeLevel per qualifying stretch, priced at the band and directed
        back toward VWAP.
    """
    if trigger not in ("close_outside", "failed_probe"):
        raise ValueError("trigger must be 'close_outside' or 'failed_probe'")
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
            bar_atr = atr.iloc[positions[timestamp]]
            if pd.isna(bar_atr) or bar_atr <= 0:
                continue

            upper, lower = float(row["upper"]), float(row["lower"])
            probe = min_probe_atr_mult * float(bar_atr)
            if trigger == "close_outside":
                if close > upper:
                    price, direction = upper, "short"
                elif close < lower:
                    price, direction = lower, "long"
                else:
                    continue
            else:
                # Traded beyond the band and closed back inside it.
                if float(bar["high"]) >= upper + probe and close < upper:
                    price, direction = upper, "short"
                elif float(bar["low"]) <= lower - probe and close > lower:
                    price, direction = lower, "long"
                else:
                    continue

            here = positions[timestamp]
            if cooldown_bars and levels and (here - positions[levels[-1].timestamp]) < cooldown_bars:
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
                        # Kept so a stored trade can be re-sliced by which
                        # reading of the band produced it.
                        "trigger": trigger,
                        "probe_atr": (
                            (max(float(bar["high"]) - upper, lower - float(bar["low"])) / bar_atr)
                            if trigger == "failed_probe" else None
                        ),
                    },
                )
            )
            emitted += 1

    return levels
