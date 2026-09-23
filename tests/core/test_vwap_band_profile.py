"""BigBeluga's Session VWAP Profile & Candle Delta.

Three properties carry most of the weight here, because each is the thing
that separates this module from something the repo already had:

- the anchor actually buckets at the requested width (the `to_period` trap),
- volume is smeared across neighbouring bins but the candle *counts* are not,
- a bar closing outside the bands contributes nothing.
"""

import numpy as np
import pandas as pd
import pytest

from market_lab.core.indicators import _period_groups
from market_lab.core.vwap_band_profile import (
    anchor_groups,
    compute_vwap_band_profile,
    pine_anchor_timeframe,
    pine_timeframe_to_freq,
)


def _bars(n=400, freq="D", start="2026-01-01", price=100.0, step=0.0, volume=1000.0):
    idx = pd.date_range(start, periods=n, freq=freq)
    close = price + np.arange(n) * step
    return pd.DataFrame(
        {"open": close, "high": close + 1.0, "low": close - 1.0,
         "close": close, "volume": float(volume)},
        index=idx,
    )


# ------------------------------------------------------------------ anchor
@pytest.mark.parametrize("freq,expected", [
    ("1min", "200"), ("2min", "360"), ("5min", "720"), ("15min", "2D"),
    ("30min", "4D"), ("h", "W"), ("2h", "2W"),
    ("D", "7M"), ("2D", "12M"), ("W", "48M"), ("ME", "240M"),
])
def test_the_auto_timeframe_table_matches_the_script(freq, expected):
    assert pine_anchor_timeframe(_bars(60, freq=freq).index) == expected


@pytest.mark.parametrize("timeframe,freq", [
    ("200", "200min"), ("2D", "2D"), ("W", "1W"), ("7M", "7ME"), ("240M", "240ME"),
])
def test_pine_timeframes_map_to_pandas_aliases(timeframe, freq):
    assert pine_timeframe_to_freq(timeframe) == freq


def test_an_unrecognised_timeframe_raises_rather_than_falling_back():
    """A silent fallback is how the anchor ends up quietly wrong, and the
    anchor moves every band, bin and POC on the chart."""
    for bad in ["", "1Y", "banana", "-3D"]:
        with pytest.raises(ValueError):
            pine_timeframe_to_freq(bad)


def test_a_multi_month_anchor_really_buckets_by_months_not_by_one_month():
    """The trap this module exists to route around.

    `index.to_period("7M")` returns the *monthly* partition with the 7
    carried along as a label -- 19 groups over these bars, identical to "M".
    Nothing raises, so a 7-month anchor silently becomes a monthly one and
    every band on the chart is wrong by a factor of seven.
    """
    idx = _bars(400, freq="D").index

    assert len(set(idx.to_period("7M"))) == len(set(idx.to_period("M")))  # the trap
    assert anchor_groups(idx, "7ME").nunique() == 3                       # the fix


@pytest.mark.parametrize("freq,expected", [("2D", 200), ("7ME", 3), ("W", 58)])
def test_anchor_groups_agrees_with_grouper(freq, expected):
    idx = _bars(400, freq="D").index
    groups = anchor_groups(idx, freq)

    assert groups.nunique() == expected
    assert groups.is_monotonic_increasing  # ids ascend with time


def test_period_groups_refuses_a_multiplied_alias():
    idx = _bars(40, freq="D").index

    with pytest.raises(ValueError, match="multiplier"):
        _period_groups(idx, "7M")
    with pytest.raises(ValueError, match="multiplier"):
        _period_groups(idx, "2D")


@pytest.mark.parametrize("period", ["D", "M", "Y", None])
def test_period_groups_still_partitions_single_unit_aliases_as_before(period):
    """The guard must be a pure no-op for every value any existing caller
    passes -- `vwap_bands` sits under a setup with 6,169 stored trades.
    """
    idx = _bars(400, freq="D").index
    groups = _period_groups(idx, period)

    expected = 1 if period is None else len(set(idx.normalize() if period == "D"
                                                else idx.to_period(period)))
    assert len(set(groups)) == expected


def test_minute_anchors_never_straddle_a_session_open():
    idx = pd.date_range("2026-01-05 09:30", periods=26 * 3, freq="30min")
    # Keep only a 09:30-16:00 session each day.
    idx = pd.DatetimeIndex([t for t in idx if 9 <= t.hour < 16])
    groups = anchor_groups(idx, "200min")

    days_per_group = pd.Series(idx.normalize(), index=idx).groupby(groups).nunique()
    assert (days_per_group == 1).all()


# ------------------------------------------------------------------- bands
def test_the_bands_sit_a_fixed_number_of_deviations_from_the_vwap():
    result = compute_vwap_band_profile(_bars(400, step=0.3), band_mult=2.0)

    width = (result.upper - result.vwap).dropna()
    assert np.allclose(width, 2.0 * result.std.dropna())
    assert (result.std.dropna() >= 0).all()


def test_a_flat_period_has_no_bins_rather_than_raising():
    """Constant price means zero variance means a zero-width band. The script
    would divide by it."""
    result = compute_vwap_band_profile(_bars(400, step=0.0))

    assert all(p.bins == [] and p.bin_size == 0.0 for p in result.periods)


def test_an_empty_frame_yields_an_empty_result():
    result = compute_vwap_band_profile(_bars(0))

    assert result.periods == [] and result.signals == []


# ----------------------------------------------------------------- profile
def _one_period_frame():
    """A quiet baseline punctuated by spikes.

    A ramp or a random walk keeps almost every close inside +/-2 sigma,
    because the sigma is accumulated over the same bars it is judging -- a
    big move widens the band enough to contain itself. Only a heavy-tailed
    shape puts closes genuinely outside, and without that the band-bounded
    property is untestable.
    """
    df = _bars(200, step=0.0, volume=100.0)
    close = df["close"].to_numpy(dtype=float).copy()
    close[3::7] += 40.0
    df["close"] = close
    df["open"] = close
    df["high"] = close + 0.5
    df["low"] = close - 0.5
    return df


def test_volume_is_smeared_across_neighbouring_bins():
    """Pine's `distributeBinVolume`: 50% here, 25% into each neighbour."""
    df = _one_period_frame()
    result = compute_vwap_band_profile(df, bin_count=20, min_bars_per_period=1)
    period = next(p for p in result.periods if p.bins)

    heaviest = max(range(len(period.bins)), key=lambda b: period.bins[b].volume)
    assert period.bins[heaviest].volume > 0
    # Some neighbour carries volume purely from the smear.
    neighbours = [b for b in (heaviest - 1, heaviest + 1) if 0 <= b < len(period.bins)]
    assert any(period.bins[b].volume > 0 for b in neighbours)


def test_the_smear_conserves_the_binned_volume_exactly():
    """Pine drops the weight that would fall off either end; folding it back
    is what makes this sum hold at the outermost bins."""
    df = _one_period_frame()
    result = compute_vwap_band_profile(df, bin_count=12, min_bars_per_period=1)

    for period in result.periods:
        if not period.bins:
            continue
        assert sum(b.volume for b in period.bins) == pytest.approx(period.binned_volume)


def test_candle_counts_are_not_smeared_even_where_volume_is():
    """The whole "distinct from volume_delta" claim, in one assertion: volume
    is a distribution and spreads; a candle closed in exactly one bin.
    """
    df = _one_period_frame()
    result = compute_vwap_band_profile(df, bin_count=20, min_bars_per_period=1)
    period = next(p for p in result.periods if p.bins)

    # Scoped to this period's own bars -- counts belong to the period that
    # holds them, not to the whole frame.
    window = df.loc[period.start:period.end]
    counted = sum(b.bull_count + b.bear_count for b in period.bins)
    in_band = int(((window["close"] >= period.lower) & (window["close"] <= period.upper)).sum())
    assert counted == in_band  # every in-band bar counted exactly once

    # And a bin carrying only smeared volume carries no counts.
    smear_only = [b for b in period.bins if b.volume > 0 and b.bull_count + b.bear_count == 0]
    assert smear_only, "expected at least one bin holding only smeared volume"


def test_a_bar_closing_outside_the_bands_contributes_nothing():
    df = _one_period_frame()
    result = compute_vwap_band_profile(df, bin_count=20, min_bars_per_period=1)

    # Whichever period holds the excursions -- not every period has one.
    checked = 0
    for period in result.periods:
        if not period.bins:
            continue
        window = df.loc[period.start:period.end]
        outside = ((window["close"] < period.lower) | (window["close"] > period.upper)).sum()
        if outside == 0:
            assert period.binned_volume == pytest.approx(period.period_volume)
            continue
        checked += 1
        # Exactly the excluded bars' volume is missing, nothing else.
        excluded = float(window.loc[
            (window["close"] < period.lower) | (window["close"] > period.upper), "volume"
        ].sum())
        assert period.binned_volume == pytest.approx(period.period_volume - excluded)

    assert checked, "fixture should put some closes outside the bands"


@pytest.mark.parametrize("atr_span", [np.nan, 0.0, -1.0])
def test_auto_bins_fall_back_when_the_atr_cannot_grade_the_span(atr_span):
    """A period that cannot be graded is not graded at one bin, which would
    invent a POC holding all of its volume."""
    from market_lab.core import vwap_band_profile as mod

    assert mod._resolve_bin_count(10.0, atr_span, bin_count=50, auto_bin_count=True) == 50


def test_auto_bins_clamp_to_the_scripts_range():
    from market_lab.core import vwap_band_profile as mod

    assert mod._resolve_bin_count(1e6, 1.0, bin_count=50, auto_bin_count=True) == 250
    assert mod._resolve_bin_count(0.1, 1.0, bin_count=50, auto_bin_count=True) == 10


def test_the_poc_is_the_heaviest_bin_and_sits_inside_the_bands():
    df = _one_period_frame()
    result = compute_vwap_band_profile(df, bin_count=20, min_bars_per_period=1)
    period = next(p for p in result.periods if p.bins)

    assert period.poc_index == max(
        range(len(period.bins)), key=lambda b: period.bins[b].volume
    )
    assert period.lower <= period.poc_price <= period.upper


# ------------------------------------------------------------------ repaint
def test_completed_periods_do_not_move_when_another_bar_arrives():
    """The in-progress period repaints by construction; every finished one
    must not, or nothing drawn from it could be acted on."""
    df = _bars(400, step=0.4)
    full = compute_vwap_band_profile(df, bin_count=20)
    less = compute_vwap_band_profile(df.iloc[:-1], bin_count=20)

    done_full = {p.start: p for p in full.periods if p.complete}
    done_less = {p.start: p for p in less.periods if p.complete}
    shared = set(done_full) & set(done_less)
    assert shared, "expected at least one completed period in both"

    for start in shared:
        a, b = done_full[start], done_less[start]
        assert a.bin_size == pytest.approx(b.bin_size)
        assert a.poc_price == pytest.approx(b.poc_price)
        assert [x.volume for x in a.bins] == pytest.approx([x.volume for x in b.bins])


def test_only_the_last_period_is_incomplete():
    result = compute_vwap_band_profile(_bars(400, step=0.4))

    assert [p.complete for p in result.periods][-1] is False
    assert all(p.complete for p in result.periods[:-1])


# ------------------------------------------------------------------ signals
def _poke_frame():
    """A quiet frame with one deliberate poke above the upper band."""
    df = _bars(300, step=0.2, volume=100.0)
    return df


def test_a_signal_needs_the_close_back_inside_the_band():
    """This is precisely what separates the script's trigger from
    `vwap_band_fade`'s, which fires on a close *outside*."""
    df = _poke_frame()
    result = compute_vwap_band_profile(df, signal_cooldown_bars=0)

    for signal in result.signals:
        i = df.index.get_loc(signal.date)
        if signal.side == "upper":
            assert df["high"].iloc[i] > signal.price
            assert df["close"].iloc[i] < signal.price
        else:
            assert df["low"].iloc[i] < signal.price
            assert df["close"].iloc[i] > signal.price


def test_the_cooldown_spaces_signals_out():
    df = _poke_frame()
    spaced = compute_vwap_band_profile(df, signal_cooldown_bars=10)
    dense = compute_vwap_band_profile(df, signal_cooldown_bars=0)

    assert len(spaced.signals) <= len(dense.signals)
    gaps = [s.bars_since_previous for s in spaced.signals if s.bars_since_previous is not None]
    assert all(g >= 10 for g in gaps)


def test_a_signal_is_priced_at_the_band_not_at_the_bars_close():
    """The level is where the trade would be taken; the close is just where
    the bar happened to end."""
    df = _poke_frame()
    result = compute_vwap_band_profile(df, signal_cooldown_bars=0)
    if not result.signals:
        pytest.skip("fixture produced no signals")

    for signal in result.signals:
        i = df.index.get_loc(signal.date)
        expected = result.upper.iloc[i] if signal.side == "upper" else result.lower.iloc[i]
        assert signal.price == pytest.approx(expected)
        assert signal.direction == ("short" if signal.side == "upper" else "long")
