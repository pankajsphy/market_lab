"""Session-anchored intraday detectors.

Every case is built with `make_intraday_bars`, which lays each inner list out
as its own calendar-day session -- `make_bars(freq="15min")` runs straight
through midnight, so these detectors would see one session and never fire.
"""

import pandas as pd
import pytest

from market_lab.core.indicators import atr as compute_atr
from market_lab.strategies.setups.intraday import (
    initial_balance_failure,
    intraday_fvg_retest,
    opening_range_break_retest,
    prior_day_level_reaction,
    session_vwap_reclaim,
    vwap_band_fade,
)
from tests.synth import make_bars, make_intraday_bars

ALL_DETECTORS = (
    initial_balance_failure,
    intraday_fvg_retest,
    opening_range_break_retest,
    prior_day_level_reaction,
    session_vwap_reclaim,
    vwap_band_fade,
)


def _flat(n, price=100.0):
    return [(price, price + 0.1, price - 0.1, price)] * n


# ---------------------------------------------------------------------------
# Shared contract
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("module", ALL_DETECTORS, ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_returns_nothing_on_daily_bars(module):
    """These key off position within a session; a daily frame has none."""
    df = make_bars([(100.0 + i, 102.0 + i, 98.0 + i, 101.0 + i) for i in range(60)])

    assert module.detect(df, compute_atr(df)) == []


@pytest.mark.parametrize("module", ALL_DETECTORS, ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_returns_nothing_on_an_empty_frame(module):
    df = make_bars([])

    assert module.detect(df, pd.Series(dtype=float)) == []


# ---------------------------------------------------------------------------
# opening_range_break_retest
# ---------------------------------------------------------------------------


def test_opening_range_break_prices_the_level_at_the_broken_edge():
    df = make_intraday_bars([[
        (100.0, 101.0, 99.0, 100.0),   # opening range: high 101, low 99
        (100.0, 101.0, 99.0, 100.0),
        (100.0, 100.5, 99.5, 100.0),
        (101.0, 103.0, 100.9, 102.5),  # closes above 101 -> break
        (102.5, 103.0, 102.0, 102.5),
    ]])

    [level] = opening_range_break_retest.detect(df, pd.Series(1.0, index=df.index))

    assert level.direction == "long"
    assert level.price == 101.0                  # the broken edge, not the break close
    assert level.timestamp == df.index[3]        # the bar that closed through it
    assert level.metadata["range_high"] == 101.0


def test_opening_range_break_fires_at_most_once_per_session():
    df = make_intraday_bars([[
        (100.0, 101.0, 99.0, 100.0),
        (100.0, 101.0, 99.0, 100.0),
        (101.0, 103.0, 100.9, 102.5),  # breaks up
        (100.0, 100.5, 97.0, 98.0),    # then breaks down -- a different day's story
        (98.0, 99.0, 97.5, 98.5),
    ]])

    levels = opening_range_break_retest.detect(df, pd.Series(1.0, index=df.index))

    assert len(levels) == 1
    assert levels[0].direction == "long"


def test_opening_range_break_needs_a_range_wide_enough_to_break():
    df = make_intraday_bars([[
        (100.0, 100.01, 99.99, 100.0),
        (100.0, 100.01, 99.99, 100.0),
        (100.0, 103.0, 100.0, 102.5),
    ]])

    assert opening_range_break_retest.detect(
        df, pd.Series(1.0, index=df.index), min_range_atr_mult=0.5
    ) == []


# ---------------------------------------------------------------------------
# prior_day_level_reaction
# ---------------------------------------------------------------------------


def test_prior_day_levels_come_from_yesterday_and_are_live_from_the_open():
    df = make_intraday_bars([
        [(100.0, 105.0, 95.0, 100.0), (100.0, 104.0, 96.0, 100.0)],  # PDH 105, PDL 95
        [(100.0, 101.0, 99.0, 100.0), (100.0, 101.0, 99.0, 100.0)],
    ])

    levels = prior_day_level_reaction.detect(df, pd.Series(1.0, index=df.index))

    assert len(levels) == 2
    assert {(lv.price, lv.direction) for lv in levels} == {(105.0, "short"), (95.0, "long")}
    assert {lv.timestamp for lv in levels} == {df.index[2]}  # day 2's opening bar


def test_prior_day_levels_need_two_sessions():
    df = make_intraday_bars([[(100.0, 105.0, 95.0, 100.0), (100.0, 104.0, 96.0, 100.0)]])

    assert prior_day_level_reaction.detect(df, pd.Series(1.0, index=df.index)) == []


# ---------------------------------------------------------------------------
# initial_balance_failure
# ---------------------------------------------------------------------------


def test_initial_balance_failure_fades_the_edge_that_was_rejected():
    df = make_intraday_bars([[
        (100.0, 101.0, 99.0, 100.0),   # IB (4 bars): high 101, low 99
        (100.0, 101.0, 99.0, 100.0),
        (100.0, 101.0, 99.0, 100.0),
        (100.0, 101.0, 99.0, 100.0),
        (100.5, 102.0, 100.0, 100.5),  # probes to 102, closes back under 101
        (100.5, 100.8, 100.0, 100.2),
    ]])

    [level] = initial_balance_failure.detect(df, pd.Series(1.0, index=df.index), min_probe_atr_mult=0.5)

    assert level.direction == "short"
    assert level.price == 101.0
    assert level.timestamp == df.index[4]
    assert level.metadata["side"] == "high"


def test_initial_balance_ignores_a_probe_that_holds_outside():
    df = make_intraday_bars([[
        (100.0, 101.0, 99.0, 100.0),
        (100.0, 101.0, 99.0, 100.0),
        (100.0, 101.0, 99.0, 100.0),
        (100.0, 101.0, 99.0, 100.0),
        (100.5, 102.0, 100.0, 101.9),  # closes above the IB high -- an extension, not a failure
    ]])

    assert initial_balance_failure.detect(df, pd.Series(1.0, index=df.index), min_probe_atr_mult=0.5) == []


# ---------------------------------------------------------------------------
# vwap_band_fade / session_vwap_reclaim
# ---------------------------------------------------------------------------


def test_vwap_band_fade_shorts_a_close_above_the_upper_band():
    session = _flat(6) + [(100.0, 130.0, 100.0, 129.0)]  # a hard stretch above the session mean
    df = make_intraday_bars([session])

    levels = vwap_band_fade.detect(df, compute_atr(df, window=3), std_mult=2.0)

    assert [lv.direction for lv in levels] == ["short"]
    assert levels[0].price < 129.0  # priced at the band, not at the extended close


def test_vwap_band_fade_default_trigger_ignores_a_probe_that_closes_back_inside():
    """The default reads the band as an extension: the bar must *close*
    beyond it. A wick through that closes back inside is a different event,
    and conflating the two would silently redefine 6,169 stored trades.
    """
    session = _flat(6) + [(100.0, 130.0, 100.0, 100.5)]  # pokes to 130, closes back at 100.5
    df = make_intraday_bars([session])

    assert vwap_band_fade.detect(df, compute_atr(df, window=3)) == []


def test_vwap_band_fade_failed_probe_trigger_takes_exactly_that_bar():
    """BigBeluga's `upperSignal`, and `initial_balance_failure`'s rule with
    the initial balance swapped for a VWAP envelope."""
    session = _flat(6) + [(100.0, 130.0, 100.0, 100.5)]
    df = make_intraday_bars([session])

    levels = vwap_band_fade.detect(df, compute_atr(df, window=3), trigger="failed_probe")

    assert [lv.direction for lv in levels] == ["short"]
    assert levels[0].price < 130.0  # the band it failed at, not the wick's high
    assert levels[0].metadata["trigger"] == "failed_probe"


def test_vwap_band_fade_probe_filter_drops_a_one_tick_poke():
    """Without it, a bar grazing the band by a hair counts as a rejected
    extension -- the reason `initial_balance_failure` carries the same knob.
    """
    session = _flat(6) + [(100.0, 130.0, 100.0, 100.5)]
    df = make_intraday_bars([session])
    atr = compute_atr(df, window=3)

    assert vwap_band_fade.detect(df, atr, trigger="failed_probe")
    assert vwap_band_fade.detect(df, atr, trigger="failed_probe", min_probe_atr_mult=50.0) == []


def test_vwap_band_fade_rejects_an_unknown_trigger():
    df = make_intraday_bars([_flat(8)])

    with pytest.raises(ValueError, match="trigger"):
        vwap_band_fade.detect(df, compute_atr(df, window=3), trigger="sideways")


def test_vwap_band_fade_cooldown_spaces_levels_within_a_session():
    """Pine's `(bar_index - lastSignalBar) >= 10`. Distinct from
    `max_per_session`, which caps the count but not the spacing.
    """
    session = _flat(4) + [(100.0, 130.0, 100.0, 129.0)] * 6
    df = make_intraday_bars([session])
    atr = compute_atr(df, window=3)

    dense = vwap_band_fade.detect(df, atr, max_per_session=99)
    spaced = vwap_band_fade.detect(df, atr, max_per_session=99, cooldown_bars=10)

    assert len(spaced) <= len(dense)
    assert len(spaced) <= 1  # only one can fit inside a session this short


def test_session_vwap_reclaim_needs_a_real_run_on_the_other_side():
    session = [
        (100.0, 100.2, 99.8, 100.0),
        (100.0, 100.2, 99.8, 100.0),
        (99.0, 99.2, 98.0, 98.2),    # below VWAP...
        (98.2, 98.5, 98.0, 98.2),
        (98.2, 98.5, 98.0, 98.2),
        (98.2, 102.0, 98.0, 101.5),  # ...then closes back across it
        (101.5, 102.0, 101.0, 101.5),
    ]
    df = make_intraday_bars([session])

    levels = session_vwap_reclaim.detect(df, compute_atr(df, window=3), min_bars_away=3)

    assert [lv.direction for lv in levels] == ["long"]
    assert levels[0].timestamp == df.index[5]


def test_session_vwap_reclaim_ignores_a_single_bar_dip():
    session = [
        (100.0, 100.2, 99.8, 100.0),
        (100.0, 100.2, 99.8, 100.0),
        (100.0, 100.2, 99.0, 99.1),   # one bar under
        (99.1, 101.0, 99.0, 100.6),   # straight back over
        (100.6, 101.0, 100.2, 100.6),
    ]
    df = make_intraday_bars([session])

    assert session_vwap_reclaim.detect(df, compute_atr(df, window=3), min_bars_away=3) == []


# ---------------------------------------------------------------------------
# intraday_fvg_retest
# ---------------------------------------------------------------------------


def test_intraday_fvg_keeps_a_same_session_gap():
    df = make_intraday_bars([[
        (100.0, 101.0, 99.0, 100.5),
        (101.0, 106.0, 101.0, 105.5),  # displacement: bar 1's high < bar 3's low
        (106.0, 108.0, 103.0, 107.0),
        (107.0, 107.5, 105.0, 105.5),  # deliberately overlaps bar 1's high: no second gap
    ]])

    [level] = intraday_fvg_retest.detect(df, pd.Series(1.0, index=df.index), min_gap_atr_mult=0.0)

    assert level.direction == "long"
    assert level.price == 101.0             # the bullish gap's bottom edge
    assert level.timestamp == df.index[1]   # the middle candle


def test_intraday_fvg_drops_the_overnight_gap():
    """The gap between one session's close and the next session's open is a
    different animal (NDOG), and spans two sessions -- so it must not appear."""
    df = make_intraday_bars([
        [(100.0, 101.0, 99.0, 100.5), (100.5, 101.0, 100.0, 100.8)],
        [(110.0, 112.0, 109.0, 111.0), (111.0, 112.0, 110.5, 111.5)],
    ])

    levels = intraday_fvg_retest.detect(df, pd.Series(1.0, index=df.index), min_gap_atr_mult=0.0)

    assert all(len({str(lv.metadata["session_date"])}) == 1 for lv in levels)
    assert all(lv.metadata["gap_bottom"] != 101.0 for lv in levels)
