import pandas as pd
import pytest

from market_lab.core.structure import SwingPoint
from market_lab.core.waves import _rule_violation, _score, find_wave_counts


def _swings(prices: list[float], *, start_type: str = "L") -> list[SwingPoint]:
    """Alternating swings at the given prices.

    Built by hand rather than run through `find_swings`, so the wave logic
    is tested independently of pivot detection -- the same isolation
    `test_liquidity.py` uses.
    """
    idx = pd.date_range("2026-01-05", periods=len(prices), freq="D")
    types = ["L", "H"] if start_type == "L" else ["H", "L"]
    return [
        SwingPoint(date=idx[i], type=types[i % 2], price=float(p))
        for i, p in enumerate(prices)
    ]


def _leg(start: float, end: float, n: int) -> list[float]:
    """`n` bars stepping from `start` to `end`, excluding start."""
    return [start + (end - start) * (i + 1) / n for i in range(n)]


# How wave 5 subdivides, as fractions of the wave-4 -> wave-5 distance.
# Five legs means four interior turning points, which is what `find_swings`
# can actually mark -- its window is centered, so the first and last bar of
# a span are never pivots.
_FIVE_LEGS = (0.55, 0.30, 0.85, 0.60, 1.0)
_THREE_LEGS = (0.60, 0.35, 1.0)
_ONE_LEG = (1.0,)


def _bars_and_swings(
    prices: list[float],
    *,
    w5_shape: tuple[float, ...] = _FIVE_LEGS,
    bars_per_leg: int = 3,
    w3_volume: float = 1000.0,
    w5_volume: float = 1000.0,
    with_volume: bool = True,
):
    """A bar frame tracing `prices`, plus swings marking its six pivots.

    Waves 1-4 run in straight legs; wave 5 is shaped by `w5_shape` so a test
    can hand the detector a fifth that subdivides, one that doesn't, and one
    too short to tell.
    """
    closes = [prices[0]]
    pivots = [0]
    for i in range(1, 5):
        closes += _leg(closes[-1], prices[i], bars_per_leg)
        pivots.append(len(closes) - 1)

    base, span = prices[4], prices[5] - prices[4]
    for frac in w5_shape:
        closes += _leg(closes[-1], base + span * frac, bars_per_leg)
    pivots.append(len(closes) - 1)

    idx = pd.date_range("2026-01-05", periods=len(closes), freq="D")
    data = {"open": closes, "high": closes, "low": closes, "close": closes}
    if with_volume:
        # Wave 3 spans pivots[2]..pivots[3], wave 5 spans pivots[4]..end.
        vol = [1000.0] * len(closes)
        for i in range(pivots[2], pivots[3] + 1):
            vol[i] = w3_volume
        for i in range(pivots[4], len(closes)):
            vol[i] = w5_volume
        data["volume"] = vol
    df = pd.DataFrame(data, index=idx)

    swings = [
        SwingPoint(date=idx[pos], type="L" if i % 2 == 0 else "H", price=float(prices[i]))
        for i, pos in enumerate(pivots)
    ]
    return df, swings


# A count that breaks nothing but the wave-5 progress test: waves 100 / 150 /
# 40, with wave 5 stopping 10 short of wave 3's 300. Same prices the sanity
# test below has always used.
_TRUNCATED = [100.0, 200.0, 150.0, 300.0, 250.0, 290.0]


# A textbook bullish impulse, built backwards from Lesson 06's ratios:
#   wave 1  100 -> 200      (length 100)
#   wave 2  retraces 0.618  -> 138.2
#   wave 3  1.618 of wave 1 -> 300
#   wave 4  retraces 0.382  -> 238.2
#   wave 5  equality        -> 338.2
_TEXTBOOK = [100.0, 200.0, 138.2, 300.0, 238.2, 338.2]


def test_finds_a_textbook_impulse_and_scores_it_highly():
    counts = find_wave_counts(_swings(_TEXTBOOK))

    assert len(counts) == 1
    count = counts[0]
    assert count.direction == "bullish"
    assert count.kind == "impulse"
    assert [p.label for p in count.points] == ["0", "1", "2", "3", "4", "5"]
    assert count.score > 0.9
    assert count.ratios["w2_retrace"] == pytest.approx(0.618, abs=0.01)
    assert count.ratios["w3_projection"] == pytest.approx(1.618, abs=0.01)
    assert count.ratios["w4_retrace"] == pytest.approx(0.382, abs=0.01)
    assert count.ratios["w5_projection"] == pytest.approx(1.0, abs=0.01)


def test_finds_the_mirrored_bearish_impulse():
    # Every price reflected about 400 -- the rules must mirror exactly.
    bearish = [400.0 - p for p in _TEXTBOOK]

    counts = find_wave_counts(_swings(bearish, start_type="H"))

    assert len(counts) == 1
    assert counts[0].direction == "bearish"
    assert counts[0].score > 0.9


# --------------------------------------------------------------- the rules
def test_rule_1_wave_2_may_not_retrace_past_wave_1s_origin():
    # Wave 2 down to 95, below the 100 the move began at.
    prices = [100.0, 200.0, 95.0, 300.0, 238.2, 338.2]
    assert "rule 1" in _rule_violation(prices, bullish=True)
    assert find_wave_counts(_swings(prices)) == []


def test_rule_2_wave_3_may_not_be_the_shortest():
    # Waves: 1 is 100 long, 3 is 20, 5 is 60 -- wave 3 shortest of the three.
    prices = [100.0, 200.0, 150.0, 170.0, 160.0, 220.0]
    assert "rule 2" in _rule_violation(prices, bullish=True)
    assert find_wave_counts(_swings(prices), allow_diagonal=False) == []


def test_rule_3_wave_4_may_not_enter_wave_1_territory():
    # Wave 4 down to 190, back below wave 1's high of 200.
    prices = [100.0, 200.0, 150.0, 400.0, 190.0, 500.0]
    assert "rule 3" in _rule_violation(prices, bullish=True)
    assert find_wave_counts(_swings(prices), allow_diagonal=False) == []


# ------------------------------------------------------------- diagonals
def test_a_wedging_overlap_is_reclassified_as_a_diagonal():
    """Lesson 10: leading and ending diagonals are the documented exception
    to rule 3 -- wave 4 may enter wave 1's territory when the structure
    contracts.
    """
    # Waves shrink in turn (100 > 80 > 40) and wave 4 overlaps wave 1.
    prices = [100.0, 200.0, 150.0, 230.0, 195.0, 235.0]
    assert "rule 3" in _rule_violation(prices, bullish=True)

    counts = find_wave_counts(_swings(prices), allow_diagonal=True)

    assert len(counts) == 1
    assert counts[0].kind == "diagonal"


def test_an_overlap_without_a_wedge_is_still_rejected():
    # Wave 4 overlaps wave 1, but the waves expand rather than contract, so
    # this is simply a broken count and not a diagonal.
    prices = [100.0, 200.0, 150.0, 400.0, 190.0, 900.0]

    assert find_wave_counts(_swings(prices), allow_diagonal=True) == []


def test_diagonals_can_be_turned_off():
    prices = [100.0, 200.0, 150.0, 230.0, 195.0, 235.0]
    assert find_wave_counts(_swings(prices), allow_diagonal=True)
    assert find_wave_counts(_swings(prices), allow_diagonal=False) == []


# ------------------------------------------------------------- extensions
def test_identifies_the_extended_wave():
    # Wave 3 runs 400 against wave 1's 100 and wave 5's 100 (Lesson 07).
    prices = [100.0, 200.0, 150.0, 550.0, 450.0, 600.0]
    counts = find_wave_counts(_swings(prices))
    assert counts and counts[0].extended_wave == "3"


def test_a_proportionate_impulse_has_no_extended_wave():
    counts = find_wave_counts(_swings(_TEXTBOOK))
    # 100 / 161.8 / 100 -- wave 3 leads but not by the margin that makes it
    # *the* extension.
    assert counts[0].extended_wave is None


# ------------------------------------------------------------- truncation
def test_a_completed_fifth_that_fails_to_exceed_wave_3_is_a_truncation():
    """Lesson 12: a fifth that finished its own five sub-waves but stopped
    short of wave 3's extreme is a truncation, not a broken count.
    """
    df, swings = _bars_and_swings(_TRUNCATED)
    assert "truncation" in _rule_violation(_TRUNCATED, bullish=True)

    counts = find_wave_counts(swings, bars=df)

    assert len(counts) == 1
    assert counts[0].kind == "truncated"


def test_a_fifth_still_subdividing_is_not_a_truncation():
    """The lesson's central claim, and the expensive mistake it names:
    calling a truncation before wave 5 has completed its internal five.
    """
    df, swings = _bars_and_swings(_TRUNCATED, w5_shape=_ONE_LEG)

    assert find_wave_counts(swings, bars=df) == []


def test_three_sub_waves_are_not_five():
    df, swings = _bars_and_swings(_TRUNCATED, w5_shape=_THREE_LEGS)

    assert find_wave_counts(swings, bars=df) == []


def test_truncation_can_be_turned_off():
    df, swings = _bars_and_swings(_TRUNCATED)
    assert find_wave_counts(swings, bars=df, allow_truncation=True)
    assert find_wave_counts(swings, bars=df, allow_truncation=False) == []


def test_without_bars_a_truncation_is_rejected_as_before():
    """No frame means the sub-count cannot run, and Lesson 12 makes that
    check the confirmation -- so every caller that doesn't pass bars keeps
    exactly the behaviour it had before truncation existed.
    """
    _, swings = _bars_and_swings(_TRUNCATED)

    assert find_wave_counts(swings) == []


def test_a_span_too_short_to_resolve_five_legs_is_rejected():
    """Unresolvable, not un-truncated. Two bars a leg leaves eleven bars
    between waves 4 and 5, below the minimum at which five legs could be
    told apart from noise.
    """
    df, swings = _bars_and_swings(_TRUNCATED, bars_per_leg=2)

    assert find_wave_counts(swings, bars=df) == []


def test_a_larger_shortfall_outranks_a_near_tie():
    """The lesson gives no threshold for *whether* a fifth is truncated, so
    any shortfall qualifies -- but a fifth that missed by a hair is
    indistinguishable from an ordinary marginal one and must not present as
    confidently as a clear failure.
    """
    clear = _bars_and_swings([100.0, 200.0, 150.0, 300.0, 250.0, 260.0])
    near_tie = _bars_and_swings([100.0, 200.0, 150.0, 300.0, 250.0, 299.5])

    clear_count = find_wave_counts(clear[1], bars=clear[0])[0]
    near_count = find_wave_counts(near_tie[1], bars=near_tie[0])[0]

    assert clear_count.kind == near_count.kind == "truncated"
    assert clear_count.evidence["shortfall"] > near_count.evidence["shortfall"]
    assert clear_count.score > near_count.score


def test_truncation_only_ever_lowers_a_score():
    """The credibility factor is a multiplier capped at 1.0, which is what
    keeps admitting truncation from admitting noise: it can never push a
    count past a `min_score` gate a clean impulse would fail.
    """
    df, swings = _bars_and_swings(_TRUNCATED)
    count = find_wave_counts(swings, bars=df)[0]

    assert count.score <= _score(count.ratios)
    assert all(0.0 <= v <= 1.0 for v in count.evidence.values())


def test_fading_volume_into_wave_5_is_credited():
    """Lesson 12 lists the impulse's lowest volume as a truncation cue."""
    faded = _bars_and_swings(_TRUNCATED, w3_volume=1000.0, w5_volume=400.0)
    heavy = _bars_and_swings(_TRUNCATED, w3_volume=1000.0, w5_volume=1500.0)

    faded_count = find_wave_counts(faded[1], bars=faded[0])[0]
    heavy_count = find_wave_counts(heavy[1], bars=heavy[0])[0]

    assert faded_count.evidence["volume_fade"] > heavy_count.evidence["volume_fade"]


def test_a_frame_without_volume_scores_neutral_not_zero():
    """A missing metric is not a failing one -- indices and some feeds carry
    no usable volume, and scoring that 0.0 would penalise every count on
    those symbols for the data's shortcoming.
    """
    df, swings = _bars_and_swings(_TRUNCATED, with_volume=False)

    assert find_wave_counts(swings, bars=df)[0].evidence["volume_fade"] == 0.5


def test_a_count_that_both_overlaps_and_truncates_is_a_diagonal():
    """Rule 3 is checked first, so the documented exception wins -- a
    truncated ending diagonal is a diagonal before it is a truncation.
    """
    # Waves shrink (100 > 80 > 30), wave 4 overlaps wave 1, and wave 5 stops
    # short of wave 3.
    prices = [100.0, 200.0, 150.0, 230.0, 195.0, 225.0]
    df, swings = _bars_and_swings(prices)

    assert "rule 3" in _rule_violation(prices, bullish=True)
    assert find_wave_counts(swings, bars=df)[0].kind == "diagonal"


def test_an_ordinary_impulse_carries_no_shortfall_and_no_evidence():
    counts = find_wave_counts(_swings(_TEXTBOOK))

    assert counts[0].ratios["w5_shortfall"] == 0.0
    assert counts[0].evidence == {}


# --------------------------------------------------------------- sanity
def test_a_fifth_wave_that_fails_to_exceed_wave_3_is_not_an_impulse():
    prices = [100.0, 200.0, 150.0, 300.0, 250.0, 290.0]
    assert "wave 5" in _rule_violation(prices, bullish=True)


def test_a_flat_series_produces_no_counts():
    assert find_wave_counts(_swings([100.0] * 6)) == []


def test_too_few_swings_produce_no_counts():
    assert find_wave_counts(_swings(_TEXTBOOK[:5])) == []
    assert find_wave_counts([]) == []


def test_counts_come_back_best_fit_first():
    # A textbook impulse followed by a second, less well-proportioned one.
    prices = _TEXTBOOK + [300.0, 500.0, 420.0, 700.0, 620.0, 800.0]
    counts = find_wave_counts(_swings(prices))
    assert len(counts) > 1
    assert counts == sorted(counts, key=lambda c: c.score, reverse=True)


def test_min_score_drops_weak_fits():
    prices = [100.0, 200.0, 199.0, 500.0, 400.0, 510.0]
    assert find_wave_counts(_swings(prices), min_score=0.0)
    assert find_wave_counts(_swings(prices), min_score=0.8) == []


def test_a_random_walk_yields_no_strong_count():
    """The guard against the criticism that automated Elliott finds a wave
    in anything: on noise, counts may survive the rules but must not score
    like a textbook impulse.
    """
    import random

    rng = random.Random(7)
    price = 100.0
    prices = []
    for _ in range(60):
        price += rng.uniform(-8, 8)
        prices.append(price)

    counts = find_wave_counts(_swings(prices), min_score=0.9)

    assert counts == []
