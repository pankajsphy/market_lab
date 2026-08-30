import pandas as pd
import pytest

from market_lab.core.structure import SwingPoint
from market_lab.core.waves import _rule_violation, find_wave_counts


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
