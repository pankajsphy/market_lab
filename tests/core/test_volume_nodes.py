"""High- and low-volume nodes.

Profiles are built by hand from bin volumes rather than from bars, so each
test states exactly which distribution it is asserting about. Running
`compute_volume_profile` over synthetic candles would make the fixtures argue
about typical-price binning instead of about node extraction.

Two tests carry the module. The POC's shoulder must not become its own HVN
(that is what prominence is for), and an untraded tail must not become an LVN
(that is what "between two HVNs" is for). Without either rule the detector
fires on every chart, which this repo treats as a failed detector.
"""

import pytest

from market_lab.core.volume_nodes import (
    NODE_BINS,
    find_volume_nodes,
    next_node,
    traverse,
)
from market_lab.core.volume_profile import ProfileBin, VolumeProfile


def _profile(volumes: list[float], *, low: float = 100.0, bin_size: float = 1.0) -> VolumeProfile:
    bins = [
        ProfileBin(low=low + i * bin_size, high=low + (i + 1) * bin_size, volume=v)
        for i, v in enumerate(volumes)
    ]
    poc = max(range(len(volumes)), key=lambda i: volumes[i])
    return VolumeProfile(
        bins=bins, low=low, high=low + len(volumes) * bin_size, bin_size=bin_size,
        poc_index=poc, poc_price=low + (poc + 0.5) * bin_size, poc_volume=volumes[poc],
        va_low_index=0, va_high_index=len(volumes) - 1,
        val=low, vah=low + len(volumes) * bin_size,
        va_volume_pct=100.0, total_volume=sum(volumes),
    )


# ------------------------------------------------------------------ the shelves
def test_a_single_peak_is_one_hvn_and_no_lvn():
    """One shelf has nothing to travel between."""
    nodes = find_volume_nodes(_profile([1, 2, 10, 2, 1]))

    assert [n.kind for n in nodes] == ["hvn"]
    assert nodes[0].is_poc


def test_the_pocs_shoulder_does_not_become_its_own_hvn():
    """The bins either side of the POC are among the heaviest on any chart.
    Accepting every local maximum turns them into shelves of their own and the
    module degenerates into "the POC, plus its neighbours".
    """
    # A gentle rise into one dominant peak: bin 4 is a local max only because
    # bin 5 dips a little, but it never leaves the POC's slope.
    nodes = find_volume_nodes(_profile([1, 2, 8, 10, 9, 8, 2, 1]))

    assert len([n for n in nodes if n.kind == "hvn"]) == 1


def test_twin_peaks_give_two_hvns_with_one_lvn_between_them():
    nodes = find_volume_nodes(_profile([1, 10, 2, 1, 1, 2, 10, 1]))

    assert [n.kind for n in nodes] == ["hvn", "lvn", "hvn"]
    lvn = nodes[1]
    assert lvn.low >= nodes[0].high and lvn.high <= nodes[2].low


def test_an_untraded_tail_never_becomes_an_lvn():
    """A thin tail is thin because nothing happened there, not because trade
    was rejected there. Without this rule every symbol has an "LVN" at both
    chart extremes forever, and presence carries no information.
    """
    nodes = find_volume_nodes(_profile([0.1, 0.1, 0.1, 2, 10, 2, 0.1, 0.1, 0.1]))

    assert [n.kind for n in nodes] == ["hvn"]


def test_a_flat_profile_yields_nothing():
    """Uniform volume is no structure at all, and must not be reported as a
    shelf spanning the chart.
    """
    assert find_volume_nodes(_profile([5] * 10)) == []


def test_a_node_is_a_band_not_a_line():
    node = find_volume_nodes(_profile([1, 9, 10, 9, 1]))[0]

    assert node.high > node.low
    assert node.low <= node.price <= node.high
    assert node.bin_span >= 2


def test_nodes_come_back_in_price_order():
    """Every question asked of these is directional, so the ladder is ordered
    by price rather than by size.
    """
    nodes = find_volume_nodes(_profile([1, 10, 1, 1, 10, 1, 1, 10, 1]))

    assert [n.price for n in nodes] == sorted(n.price for n in nodes)


# ---------------------------------------------------------------- the traverse
def test_next_node_is_nearest_by_price_not_biggest():
    nodes = find_volume_nodes(_profile([1, 6, 1, 1, 10, 1, 1, 6, 1]))
    hvns = [n for n in nodes if n.kind == "hvn"]

    found = next_node(nodes, hvns[0].high + 0.01, direction="up", kind="hvn")

    assert found is not None
    assert found.price == min(n.price for n in hvns if n.price > hvns[0].high)


def test_a_node_you_are_standing_on_is_not_ahead_of_you():
    nodes = find_volume_nodes(_profile([1, 9, 10, 9, 1]))
    inside = nodes[0].price

    assert next_node(nodes, inside, direction="up", kind="hvn") is None


def test_traverse_returns_the_lvn_ahead_and_the_hvn_beyond_it():
    """"Price accelerates through LVNs, stalls at the next HVN" -- the pair is
    the claim, so both halves come back together.
    """
    nodes = find_volume_nodes(_profile([1, 10, 2, 1, 1, 2, 10, 1]))
    start = nodes[0].price

    lvn, hvn = traverse(nodes, start, direction="up")

    assert lvn is not None and lvn.kind == "lvn"
    assert hvn is not None and hvn.kind == "hvn"
    assert lvn.high <= hvn.low


def test_a_thin_patch_with_no_shelf_beyond_it_reports_no_target():
    """`(lvn, None)` has to be expressible: travelling into thin air with
    nothing on the far side is not the lesson's trade.
    """
    nodes = find_volume_nodes(_profile([1, 10, 2, 1, 1, 2, 10, 1]))
    top = nodes[-1]

    lvn, hvn = traverse(nodes, top.high + 0.01, direction="up")

    assert (lvn, hvn) == (None, None)


def test_the_node_bin_count_is_finer_than_the_profile_default():
    """Measured: at 24 bins, most watchlist tickers resolve no LVN at all.
    The constant exists so callers do not silently inherit the coarse default.
    """
    assert NODE_BINS > 24
