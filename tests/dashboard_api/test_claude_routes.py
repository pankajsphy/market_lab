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
