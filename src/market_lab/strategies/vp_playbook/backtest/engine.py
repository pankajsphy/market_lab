"""Bar-by-bar trade simulation: walk each TradeLevel forward to its entry
(the first bar, after the level became known, whose range touches the
level's price -- "no need to wait for any sort of confirmation," per the
book), then apply an exit rule from `exit_rules.py` bar by bar until it
exits or the data runs out.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import pandas as pd

from market_lab.core.sessions import split_into_sessions
from market_lab.scanning.risk import fixed_distance
from ..setups.base import TradeLevel
from .exit_rules import Exit, ExitState, FixedExitRule, entry_bar_exit

StopFn = Callable[[pd.DataFrame, pd.Series, TradeLevel, float], float]
TargetFn = Callable[[pd.DataFrame, pd.Series, TradeLevel, float], float]


def default_stop_fn(df: pd.DataFrame, atr: pd.Series, level: TradeLevel, entry_price: float, *, atr_mult: float = 1.0) -> float:
    """Fixed ATR-based Stop-loss: `atr_mult` * ATR (at the entry bar) away
    from the entry, against the trade direction.
    """
    entry_atr = atr.loc[level.timestamp]
    distance = fixed_distance(entry_atr, atr_mult)
    return entry_price - distance if level.direction == "long" else entry_price + distance


def default_target_fn(df: pd.DataFrame, atr: pd.Series, level: TradeLevel, entry_price: float, *, atr_mult: float = 1.0) -> float:
    """Fixed ATR-based Profit Target: `atr_mult` * ATR (at the entry bar)
    away from the entry, in the trade direction -- a 1:1 planned RRR by
    default when paired with `default_stop_fn`'s own default, matching the
    book's own stated preference ("my personal preference is RRR close to
    1:1").
    """
    entry_atr = atr.loc[level.timestamp]
    distance = fixed_distance(entry_atr, atr_mult)
    return entry_price + distance if level.direction == "long" else entry_price - distance


@dataclass(kw_only=True)
class Trade:
    level: TradeLevel
    entry_date: object | None
    entry_price: float | None
    initial_stop_price: float | None
    target_price: float | None
    exit_date: object | None
    exit_price: float | None
    exit_reason: str | None  # "target" | "stop" | "timeout" | "session_close" | "no_entry"
    r_multiple: float | None  # gross -- what this has always meant
    # Round-trip cost in price units, and the R after paying it. Both are 0.0
    # and equal-to-gross when `cost_bps` is 0, which is the default, so every
    # measurement taken before costs existed still reads the same.
    cost: float = 0.0
    r_multiple_net: float | None = None


def _find_entry_index(df: pd.DataFrame, level: TradeLevel, positions: dict, max_wait_bars: int | None) -> int | None:
    start = positions.get(level.timestamp)
    if start is None:
        return None
    end = len(df) if max_wait_bars is None else min(start + 1 + max_wait_bars, len(df))

    for i in range(start + 1, end):
        if df["low"].iloc[i] <= level.price <= df["high"].iloc[i]:
            return i
    return None


def _fill_price(exit: Exit, bar: pd.Series, direction: str, *, gapped: bool) -> float:
    """What the exit actually fills at, allowing for gaps.

    A touched level is only available if price traded there. When a bar
    *opens* already beyond the stop, the fill is the open -- worse than the
    stop, and the difference is the whole reason a gap is feared. The same
    rule in reverse gives a target that gaps in your favour the better price.

    `gapped=False` on the entry bar: the position did not exist at that bar's
    open, so its open says nothing about the fill. The level itself is the
    only defensible price there.

    A close-triggered exit is never adjusted -- it fills at the close it
    reacted to, which by definition already happened.
    """
    if not exit.on_touch or not gapped:
        return exit.price

    open_price = float(bar["open"])
    if exit.reason == "stop":
        return min(exit.price, open_price) if direction == "long" else max(exit.price, open_price)
    return max(exit.price, open_price) if direction == "long" else min(exit.price, open_price)


def _session_end_indices(df: pd.DataFrame) -> list[int]:
    """For each bar, the positional index of the last bar of its session.

    Sessions come from `core.sessions.split_into_sessions` (calendar-day
    slices), so on daily-or-coarser bars every "session" is one bar and each
    entry maps to itself -- which is why `flat_at_session_close` is only
    meaningful on intraday frames.
    """
    ends: list[int] = []
    for session in split_into_sessions(df):
        last = len(ends) + len(session.df) - 1
        ends.extend([last] * len(session.df))
    return ends


def percent_stop_fn(
    df: pd.DataFrame, atr: pd.Series, level: TradeLevel, entry_price: float, *, pct: float = 1.0
) -> float:
    """Stop `pct` percent of the entry price away, against the direction.

    The alternative to `default_stop_fn`'s ATR multiple. A percent stop is what
    a broker order actually looks like and is comparable across tickers; an ATR
    stop adapts to each name's own volatility. Neither is better, so both ship
    and the caller says which.
    """
    distance = entry_price * pct / 100.0
    return entry_price - distance if level.direction == "long" else entry_price + distance


def percent_target_fn(
    df: pd.DataFrame, atr: pd.Series, level: TradeLevel, entry_price: float, *, pct: float = 1.0
) -> float:
    """Target `pct` percent of the entry price away, with the direction."""
    distance = entry_price * pct / 100.0
    return entry_price + distance if level.direction == "long" else entry_price - distance


def rr_target_fn(
    df: pd.DataFrame,
    atr: pd.Series,
    level: TradeLevel,
    entry_price: float,
    *,
    stop_fn: StopFn,
    reward: float = 1.0,
) -> float:
    """Target `reward` times the stop distance away -- a planned R:R.

    `TargetFn`'s signature does not carry the stop price, and widening it would
    change a contract several callers depend on. So this takes the *stop
    function* instead and recomputes the stop from the same four arguments the
    engine passes both of them. Deterministic, so the two can never disagree.
    """
    stop_price = stop_fn(df, atr, level, entry_price)
    distance = abs(entry_price - stop_price) * reward
    return entry_price + distance if level.direction == "long" else entry_price - distance


def simulate_trades(
    df: pd.DataFrame,
    levels: list[TradeLevel],
    atr: pd.Series,
    *,
    exit_rule=None,
    stop_fn: StopFn = default_stop_fn,
    target_fn: TargetFn = default_target_fn,
    max_wait_bars: int | None = None,
    max_hold_bars: int | None = None,
    flat_at_session_close: bool = False,
    cost_bps: float = 0.0,
) -> list[Trade]:
    """Simulate every level in `levels` independently (trades don't share
    capital/exposure in this simulator -- see `report.py` for aggregate
    stats across however many trades actually overlap).

    Args:
        df: OHLCV DataFrame the levels were detected on.
        levels: TradeLevels from any setup detector (or several concatenated).
        atr: `market_lab.core.indicators.atr(df)`.
        exit_rule: an `exit_rules` instance (defaults to `FixedExitRule()`).
        stop_fn/target_fn: `(df, atr, level, entry_price) -> price`,
            called once at entry to set the trade's initial SL/PT.
        max_wait_bars: give up waiting for entry after this many bars past
            the level's timestamp (None = wait indefinitely).
        max_hold_bars: force-close at market (the bar's close) after this
            many bars in the trade (None = hold until the exit rule fires
            or the data runs out).
        flat_at_session_close: close any trade still open at the last bar of
            its entry session, at that bar's close, with
            `exit_reason="session_close"`. What makes an intraday hit rate
            an intraday hit rate -- without it the simulator happily holds a
            5-minute setup over the weekend. No-op on daily-or-coarser bars,
            where each session is a single bar.

    Returns:
        One Trade per level, in the same order (including levels that
        never got an entry, `exit_reason="no_entry"`).
    """
    exit_rule = exit_rule or FixedExitRule()
    positions = {date: i for i, date in enumerate(df.index)}
    session_ends = _session_end_indices(df) if flat_at_session_close else None
    n = len(df)
    trades: list[Trade] = []

    for level in levels:
        entry_index = _find_entry_index(df, level, positions, max_wait_bars)
        if entry_index is None:
            trades.append(
                Trade(
                    level=level,
                    entry_date=None,
                    entry_price=None,
                    initial_stop_price=None,
                    target_price=None,
                    exit_date=None,
                    exit_price=None,
                    exit_reason="no_entry",
                    r_multiple=None,
                )
            )
            continue

        entry_price = level.price
        stop_price = stop_fn(df, atr, level, entry_price)
        target_price = target_fn(df, atr, level, entry_price)
        state = ExitState(entry_price=entry_price, direction=level.direction, stop_price=stop_price, target_price=target_price)

        end = n if max_hold_bars is None else min(entry_index + 1 + max_hold_bars, n)
        session_end = session_ends[entry_index] if session_ends is not None else None
        if session_end is not None:
            end = min(end, session_end + 1)

        exit_date, exit_price, exit_reason = None, None, None
        # **From the entry bar, not the bar after it.** `_find_entry_index`
        # returns the bar whose range contains the level, so the fill happens
        # *inside* that bar -- and the same bar can trade straight through the
        # stop. Skipping it recorded a long entered at 100 with a 99 stop, on a
        # bar that traded to 98, as a +1R target win several bars later. The
        # rules' own docstring always said "from the trade's entry bar onward";
        # only the loop disagreed.
        #
        # **On the entry bar, adverse outcomes only.** Intrabar order is
        # unknowable from OHLC, and the two sides of that ignorance are not
        # symmetric. A stop inside the entry bar's range may have happened
        # before the fill, so assuming it happened after is the safe reading.
        # A *target* inside that range is the same ambiguity pointing the
        # other way -- a long filled at 100 on a bar whose high was 103 may
        # well have printed that high on the way down, before the fill --
        # and booking it is the unsafe reading.
        #
        # Measured, not reasoned: checking the entry bar symmetrically moved
        # 179 trades from loss to win across the sweep and nearly doubled
        # total R. A fix for an optimistic bug cannot be allowed to introduce
        # a larger one.
        for i in range(entry_index, end):
            bar = df.iloc[i]
            first_bar = i == entry_index
            result = (entry_bar_exit(exit_rule, state, bar) if first_bar
                      else exit_rule.check(state, bar))
            if result is not None:
                exit_date = df.index[i]
                exit_price = _fill_price(result, bar, state.direction,
                                         gapped=i > entry_index)
                exit_reason = result.reason
                break

        if exit_reason is None:
            exit_date = df.index[end - 1]
            exit_price = float(df["close"].iloc[end - 1])
            # Distinguished from "timeout" because they mean different things:
            # a session close is the rule working as intended, a timeout is a
            # trade the rules never resolved.
            exit_reason = "session_close" if end - 1 == session_end else "timeout"

        risk_amount = abs(entry_price - stop_price)
        signed_pnl = (exit_price - entry_price) if level.direction == "long" else (entry_price - exit_price)
        r_multiple = signed_pnl / risk_amount if risk_amount else None

        # `cost_bps` is charged per side, so a round trip pays it on the entry
        # notional and again on the exit notional. It stands in for commission
        # and the half-spread crossed at each end.
        cost = (entry_price + exit_price) * cost_bps / 10_000.0
        r_multiple_net = (signed_pnl - cost) / risk_amount if risk_amount else None

        trades.append(
            Trade(
                level=level,
                entry_date=df.index[entry_index],
                entry_price=entry_price,
                initial_stop_price=stop_price,
                target_price=target_price,
                exit_date=exit_date,
                exit_price=exit_price,
                exit_reason=exit_reason,
                r_multiple=r_multiple,
                cost=cost,
                r_multiple_net=r_multiple_net,
            )
        )

    return trades
