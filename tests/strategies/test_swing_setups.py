"""Swing-horizon detectors: structure and profile setups on daily bars.

The recurring assertion across this file is the timestamp one. A level must be
dated at the bar it became *knowable* -- the BOS that revealed an order block,
the bar a breaker failed, the later half of a unicorn -- not at the candle it
is drawn from, which is earlier. Getting that wrong lets the backtester fill
entries from before the setup existed and quietly inflates every hit rate it
produces.
"""

import pandas as pd
import pytest

from market_lab.core.indicators import atr as compute_atr
from market_lab.strategies.setups.swing import (
    breaker_block_retest,
    liquidity_sweep_reversal,
    order_block_retest,
    rsi_divergence_reversal,
    sfp_liquidity_combo,
    smc_order_block,
    stacked_level_reaction,
    unicorn,
    value_area_edge_fade,
    wave_entry,
)
from tests.synth import make_bars

ALL_DETECTORS = (
    breaker_block_retest,
    liquidity_sweep_reversal,
    order_block_retest,
    rsi_divergence_reversal,
    sfp_liquidity_combo,
    smc_order_block,
    unicorn,
    value_area_edge_fade,
)


def _zigzag(turning_points, bars_per_leg=3):
    """Walk price between successive turning points, one bar per step -- the
    swing structure every PD-array primitive is built on."""
    rows, price = [], turning_points[0]
    for target in turning_points[1:]:
        step = (target - price) / bars_per_leg
        for _ in range(bars_per_leg):
            nxt = price + step
            rows.append((price, max(price, nxt) + 0.3, min(price, nxt) - 0.3, nxt))
            price = nxt
    return rows


@pytest.fixture
def structured():
    """Down, up, deeper down, hard up: enough swings to produce order blocks,
    a failed one (the breaker) and an FVG overlapping it (the unicorn)."""
    df = make_bars(_zigzag([100, 90, 95, 85, 110, 95, 115]))
    return df, compute_atr(df, window=5)


# ---------------------------------------------------------------------------
# Shared contract
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("module", ALL_DETECTORS, ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_returns_nothing_on_an_empty_frame(module):
    df = make_bars([])

    assert module.detect(df, pd.Series(dtype=float)) == []


@pytest.mark.parametrize("module", ALL_DETECTORS, ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_returns_nothing_on_a_flat_frame(module):
    """No swings, no structure, no profile shape -- nothing to trade."""
    df = make_bars([(100.0, 100.0, 100.0, 100.0)] * 40)

    assert module.detect(df, compute_atr(df, window=5)) == []


@pytest.mark.parametrize("module", ALL_DETECTORS, ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_levels_are_chronological_and_dated_inside_the_frame(module, structured):
    df, atr = structured

    levels = module.detect(df, atr)
    stamps = [lv.timestamp for lv in levels]

    assert all(ts in df.index for ts in stamps)
    assert stamps == sorted(stamps)
    assert all(lv.direction in ("long", "short") for lv in levels)


# ---------------------------------------------------------------------------
# order_block_retest
# ---------------------------------------------------------------------------


def test_order_block_is_dated_at_the_break_not_at_the_block_candle(structured):
    df, atr = structured

    first = order_block_retest.detect(df, atr, swing_lookback=2)[0]

    # The block candle sits earlier in the frame than the break that revealed it.
    assert first.window_start < first.timestamp
    assert first.direction == "short"
    assert first.price == pytest.approx(first.metadata["zone_bottom"])  # bearish -> near edge is the bottom


def test_order_block_drops_zones_thinner_than_the_minimum(structured):
    df, atr = structured

    assert order_block_retest.detect(df, atr, swing_lookback=2, min_zone_atr_mult=50.0) == []


# ---------------------------------------------------------------------------
# breaker_block_retest / unicorn
# ---------------------------------------------------------------------------


def test_breaker_is_dated_at_the_bar_the_block_failed(structured):
    df, atr = structured

    [breaker] = breaker_block_retest.detect(df, atr, swing_lookback=2)

    assert breaker.direction == "long"                      # a bearish block price closed above
    assert breaker.price == pytest.approx(breaker.metadata["zone_top"])
    assert breaker.timestamp > breaker.window_start         # the origin block came first


def test_unicorn_is_dated_at_whichever_half_formed_last(structured):
    df, atr = structured

    [stack] = unicorn.detect(df, atr, swing_lookback=2)

    breaker_date = pd.Timestamp(stack.metadata["breaker_date"])
    fvg_date = pd.Timestamp(stack.metadata["fvg_date"])
    assert stack.timestamp == max(breaker_date, fvg_date)
    assert stack.metadata["overlap_bottom"] < stack.metadata["overlap_top"]


def test_unicorn_needs_a_real_overlap(structured):
    df, atr = structured

    assert unicorn.detect(df, atr, swing_lookback=2, min_overlap_atr_mult=50.0) == []


# ---------------------------------------------------------------------------
# liquidity_sweep_reversal
# ---------------------------------------------------------------------------


@pytest.fixture
def swept():
    """Two equal highs at ~110, then a bar that wicks to 113 and closes back
    at 104 -- stops taken, level reclaimed."""
    df = make_bars([
        (100, 100.5, 99.5, 100), (103, 103.5, 102.5, 103), (106, 106.5, 105.5, 106),
        (110, 110.2, 109.5, 109),
        (106, 106.5, 105.5, 106), (102, 102.5, 101.5, 102), (105, 105.5, 104.5, 105),
        (110, 110.1, 109.4, 109),
        (106, 106.5, 105.5, 106), (103, 103.5, 102.5, 103),
        (105, 113.0, 104.5, 104.0),
        (104, 104.5, 103.0, 103.5), (103.5, 104.0, 102.5, 103.0), (103, 103.5, 102.0, 102.5),
    ])
    return df, compute_atr(df, window=4)


def test_sweep_of_buyside_liquidity_is_traded_short_from_the_swept_level(swept):
    df, atr = swept

    levels = liquidity_sweep_reversal.detect(df, atr, swing_lookback=2, tolerance_atr=0.1)
    buyside = [lv for lv in levels if lv.metadata["side"] == "buyside"]

    assert [lv.direction for lv in buyside] == ["short"]
    assert buyside[0].price == pytest.approx(110.2)     # the level, not the 113 wick extreme
    assert buyside[0].timestamp == df.index[10]         # the sweep bar
    assert buyside[0].metadata["pool_size"] == 2        # both equal highs


def test_min_pool_size_keeps_only_stacked_pools(swept):
    df, atr = swept

    levels = liquidity_sweep_reversal.detect(
        df, atr, swing_lookback=2, tolerance_atr=0.1, min_pool_size=2
    )

    assert {lv.metadata["side"] for lv in levels} == {"buyside"}
    assert all(lv.metadata["pool_size"] >= 2 for lv in levels)


# ---------------------------------------------------------------------------
# smc_order_block
# ---------------------------------------------------------------------------


def test_smc_order_block_is_dated_at_its_structure_event():
    df = make_bars(_zigzag([100, 80, 95, 70, 120, 100, 130], bars_per_leg=4))
    atr = compute_atr(df, window=5)

    levels = smc_order_block.detect(df, atr, leg_size=3, atr_length=10, max_blocks=50)

    assert levels
    for level in levels:
        # window_start is the anchor candle inside the impulse leg; the event
        # that revealed it always comes later.
        assert level.window_start < level.timestamp


# ---------------------------------------------------------------------------
# value_area_edge_fade
# ---------------------------------------------------------------------------


@pytest.fixture
def balanced():
    """A rotating market: most volume near the centre, thin tails -- the D
    shape the fade is gated on."""
    spec = [(0, 3000), (1, 2500), (-1, 2500), (0, 3000), (2, 900),
            (-2, 900), (3, 300), (-3, 300), (1, 2000), (-1, 2000)]
    rows = [(100 + o, 100 + o + 1.0, 100 + o - 1.0, 100 + o, v) for o, v in spec * 2]
    df = make_bars(rows)
    return df, compute_atr(df, window=5)


def test_balanced_profile_yields_both_edges(balanced):
    df, atr = balanced

    levels = value_area_edge_fade.detect(df, atr, window_bars=10, step_bars=5)

    assert levels
    assert {lv.direction for lv in levels} == {"long", "short"}
    for lv in levels:
        assert lv.metadata["shape"] == "D"
        assert lv.price in (lv.metadata["val"], lv.metadata["vah"])
        # The profile is only computable once the window's last bar closed.
        assert lv.timestamp == lv.window_end


def test_a_trending_profile_is_not_faded(balanced):
    df, atr = balanced

    # Ask for shapes this window is not, and nothing should qualify.
    assert value_area_edge_fade.detect(df, atr, window_bars=10, step_bars=5, shapes=("thin",)) == []


# ---------------------------------------------------------------------------
# sfp_liquidity_combo -- BigBeluga Market Concepts lesson 13
# ---------------------------------------------------------------------------


def _flat(n, level=100.0):
    return [(level, level + 1, level - 1, level)] * n


def _swept_high_frame():
    """A swing high, a long rest, then a bar that wicks well past it and
    closes back inside -- the sweep -- followed by bars that never re-break
    it, so it confirms.

    Long enough that the resampled higher timeframe has structure of its own,
    since the detector's default is to require agreement with it.
    """
    return make_bars(_flat(6) + [(100, 110, 99, 100)] + _flat(10) + [(100, 115, 99, 100)] + _flat(10))


def test_an_unconfirmed_combo_is_dropped_by_default():
    """The lesson enters "on the next candle showing rejection", and names
    entering before that as a critical mistake -- so confirmation is the
    default, not an option.
    """
    # Identical up to the sweep, but the next bar pushes straight back
    # through the swept level, so nothing ever confirms.
    df = make_bars(
        _flat(6) + [(100, 110, 99, 100)] + _flat(10)
        + [(100, 115, 99, 100), (100, 120, 99, 119)] + _flat(9, 119.0)
    )
    atr = compute_atr(df, window=5)

    bare = sfp_liquidity_combo.detect(df, atr, require_confirmed=False, require_htf_agreement=False)
    gated = sfp_liquidity_combo.detect(df, atr, require_confirmed=True, require_htf_agreement=False)

    assert bare, "the sweep itself should still be found"
    assert len(gated) < len(bare)


def test_a_confirmed_combo_is_dated_at_the_confirming_bar_not_the_sweep():
    """Confirmation is a property of the *next* bar, so that is when the
    setup became knowable. Dating it at the sweep would let the backtester
    fill an entry from before the setup existed.
    """
    df = _swept_high_frame()

    levels = sfp_liquidity_combo.detect(df, compute_atr(df, window=5), require_htf_agreement=False)

    assert levels
    for lv in levels:
        assert lv.timestamp in df.index
        assert lv.timestamp > pd.Timestamp(lv.metadata["sweep_date"])


def test_the_wick_extreme_travels_in_metadata():
    """The lesson's stop goes beyond it. `TradeLevel` has no stop field, so
    carrying the number is the most the contract allows -- see the module
    docstring.
    """
    df = _swept_high_frame()

    levels = sfp_liquidity_combo.detect(df, compute_atr(df, window=5), require_htf_agreement=False)

    assert levels
    for lv in levels:
        wick = lv.metadata["wick_extreme"]
        assert wick > lv.price if lv.direction == "short" else wick < lv.price


def test_requiring_htf_agreement_can_only_narrow_the_result():
    df = _swept_high_frame()
    atr = compute_atr(df, window=5)

    loose = sfp_liquidity_combo.detect(df, atr, require_htf_agreement=False)
    strict = sfp_liquidity_combo.detect(df, atr, require_htf_agreement=True)

    assert len(strict) <= len(loose)
    assert {lv.timestamp for lv in strict} <= {lv.timestamp for lv in loose}


# ---------------------------------------------------------------------------
# rsi_divergence_reversal
# ---------------------------------------------------------------------------


def _diverging_frame():
    """A rally to a higher high on fading momentum -- price up, RSI down."""
    rows = _zigzag([100, 108, 102, 112, 104, 118, 110], bars_per_leg=7)
    # A long flat tail so the second pivot is confirmable and the level lands
    # inside the frame.
    rows += [(110.0, 110.5, 109.5, 110.0)] * 10
    return make_bars(rows)


def test_the_level_is_dated_after_the_pivot_not_on_it():
    """`find_swings` centres its window, so the divergence is not knowable
    until `swing_lookback` bars later. Dating it at the pivot would let the
    backtester fill from a bar on which nobody could have seen it.
    """
    df = _diverging_frame()

    levels = rsi_divergence_reversal.detect(df, compute_atr(df, window=5))

    for lv in levels:
        assert lv.timestamp in df.index
        assert lv.timestamp > lv.window_end
        assert lv.metadata["confirmation_lag_bars"] == 3


def test_only_regular_divergences_are_traded():
    """Hidden divergence argues continuation -- the opposite trade -- so it
    has no business in a reversal setup.
    """
    df = _diverging_frame()

    levels = rsi_divergence_reversal.detect(df, compute_atr(df, window=5))

    assert all(lv.metadata["kind"] == "regular" for lv in levels)


def test_requiring_agreement_can_only_narrow_the_result():
    df = _diverging_frame()
    atr = compute_atr(df, window=5)

    alone = rsi_divergence_reversal.detect(df, atr, min_agreement=1)
    confluent = rsi_divergence_reversal.detect(df, atr, min_agreement=5)

    assert len(confluent) <= len(alone)
    assert {lv.timestamp for lv in confluent} <= {lv.timestamp for lv in alone}


# ---------------------------------------------------------------------------
# stacked_level_reaction -- lesson 16's claim, and its causality
# ---------------------------------------------------------------------------


def _shelf_bars(n=320):
    """Bars that build real structure and revisit two price shelves, so the
    detector has genuine multi-family agreement to find rather than a
    hand-placed cluster.
    """
    import numpy as np

    rng = np.random.default_rng(11)
    rows, price = [], 100.0
    for i in range(n):
        target = 100.0 if (i // 30) % 2 == 0 else 118.0
        price += (target - price) * 0.25 + rng.normal(0, 0.5)
        rows.append((price - 0.2, price + 1.1, price - 1.1, price))
    return make_bars(rows)


def test_more_agreement_never_yields_more_levels():
    """`min_independence` is a filter, so raising it can only remove. If it
    ever added, the parameter would not be measuring what the sweep claims.
    """
    df = _shelf_bars()
    atr = compute_atr(df)

    loose = stacked_level_reaction.detect(df, atr, min_independence=1)
    strict = stacked_level_reaction.detect(df, atr, min_independence=3)

    assert len(strict) <= len(loose)


def test_every_level_is_dated_at_or_after_its_stack_became_knowable():
    """The stack composes six detectors, each with its own way of leaking the
    future. `window_start` is the latest member's `known_from`, and no level
    may be dated before it.
    """
    df = _shelf_bars()

    for level in stacked_level_reaction.detect(df, compute_atr(df), min_independence=1):
        assert level.timestamp >= level.window_start


def test_the_reported_family_count_matches_the_gate():
    df = _shelf_bars()

    levels = stacked_level_reaction.detect(df, compute_atr(df), min_independence=3)

    assert all(lv.metadata["independence"] >= 3 for lv in levels)


def test_consecutive_bars_inside_a_stack_are_one_test():
    """Price loitering in a zone for a week is one test, not five -- otherwise
    a single visit burns every allowed test and the first-test rule cannot be
    measured at all.
    """
    df = _shelf_bars()

    levels = stacked_level_reaction.detect(df, compute_atr(df), min_independence=1, max_tests=0)

    assert all(lv.metadata["tests_before"] == 0 for lv in levels)


# ---------------------------------------------------------------------------
# wave_entry -- lesson 13's two timings
# ---------------------------------------------------------------------------


def _wave_bars():
    """A zigzag with a lead-in leg, so the impulse origin is a real pivot."""
    rows, price = [], 112.0
    for target in (100.0, 120.0, 108.0, 145.0, 134.0, 158.0):
        step = (target - price) / 6
        for _ in range(6):
            nxt = price + step
            rows.append((price, max(price, nxt) + 0.2, min(price, nxt) - 0.2, nxt))
            price = nxt
    return make_bars(rows)


def test_confirmed_is_a_strict_subset_of_aggressive():
    """Confirmation only ever removes entries -- it waits for a change of
    character that may never come. If it ever added, `style` would not be
    measuring the lesson's question.
    """
    df = _wave_bars()
    atr = compute_atr(df)

    aggressive = wave_entry.detect(df, atr, style="aggressive")
    confirmed = wave_entry.detect(df, atr, style="confirmed")

    assert len(confirmed) <= len(aggressive)


def test_every_level_carries_the_rule_that_invalidates_it():
    """"A wave count is not a signal -- it is a map of where you are", and the
    map is only worth anything because of the invalidation.
    """
    for level in wave_entry.detect(_wave_bars(), compute_atr(_wave_bars()), style="aggressive"):
        assert level.metadata["invalidation"] is not None
        assert level.metadata["target_basis"]


def test_no_wave_five_entry_is_ever_emitted():
    """The lesson refuses late fifth waves outright."""
    levels = wave_entry.detect(_wave_bars(), compute_atr(_wave_bars()), style="aggressive")

    assert all(lv.metadata["wave"] != "wave_five" for lv in levels)


def test_a_long_is_priced_at_the_top_of_its_zone():
    """Price meets the near edge first coming back into the zone."""
    df = _wave_bars()

    for level in wave_entry.detect(df, compute_atr(df), style="aggressive"):
        if level.direction == "long":
            assert level.price == pytest.approx(level.metadata["zone_high"])
        else:
            assert level.price == pytest.approx(level.metadata["zone_low"])


# ---------------------------------------------------------------------------
# smc_inducement_entry (BigBeluga SMC Course lessons 02-05)


def _smc_course_path():
    """BOS up (protected 12.8), a pullback whose first low (13.3) is the
    inducement, a dip through it to 13.2 that holds above 12.8, then an
    internal break back up -- the lesson 05 'Entry B' sequence."""
    from tests.core.test_smc_course import PATH, bars

    df = bars(PATH[:30] + [14.2, 13.4, 14.5, 15.5, 16.5, 17.5, 18.5, 19.5, 20.5])
    return df, compute_atr(df, window=5)


def test_smc_inducement_entry_waits_for_the_inducement_and_the_internal_break():
    from market_lab.strategies.setups.swing import smc_inducement_entry

    df, atr = _smc_course_path()
    levels = smc_inducement_entry.detect(df, atr, swing_lookback=2, internal_lookback=1)
    assert len(levels) == 1
    level = levels[0]
    # Dated at the internal break's close (bar 33), not at the inducement or the dip.
    assert level.timestamp == df.index[33] and level.price == 15.5 and level.direction == "long"
    m = level.metadata
    assert (m["inducement"], m["protected"], m["target"]) == (13.3, 12.8, 19.2)
    assert m["stop"] < m["reaction"] == pytest.approx(13.2)
    assert "discount" in level.confluences


def test_smc_first_pullback_entry_is_a_limit_at_the_inducement_once_confirmed():
    from market_lab.strategies.setups.swing import smc_inducement_entry

    df, atr = _smc_course_path()
    levels = smc_inducement_entry.detect_first_pullback(df, atr, swing_lookback=2, internal_lookback=1)
    latest = levels[-1]
    # The pivot at bar 27 is only known at bar 28 (one internal bar to its right).
    assert latest.timestamp == df.index[28] and latest.price == 13.3
    assert latest.metadata["stop"] < 13.3 and latest.metadata["target"] == 19.2


def test_smc_inducement_entry_skips_a_reaction_that_breaks_the_protected_low():
    from market_lab.strategies.setups.swing import smc_inducement_entry
    from tests.core.test_smc_course import PATH, bars

    # Same shape, but the dip wicks to 12.5 -- under the 12.8 protected low --
    # while closing above it: structure holds, the entry's premise does not.
    df = bars(PATH[:30] + [14.2, 13.4, 14.5, 15.5, 16.5, 17.5], wicks={31: (12.5, None)})
    atr = compute_atr(df, window=5)
    assert smc_inducement_entry.detect(df, atr, swing_lookback=2, internal_lookback=1) == []


def test_smc_structural_stop_and_target_fns_read_the_levels_metadata():
    from market_lab.strategies.setups.swing import smc_inducement_entry

    df, atr = _smc_course_path()
    level = smc_inducement_entry.detect(df, atr, swing_lookback=2, internal_lookback=1)[0]
    assert smc_inducement_entry.structural_stop_fn(df, atr, level, 15.5) == level.metadata["stop"]
    assert smc_inducement_entry.structural_target_fn(df, atr, level, 15.5) == 19.2
