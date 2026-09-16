"""Channels, wedges and their breaks (Market Concepts lesson 18).

Bars are built to a shape so each test states which geometry it asserts on.

Three tests carry the module: the classification matches the lesson's own
definitions, a pattern is never drawable before its last defining pivot was
confirmed (the lines rest on pivots, so a channel found on a whole frame
otherwise "predicts" breaks inside its own span), and a break is a close
rather than a wick.
"""

import numpy as np
import pandas as pd
import pytest

from market_lab.core.channels import find_channel, find_channel_break
from tests.synth import make_bars


def _shaped(n: int, lower, upper, *, noise: float = 0.0) -> pd.DataFrame:
    """Bars oscillating between two boundary functions of the bar index."""
    rng = np.random.default_rng(1)
    rows = []
    for i in range(n):
        lo, hi = lower(i), upper(i)
        mid = (lo + hi) / 2
        # Ride alternately to each boundary so both sides collect touches.
        if (i // 7) % 2 == 0:
            low, high = lo, mid + (hi - mid) * 0.3
        else:
            low, high = mid - (mid - lo) * 0.3, hi
        if noise:
            low += rng.normal(0, noise)
            high += rng.normal(0, noise)
        close = (low + high) / 2
        rows.append((close, high, low, close))
    return make_bars(rows)


def _ascending(n: int = 220) -> pd.DataFrame:
    return _shaped(n, lambda i: 100 + 0.20 * i, lambda i: 110 + 0.20 * i)


def _rising_wedge(n: int = 220) -> pd.DataFrame:
    # Support rises faster than resistance -- the lesson's definition.
    return _shaped(n, lambda i: 100 + 0.22 * i, lambda i: 118 + 0.14 * i)


def _falling_wedge(n: int = 220) -> pd.DataFrame:
    # Resistance falls faster than support.
    return _shaped(n, lambda i: 100 - 0.14 * i, lambda i: 118 - 0.22 * i)


# ------------------------------------------------------- classification
def test_an_ascending_channel_is_recognised():
    c = find_channel(_ascending())

    assert c is not None
    assert c.kind == "ascending"
    assert c.support.slope > 0 and c.resistance.slope > 0
    # The lesson gives channels no directional bias.
    assert c.bias is None


def test_a_rising_wedge_is_recognised_and_called_bearish():
    """"Upper line rises slower than lower ... often bearish"."""
    c = find_channel(_rising_wedge())

    assert c is not None
    assert c.kind == "rising_wedge"
    assert c.support.slope > c.resistance.slope > 0
    assert c.bias == "bearish"


def test_a_falling_wedge_is_recognised_and_called_bullish():
    c = find_channel(_falling_wedge())

    assert c is not None
    assert c.kind == "falling_wedge"
    assert c.bias == "bullish"


def test_a_wedge_converges_and_a_channel_does_not():
    wedge = find_channel(_rising_wedge())
    channel = find_channel(_ascending())

    assert wedge.convergence > channel.convergence
    assert wedge.is_wedge and not channel.is_wedge


def test_the_three_touch_rule_is_a_parameter_not_a_constant():
    """"Wait for at least 3 touches" is the lesson's qualification rule, and
    measured it does nothing -- so it has to be adjustable to be testable.
    """
    df = _ascending()

    assert find_channel(df, min_touches=2) is not None
    strict = find_channel(df, min_touches=99)
    assert strict is None


def test_each_line_carries_its_own_touch_count():
    c = find_channel(_ascending())

    assert c.support.touches >= 3 and c.resistance.touches >= 3
    assert c.touches == c.support.touches + c.resistance.touches


# ----------------------------------------------------------- causality
def test_a_pattern_is_not_drawable_before_its_last_pivot_confirmed():
    """The lines rest on pivots including the most recent one, so a channel
    found on a whole frame would otherwise "predict" breaks inside its own
    span. Everything downstream keys off `knowable_at`.
    """
    c = find_channel(_ascending())

    assert c.knowable_at is not None
    assert c.knowable_at > c.start_date
    assert c.knowable_at >= max(c.support.last_date, c.resistance.last_date)


def test_a_break_is_never_reported_before_the_pattern_was_drawable():
    df = _ascending()
    c = find_channel(df)

    brk = find_channel_break(df, c)

    if brk is not None:
        assert brk.date >= c.knowable_at


# --------------------------------------------------------------- breaks
def test_a_break_is_a_close_through_not_a_wick():
    """The same rule `trendlines.find_trendline_break` applies: a wick back
    inside is a rejection of the line, the opposite of breaking it.
    """
    df = _ascending(220).copy()
    c = find_channel(df)
    i = len(df) - 1
    # A deep wick below support, closing back inside.
    df.iloc[i, df.columns.get_loc("low")] = c.support.price_at(i) - 20.0

    assert find_channel_break(df, c) is None


def test_the_target_is_a_full_channel_height_from_the_break():
    """"Breakouts typically produce a full measured move equal to the
    channel's height" -- measured, only 40.5% get there, so the projection is
    reported rather than assumed.
    """
    df = _ascending(240).copy()
    c = find_channel(df)
    i = len(df) - 1
    df.iloc[i, df.columns.get_loc("close")] = c.resistance.price_at(i) + 5.0
    df.iloc[i, df.columns.get_loc("high")] = c.resistance.price_at(i) + 6.0

    brk = find_channel_break(df, c)

    assert brk is not None and brk.direction == "up"
    assert brk.target == pytest.approx(brk.price + c.height)


def test_a_frame_too_short_or_shapeless_yields_nothing():
    assert find_channel(pd.DataFrame()) is None
    assert find_channel(make_bars([(1, 2, 0.5, 1.5)] * 30)) is None


def test_crossed_lines_are_not_reported_as_a_pattern():
    """A wedge whose lines have already met resolved before now; returning it
    would draw a pattern with negative height.
    """
    # Converge hard enough that the lines cross before the last bar.
    df = _shaped(220, lambda i: 100 + 0.30 * i, lambda i: 130 + 0.02 * i)

    c = find_channel(df)

    assert c is None or c.height > 0
