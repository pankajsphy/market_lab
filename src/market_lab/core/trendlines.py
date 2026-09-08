"""Support and resistance trendlines drawn through a chart's extreme lows
and highs.

A support line is one that price has never closed the gap under: no bar's
low sits below it. A resistance line is the mirror: no bar's high sits above
it. Written out that way, the set of all valid support lines is exactly the
**lower convex hull** of the `(bar index, low)` points, and the valid
resistance lines are the **upper convex hull** of `(bar index, high)`. The
hull's vertices are, by construction, the most extreme lows/highs -- so a
hull edge joins lowest-to-lowest (or highest-to-highest), which is what
drawing a trendline by hand does.

On top of that, the two lines are constrained to the directions that make
them the classic convergent pair a chartist draws:

- **Support never slopes down** -- it joins successively *higher* lows.
- **Resistance never slopes up** -- it joins the highest high to the next
  highest, in decreasing order.

Flat counts for both, so an ordinary horizontal support/resistance level
through equal extremes is still found. If no hull edge on a side runs the
required way, that side simply gets no line rather than a misleading one.

Validity holds all the way to the last bar, not just between the two anchor
points -- that's what stops a "support" line from ending up above current
price, which an earlier version of this module did by checking only the
span between its anchors and then extending past them.

Those two properties together also bound the forward extension: an
ascending support line, extended past its right anchor, stays below the
hull (consecutive lower-hull edges have increasing slope) and therefore
below every later low, while sloping up it can never dip under the lowest
low. So it always lands inside the price range the candlesticks occupy, and
needs no clipping to keep from stretching the y-axis. Resistance is the
mirror image.

Distinct from `core.structure`'s BOS/ChoCH swing detector, which labels an
alternating H/L/H/L sequence rather than fitting lines to extremes.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(kw_only=True)
class SwingTrendline:
    start_date: object
    start_price: float
    end_date: object
    end_price: float
    kind: str  # "support" | "resistance"


def _cross(o: tuple[int, float], a: tuple[int, float], b: tuple[int, float]) -> float:
    """z-component of (a - o) x (b - o) -- positive when o->a->b turns left."""
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _hull(points: list[tuple[int, float]], *, lower: bool) -> list[tuple[int, float]]:
    """Monotone-chain convex hull of x-sorted `points`, keeping only the
    lower chain (every point on or above it) or the upper chain (every point
    on or below it).

    Collinear vertices are dropped, so three lows lying exactly on one line
    yield a single edge spanning all three rather than two shorter ones.
    """
    chain: list[tuple[int, float]] = []
    for point in points:
        while len(chain) >= 2 and (
            _cross(chain[-2], chain[-1], point) <= 0 if lower else _cross(chain[-2], chain[-1], point) >= 0
        ):
            chain.pop()
        chain.append(point)
    return chain


def _anchored_hull_edge(prices, *, lower: bool, rising: bool) -> tuple[int, int] | None:
    """`(start_idx, end_idx)` of the first edge of the requested hull chain
    that runs the required way -- non-descending when `rising`, non-ascending
    otherwise -- or None if no edge qualifies.

    "First" is what anchors the line on the extreme. Hull slopes are
    monotonic along the chain (increasing on the lower hull, decreasing on
    the upper), so each chain has a single turning point: the lowest low on
    the lower hull, the highest high on the upper. Every qualifying edge lies
    on the far side of it, and the first one starts exactly *at* it -- so
    support runs from the lowest low up to the next lowest, and resistance
    from the highest high down to the next highest.
    """
    points = [(i, float(p)) for i, p in enumerate(prices) if p == p]  # drop NaN
    if len(points) < 2:
        return None

    chain = _hull(points, lower=lower)
    for (start, start_price), (end, end_price) in zip(chain, chain[1:]):
        if end <= start:
            continue
        slope = (end_price - start_price) / (end - start)
        if slope < 0 if rising else slope > 0:
            continue
        return (start, end)
    return None


def find_swing_trendlines(df: pd.DataFrame) -> list[SwingTrendline]:
    """The current support and resistance trendlines, each extended forward
    to the chart's last bar.

    Support joins successively higher lows (lower hull, non-descending);
    resistance joins the highest high to the next highest, in decreasing
    order (upper hull, non-ascending) -- see the module docstring. Returns 0,
    1, or 2 lines: a side with no qualifying edge is omitted rather than
    given a line running the wrong way.
    """
    if df.empty:
        return []

    last_idx = len(df) - 1
    out: list[SwingTrendline] = []
    for kind, column, lower, rising in (
        ("support", "low", True, True),
        ("resistance", "high", False, False),
    ):
        prices = df[column].to_numpy()
        edge = _anchored_hull_edge(prices, lower=lower, rising=rising)
        if edge is None:
            continue
        a, b = edge
        slope = (float(prices[b]) - float(prices[a])) / (b - a)
        out.append(
            SwingTrendline(
                start_date=df.index[a],
                start_price=float(prices[a]),
                end_date=df.index[last_idx],
                end_price=float(prices[a]) + slope * (last_idx - a),
                kind=kind,
            )
        )
    return out


@dataclass(kw_only=True)
class TrendlineBreak:
    line: SwingTrendline
    date: object  # the bar that closed through
    price: float  # that bar's close
    line_price: float  # where the line sat on that bar
    bars_held: int  # bars the line capped price before it broke


def trendline_price_at(line: SwingTrendline, df: pd.DataFrame, date) -> float:
    """Where `line` sits on the bar at `date`, extrapolating past its anchors.

    Interpolated on **bar index, not calendar time**. The chart hides weekends
    and overnight gaps (`plotly_charts._apply_rangebreaks`), so a line drawn
    across bars drifts against those bars if it is evaluated in calendar time
    -- a Monday would sit three days along a line the eye reads as one step.
    Bar index is the axis the line was drawn on.
    """
    positions = {stamp: i for i, stamp in enumerate(df.index)}
    a, b = positions.get(line.start_date), positions.get(line.end_date)
    if a is None or b is None or a == b:
        return float(line.start_price)
    at = positions.get(date)
    if at is None:
        return float(line.start_price)
    slope = (line.end_price - line.start_price) / (b - a)
    return float(line.start_price + slope * (at - a))


def find_trendline_break(
    df: pd.DataFrame,
    line: SwingTrendline,
    *,
    after=None,
    min_closes: int = 1,
) -> TrendlineBreak | None:
    """The first bar to close decisively through `line`, or None.

    A **close** through, never a wick. That matches
    `structure.detect_structure_events`, which is close-based, and it is the
    same distinction Lesson 11 draws for sweeps: a wick past a level that
    closes back inside is a rejection of the level, which is the opposite of
    breaking it.

    Direction follows `kind`: a resistance line breaks upward, a support line
    downward. `min_closes` requires that many *consecutive* closes beyond the
    line before calling it, for callers that want more than a single bar.

    `after` skips everything up to and including that date -- how a caller
    asks for the break that ended a regime rather than some earlier poke.
    """
    if df.empty or min_closes < 1:
        return None

    upward = line.kind == "resistance"
    run = 0
    first_of_run = None
    held = 0

    for stamp in df.index:
        if after is not None and stamp <= after:
            continue
        level = trendline_price_at(line, df, stamp)
        close = float(df["close"].loc[stamp])
        beyond = close > level if upward else close < level
        if not beyond:
            run = 0
            first_of_run = None
            held += 1
            continue
        run += 1
        if first_of_run is None:
            first_of_run = stamp
        if run >= min_closes:
            # Dated at the first close of the run, not the confirming one:
            # that is the bar the line actually gave way on.
            return TrendlineBreak(
                line=line,
                date=first_of_run,
                price=float(df["close"].loc[first_of_run]),
                line_price=trendline_price_at(line, df, first_of_run),
                bars_held=held,
            )
    return None
