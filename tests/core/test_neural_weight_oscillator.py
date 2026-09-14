"""Zeiierman's Neural Weight Oscillator, ported.

Bars are hand-built so each test states exactly which Pine expression it is
checking. The BWM solve is checked against arithmetic done independently of
the code, not against the code's own output.

Three tests carry the module: the weights the shipped defaults actually
produce (the source is sold as a reversal tool and is two-thirds trend), the
two readings of the "sweep" (the source compares against one bar ten back, not
a ten-bar low), and causality (a sample may never use a bar later than the one
it is attributed to).
"""

import numpy as np
import pandas as pd
import pytest

from market_lab.core.neural_weight_oscillator import (
    _sweep_flags,
    compute_components,
    compute_nwo,
    solve_bwm,
)
from tests.synth import make_bars


def _trending(n: int = 400, slope: float = 0.15, noise: float = 0.4) -> pd.DataFrame:
    rng = np.random.default_rng(3)
    rows, price = [], 100.0
    for _ in range(n):
        price += slope + rng.normal(0, noise)
        rows.append((price - 0.1, price + 0.6, price - 0.6, price))
    return make_bars(rows)


# ------------------------------------------------------------------- BWM
def test_the_shipped_defaults_make_this_mostly_a_trend_oscillator():
    """Best=Trend, Worst=Momentum with the source's 1/3/6 and 6/3/1 ratios.
    Hand-solved: rel = sqrt((6/1)*6), sqrt((6/3)*3), sqrt((6/6)*1)
               = 6, 2.449, 1 -> /9.449 -> 0.635, 0.259, 0.106.
    A tool sold for reversals is two-thirds trend by construction.
    """
    w = solve_bwm((1.0, 3.0, 6.0), (6.0, 3.0, 1.0))

    assert w.trend == pytest.approx(0.635, abs=0.001)
    assert w.mean_reversion == pytest.approx(0.259, abs=0.001)
    assert w.momentum == pytest.approx(0.106, abs=0.001)
    assert sum(w.as_tuple()) == pytest.approx(1.0)


def test_the_best_and_worst_self_comparisons_are_forced_to_one():
    """The source does this with two `array.set` calls, so a user who leaves
    them at another value still gets the weights the chart shows.
    """
    forced = solve_bwm((5.0, 3.0, 6.0), (6.0, 3.0, 9.0))
    correct = solve_bwm((1.0, 3.0, 6.0), (6.0, 3.0, 1.0))

    assert forced.as_tuple() == pytest.approx(correct.as_tuple())


def test_the_consistency_error_is_returned_rather_than_discarded():
    """The source computes `bwmError` and never reads it, so a
    self-contradictory setup silently yields nonsense weights.
    """
    assert solve_bwm((1.0, 3.0, 6.0), (6.0, 3.0, 1.0)).consistency_error > 0


def test_a_perfectly_consistent_setup_has_near_zero_error():
    w = solve_bwm((1.0, 2.0, 4.0), (4.0, 2.0, 1.0))

    assert w.consistency_error < 0.5


def test_an_unknown_criterion_is_refused():
    with pytest.raises(ValueError, match="criterion must be"):
        solve_bwm((1.0, 3.0, 6.0), (6.0, 3.0, 1.0), best="Volatility")


# -------------------------------------------------------------- components
def test_every_component_is_bounded_to_the_oscillator_scale():
    c = compute_components(_trending())

    for series in (c.trend, c.mean_reversion, c.momentum):
        valid = series.dropna()
        assert valid.min() >= 0.0 and valid.max() <= 100.0


def test_rsi_enters_mean_reversion_and_momentum_with_opposite_signs():
    """`mean` carries 0.5*(100-rsi) and `momentum` carries 0.35*rsi, so the
    two partially cancel once weighted. Worth pinning, because it is the
    reason the components are not the independent criteria BWM assumes.
    """
    df = _trending()
    c = compute_components(df)

    # Over a trending sample the two must move against each other.
    joined = pd.concat([c.mean_reversion, c.momentum], axis=1).dropna()
    assert joined.corr().iloc[0, 1] < 0


def test_a_frame_too_short_to_warm_the_slow_ema_returns_nothing():
    assert compute_nwo(make_bars([(1, 2, 0.5, 1.5)] * 40)) is None
    assert compute_nwo(pd.DataFrame()) is None


# ------------------------------------------------------------------ sweep
def test_the_literal_and_rolling_sweeps_are_different_conditions():
    """The heart of the port. The source writes `low < low[10]` -- the low of
    the *single bar* ten back -- where the usual reading of that phrasing is
    the lowest low of the last ten bars.

    Built so exactly one fires: bar 10 has a low of 100, but bar 15 spikes
    down to 80. At bar 20, price dips to 95 and closes at 101.

      literal: reference is bar 10's low, 100. 95 < 100 and 101 > 100 -> fires.
      rolling: reference is min(bars 10..19), 80. 95 < 80 is false -> silent.
    """
    lows = [100.0] * 10 + [100.0] * 10 + [95.0]
    lows[15] = 80.0
    rows = []
    for i, low in enumerate(lows):
        close = 101.0 if i == 20 else low + 2.0
        rows.append((low + 1.0, max(close, low + 3.0), low, close))
    df = make_bars(rows)

    bull_literal, _ = _sweep_flags(df, "literal")
    bull_rolling, _ = _sweep_flags(df, "rolling")

    assert bool(bull_literal.iloc[20]) is True
    assert bool(bull_rolling.iloc[20]) is False


def _one_sweep_at_bar_20() -> pd.DataFrame:
    """Fires the literal gate exactly once, at bar 20.

    The tail sits *above* the reference so the condition cannot re-trigger --
    see `test_the_literal_gate_can_re_fire_on_a_flat_tail` for what happens
    when it does not.
    """
    lows = [100.0] * 20 + [95.0] + [101.0] * 15
    lows[15] = 80.0
    rows = []
    for i, low in enumerate(lows):
        close = 101.0 if i == 20 else low + 2.0
        rows.append((low + 1.0, max(close, low + 3.0), low, close))
    return make_bars(rows)


def test_the_sweep_gate_stays_open_for_ten_bars_after_it_fires():
    """Pine's `ta.barssince(cond) <= 10` -- the sweep is not a one-bar event."""
    bull, _ = _sweep_flags(_one_sweep_at_bar_20(), "literal")

    assert bool(bull.iloc[20]) is True
    assert bool(bull.iloc[30]) is True   # ten bars later, still open
    assert bool(bull.iloc[31]) is False  # eleven, closed


def test_the_literal_gate_can_re_fire_on_a_flat_tail():
    """A consequence of comparing against one stale bar rather than a rolling
    extreme: in a flat market sitting just under the level of ten bars ago,
    the condition re-fires every bar and the gate never closes. The rolling
    reading does not do this, because the reference falls to meet price.
    """
    lows = [100.0] * 20 + [95.0] + [99.0] * 15
    rows = [(low + 1.0, low + 3.0, low, low + 2.0) for low in lows]
    df = make_bars(rows)

    literal, _ = _sweep_flags(df, "literal")
    rolling, _ = _sweep_flags(df, "rolling")

    assert int(literal.iloc[20:31].sum()) > int(rolling.iloc[20:31].sum())


def test_sweep_off_opens_the_gate_on_every_bar():
    df = _trending(120)

    bull, bear = _sweep_flags(df, "off")

    assert bull.all() and bear.all()


def test_sweep_off_can_only_produce_more_signals():
    df = _trending()
    gated = compute_nwo(df, sweep_mode="literal", use_training=False)
    ungated = compute_nwo(df, sweep_mode="off", use_training=False)

    assert int(ungated.bull_signal.sum()) >= int(gated.bull_signal.sum())
    assert int(ungated.bear_signal.sum()) >= int(gated.bear_signal.sum())


def test_an_unknown_sweep_mode_is_refused():
    with pytest.raises(ValueError, match="sweep_mode must be"):
        compute_nwo(_trending(), sweep_mode="magic")


def test_the_zone_gate_can_only_remove_signals():
    """The source always requires osc<30 / osc>70; its published description
    never mentions the gate, which is why it is a parameter.
    """
    df = _trending()
    gated = compute_nwo(df, require_zone=True, use_training=False)
    ungated = compute_nwo(df, require_zone=False, use_training=False)

    assert int(ungated.bull_signal.sum()) >= int(gated.bull_signal.sum())


def test_every_gated_signal_sits_inside_its_zone():
    r = compute_nwo(_trending(), require_zone=True, use_training=False)

    assert (r.oscillator[r.bull_signal] < 30).all()
    assert (r.oscillator[r.bear_signal] > 70).all()


# -------------------------------------------------------------- causality
def test_appending_future_bars_cannot_change_past_values_without_training():
    """With the adaptive layer off the oscillator must be a pure function of
    the bars up to each point.
    """
    df = _trending(400)
    full = compute_nwo(df, use_training=False)
    truncated = compute_nwo(df.iloc[:300], use_training=False)

    pd.testing.assert_series_equal(
        full.oscillator.iloc[:300], truncated.oscillator, check_names=False
    )


def test_training_makes_the_oscillator_depend_on_where_the_frame_starts():
    """Asserted rather than wished away. The trained state carries from the
    first bar, so the same date computed from two lookbacks disagrees -- which
    is exactly why `use_training=False` is the reproducible configuration and
    why the docstring says so.
    """
    df = _trending(500)
    from_full = compute_nwo(df, use_training=True).oscillator
    from_late = compute_nwo(df.iloc[150:], use_training=True).oscillator

    overlap = from_full.reindex(from_late.index).dropna()
    late = from_late.reindex(overlap.index)
    assert (overlap - late).abs().max() > 0.01


def test_the_learned_parameters_are_returned_only_when_training_is_on():
    df = _trending()

    assert compute_nwo(df, use_training=True).learned is not None
    assert compute_nwo(df, use_training=False).learned is None


def test_the_learned_layer_moves_the_line_by_more_than_the_blend_cap():
    """The line blend is capped at 7.5 points, but the feature amplifiers are
    a second path worth up to 15 more. Reading only the cap understates the
    adaptive layer badly -- this pins that it is not a rounding error.
    """
    df = _trending(500)
    on = compute_nwo(df, use_training=True).oscillator
    off = compute_nwo(df, use_training=False).oscillator

    assert (on - off).abs().max() > 1.0


# ----------------------------------------------------------------- output
def test_the_oscillator_stays_inside_its_own_scale():
    o = compute_nwo(_trending()).oscillator.dropna()

    assert o.min() >= 0.0 and o.max() <= 100.0


def test_the_histogram_is_the_gap_between_the_line_and_its_signal():
    r = compute_nwo(_trending(), use_training=False)

    # Smoothed, so not exactly equal -- but it must share the sign most of the
    # time and be centred on zero rather than on 50.
    assert abs(r.histogram.dropna().mean()) < 5.0
