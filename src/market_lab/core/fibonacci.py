"""Fibonacci retracement and projection between two price points.

Every function here is **direction-agnostic**: it measures along the leg
rather than in absolute price, so a falling leg behaves exactly like a
rising one and callers need no up/down branching. A retracement of 0.618 on
a rally and on a selloff both mean "gave back 61.8% of the move".

Written for `core.waves` (BigBeluga's Wave Analysis series measures every
wave as a ratio of another) but deliberately generic -- nothing here knows
about waves.
"""

from __future__ import annotations

from collections.abc import Iterable

# The retracement levels the series actually cites -- Wave 2 at 0.5/0.618
# typically, 0.382 when shallow, 0.786 when sharp; Wave 4 at 0.236/0.382,
# 0.5 when deep.
RETRACEMENTS = (0.236, 0.382, 0.5, 0.618, 0.786)

# Projection ratios: Wave 3 at 1.618 (2.618+ when extended), Wave 5 at
# equality or 0.618, Wave C at equality or 1.618.
EXTENSIONS = (0.618, 1.0, 1.272, 1.618, 2.618)


def leg(origin: float, extreme: float) -> float:
    """Signed size of the move from `origin` to `extreme`."""
    return extreme - origin


def retracement(origin: float, extreme: float, point: float) -> float:
    """How much of the `origin` -> `extreme` leg `point` has given back.

    0.0 sits at `extreme` (nothing retraced), 1.0 back at `origin` (the
    whole leg undone), and >1.0 means it traded clean through the origin --
    which is exactly the test Elliott's first rule needs.

    Returns NaN for a zero-length leg: two swings at an identical price
    have no move to measure a fraction of.
    """
    span = leg(origin, extreme)
    if span == 0:
        return float("nan")
    return (extreme - point) / span


def projection(origin: float, extreme: float, anchor: float, ratio: float) -> float:
    """Price `ratio` times the `origin` -> `extreme` leg beyond `anchor`,
    continuing in the leg's own direction.

    Projecting 1.618 of wave 1 from the end of wave 2 gives the classic
    wave 3 target; the same call on a falling leg gives the downside one.
    """
    return anchor + leg(origin, extreme) * ratio


def projection_ratio(origin: float, extreme: float, anchor: float, point: float) -> float:
    """Inverse of `projection`: what multiple of the `origin` -> `extreme`
    leg is `anchor` -> `point`?

    Measures a completed wave against an earlier one -- wave 3 as a multiple
    of wave 1, wave C as a multiple of wave A.
    """
    span = leg(origin, extreme)
    if span == 0:
        return float("nan")
    return (point - anchor) / span


def nearest_ratio(value: float, ratios: Iterable[float] = RETRACEMENTS) -> tuple[float, float]:
    """The closest ratio to `value`, and how far off it is.

    Returns `(nan, inf)` for a NaN input so a degenerate leg propagates as
    "no fit" rather than silently snapping to the nearest level.
    """
    if value != value:  # NaN
        return float("nan"), float("inf")
    best = min(ratios, key=lambda r: abs(r - value))
    return best, abs(best - value)


def band_fit(value: float, low: float, high: float, tolerance: float) -> float:
    """How well `value` sits inside the band `[low, high]`, as 0..1.

    1.0 anywhere within the band, tapering linearly to 0.0 once `tolerance`
    outside it. This is what turns the series' "the zone that comes up most
    often" phrasing into a score: inside the cited zone is a full mark, a
    little outside is partial credit, far outside is none.
    """
    if value != value:  # NaN
        return 0.0
    if low <= value <= high:
        return 1.0
    if tolerance <= 0:
        return 0.0
    distance = low - value if value < low else value - high
    return max(0.0, 1.0 - distance / tolerance)
