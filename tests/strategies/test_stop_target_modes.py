"""Stops and targets in percent, ATR, or a multiple of the stop.

The engine has always taken pluggable `stop_fn`/`target_fn`; what was missing
was anything to plug in but the ATR pair. These three tests pin what each unit
means, and one of them exists purely to stop the new controls moving the old
default: `test_atr_mode_reproduces_the_existing_default` asserts the ATR path
is still exactly what every stored measurement was taken with.
"""

from functools import partial

import pandas as pd
import pytest

from market_lab.strategies.trade_level import TradeLevel
from market_lab.strategies.vp_playbook.backtest.engine import (
    default_stop_fn,
    default_target_fn,
    percent_stop_fn,
    percent_target_fn,
    rr_target_fn,
    simulate_trades,
)


def _frame(n: int = 8) -> pd.DataFrame:
    rows = [(100, 112, 88, 100)] * n
    o, h, low, c = zip(*rows)
    return pd.DataFrame(
        {"open": o, "high": h, "low": low, "close": c, "volume": 1e6},
        index=pd.date_range("2026-01-01", periods=n, freq="D"),
    )


def _level(df, direction="long"):
    return TradeLevel(timestamp=df.index[2], price=100.0, direction=direction, setup_kind="test")


def _first(trades):
    return [t for t in trades if t.exit_reason != "no_entry"][0]


@pytest.mark.parametrize("direction,sign", [("long", -1), ("short", 1)])
def test_a_percent_stop_sits_that_far_from_entry_on_both_sides(direction, sign):
    df = _frame()
    atr = pd.Series(10.0, index=df.index)

    t = _first(simulate_trades(
        df, [_level(df, direction)], atr,
        stop_fn=partial(percent_stop_fn, pct=2.0),
        target_fn=partial(percent_target_fn, pct=4.0),
    ))

    assert t.initial_stop_price == pytest.approx(100.0 + sign * 2.0)
    assert t.target_price == pytest.approx(100.0 - sign * 4.0)


def test_a_percent_stop_ignores_atr_entirely():
    """That is the point of it: an ATR stop adapts to the name's volatility, a
    percent stop is the same everywhere.
    """
    df = _frame()

    wide = _first(simulate_trades(df, [_level(df)], pd.Series(50.0, index=df.index),
                                  stop_fn=partial(percent_stop_fn, pct=2.0)))
    tight = _first(simulate_trades(df, [_level(df)], pd.Series(1.0, index=df.index),
                                   stop_fn=partial(percent_stop_fn, pct=2.0)))

    assert wide.initial_stop_price == pytest.approx(tight.initial_stop_price)


def test_an_rr_target_lands_that_many_stop_distances_away():
    """`TargetFn` never receives the stop price, so `rr_target_fn` takes the
    stop *function* and recomputes it. This is the test that they agree.
    """
    df = _frame()
    atr = pd.Series(10.0, index=df.index)
    stop = partial(default_stop_fn, atr_mult=1.0)

    t = _first(simulate_trades(
        df, [_level(df)], atr,
        stop_fn=stop,
        target_fn=partial(rr_target_fn, stop_fn=stop, reward=2.0),
    ))

    risk = abs(t.entry_price - t.initial_stop_price)
    assert risk == pytest.approx(10.0)
    assert abs(t.target_price - t.entry_price) == pytest.approx(2.0 * risk)


def test_an_rr_target_follows_a_percent_stop_too():
    """The two controls are independent: the stop's unit does not constrain
    the target's.
    """
    df = _frame()
    atr = pd.Series(10.0, index=df.index)
    stop = partial(percent_stop_fn, pct=3.0)

    t = _first(simulate_trades(
        df, [_level(df)], atr,
        stop_fn=stop,
        target_fn=partial(rr_target_fn, stop_fn=stop, reward=1.5),
    ))

    assert t.initial_stop_price == pytest.approx(97.0)
    assert t.target_price == pytest.approx(100.0 + 1.5 * 3.0)


def test_atr_mode_reproduces_the_existing_default():
    """Guards the thing the new controls could quietly break: the ATR path has
    to stay exactly what `probabilities.db` and docs/STRATEGIES.md were
    measured with.
    """
    df = _frame()
    atr = pd.Series(10.0, index=df.index)

    plain = _first(simulate_trades(df, [_level(df)], atr))
    explicit = _first(simulate_trades(
        df, [_level(df)], atr,
        stop_fn=partial(default_stop_fn, atr_mult=1.0),
        target_fn=partial(default_target_fn, atr_mult=1.0),
    ))

    assert plain.initial_stop_price == pytest.approx(explicit.initial_stop_price)
    assert plain.target_price == pytest.approx(explicit.target_price)
    assert plain.r_multiple == pytest.approx(explicit.r_multiple)
