"""PD Array (Premium/Discount Arrangement) helpers.

Background (see the ICT "PD Array" tutorial): a "dealing range" is drawn
between a recent swing high and swing low. The midpoint (equilibrium) splits
it into a premium zone (top half — favor selling) and a discount zone
(bottom half — favor buying). The full PD Array toolkit implemented here:

- Premium/discount zone (`compute_dealing_range`, `classify_zone`)
- Fair Value Gaps (`find_fair_value_gaps`)
- Order Blocks (`find_order_blocks`)
- Breaker Blocks (`find_breaker_blocks`)
- Mitigation Blocks (`find_mitigation_blocks`)
- Unicorn model (`find_unicorn_setups`) — breaker/FVG confluence
- New Day / New Week Opening Gaps (`find_ndog`, `find_nwog`)

IMPORTANT CAVEAT: ICT educators don't all define Order Block / Breaker Block
/ Mitigation Block identically, and the exact rules vary between sources.
The rules used here are deliberately simple, mechanical, and documented on
each function so the behavior is transparent — treat them as a reasonable
approximation, not a canonical reference implementation.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from market_lab.core.structure import StructureEvent, SwingPoint


@dataclass(kw_only=True)
class DealingRange:
    high: float
    low: float
    equilibrium: float
    high_date: object
    low_date: object


@dataclass(kw_only=True)
class PDArrayZone:
    kind: str
    type: str  # "bullish" | "bearish"
    start_date: object
    bottom: float
    top: float
    end_date: object | None = None  # set later by _mark_mitigation for most kinds
    filled: bool = False


@dataclass(kw_only=True)
class OrderBlock(PDArrayZone):
    event_date: object


@dataclass(kw_only=True)
class BreakerBlock(PDArrayZone):
    ob_start_date: object


@dataclass(kw_only=True)
class MitigationBlock(PDArrayZone):
    event_date: object


@dataclass(kw_only=True)
class UnicornSetup(PDArrayZone):
    pass


@dataclass(kw_only=True)
class FairValueGap(PDArrayZone):
    formed_at: object


@dataclass(kw_only=True)
class OpeningGap(PDArrayZone):
    """Shared by find_ndog/find_nwog -- identical shape, differentiated only
    by kind='ndog'/'nwog' at construction, not by separate classes."""

    formed_at: object


def compute_dealing_range(swings: list[SwingPoint]) -> DealingRange | None:
    """Derive a premium/discount dealing range from the two most recent swings.

    Uses the last two entries of `swings` (guaranteed to alternate H/L by
    structure.find_swings), i.e. the most recently completed swing leg.

    Returns:
        DealingRange, or None if fewer than 2 swings exist.
    """
    if len(swings) < 2:
        return None

    a, b = swings[-2], swings[-1]
    high_swing = a if a.type == "H" else b
    low_swing = a if a.type == "L" else b
    if high_swing.type != "H" or low_swing.type != "L":
        # Shouldn't happen given alternating swings, but guard anyway.
        prices = [a, b]
        high_swing = max(prices, key=lambda s: s.price)
        low_swing = min(prices, key=lambda s: s.price)

    high, low = high_swing.price, low_swing.price
    return DealingRange(
        high=high,
        low=low,
        equilibrium=(high + low) / 2,
        high_date=high_swing.date,
        low_date=low_swing.date,
    )


def classify_zone(price: float, dealing_range: DealingRange, eq_band_pct: float = 0.05) -> str:
    """Classify a price as 'premium', 'discount', or 'equilibrium'.

    eq_band_pct: fraction of the range width around the midpoint that counts
    as neutral "equilibrium" rather than clearly premium/discount (default 5%).
    """
    high, low, eq = dealing_range.high, dealing_range.low, dealing_range.equilibrium
    span = high - low
    if span <= 0:
        return "equilibrium"

    band = span * eq_band_pct
    if price > eq + band:
        return "premium"
    if price < eq - band:
        return "discount"
    return "equilibrium"


def plot_pd_zone_on_axis(ax, dealing_range: DealingRange, label_x=0.99) -> None:
    """Shade premium (red) / discount (green) zones and draw the equilibrium
    line across the full width of `ax` (uses axes-relative x, so it works the
    same on a real-date axis or an mplfinance integer-position axis).
    """
    high, low, eq = dealing_range.high, dealing_range.low, dealing_range.equilibrium

    ax.axhspan(eq, high, color="red", alpha=0.06, zorder=0)
    ax.axhspan(low, eq, color="green", alpha=0.06, zorder=0)
    ax.axhline(eq, color="gray", linestyle=":", linewidth=1, zorder=1)

    trans = ax.get_yaxis_transform()  # x in axes-fraction, y in data coords
    ax.text(label_x, high, " Premium", color="firebrick", fontsize=7.5, ha="right", va="bottom", transform=trans)
    ax.text(label_x, low, " Discount", color="seagreen", fontsize=7.5, ha="right", va="top", transform=trans)
    ax.text(label_x, eq, " EQ", color="gray", fontsize=7, ha="right", va="center", transform=trans)


def find_fair_value_gaps(df: pd.DataFrame, max_gaps_per_side: int = 15) -> list[FairValueGap]:
    """Find 3-candle Fair Value Gaps (imbalances).

    Bullish FVG: low[i+1] > high[i-1] — the gap is (high[i-1], low[i+1]).
    Bearish FVG: high[i+1] < low[i-1] — the gap is (high[i+1], low[i-1]).

    Each gap is tracked forward to see if price later trades back into it
    ("mitigated"/filled); its 'end_date' is the mitigation bar if filled, or
    the last bar in `df` if still open.

    Returns the most recent `max_gaps_per_side` unfilled gaps of each
    direction, plus any filled ones among those same recent candidates
    (keeps the chart from getting cluttered on long lookbacks).
    """
    highs, lows = df["high"], df["low"]
    dates = df.index
    n = len(df)
    gaps: list[FairValueGap] = []
    start_idxs: list[int] = []

    for i in range(1, n - 1):
        prev_high, prev_low = highs.iloc[i - 1], lows.iloc[i - 1]
        next_high, next_low = highs.iloc[i + 1], lows.iloc[i + 1]

        if next_low > prev_high:
            gaps.append(FairValueGap(
                kind="fvg", type="bullish", start_date=dates[i - 1], formed_at=dates[i],
                bottom=float(prev_high), top=float(next_low),
            ))
            # Mitigation scan starts *after* the gap-forming 3rd candle
            # (i+1), not at it: gap.top/gap.bottom are literally defined as
            # that candle's own low/high, so starting the scan there made
            # every gap trivially "touch" itself on the very first check
            # (lows.iloc[i+1] <= gap.top reduces to lows.iloc[i+1] <=
            # lows.iloc[i+1]) -- always true, regardless of any real re-entry.
            start_idxs.append(i + 2)
        elif next_high < prev_low:
            gaps.append(FairValueGap(
                kind="fvg", type="bearish", start_date=dates[i - 1], formed_at=dates[i],
                bottom=float(next_high), top=float(prev_low),
            ))
            start_idxs.append(i + 2)

    # Determine mitigation (first later bar that trades back into the gap).
    for gap, start_idx in zip(gaps, start_idxs):
        end_date = dates[-1]
        filled = False
        for j in range(start_idx, n):
            if gap.type == "bullish":
                touched = lows.iloc[j] <= gap.top
            else:
                touched = highs.iloc[j] >= gap.bottom
            if touched:
                end_date = dates[j]
                filled = True
                break
        gap.end_date = end_date
        gap.filled = filled

    bullish = [g for g in gaps if g.type == "bullish"][-max_gaps_per_side:]
    bearish = [g for g in gaps if g.type == "bearish"][-max_gaps_per_side:]
    return sorted(bullish + bearish, key=lambda g: g.formed_at)


def plot_fvgs_on_axis(ax, fvgs: list[FairValueGap], x_for) -> None:
    """Draw each FVG as a shaded rectangle from its formation bar to its
    mitigation bar (or the last bar, if still open).

    x_for: callable(date) -> x-coordinate on `ax` (real Timestamp for a line
    chart, integer bar position for an mplfinance candle axis).
    """
    for gap in fvgs:
        color = "tab:green" if gap.type == "bullish" else "tab:red"
        alpha = 0.12 if gap.filled else 0.25
        x0, x1 = x_for(gap.start_date), x_for(gap.end_date)
        ax.fill_betweenx([gap.bottom, gap.top], x0, x1, color=color, alpha=alpha, zorder=0, linewidth=0)


def _mark_mitigation(df: pd.DataFrame, zones: list[PDArrayZone], from_key: str = "start_date") -> None:
    """Shared helper: for each zone, scan forward from `getattr(zones[i], from_key)`
    (exclusive) to find the first bar whose range overlaps the zone — that's
    when it's "mitigated" (touched again). Sets 'end_date' and 'filled'
    in-place. If never touched, 'end_date' is the last bar in df.
    """
    dates = df.index
    idx_of = {d: i for i, d in enumerate(dates)}
    lows, highs = df["low"], df["high"]

    for z in zones:
        start_i = idx_of[getattr(z, from_key)]
        end_date = dates[-1]
        filled = False
        for j in range(start_i + 1, len(df)):
            if highs.iloc[j] >= z.bottom and lows.iloc[j] <= z.top:
                end_date = dates[j]
                filled = True
                break
        z.end_date = end_date
        z.filled = filled


def find_order_blocks(df: pd.DataFrame, events: list[StructureEvent], max_lookback: int = 20) -> list[OrderBlock]:
    """Order Blocks: the last opposite-colored candle before a BOS/ChoCH impulse.

    Bullish OB = last bearish (close < open) candle before a bullish
    BOS/ChoCH. Bearish OB = last bullish candle before a bearish BOS/ChoCH.
    The zone is that candle's full [low, high] range. Scans back at most
    `max_lookback` bars from the break; skipped if none is found in range.

    Marked 'filled' once price later trades back into the zone.
    """
    dates = df.index
    idx_of = {d: i for i, d in enumerate(dates)}
    opens, closes = df["open"], df["close"]
    obs: list[OrderBlock] = []

    for e in events:
        break_i = idx_of.get(e.date)
        if break_i is None:
            continue
        bullish = e.direction == "bullish"
        earliest = max(0, break_i - max_lookback)
        found_i = None
        for i in range(break_i - 1, earliest - 1, -1):
            is_bearish_candle = closes.iloc[i] < opens.iloc[i]
            is_bullish_candle = closes.iloc[i] > opens.iloc[i]
            if bullish and is_bearish_candle:
                found_i = i
                break
            if not bullish and is_bullish_candle:
                found_i = i
                break
        if found_i is None:
            continue

        obs.append(OrderBlock(
            kind="ob",
            type="bullish" if bullish else "bearish",
            start_date=dates[found_i],
            event_date=e.date,
            bottom=float(df["low"].iloc[found_i]),
            top=float(df["high"].iloc[found_i]),
        ))

    _mark_mitigation(df, obs)
    return obs


def find_breaker_blocks(order_blocks: list[OrderBlock], df: pd.DataFrame) -> list[BreakerBlock]:
    """Breaker Blocks: an Order Block that later fails (price closes through
    it) flips into a breaker of the opposite bias — former resistance
    becomes support, or vice versa. The box is drawn from the moment it
    fails (becomes a breaker) onward.
    """
    dates = df.index
    idx_of = {d: i for i, d in enumerate(dates)}
    closes = df["close"]
    breakers: list[BreakerBlock] = []

    for ob in order_blocks:
        start_i = idx_of[ob.start_date]
        for j in range(start_i + 1, len(df)):
            c = closes.iloc[j]
            if ob.type == "bullish" and c < ob.bottom:
                breakers.append(BreakerBlock(
                    kind="breaker", type="bearish",
                    start_date=dates[j], ob_start_date=ob.start_date,
                    bottom=ob.bottom, top=ob.top,
                ))
                break
            if ob.type == "bearish" and c > ob.top:
                breakers.append(BreakerBlock(
                    kind="breaker", type="bullish",
                    start_date=dates[j], ob_start_date=ob.start_date,
                    bottom=ob.bottom, top=ob.top,
                ))
                break

    _mark_mitigation(df, breakers)
    return breakers


def find_mitigation_blocks(df: pd.DataFrame, events: list[StructureEvent]) -> list[MitigationBlock]:
    """Mitigation Blocks (simplified): at each ChoCH (trend reversal), use
    the *body* range (open-close, not the full wick) of the swing candle
    that just failed as the zone — the origin of the failed leg, which
    price often revisits to "mitigate" leftover orders before continuing
    in the new direction. `type` is the new bias the ChoCH establishes.
    """
    dates = df.index
    idx_of = {d: i for i, d in enumerate(dates)}
    blocks: list[MitigationBlock] = []

    for e in events:
        if e.label != "ChoCH":
            continue
        level_i = idx_of.get(e.level_date)
        if level_i is None:
            continue
        o, c = float(df["open"].iloc[level_i]), float(df["close"].iloc[level_i])
        bottom, top = (o, c) if o < c else (c, o)
        if bottom == top:
            continue  # flat doji body, nothing to shade
        blocks.append(MitigationBlock(
            kind="mitigation",
            type=e.direction,
            start_date=e.level_date,
            event_date=e.date,
            bottom=bottom, top=top,
        ))

    _mark_mitigation(df, blocks)
    return blocks


def find_unicorn_setups(breakers: list[BreakerBlock], fvgs: list[FairValueGap]) -> list[UnicornSetup]:
    """Unicorn model: confluence between a same-direction Breaker Block and
    Fair Value Gap whose price ranges overlap — a higher-probability PD
    Array stack.
    """
    setups = []
    for b in breakers:
        for g in fvgs:
            if b.type != g.type:
                continue
            bottom = max(b.bottom, g.bottom)
            top = min(b.top, g.top)
            if bottom >= top:
                continue
            start_date = min(b.start_date, g.start_date)
            end_date = max(b.end_date, g.end_date)
            setups.append(UnicornSetup(
                kind="unicorn", type=b.type,
                start_date=start_date, end_date=end_date,
                bottom=bottom, top=top,
                filled=bool(b.filled or g.filled),
            ))
    return setups


def find_ndog(df: pd.DataFrame, max_gaps: int = 15) -> list[OpeningGap]:
    """New Day Opening Gap: a gap between one bar's close and the next bar's
    open. Meant for Daily-interval data — on intraday data almost every bar
    "gaps" slightly and this stops being a meaningful signal, so this is
    only useful when `df` is Daily (or coarser) bars.
    """
    dates = df.index
    closes, opens = df["close"], df["open"]
    gaps: list[OpeningGap] = []

    for i in range(1, len(df)):
        prev_close, open_ = float(closes.iloc[i - 1]), float(opens.iloc[i])
        if open_ == prev_close:
            continue
        bottom, top = sorted([prev_close, open_])
        gaps.append(OpeningGap(
            kind="ndog",
            type="bullish" if open_ > prev_close else "bearish",
            start_date=dates[i - 1], formed_at=dates[i],
            bottom=bottom, top=top,
        ))

    _mark_mitigation(df, gaps, from_key="formed_at")
    return gaps[-max_gaps:]


def find_nwog(df: pd.DataFrame, max_gaps: int = 10) -> list[OpeningGap]:
    """New Week Opening Gap: like NDOG, but only across ISO-week boundaries
    (e.g. Friday's close to Monday's open). Only meaningful on Daily-interval
    data spanning multiple weeks.
    """
    dates = df.index
    iso_weeks = [(d.isocalendar()[0], d.isocalendar()[1]) for d in dates]
    closes, opens = df["close"], df["open"]
    gaps: list[OpeningGap] = []

    for i in range(1, len(df)):
        if iso_weeks[i] == iso_weeks[i - 1]:
            continue
        prev_close, open_ = float(closes.iloc[i - 1]), float(opens.iloc[i])
        if open_ == prev_close:
            continue
        bottom, top = sorted([prev_close, open_])
        gaps.append(OpeningGap(
            kind="nwog",
            type="bullish" if open_ > prev_close else "bearish",
            start_date=dates[i - 1], formed_at=dates[i],
            bottom=bottom, top=top,
        ))

    _mark_mitigation(df, gaps, from_key="formed_at")
    return gaps[-max_gaps:]


# Visual style per PD-array "kind". Direction (bullish/bearish) still maps to
# blue/red-family colors within a kind; the linestyle distinguishes kinds.
ZONE_STYLES = {
    "ob": {"bullish": "#1f77b4", "bearish": "#d62728", "linestyle": "-", "label": "Order Block"},
    "breaker": {"bullish": "#1f77b4", "bearish": "#d62728", "linestyle": "--", "label": "Breaker Block"},
    "mitigation": {"bullish": "#1f77b4", "bearish": "#d62728", "linestyle": ":", "label": "Mitigation Block"},
    "unicorn": {"bullish": "#b8860b", "bearish": "#b8860b", "linestyle": "-", "label": "Unicorn"},
    "ndog": {"bullish": "#7f7f7f", "bearish": "#7f7f7f", "linestyle": "-.", "label": "NDOG"},
    "nwog": {"bullish": "#4d4d4d", "bearish": "#4d4d4d", "linestyle": "-.", "label": "NWOG"},
    # Used by session_volume_profile.py for per-session Value Area boxes --
    # directionless like ndog/nwog, so both keys share the same color.
    "session_va": {"bullish": "#f9a825", "bearish": "#f9a825", "linestyle": "-", "label": "Value Area"},
}


def plot_zones_on_axis(ax, zones: list[PDArrayZone], x_for, kind: str, alpha: float = 0.15) -> None:
    """Generic zone-box renderer shared by order blocks, breaker blocks,
    mitigation blocks, unicorn setups, NDOG, and NWOG. Each zone is drawn as
    a shaded box (fainter if already 'filled'/mitigated) with a dashed/
    dotted outline whose style is specific to `kind`.

    x_for: callable(date) -> x-coordinate on `ax` (real Timestamp for a line
    chart, integer bar position for an mplfinance candle axis).
    """
    style = ZONE_STYLES[kind]
    for z in zones:
        color = style[z.type]
        x0, x1 = x_for(z.start_date), x_for(z.end_date)
        face_alpha = alpha * (0.6 if z.filled else 1.0)
        ax.fill_betweenx([z.bottom, z.top], x0, x1, color=color, alpha=face_alpha, zorder=0, linewidth=0)
        ax.plot(
            [x0, x1, x1, x0, x0], [z.bottom, z.bottom, z.top, z.top, z.bottom],
            color=color, linestyle=style["linestyle"], linewidth=1.0, alpha=0.85, zorder=1,
        )
