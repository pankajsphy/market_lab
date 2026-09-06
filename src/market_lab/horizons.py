"""Trading horizons: what "intraday" and "swing" mean, in one place.

A setup's hit rate is not a property of the setup alone -- it is a property
of the setup *plus* the bars it was measured on and how long a trade was
allowed to run. Measuring an opening-range break on daily bars, or holding a
Volume Accumulation level for three bars, answers a question nobody asked.
So the sweep, the backtest skill and the probability DB all read their
ktype/lookback/hold rules from here rather than each picking their own, and
a stored row's `horizon` says exactly which question it answers.

The two that matter are `intraday` (session-anchored, flat by the close) and
`swing` (multi-day holds on daily bars). `scalp` and `position` are the same
two ideas pushed a rung finer and a rung coarser.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from market_lab.data.router import max_lookback_days


@dataclass(frozen=True)
class Horizon:
    key: str
    ktype: str
    lookback_days: int
    max_wait_bars: int  # give up waiting for the entry fill after this many bars
    max_hold_bars: int  # force-close at market after this many bars in the trade
    flat_at_session_close: bool  # intraday horizons never hold overnight
    atr_window: int = 14
    note: str = ""  # set by resolve() when a market forced a change


# max_hold_bars for the intraday horizons is one full session's worth of bars
# (26 x 15min, 78 x 5min covers the 6.5h US session), so a trade can use the
# whole day but never carries into the next one -- `flat_at_session_close`
# closes it at the bell regardless.
HORIZONS: dict[str, Horizon] = {
    "scalp": Horizon(
        key="scalp", ktype="5min", lookback_days=55,
        max_wait_bars=6, max_hold_bars=78, flat_at_session_close=True,
    ),
    "intraday": Horizon(
        key="intraday", ktype="15min", lookback_days=180,
        max_wait_bars=8, max_hold_bars=26, flat_at_session_close=True,
    ),
    "swing": Horizon(
        key="swing", ktype="daily", lookback_days=730,
        max_wait_bars=20, max_hold_bars=40, flat_at_session_close=False,
    ),
    "position": Horizon(
        key="position", ktype="daily", lookback_days=1825,
        max_wait_bars=30, max_hold_bars=120, flat_at_session_close=False,
    ),
}

INTRADAY_HORIZONS = ("scalp", "intraday")
SWING_HORIZONS = ("swing", "position")


def resolve(horizon_key: str, market: str = "US") -> Horizon:
    """The horizon `horizon_key`, adjusted to what `market` can actually serve.

    US/HK/CN symbols go through OpenD, which serves months of intraday
    history. ASX symbols go through yfinance, which serves ~40 sessions of
    5m/15m bars and nothing older -- so an `intraday` sweep of an ASX name
    is measured over a much smaller sample than the same sweep of a US name.
    That shrinkage is recorded in the returned Horizon's `note` so it can
    travel with the number into the results table, rather than being
    discovered later as an unexplained difference in sample size.

    Raises:
        KeyError: if `horizon_key` isn't a known horizon.
    """
    if horizon_key not in HORIZONS:
        available = ", ".join(HORIZONS)
        raise KeyError(f"Unknown horizon '{horizon_key}'. Available: {available}")

    horizon = HORIZONS[horizon_key]
    cap = max_lookback_days(market, horizon.ktype)
    if cap is None or horizon.lookback_days <= cap:
        return horizon

    return replace(
        horizon,
        lookback_days=cap,
        note=(
            f"{market} serves at most ~{cap} days of {horizon.ktype} bars "
            f"(requested {horizon.lookback_days}) -- expect a smaller sample"
        ),
    )


def list_horizons() -> list[Horizon]:
    return list(HORIZONS.values())
