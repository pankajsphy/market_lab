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
