"""Wave entry zones (Wave Analysis lesson 13).

Bars are built by hand as clean zigzags so each test states exactly which
geometry it asserts about.

Two tests carry the module. Every zone must be computable *before* price
reaches it -- reading an entry off a finished count would price a trade with
knowledge of how wave 5 ended. And reaching a zone must not be confused with
confirming it: "the zone says where, structure says when" is the lesson's own
sentence and the measured difference between 49.6% and 63.0%.
"""

import pandas as pd
import pytest

from market_lab.core.structure import SwingPoint
from market_lab.core.wave_entries import find_wave_entries, live_entries


def _bars(points, per_leg=6):
    """A zigzag through `points`, one bar per step.

    `find_swings` centres its window, so the first and last points of a
    zigzag can never be pivots. Every fixture therefore starts with a
    throwaway lead-in leg whose only job is to make the *second* point a
    detectable swing.
    """
    rows, price = [], points[0]
    for target in points[1:]:
        step = (target - price) / per_leg
        for _ in range(per_leg):
            nxt = price + step
            rows.append((price, max(price, nxt) + 0.2, min(price, nxt) - 0.2, nxt))
            price = nxt
    idx = pd.date_range("2026-01-01", periods=len(rows), freq="D")
    o, h, low, c = zip(*rows)
    return pd.DataFrame(
        {"open": o, "high": h, "low": low, "close": c, "volume": 1_000_000.0}, index=idx
    )


def _impulse():
    """0->1 up, 2 retraces ~60%, 3 up, 4 retraces ~30%, 5 up."""
    return _bars([112, 100, 120, 108, 145, 134, 158])


def _from(entries, kind, origin):
    """The entry of `kind` whose retraced leg starts at `origin`.

    Fixtures carry a lead-in leg, so "the first wave_two" is not necessarily
    the one a test means.
    """
    return next(
        e for e in entries
        if e.kind == kind and abs(e.origin - origin) < 1.0
    )


# ------------------------------------------------------------------ zones
def test_the_wave_two_zone_is_the_50_to_618_retracement_of_wave_one():
    df = _bars([112, 100, 120, 108, 145])

    two = _from(find_wave_entries(df), "wave_two", origin=100.0)

    # 50% and 61.8% back from 120 toward 100.
    span = two.extreme - two.origin
    assert two.zone_low == pytest.approx(two.extreme - span * 0.618, abs=0.01)
    assert two.zone_high == pytest.approx(two.extreme - span * 0.500, abs=0.01)


def test_the_wave_two_invalidation_is_rule_one():
    """"A breach beyond the start of wave one" -- nothing else."""
    df = _bars([112, 100, 120, 108, 145])

    two = _from(find_wave_entries(df), "wave_two", origin=100.0)

    assert two.invalidation == two.origin
    assert "rule 1" in two.detail["rule"]


def test_the_wave_four_invalidation_is_the_wave_one_high():
    """Rule 3: wave 4 does not enter wave 1 territory."""
    four = [e for e in find_wave_entries(_impulse()) if e.kind == "wave_four"]

    assert four
    # The wave-1 high, whichever count this is: ~120 for the intended one.
    assert any(abs(e.invalidation - 120.0) < 1.0 for e in four)
    assert all("rule 3" in e.detail["rule"] for e in four)


def test_the_deep_edge_is_carried_separately_from_the_zone():
    """"Sometimes 78.6% on sharper second waves" is a deeper, different trade;
    widening the zone to include it would hide that.
    """
    two = _from(find_wave_entries(_bars([112, 100, 120, 108, 145])), "wave_two", origin=100.0)

    span = two.extreme - two.origin
    assert two.deep_edge == pytest.approx(two.extreme - span * 0.786, abs=0.01)
    assert two.deep_edge < two.zone_low


def test_targets_come_from_lesson_six():
    entries = find_wave_entries(_impulse())

    two = next(e for e in entries if e.kind == "wave_two")
    assert "1.618" in two.target_basis
    four = [e for e in entries if e.kind == "wave_four"]
    if four:
        assert "equality" in four[0].target_basis


# ------------------------------------------------------------- causality
def test_every_zone_is_computable_before_price_could_reach_it():
    """The whole design. A zone known only after the retracement happened is
    not a zone anyone could have traded.
    """
    for entry in find_wave_entries(_impulse()):
        assert entry.knowable_at > entry.extreme_date
        if entry.reached_at is not None:
            assert entry.reached_at >= entry.knowable_at


def test_confirmation_never_precedes_reaching_the_zone():
    for entry in find_wave_entries(_impulse()):
        if entry.confirmed_at is not None:
            assert entry.reached_at is not None
            assert entry.confirmed_at > entry.reached_at


# ------------------------------------------------------------- the states
def test_reached_and_confirmed_are_not_the_same_state():
    """"The zone says where. Structure says when." Measured, the difference is
    49.6% against 63.0%, so collapsing them would erase the finding.
    """
    statuses = {e.status for e in find_wave_entries(_impulse())}

    assert statuses <= {"pending", "reached", "confirmed", "invalidated"}


def test_a_breach_of_the_invalidation_kills_the_entry():
    # Wave 1 up to 120, then a retracement that runs straight through 100.
    df = _bars([112, 100, 120, 95, 110])

    two = [e for e in find_wave_entries(df) if e.kind == "wave_two"]

    assert two
    assert any(e.status == "invalidated" for e in two)
    assert all(e.confirmed_at is None for e in two if e.status == "invalidated")


def test_invalidation_is_checked_before_the_zone_is_reached():
    """A count can be killed before the trade ever triggers, and a zone touch
    after that is not an entry.
    """
    df = _bars([112, 100, 120, 95, 115])

    for entry in find_wave_entries(df):
        if entry.status == "invalidated" and entry.reached_at is not None:
            assert entry.reached_at <= entry.invalidated_at


def test_live_entries_excludes_the_invalidated():
    entries = find_wave_entries(_bars([112, 100, 120, 95, 115]))

    assert all(e.status != "invalidated" for e in live_entries(entries))


# ------------------------------------------------------ what is refused
def test_there_is_no_wave_five_entry():
    """The lesson refuses late fifth waves outright -- "the move is maturing,
    the risk is asymmetric against you".
    """
    kinds = {e.kind for e in find_wave_entries(_impulse())}

    assert "wave_five" not in kinds
    assert kinds <= {"wave_two", "wave_four", "correction_c"}


def test_kinds_filters_rather_than_the_caller():
    entries = find_wave_entries(_impulse(), kinds=("wave_two",))

    assert {e.kind for e in entries} <= {"wave_two"}


def test_an_empty_or_flat_frame_yields_nothing():
    assert find_wave_entries(pd.DataFrame()) == []
    flat = _bars([100, 100.0001])
    assert find_wave_entries(flat) == []


def test_swings_may_be_supplied_rather_than_recomputed():
    df = _impulse()
    hand = [
        SwingPoint(date=df.index[6], type="L", price=100.0),
        SwingPoint(date=df.index[12], type="H", price=120.0),
        SwingPoint(date=df.index[18], type="L", price=108.0),
    ]

    entries = find_wave_entries(df, hand)

    assert any(e.kind == "wave_two" for e in entries)
