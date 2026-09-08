"""High- and low-volume nodes: the ladder inside a volume profile.

BigBeluga's "Market Concepts" Lesson 15 reads a profile as more than its POC.
**HVNs** are the heavy-trading shelves that "act like magnets and often
provide support/resistance"; **LVNs** are the thin stretches, "areas price
tends to move THROUGH quickly, not linger in". The mechanic the lesson names
is a pair, not a level: *"price accelerates through LVNs, stalls at the next
HVN"* -- which is what `traverse` returns.

Two decisions carry the module, and both exist to stop it firing everywhere:

**A peak needs prominence, not just height.** The two bins either side of the
POC are, by construction, among the heaviest on the chart. Accepting every
local maximum makes them HVNs of their own and the module degenerates into
"the POC, plus its shoulders". So a peak must rise `min_prominence` above the
lowest point separating it from any higher peak -- the topographic sense of
the word.

**An LVN only exists between two accepted HVNs.** The lesson's claim is about
travelling *from* thin air *to* a shelf; a thin patch with no shelf beyond it
has nothing to accelerate toward. This also excludes the profile's untraded
tails, which are thin because nothing happened there rather than because
trade was rejected there. Without the rule, every symbol has an "LVN" at both
chart extremes, forever -- presence would carry no information at all.

Distinct from the three things it sits closest to:

- `scanning.profile_shapes.classify_profile_shape` labels a profile's *overall*
  shape (D / P / b / thin) in one word. This decomposes the same profile into
  an ordered ladder; the shape says what the distribution looks like, the
  ladder says which prices to watch.
- `volume_profile.classify_relative_to_profile` answers inside / above / below
  the value area -- three states for the whole profile. A node is finer, and
  an HVN can sit outside the value area.
- `strategies.setups.filters.volume_node` keeps a level within a tolerance of
  **the single POC** of a trailing window. It could be rewritten on top of
  this module, and deliberately is not: it has measured sweep rows behind it,
  and changing what it accepts would silently re-measure them.

See `docs/bigbeluga_market_concepts_lessons.md`.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .periods import coarser_periods, completed_periods
from .volume_profile import VolumeProfile, compute_volume_profile

# A peak must rise this far above the saddle separating it from any higher
# peak, in units of the POC's own volume. Set by the M1 census -- see the
# module's entry in docs/key_levels.md.
_MIN_PROMINENCE = 0.15

# ...and must itself reach this fraction of the POC. A local maximum at 4% of
# the POC is a bump in a desert, not a shelf anyone is trading off.
_MIN_PEAK_FRAC = 0.50

# A node's band extends out from its peak while bins hold this fraction of the
# peak. Nodes are zones, not lines -- the same rule `sr_map` states for S/R.
_EDGE_FRAC = 0.50

# A valley counts as an LVN only if it is this thin relative to the *smaller*
# of the two HVNs flanking it. Against the smaller one deliberately: a dip that
# is only thin compared to a towering neighbour is not a gap in participation.
_LVN_MAX_FRAC = 0.50

# **Nodes need a finer profile than a shape classifier does**, and the census
# is what showed it. Over 62 watchlist tickers on two years of daily bars, the
# binding constraint on finding any LVN at all was bin width, not the
# thresholds above: at `compute_volume_profile`'s default 24 bins, 48-65% of
# tickers had no LVN at any `lvn_max_frac` from 0.35 to 0.65, because a valley
# two bins wide cannot resolve inside a bin a tenth of the range across. At 48
# bins the same settings leave a median of 3 HVNs and 1 LVN with 27% of
# tickers LVN-less and HVN bands covering 22% of the range -- inside every
# target. Callers should pass `num_bins=NODE_BINS`.
#
# `compute_volume_profile`'s own default stays at 24: `value_area_edge_fade`
# and the screener are measured against it, and rebinning them to serve this
# module would silently re-measure both.
NODE_BINS = 48


@dataclass(kw_only=True)
class VolumeNode:
    kind: str  # "hvn" | "lvn"
    price: float  # volume-weighted centre of the band
    low: float  # band bottom -- a bin edge
    high: float  # band top -- a bin edge
    volume: float
    volume_frac: float  # share of the profile's total volume
    peak_frac: float  # peak (or valley) bin volume, as a fraction of the POC's
    prominence: float  # how far the peak rises above its saddle; 0.0 for an LVN
    bin_span: int  # bins covered; 1 is a single-bin spike
    is_poc: bool
    inside_value_area: bool


def _weights(profile: VolumeProfile) -> list[float]:
    """Bin volumes as a fraction of the POC's, so thresholds are scale-free.

    `poc_volume` is the maximum by construction, so every weight is 0..1 and
    the same constants mean the same thing on any symbol at any price -- the
    ratio reasoning `sr_map` uses for its volume component.
    """
    if profile.poc_volume <= 0:
        return [0.0] * len(profile.bins)
    return [b.volume / profile.poc_volume for b in profile.bins]


def _prominence(w: list[float], peak: int) -> float:
    """How far `peak` rises above the saddle joining it to any higher peak.

    Walks out in both directions to the first higher bin (or the profile's
    edge), tracking the lowest point on the way, and returns the peak's height
    above the *higher* of the two saddles. A shoulder of the POC has a saddle
    almost as high as itself and scores near zero, which is the point.
    """
    saddles = []
    for step in (-1, 1):
        i = peak + step
        floor = w[peak]
        while 0 <= i < len(w) and w[i] <= w[peak]:
            floor = min(floor, w[i])
            i += step
        # Running off the end means nothing higher lies that way; the tail's
        # own minimum is still the saddle for that side.
        saddles.append(floor)
    return w[peak] - max(saddles)


def _band(w: list[float], peak: int, edge_frac: float) -> tuple[int, int]:
    """The contiguous run around `peak` holding `edge_frac` of its volume.

    Stops at the first bin that either falls below the threshold or turns back
    up -- a rise means the next shelf has started and belongs to its own node.
    """
    lo = hi = peak
    threshold = w[peak] * edge_frac
    i = peak - 1
    while i >= 0 and w[i] >= threshold and w[i] <= w[i + 1]:
        lo = i
        i -= 1
    i = peak + 1
    while i < len(w) and w[i] >= threshold and w[i] <= w[i - 1]:
        hi = i
        i += 1
    return lo, hi


def _node(profile: VolumeProfile, kind: str, lo: int, hi: int, peak: int, prominence: float) -> VolumeNode:
    bins = profile.bins[lo : hi + 1]
    volume = sum(b.volume for b in bins)
    centre = (
        sum(((b.low + b.high) / 2) * b.volume for b in bins) / volume
        if volume > 0
        else (profile.bins[peak].low + profile.bins[peak].high) / 2
    )
    return VolumeNode(
        kind=kind,
        price=centre,
        low=profile.bins[lo].low,
        high=profile.bins[hi].high,
        volume=volume,
        volume_frac=volume / profile.total_volume if profile.total_volume else 0.0,
        peak_frac=(profile.bins[peak].volume / profile.poc_volume) if profile.poc_volume else 0.0,
        prominence=prominence,
        bin_span=hi - lo + 1,
        is_poc=lo <= profile.poc_index <= hi,
        inside_value_area=profile.va_low_index <= peak <= profile.va_high_index,
    )


def find_volume_nodes(
    profile: VolumeProfile,
    *,
    min_peak_frac: float = _MIN_PEAK_FRAC,
    min_prominence: float = _MIN_PROMINENCE,
    edge_frac: float = _EDGE_FRAC,
    lvn_max_frac: float = _LVN_MAX_FRAC,
) -> list[VolumeNode]:
    """The profile's HVNs and LVNs, interleaved and sorted by price ascending.

    Ascending rather than by size because every question asked of this is
    directional -- "the next shelf above", "the thin patch below" -- and an
    ordered ladder answers those directly.

    Takes a `VolumeProfile` the caller already built rather than bars, matching
    how `sfp_liquidity` takes swings: `chart_service` and `_profile_lines`
    both compute a profile anyway, and a second one here could disagree with
    the histogram drawn beside it.
    """
    if profile is None or not profile.bins or profile.poc_volume <= 0:
        return []

    w = _weights(profile)
    n = len(w)

    peaks: list[tuple[int, int, int, float]] = []  # (lo, hi, peak, prominence)
    for i in range(n):
        left = w[i - 1] if i > 0 else -1.0
        right = w[i + 1] if i < n - 1 else -1.0
        # `>` on the left makes a flat plateau resolve to its leftmost bin, so
        # a shelf of equal bins is one peak rather than several.
        if not (w[i] > left and w[i] >= right):
            continue
        if w[i] < min_peak_frac:
            continue
        prominence = _prominence(w, i)
        if prominence < min_prominence:
            continue
        peaks.append((*_band(w, i, edge_frac), i, prominence))

    if not peaks:
        return []

    # Overlapping bands mean two peaks share a shelf; keep the taller.
    peaks.sort(key=lambda p: p[0])
    merged: list[tuple[int, int, int, float]] = []
    for lo, hi, peak, prom in peaks:
        if merged and lo <= merged[-1][1]:
            prev = merged[-1]
            better = prev if w[prev[2]] >= w[peak] else (lo, hi, peak, prom)
            merged[-1] = (min(prev[0], lo), max(prev[1], hi), better[2], better[3])
            continue
        merged.append((lo, hi, peak, prom))

    nodes = [_node(profile, "hvn", lo, hi, peak, prom) for lo, hi, peak, prom in merged]

    # LVNs live strictly between two accepted HVNs -- see the module docstring.
    for left, right in zip(merged, merged[1:]):
        gap = range(left[1] + 1, right[0])
        if not gap:
            continue
        valley = min(gap, key=lambda i: w[i])
        ceiling = lvn_max_frac * min(w[left[2]], w[right[2]])
        if w[valley] > ceiling:
            continue
        lo = hi = valley
        while lo - 1 > left[1] and w[lo - 1] <= ceiling:
            lo -= 1
        while hi + 1 < right[0] and w[hi + 1] <= ceiling:
            hi += 1
        nodes.append(_node(profile, "lvn", lo, hi, valley, 0.0))

    nodes.sort(key=lambda node: node.price)
    return nodes


def next_node(nodes: list[VolumeNode], price: float, *, direction: str, kind: str = "hvn") -> VolumeNode | None:
    """The nearest node of `kind` beyond `price`, by price rather than by size.

    `direction` is where price is heading. A node whose band already contains
    `price` is not ahead of it -- you are standing on that shelf, not
    approaching it. Mirrors `sr_map.next_obstacle`, which settled the same
    question for S/R levels.
    """
    candidates = [n for n in nodes if n.kind == kind]
    if direction == "up":
        above = [n for n in candidates if n.low > price]
        return min(above, key=lambda n: n.low - price, default=None)
    below = [n for n in candidates if n.high < price]
    return max(below, key=lambda n: n.high, default=None)


def traverse(nodes: list[VolumeNode], price: float, *, direction: str) -> tuple[VolumeNode | None, VolumeNode | None]:
    """`(the LVN immediately ahead, the HVN beyond it)` -- the lesson's sentence.

    "Price accelerates through LVNs, stalls at the next HVN". Returning both
    as a pair rather than separately mirrors `sr_map.clear_run`'s
    "(what is in the way, what lies beyond)" shape, and makes the missing
    half explicit: a thin patch with no shelf past it is a `(lvn, None)` and
    should not be traded as though there were a target.
    """
    lvn = next_node(nodes, price, direction=direction, kind="lvn")
    if lvn is None:
        return None, next_node(nodes, price, direction=direction, kind="hvn")
    # Anchored at the LVN's centre, not its far edge. The bands are built from
    # adjacent bins, so an LVN's top edge is exactly the next HVN's bottom
    # edge -- searching from the edge excludes the very shelf being asked for.
    return lvn, next_node(nodes, lvn.price, direction=direction, kind="hvn")


@dataclass(kw_only=True)
class PocRecord:
    """One completed period's POC, and whether price has been back to it."""

    period: str  # "D" | "W" | "M"
    price: float
    low: float  # the POC *bin's* bounds -- a POC is a bin, not a line
    high: float
    period_start: object
    period_end: object
    # The first bar strictly after the period closed. A chart may draw the
    # level from `period_end`; anything a backtest reads must not, because the
    # profile is not computable until the period is over.
    known_from: object
    volume_frac: float
    revisited: bool  # a POC price has not returned to is the "naked" one
    first_revisit: object | None
    touches: int
    bars_since_known: int


def compute_period_pocs(
    df: pd.DataFrame,
    *,
    periods: tuple[str, ...] | None = None,
    num_bins: int = 24,
    max_per_period: int = 3,
) -> list[PocRecord]:
    """Recent completed periods' POCs, newest first within each period.

    `periods=None` asks `periods.coarser_periods` which reference periods are
    worth computing for this frame, so a daily chart never reports a "prior
    day POC" that is just this bar's own typical price.

    The lesson's "higher timeframe POCs are more reliable" is carried as the
    `period` field rather than a weight -- what to do with it is the caller's
    decision, and `key_levels` scores it.
    """
    if df.empty:
        return []

    wanted = coarser_periods(df) if periods is None else periods
    index = list(df.index)
    position = {stamp: i for i, stamp in enumerate(index)}

    out: list[PocRecord] = []
    for period in wanted:
        slices = completed_periods(df, period)
        for _key, window in slices[-max_per_period:]:
            profile = compute_volume_profile(window, num_bins=num_bins)
            if profile is None:
                continue

            end_i = position.get(window.index[-1])
            if end_i is None or end_i + 1 >= len(index):
                continue
            known_i = end_i + 1

            bin_low = profile.bins[profile.poc_index].low
            bin_high = profile.bins[profile.poc_index].high
            after = df.iloc[known_i:]
            hits = [
                stamp
                for stamp, low, high in zip(after.index, after["low"], after["high"])
                if float(low) <= bin_high and float(high) >= bin_low
            ]
            out.append(
                PocRecord(
                    period=period,
                    price=profile.poc_price,
                    low=bin_low,
                    high=bin_high,
                    period_start=window.index[0],
                    period_end=window.index[-1],
                    known_from=index[known_i],
                    volume_frac=(profile.poc_volume / profile.total_volume) if profile.total_volume else 0.0,
                    revisited=bool(hits),
                    first_revisit=hits[0] if hits else None,
                    touches=len(hits),
                    bars_since_known=len(index) - 1 - known_i,
                )
            )
    return out
