"""Textbook fixtures for every catalogued candlestick pattern.

Each pattern gets a hand-built OHLC fixture drawn to the classic definition,
asserted to fire; the sharper cases also get a near-miss fixture asserted
*not* to fire. The package had no tests at all before this, and three real
bugs were sitting in it (see the regression tests at the bottom), so these
fixtures are the spec the detector is held to.
"""

import csv
import time
from pathlib import Path

import pandas as pd
import pytest

from market_lab.core.patterns.candlestick_patterns import (
    PATTERN_SPANS,
    CandlestickPatternDetector,
)

_PATTERNS_CSV = Path(__file__).resolve().parents[2] / "src/market_lab/core/patterns/patterns.csv"


def _bars(rows: list[tuple]) -> pd.DataFrame:
    """OHLC frame from (open, high, low, close) tuples, capitalized columns
    and a daily DatetimeIndex -- the detector's input contract.
    """
    idx = pd.date_range("2026-01-05", periods=len(rows), freq="D")
    return pd.DataFrame(
        [{"Open": o, "High": h, "Low": lo, "Close": c, "Volume": 1000.0} for o, h, lo, c in rows],
        index=idx,
    )


def _names(rows: list[tuple]) -> set[str]:
    return {r.pattern_name for r in CandlestickPatternDetector(_bars(rows)).detect_all_patterns()}


# A quiet leading bar, so the 1-candle patterns that peek at the previous
# close for their trend proxy have something to compare against.
_FLAT = (100, 101, 99, 100)


# --------------------------------------------------------------- fixtures
# (pattern name, rows) -- each drawn to the textbook definition.
_FIXTURES: list[tuple[str, list[tuple]]] = [
    ("Hammer", [_FLAT, (96, 97.5, 92, 97)]),
    ("Inverted Hammer", [_FLAT, (96, 101, 95.7, 97)]),
    ("Shooting Star", [_FLAT, (102, 105, 100.8, 101)]),
    ("Hanging Man", [_FLAT, (102, 102.2, 98, 101)]),
    ("Dragonfly Doji", [_FLAT, (100, 100.1, 95, 100.05)]),
    ("Gravestone Doji", [_FLAT, (100, 105, 99.95, 100.05)]),
    ("Bullish Marubozu", [_FLAT, (100, 110, 100, 110)]),
    ("Bearish Marubozu", [_FLAT, (110, 110, 100, 100)]),
    ("Bullish Engulfing", [(100, 101, 98, 99), (98.5, 103, 98, 102.5)]),
    ("Bearish Engulfing", [(99, 101, 98, 100), (100.5, 101, 96, 97)]),
    ("Piercing Line", [(100, 101, 95, 96), (95.5, 99.5, 95, 99)]),
    ("Dark Cloud Cover", [(95, 101, 95, 100), (100.5, 101, 96, 96.5)]),
    ("Bearish Sash", [(95, 105.5, 94.5, 105), (103, 103.5, 96, 97)]),
    (
        "Morning Star",
        [(105, 106, 99, 100), (99, 99.6, 96, 98.8), (99.5, 105, 99, 104)],
    ),
    (
        "Evening Star",
        [(100, 106, 99, 105), (106, 109, 105.6, 106.2), (105.8, 106, 100, 101)],
    ),
    (
        "Three White Soldiers",
        [(100, 105.2, 99.8, 105), (102, 107.2, 101.8, 107), (104, 109.2, 103.8, 109)],
    ),
    (
        "Three Black Crows",
        [(105, 105.2, 99.8, 100), (103, 103.2, 97.8, 98), (101, 101.2, 95.8, 96)],
    ),
    (
        # Two bullish candles with a gap, then a bearish candle opening inside
        # the second body and closing into the gap without filling it.
        "Upside Tasuki Gap",
        [(100, 103, 99.5, 102.5), (104, 107, 103.8, 106.5), (106, 106.2, 103.2, 103.4)],
    ),
    (
        "Downside Tasuki Gap",
        [(102.5, 103, 99.5, 100), (98, 98.2, 95, 95.5), (96, 99.3, 95.8, 99.2)],
    ),
    (
        "Rising Three Methods",
        [
            (100, 110.5, 99.5, 110),
            (108, 108.6, 106, 107.8),
            (107.5, 108, 105.5, 107.3),
            (107, 107.5, 105, 106.8),
            (107, 115.5, 106.5, 115),
        ],
    ),
    (
        "Falling Three Methods",
        [
            (110, 110.5, 99.5, 100),
            (102, 104, 101.4, 102.2),
            (102.5, 104.5, 101.9, 102.7),
            (103, 105, 102.4, 103.2),
            (103, 103.5, 94.5, 95),
        ],
    ),
]


@pytest.mark.parametrize("pattern,rows", _FIXTURES, ids=[f[0] for f in _FIXTURES])
def test_textbook_fixture_is_detected(pattern, rows):
    assert pattern in _names(rows)


@pytest.mark.parametrize("pattern,rows", _FIXTURES, ids=[f[0] for f in _FIXTURES])
def test_detected_span_matches_the_catalogued_candle_count(pattern, rows):
    """`candle_indices` must cover exactly the candles the pattern is made
    of -- it's what the chart's bounding box is drawn from. Cross-checked
    against patterns.csv, the one accurate inventory in the package.
    """
    with _PATTERNS_CSV.open() as fh:
        expected = {row["pattern"]: int(row["candle_count"]) for row in csv.DictReader(fh)}

    hit = next(
        r for r in CandlestickPatternDetector(_bars(rows)).detect_all_patterns()
        if r.pattern_name == pattern
    )
    assert hit.candle_indices is not None, "span is what the bounding box is drawn from"
    assert len(hit.candle_indices) == expected[pattern]
    # Contiguous, and anchored so the last candle is the one the hit is dated on.
    assert hit.candle_indices == list(range(hit.candle_indices[0], hit.candle_indices[-1] + 1))
    assert hit.candle_indices[-1] == len(rows) - 1


def test_every_catalogued_pattern_has_a_fixture():
    """Guards against a detector being added or renamed without a test."""
    with _PATTERNS_CSV.open() as fh:
        catalogued = {row["pattern"] for row in csv.DictReader(fh)}
    # Doji/Spinning Top are indecision signals, deliberately not surfaced as
    # chart overlays; the FVG pair delegates to core.pd_array, which has its
    # own tests and its own catalog entry.
    not_surfaced = {"Doji", "Spinning Top", "Bullish Fair Value Gap", "Bearish Fair Value Gap"}
    assert catalogued - not_surfaced == {name for name, _ in _FIXTURES}


# ------------------------------------------------------ regression: bugs
def test_tasuki_gap_can_actually_fire():
    """Regression: both Tasuki detectors were unfireable. They required
    `prev.Close < curr.Open` AND `curr.Open < prev.Close` -- contradictory --
    so they returned False for every bar of every series ever passed in.
    """
    up = dict(_FIXTURES)["Upside Tasuki Gap"]
    down = dict(_FIXTURES)["Downside Tasuki Gap"]
    assert "Upside Tasuki Gap" in _names(up)
    assert "Downside Tasuki Gap" in _names(down)


def test_tasuki_gap_does_not_fire_once_the_gap_is_filled():
    # Same shape, but the third candle closes below the first candle's high,
    # so the gap is filled and the continuation reading is void.
    filled = [(100, 103, 99.5, 102.5), (104, 107, 103.8, 106.5), (106, 106.2, 101, 101.5)]
    assert "Upside Tasuki Gap" not in _names(filled)


def test_piercing_line_does_not_double_fire_with_bullish_engulfing():
    """Regression: Piercing Line was missing its upper bound
    (`curr.Close < prev.Open`), so every Bullish Engulfing also registered
    as a Piercing Line -- 7 of 9 on a real 265-bar chart.
    """
    engulfing = dict(_FIXTURES)["Bullish Engulfing"]
    names = _names(engulfing)
    assert "Bullish Engulfing" in names
    assert "Piercing Line" not in names


def test_dark_cloud_cover_does_not_double_fire_with_bearish_engulfing():
    engulfing = dict(_FIXTURES)["Bearish Engulfing"]
    names = _names(engulfing)
    assert "Bearish Engulfing" in names
    assert "Dark Cloud Cover" not in names


def test_piercing_line_still_fires_on_a_partial_penetration():
    # The other side of the fix: a close above the midpoint but short of the
    # prior open is a Piercing Line and must survive.
    piercing = dict(_FIXTURES)["Piercing Line"]
    assert "Piercing Line" in _names(piercing)


# ------------------------------------------------------------ near-misses
def test_engulfing_needs_to_actually_engulf():
    # Second body closes below the prior open -- covers most of it, not all.
    assert "Bullish Engulfing" not in _names([(100, 101, 98, 99), (98.5, 100, 98, 99.5)])


def test_hammer_needs_a_preceding_down_move():
    # Identical hammer shape, but the prior close is below it, so there is
    # no down move for it to reverse.
    assert "Hammer" not in _names([(90, 91, 89, 90), (96, 97.5, 92, 97)])


def test_three_white_soldiers_needs_all_three_to_be_long():
    stunted = [(100, 105.2, 99.8, 105), (102, 107.2, 101.8, 107), (104, 109.2, 103.8, 104.4)]
    assert "Three White Soldiers" not in _names(stunted)


# ------------------------------------------------------------ performance
def test_detection_is_fast_enough_for_an_interactive_chart():
    """The original per-bar `.iloc` scan cost ~280 ms for 265 bars (~1.1 s on
    a 1000-bar intraday chart), which would have swamped the ~20 ms chart
    request the OHLCV cache buys. Detection runs once per request, so it has
    to stay small next to that.
    """
    rows = [(100 + (i % 7), 103 + (i % 7), 97 + (i % 7), 101 + (i % 5)) for i in range(1000)]
    df = _bars(rows)

    start = time.perf_counter()
    CandlestickPatternDetector(df).detect_all_patterns()
    elapsed_ms = (time.perf_counter() - start) * 1000

    assert elapsed_ms < 150, f"detection took {elapsed_ms:.0f} ms for {len(df)} bars"


def test_span_table_matches_the_catalogued_candle_counts():
    """Covers the four patterns that have no fixture above (Doji, Spinning
    Top, and the FVG pair), so the table can't drift from patterns.csv.
    """
    with _PATTERNS_CSV.open() as fh:
        expected = {row["pattern"]: int(row["candle_count"]) for row in csv.DictReader(fh)}
    assert PATTERN_SPANS == expected
