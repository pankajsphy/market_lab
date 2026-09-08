"""The CONTEXT digest Ask Claude is fed.

These test the *formatting*, not the detectors -- the digest is the only
thing Claude sees, so a block that drops the evidence behind a claim is a
correctness bug even when every detector underneath it is right.
"""

import pandas as pd

from market_lab.core.structure import SwingPoint
from market_lab.dashboard_api.claude_routes import _wave_lines
from tests.core.test_waves import _TRUNCATED, _ONE_LEG, _bars_and_swings


def _flat(n=60):
    idx = pd.date_range("2026-01-05", periods=n, freq="D")
    closes = [100.0] * n
    return pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": [1] * n},
        index=idx,
    )


def test_a_truncation_carries_its_shortfall_and_its_sub_count():
    """Lesson 12's confirmation is internal completeness, and the shortfall
    is what separates a clear failure from a near-tie. A digest that said
    only "truncated" would invite exactly the overconfident read the lesson
    warns about.
    """
    df, swings = _bars_and_swings(_TRUNCATED)

    text = "\n".join(_wave_lines(df, swings))

    assert "truncated" in text
    assert "fell short" in text and "%" in text
    assert "sub-waves" in text
    assert "truncation evidence:" in text


def test_an_ordinary_count_carries_no_truncation_lines():
    df, swings = _bars_and_swings(_TRUNCATED, w5_shape=_ONE_LEG)
    # Same prices, but wave 5 doesn't subdivide -- so no count survives and
    # the block must say so rather than going quiet.
    lines = _wave_lines(df, swings)

    assert lines == ["Elliott count: no valid five-wave count over these swings"]


def test_no_count_is_stated_not_omitted():
    """An absent block would leave Claude unable to tell "no valid count"
    from "waves weren't looked at" -- and it will happily fill that gap.
    """
    lines = _wave_lines(_flat(), [])

    assert len(lines) == 1
    assert "no valid five-wave count" in lines[0]


def test_the_label_names_the_frame():
    df, swings = _bars_and_swings(_TRUNCATED)

    assert _wave_lines(df, swings, label=" (4h)")[0].startswith("Elliott count (4h):")


def test_every_pivot_appears_with_its_price():
    df, swings = _bars_and_swings(_TRUNCATED)

    pivots = _wave_lines(df, swings)[1]

    for label in ("0", "1", "2", "3", "4", "5"):
        assert f"{label} " in pivots
    assert "300.0000" in pivots  # wave 3's extreme, the one wave 5 missed


# ---------------------------------------------------------------------------
# The structural read (BigBeluga's BSX write-up)
# ---------------------------------------------------------------------------

from tests.core.test_break_retest import _BREAKOUT, _DOWNTREND, _frame, _leg  # noqa: E402

from market_lab.dashboard_api.claude_routes import _narrative_lines  # noqa: E402


def _held_frame():
    return _frame(_DOWNTREND + _BREAKOUT + _leg(92, 67, 5) + _leg(67, 104, 9))


def _failed_frame():
    return _frame(_DOWNTREND + _BREAKOUT + _leg(92, 55, 9) + _leg(55, 58, 4))


def test_no_setup_is_stated_not_omitted():
    """An absent block leaves Claude unable to tell "no chain found" from
    "structure wasn't looked at", and it will fill that gap.
    """
    lines = _narrative_lines(_frame([(100.0, 100.5, 99.5, 100.0)] * 80))

    assert len(lines) == 1
    assert "no recent break-and-retest" in lines[0]


def test_a_held_retest_and_a_failed_one_read_differently():
    """The distinction the prompt leans on. Both have a valid break behind
    them; only one is a setup.
    """
    held = "\n".join(_narrative_lines(_held_frame()))
    failed = "\n".join(_narrative_lines(_failed_frame()))

    assert "HELD" in held and "FAILED" not in held
    assert "FAILED" in failed


def test_the_invalidation_level_is_always_quoted():
    text = "\n".join(_narrative_lines(_held_frame()))

    assert "invalidation:" in text
    assert "ends the premise" in text


def test_the_shift_is_never_called_an_mss():
    """`core.structure` has no MSS label; using the source's word would imply
    a detector that does not exist.
    """
    text = "\n".join(_narrative_lines(_held_frame()))

    assert "ChoCH" in text
    assert "not an MSS" in text


def test_the_label_names_the_frame():
    assert _narrative_lines(_held_frame(), label=" (daily)")[0].startswith(
        "Structural read (daily):"
    )


def test_news_timing_is_placed_against_the_break():
    """Handed two separate lists a narrator has to guess the relationship;
    the offset is the whole observation.
    """
    import datetime as dt

    df = _held_frame()
    after = df.index[-1].date() + dt.timedelta(days=5)

    text = "\n".join(_narrative_lines(df, news_dates=[after]))

    assert "news vs structure" in text
    assert "the break came first" in text


# ---------------------------------------------------------------------------
# _divergence_lines -- how divergence is stated to the model
# ---------------------------------------------------------------------------

import numpy as np  # noqa: E402

from market_lab.dashboard_api.claude_routes import _divergence_lines  # noqa: E402


def _diverging_frame() -> pd.DataFrame:
    """A higher high reached on visibly weaker momentum -- regular bearish.

    Built from real bars rather than a hand-written oscillator because this
    block computes all six itself; a synthetic series would test nothing about
    what the digest actually says.
    """
    close = np.concatenate([
        np.linspace(100, 140, 40),
        np.linspace(140, 125, 20),
        np.linspace(125, 143, 40),  # higher high, shallower slope
        np.linspace(143, 138, 20),
    ])
    idx = pd.date_range("2026-01-01", periods=len(close), freq="D")
    return pd.DataFrame(
        {"open": close, "high": close + 1, "low": close - 1, "close": close, "volume": 1e6},
        index=idx,
    )


def test_a_divergence_is_reported_with_its_kind_reading_and_agreement():
    lines = _divergence_lines(_diverging_frame())

    body = "\n".join(lines[1:])
    assert "regular bearish -> reversal" in body
    assert "/6 agree" in body


def test_the_confirmation_lag_is_always_stated():
    """A divergence without its lag reads as live when it is days old, and
    `find_swings` centres its window so it never is.
    """
    lines = _divergence_lines(_diverging_frame())

    assert "knowable" in lines[1] and "bars ago" in lines[1]


def test_agreement_is_framed_as_rarity_and_never_as_edge():
    """The design assumed confluence carried the signal; the measurement said
    48.8% at one oscillator against 50.6% at five. The header has to carry
    that, or a narrator will sell four-of-six as confidence.
    """
    header = _divergence_lines(_diverging_frame())[0].lower()

    assert "not whether it works" in header
    assert "48.8%" in header and "50.6%" in header


def test_no_divergence_is_stated_rather_than_omitted():
    """Silence would read as "not checked". This block always answers."""
    flat = pd.DataFrame(
        {"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0, "volume": 1e6},
        index=pd.date_range("2026-01-01", periods=60, freq="D"),
    )

    lines = _divergence_lines(flat)

    assert len(lines) == 1
    assert "none across RSI/MACD/CVD/OBV/Stochastic/MFI" in lines[0]


def test_stale_divergences_are_dropped_by_the_recency_window():
    """A divergence from 80 bars ago is history, not a read on now."""
    assert "none across" in _divergence_lines(_diverging_frame(), recent_bars=5)[0]


def test_the_label_names_the_frame_for_divergence():
    lines = _divergence_lines(_diverging_frame(), label=" (4h)")

    assert lines[0].startswith("divergence (4h)")
