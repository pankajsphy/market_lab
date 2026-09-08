"""Confluence across heterogeneous level types.

`KeyLevel`s are built by hand rather than run through the adapters, so each
test states exactly which arrangement it is asserting about.

Three tests carry the module. A zero-width level must cluster with a
zone-shaped one (the case `pd_array.find_zone_confluence` rejects outright,
and the reason this module exists). Independence must count families rather
than members, or the chattiest detector decides the score. And a structural
level must not decay, or this module contradicts the S/R map it consumes.
"""

from datetime import datetime, timedelta

import pandas as pd
import pytest

from market_lab.core.key_levels import (
    KeyLevel,
    build_key_levels,
    nearest_cluster,
    relevance,
    top_key_levels,
)

DAY = timedelta(days=1)
T0 = datetime(2026, 1, 1)


def _level(price, *, family="period", source="pdh", low=None, high=None,
           known_from=T0, period="D", tests=0):
    return KeyLevel(
        price=price, low=price if low is None else low, high=price if high is None else high,
        source=source, family=family, known_from=known_from, period=period, tests=tests,
    )


# ------------------------------------------------------- the reconciliation
def test_a_single_price_level_clusters_with_a_zone():
    """A PDH is a price and an order block is a band. Overlapping them is the
    whole job, and it is exactly what `find_zone_confluence` cannot do -- it
    rejects zero-width bands outright.
    """
    levels = [
        _level(100.0, family="period", source="pdh"),
        _level(100.0, family="zone", source="ob", low=99.5, high=100.5, period=None),
    ]

    clusters = build_key_levels(levels, atr=1.0, as_of=T0, min_independence=2)

    assert len(clusters) == 1
    assert clusters[0].independence == 2
    assert set(clusters[0].families) == {"period", "zone"}


def test_levels_far_apart_do_not_cluster():
    levels = [_level(100.0, family="period"), _level(140.0, family="zone", period=None)]

    assert build_key_levels(levels, atr=1.0, as_of=T0, min_independence=2) == []


def test_clustering_does_not_chain():
    """Anchor-based, not last-member-based: a run of levels each just inside
    the tolerance must not merge into one cluster spanning many times it.
    """
    levels = [_level(100.0 + i * 0.4, family=f, period=None)
              for i, f in enumerate(("period", "zone", "structure", "profile"))]

    clusters = build_key_levels(levels, atr=1.0, as_of=T0, merge_atr=0.25, min_independence=1)

    assert len(clusters) > 1
    assert all(c.high - c.low < 1.5 for c in clusters)


# --------------------------------------------------------- independence
def test_independence_counts_families_not_members():
    """Three FVGs at one price is one observation with a stutter. Counting
    members would let the chattiest detector decide the score --
    `find_fair_value_gaps` alone yields hundreds of zones per frame.
    """
    levels = [_level(100.0, family="zone", source="fvg", low=99.8, high=100.2, period=None)
              for _ in range(3)]

    clusters = build_key_levels(levels, atr=1.0, as_of=T0, min_independence=1)

    assert len(clusters[0].members) == 3
    assert clusters[0].independence == 1


def test_the_default_floor_is_three_families():
    """Measured: 2 families cover 44% of a chart's price range and carry
    nothing; 3 cover 19%.
    """
    two = [_level(100.0, family="period"), _level(100.0, family="zone", low=99.8, high=100.2, period=None)]

    assert build_key_levels(two, atr=1.0, as_of=T0) == []
    assert build_key_levels(two, atr=1.0, as_of=T0, min_independence=2) != []


# ---------------------------------------------------------------- decay
def test_a_reference_level_decays_with_age():
    fresh = _level(100.0, known_from=T0, period="D")
    old = _level(100.0, known_from=T0 - 20 * DAY, period="D")

    assert relevance(fresh, as_of=T0) > relevance(old, as_of=T0)


def test_a_monthly_level_decays_more_slowly_than_a_daily_one():
    """"Prior week/month carry even more weight" and "a week later it's much
    less relevant" is said of a *daily* level. One constant in own-period
    units is the only way both stay true.
    """
    week_later = T0 + 7 * DAY
    daily = _level(100.0, known_from=T0, period="D")
    monthly = _level(100.0, known_from=T0, period="M")

    assert relevance(monthly, as_of=week_later) > relevance(daily, as_of=week_later)


def test_each_test_after_the_first_weakens_a_reference_level():
    """"The cleanest reactions happen on the first test.\""""
    untested = _level(100.0, tests=0)
    twice = _level(100.0, tests=2)

    assert relevance(untested, as_of=T0) > relevance(twice, as_of=T0)


def test_a_structural_level_never_decays():
    """Lesson 14 scores age and tests as *strength* for S/R -- they are what
    qualified the level. Decaying them here would contradict the map this
    module consumes.
    """
    old = _level(100.0, family="structure", source="sr", known_from=T0 - 400 * DAY,
                 period=None, tests=6)

    assert relevance(old, as_of=T0) == 1.0


# ------------------------------------------------------------- causality
def test_a_level_not_yet_knowable_is_excluded():
    levels = [
        _level(100.0, family="period", known_from=T0),
        _level(100.0, family="zone", low=99.8, high=100.2, known_from=T0 + 5 * DAY, period=None),
    ]

    assert build_key_levels(levels, atr=1.0, as_of=T0, min_independence=2) == []


def test_a_clusters_known_from_is_its_latest_member():
    """The cluster is not knowable until every member is."""
    levels = [
        _level(100.0, family="period", known_from=T0),
        _level(100.0, family="zone", low=99.8, high=100.2, known_from=T0 + 3 * DAY, period=None),
        _level(100.0, family="profile", known_from=T0 + 1 * DAY, period=None),
    ]

    cluster = build_key_levels(levels, atr=1.0, as_of=T0 + 10 * DAY, min_independence=2)[0]

    assert cluster.known_from == T0 + 3 * DAY


# ------------------------------------------------------------- selection
def test_the_map_keeps_one_cluster_either_side_of_price():
    """The unrepresented side is the one a reader most needs -- the rule
    `build_sr_map` already settled.
    """
    def _trio(price, known):
        return [_level(price, family=f, low=price - 0.1, high=price + 0.1, known_from=known,
                       period=None if f != "period" else "D")
                for f in ("period", "zone", "structure")]

    levels = _trio(100.0, T0) + _trio(101.0, T0) + _trio(90.0, T0 - 30 * DAY)
    clusters = build_key_levels(levels, atr=1.0, as_of=T0, min_independence=3)

    chosen = top_key_levels(clusters, price=99.0, max_levels=2)

    assert any(c.price > 99.0 for c in chosen)
    assert any(c.price < 99.0 for c in chosen)


def test_nearest_cluster_is_nearest_by_price_not_strongest():
    def _trio(price):
        return [_level(price, family=f, low=price - 0.1, high=price + 0.1,
                       period=None if f != "period" else "D")
                for f in ("period", "zone", "structure")]

    clusters = build_key_levels(_trio(105.0) + _trio(110.0), atr=1.0, as_of=T0)

    assert nearest_cluster(clusters, 100.0, direction="up").price == pytest.approx(105.0, abs=0.5)


def test_a_cluster_you_are_standing_in_is_not_ahead_of_you():
    levels = [_level(100.0, family=f, low=99.0, high=101.0, period=None if f != "period" else "D")
              for f in ("period", "zone", "structure")]
    clusters = build_key_levels(levels, atr=1.0, as_of=T0)

    assert nearest_cluster(clusters, 100.0, direction="up") is None


def test_no_levels_and_no_atr_are_handled():
    assert build_key_levels([], atr=1.0, as_of=T0) == []
    assert build_key_levels([_level(100.0)], atr=0.0, as_of=T0) == []
    assert top_key_levels([], price=100.0) == []
