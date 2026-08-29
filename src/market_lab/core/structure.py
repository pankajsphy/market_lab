"""Market structure analysis: swing highs/lows, Break of Structure (BoS),
and Change of Character (ChoCH).

This is a simplified, transparent implementation of the common "smart money
concepts" market-structure charting technique. Exact conventions vary between
tools; the rules used here are:

Swing points
    A swing high is a bar whose `high` is the max within a symmetric window
    of `lookback` bars on each side (a "fractal" high). A swing low is the
    mirror image on `low`. Consecutive swing points of the same type (which
    can happen at the edges of the window logic) are collapsed to keep only
    the more extreme one, so the final sequence always alternates
    high / low / high / low ...

Swing labels
    Each swing high is HH (Higher High) or LH (Lower High) relative to the
    previous swing high; each swing low is HL (Higher Low) or LL (Lower Low)
    relative to the previous swing low. The very first swing of each type has
    no prior reference and is labeled plainly as H or L.

Break of Structure (BoS) / Change of Character (ChoCH)
    We track the most recent *unbroken* swing high and swing low as the
    active resistance/support levels, and scan bar-by-bar for a close price
    that breaks through one of them:

    - If the break continues the prevailing trend (e.g. price breaks above
      the active swing high while already in an uptrend), it's a BoS.
    - If the break goes against the prevailing trend (e.g. price breaks
      below the active swing low while in an uptrend), it's a ChoCH — the
      first sign of a potential reversal — and the trend flips.
    - The very first break (before any trend is established) is labeled BoS
      by convention, since it's what establishes the initial trend.

    Once a level is broken it's retired; the next confirmed swing of that
    type becomes the new active level, whether it's higher or lower than the
    one before (that's simply the newest turning point to watch).
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import pandas as pd


@dataclass(kw_only=True)
class SwingPoint:
    date: object
    type: str  # "H" | "L"
    price: float
    label: str | None = None  # filled in by label_swings


@dataclass(kw_only=True)
class StructureEvent:
    date: object
    price: float
    label: str  # "BOS" | "ChoCH"
    direction: str  # "bullish" | "bearish"
    level_date: object


def find_swings(df: pd.DataFrame, lookback: int = 3) -> list[SwingPoint]:
    """Find alternating swing highs/lows using a symmetric fractal window.

    Args:
        df: DataFrame with 'high' and 'low' columns, indexed by date.
        lookback: number of bars required on each side of a pivot.

    Returns:
        Chronological list of SwingPoint, guaranteed to alternate 'H'/'L'.
    """
    if len(df) < 2 * lookback + 1:
        return []

    window = 2 * lookback + 1
    roll_max = df["high"].rolling(window=window, center=True).max()
    roll_min = df["low"].rolling(window=window, center=True).min()

    is_high = df["high"] == roll_max
    is_low = df["low"] == roll_min

    candidates = []
    for date in df.index:
        if bool(is_high.loc[date]):
            candidates.append(SwingPoint(date=date, type="H", price=float(df.loc[date, "high"])))
        if bool(is_low.loc[date]):
            candidates.append(SwingPoint(date=date, type="L", price=float(df.loc[date, "low"])))

    candidates.sort(key=lambda c: c.date)

    # Enforce strict alternation, keeping the more extreme pivot when two of
    # the same type appear back-to-back.
    swings: list[SwingPoint] = []
    for c in candidates:
        if swings and swings[-1].type == c.type:
            if c.type == "H" and c.price > swings[-1].price:
                swings[-1] = c
            elif c.type == "L" and c.price < swings[-1].price:
                swings[-1] = c
            # else: less extreme duplicate, skip it
        else:
            swings.append(c)

    return swings


def label_swings(swings: list[SwingPoint]) -> list[SwingPoint]:
    """Add HH/LH/HL/LL (or plain H/L for the first of each type) labels."""
    last_high = None
    last_low = None
    labeled = []

    for s in swings:
        if s.type == "H":
            label = "H" if last_high is None else ("HH" if s.price > last_high else "LH")
            last_high = s.price
        else:
            label = "L" if last_low is None else ("HL" if s.price > last_low else "LL")
            last_low = s.price
        labeled.append(replace(s, label=label))

    return labeled


def detect_structure_events(df: pd.DataFrame, labeled_swings: list[SwingPoint]) -> list[StructureEvent]:
    """Scan bar-by-bar for BoS / ChoCH breaks of the active swing levels.

    'price'/'level_date' on the returned events describe the swing level
    that was broken, and 'date' is the bar where the break (close beyond
    that level) happened.
    """
    events: list[StructureEvent] = []
    if not labeled_swings:
        return events

    trend: str | None = None
    active_high: dict | None = None
    active_low: dict | None = None
    swing_idx = 0
    n_swings = len(labeled_swings)

    for date, row in df.iterrows():
        while swing_idx < n_swings and labeled_swings[swing_idx].date <= date:
            s = labeled_swings[swing_idx]
            if s.type == "H":
                active_high = {"date": s.date, "price": s.price, "broken": False}
            else:
                active_low = {"date": s.date, "price": s.price, "broken": False}
            swing_idx += 1

        close = row["close"]

        if active_high is not None and not active_high["broken"] and close > active_high["price"]:
            active_high["broken"] = True
            label = "ChoCH" if trend == "down" else "BOS"
            trend = "up"
            events.append(
                StructureEvent(
                    date=date,
                    price=active_high["price"],
                    label=label,
                    direction="bullish",
                    level_date=active_high["date"],
                )
            )
        elif active_low is not None and not active_low["broken"] and close < active_low["price"]:
            active_low["broken"] = True
            label = "ChoCH" if trend == "up" else "BOS"
            trend = "down"
            events.append(
                StructureEvent(
                    date=date,
                    price=active_low["price"],
                    label=label,
                    direction="bearish",
                    level_date=active_low["date"],
                )
            )

    return events


def analyze_structure(df: pd.DataFrame, lookback: int = 3) -> tuple[list[SwingPoint], list[StructureEvent]]:
    """Convenience wrapper: find swings, label them, and detect BoS/ChoCH events."""
    swings = label_swings(find_swings(df, lookback=lookback))
    events = detect_structure_events(df, swings)
    return swings, events


def current_bias(events: list[StructureEvent]) -> str | None:
    """The prevailing trend implied by the most recent BOS/ChoCH event.

    Returns 'up', 'down', or None if no structure break has occurred yet
    (not enough data / no clean break within the analyzed window).
    """
    if not events:
        return None
    return "up" if events[-1].direction == "bullish" else "down"


def classify_structural_protection(
    swings: list[SwingPoint], events: list[StructureEvent]
) -> list[str]:
    """Label each swing "strong" or "weak" by *structural protection*, per
    the "Structure Quality: Strong vs Weak" lesson -- a distinct notion from
    `scanning.structure_ext.classify_swing_strength` (which scores a swing's
    own candle-rejection aggression, not whether the opposite-type swing
    protecting it still holds).

    A swing high is "weak" if the swing low immediately preceding it (the
    higher-low that's supposed to be protecting it) had *already been
    broken* by a ChoCH before this high even formed -- i.e. the "higher
    high" isn't backed by a still-intact "higher low". Otherwise "strong".
    Mirrored for swing lows against the preceding swing high. The very
    first swing of each type has no prior opposite swing to be protected
    by, so it defaults to "strong" (nothing yet disproves it).

    Reuses `events`' existing broken-level bookkeeping rather than
    re-deriving it: a bullish-direction event's `level_date` is a swing
    HIGH that got broken; a bearish-direction event's `level_date` is a
    swing LOW that got broken (see `detect_structure_events`).

    Returns:
        One label per swing, same order as `swings`.
    """
    broken_high_at = {e.level_date: e.date for e in events if e.direction == "bullish"}
    broken_low_at = {e.level_date: e.date for e in events if e.direction == "bearish"}

    labels: list[str] = []
    for i, s in enumerate(swings):
        protector = swings[i - 1] if i > 0 else None
        if s.type == "H":
            is_weak = (
                protector is not None
                and protector.type == "L"
                and protector.date in broken_low_at
                and broken_low_at[protector.date] < s.date
            )
        else:
            is_weak = (
                protector is not None
                and protector.type == "H"
                and protector.date in broken_high_at
                and broken_high_at[protector.date] < s.date
            )
        labels.append("weak" if is_weak else "strong")

    return labels


@dataclass(kw_only=True)
class SwingFailurePattern:
    date: object  # the sweeping/rejecting candle
    swept_level: float
    swept_swing_date: object
    type: str  # "bullish" (swept a low, traps sellers) | "bearish" (swept a high, traps buyers)
    close_back_ratio: float  # how much of the candle's own range closed back inside, 0..1
    confirmed: bool = False  # True once the following bar also fails to re-break swept_level


def find_swing_failure_patterns(
    df: pd.DataFrame, swings: list[SwingPoint], *, max_active_per_side: int = 5
) -> list[SwingFailurePattern]:
    """Swing Failure Patterns (SFP): a candle wicks past a prior swing
    high/low but *closes back inside* the range -- "a candle pushes above a
    recent high (or below a recent low) with its wick, but then closes back
    below (or above) that level."

    Distinct from three similar-looking things already in this repo:
    - `scanning.structure_ext.classify_swing_strength`'s "strong" label
      fires on *any* pivot with an aggressive wick + fast reversal,
      regardless of whether it's sweeping a previously-established level.
    - `scanning.structure_ext.find_failed_auctions` is about 2+ bars sharing
      the same extreme (auction theory), not a single wick-and-reject past
      a prior swing.
    - A genuine close-through of the same level is simply a BOS/ChoCH
      (`detect_structure_events`), not an SFP -- once a level is broken by
      a real close, it stops being tracked here (see below).

    Mechanism: walks bar-by-bar (like `detect_structure_events`), keeping
    the most recent `max_active_per_side` swing highs/lows per side that
    haven't yet been broken by a genuine close-through. On each bar, any
    tracked level whose price is exceeded by the bar's wick but not its
    close is flagged as swept (the level stays tracked afterward -- it can
    be swept more than once before it's ever genuinely broken); any level
    whose price is exceeded by the bar's *close* is retired with no SFP
    recorded (that's a real break, not a failure).

    `confirmed` is filled in afterward: True once the very next bar also
    fails to trade back past `swept_level` (the lesson's "next candle
    should not push past the swept level again"); stays False if the sweep
    is the last bar in `df` (not enough data yet to confirm).

    Args:
        df: OHLCV DataFrame.
        swings: output of `find_swings` (labels not required).
        max_active_per_side: how many of the most recent unbroken swing
            highs/lows to check each bar against (bounds the scan; very old
            swings aren't meaningful sweep targets anymore).

    Returns:
        Chronological list of SwingFailurePattern.
    """
    if df.empty or not swings:
        return []

    dates = df.index
    highs, lows, closes = df["high"], df["low"], df["close"]
    n = len(df)

    active_highs: list[SwingPoint] = []
    active_lows: list[SwingPoint] = []
    swing_idx = 0
    n_swings = len(swings)
    results: list[SwingFailurePattern] = []

    for j, date in enumerate(dates):
        while swing_idx < n_swings and swings[swing_idx].date <= date:
            s = swings[swing_idx]
            if s.type == "H":
                active_highs = (active_highs + [s])[-max_active_per_side:]
            else:
                active_lows = (active_lows + [s])[-max_active_per_side:]
            swing_idx += 1

        high_j, low_j, close_j = highs.iloc[j], lows.iloc[j], closes.iloc[j]
        bar_range = high_j - low_j

        still_active: list[SwingPoint] = []
        for h in active_highs:
            if high_j > h.price:
                if close_j > h.price:
                    continue  # genuine close-through -- a BOS/ChoCH, not an SFP; retire the level
                close_back_ratio = (high_j - close_j) / bar_range if bar_range > 0 else 0.0
                results.append(SwingFailurePattern(
                    date=date, swept_level=h.price, swept_swing_date=h.date,
                    type="bearish", close_back_ratio=close_back_ratio,
                ))
                still_active.append(h)
            else:
                still_active.append(h)
        active_highs = still_active

        still_active = []
        for l in active_lows:
            if low_j < l.price:
                if close_j < l.price:
                    continue
                close_back_ratio = (close_j - low_j) / bar_range if bar_range > 0 else 0.0
                results.append(SwingFailurePattern(
                    date=date, swept_level=l.price, swept_swing_date=l.date,
                    type="bullish", close_back_ratio=close_back_ratio,
                ))
                still_active.append(l)
            else:
                still_active.append(l)
        active_lows = still_active

    idx_of = {d: i for i, d in enumerate(dates)}
    for sfp in results:
        j = idx_of[sfp.date]
        if j + 1 >= n:
            continue
        if sfp.type == "bearish":
            sfp.confirmed = bool(highs.iloc[j + 1] <= sfp.swept_level)
        else:
            sfp.confirmed = bool(lows.iloc[j + 1] >= sfp.swept_level)

    return results


@dataclass(kw_only=True)
class WeeklyHighLow:
    high: float
    low: float
    week_start: object
    week_end: object


def compute_previous_week_high_low(df: pd.DataFrame) -> WeeklyHighLow | None:
    """The high/low of the most recent *fully completed* ISO week before the
    week `df`'s last bar falls in -- "Previous Week High/Low" (PWH/PWL), a
    common reference level distinct from swing-based structure.

    Uses the same ISO-week grouping (`d.isocalendar()`) as
    `pd_array.find_nwog`'s week-boundary detection, for consistency with the
    rest of this repo's week-boundary handling.

    Returns:
        None if `df` doesn't span at least 2 distinct ISO weeks (there's no
        "previous" completed week to report).
    """
    if df.empty:
        return None

    iso_weeks = [d.isocalendar()[:2] for d in df.index]  # (iso_year, iso_week)
    current_week = iso_weeks[-1]

    earlier_weeks = [week for week in iso_weeks if week != current_week]
    if not earlier_weeks:
        return None
    prev_week = max(earlier_weeks)

    mask = [week == prev_week for week in iso_weeks]
    window = df.loc[mask]
    return WeeklyHighLow(
        high=float(window["high"].max()),
        low=float(window["low"].min()),
        week_start=window.index[0],
        week_end=window.index[-1],
    )


# Colors: green shades for bullish structure (HH/HL), red shades for bearish (LH/LL).
_SWING_COLORS = {
    "HH": "#1a9850",
    "HL": "#66bd63",
    "LH": "#d73027",
    "LL": "#f46d43",
    "H": "#666666",
    "L": "#666666",
}
_EVENT_COLORS = {"BOS": "#1f77b4", "ChoCH": "#e6790a"}


def plot_structure_on_axis(ax, swings: list[SwingPoint], events: list[StructureEvent], x_for, y_span: float) -> list:
    """Draw swing labels and BoS/ChoCH break lines onto an existing price axis.

    Args:
        ax: a matplotlib Axes already showing the price series.
        swings: output of label_swings() / analyze_structure().
        events: output of detect_structure_events() / analyze_structure().
        x_for: callable(date) -> x-coordinate on `ax` (a real Timestamp for a
            plain matplotlib line chart, or an integer bar position for an
            mplfinance candlestick axis, whose x-axis is row-indexed).
        y_span: (max_price - min_price) of the plotted data, used to scale
            label offsets proportionally to the chart's vertical size.

    Returns:
        List of (proxy_artist, label) tuples suitable for building a legend.
    """
    offset = 0.02 * y_span if y_span else 1.0

    for s in swings:
        x = x_for(s.date)
        color = _SWING_COLORS.get(s.label, "#666666")
        is_high = s.type == "H"
        text_y = s.price + offset if is_high else s.price - offset
        va = "bottom" if is_high else "top"

        ax.plot(x, s.price, marker="o", markersize=3, color=color, zorder=5)
        ax.annotate(
            s.label,
            xy=(x, s.price),
            xytext=(x, text_y),
            ha="center",
            va=va,
            fontsize=7.5,
            fontweight="bold",
            color=color,
        )

    for e in events:
        x_level = x_for(e.level_date)
        x_break = x_for(e.date)
        color = _EVENT_COLORS.get(e.label, "#555555")

        ax.hlines(
            y=e.price,
            xmin=x_level,
            xmax=x_break,
            colors=color,
            linestyles="dashed",
            linewidth=1.1,
            zorder=4,
        )

        arrow = "▲" if e.direction == "bullish" else "▼"
        text_y = e.price + offset * 1.3 if e.direction == "bullish" else e.price - offset * 1.3
        va = "bottom" if e.direction == "bullish" else "top"
        ax.annotate(
            f"{e.label} {arrow}",
            xy=(x_break, e.price),
            xytext=(x_break, text_y),
            ha="center",
            va=va,
            fontsize=8,
            fontweight="bold",
            color=color,
        )

    import matplotlib.lines as mlines

    legend_handles = [
        mlines.Line2D([], [], color=_SWING_COLORS["HH"], marker="o", linestyle="", markersize=5, label="HH / HL (bullish swing)"),
        mlines.Line2D([], [], color=_SWING_COLORS["LH"], marker="o", linestyle="", markersize=5, label="LH / LL (bearish swing)"),
        mlines.Line2D([], [], color=_EVENT_COLORS["BOS"], linestyle="--", label="BOS (break of structure)"),
        mlines.Line2D([], [], color=_EVENT_COLORS["ChoCH"], linestyle="--", label="ChoCH (change of character)"),
    ]
    return legend_handles
