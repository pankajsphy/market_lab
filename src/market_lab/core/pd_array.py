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

from market_lab.core.indicators import atr as compute_atr
from market_lab.core.indicators import volume_ratio
from market_lab.core.structure import StructureEvent, SwingPoint, find_swings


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
    strength: str = "balanced"  # see classify_zone_strength


@dataclass(kw_only=True)
class BreakerBlock(PDArrayZone):
    ob_start_date: object
    strength: str = "balanced"  # inherited from the origin OrderBlock, not recomputed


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


@dataclass(kw_only=True)
class VolumeWeightedOrderBlock(PDArrayZone):
    """See find_volume_weighted_order_blocks."""

    trigger_price: float
    volume_strength: float
    confirmed: bool = False
    confirmed_date: object | None = None  # bar the ATR-displacement trigger was crossed; None until confirmed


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


_ZONE_STRENGTH_THRESHOLDS = (0.3, 0.55, 0.8)  # body/range ratio cutoffs: weak < balanced < high < strong


def classify_zone_strength(df: pd.DataFrame, zone_start_date: object) -> str:
    """'weak' | 'balanced' | 'high' | 'strong', from how one-sided the
    origin candle's open->close move was relative to its own high-low
    range -- "when one side massively overwhelms the other inside a single
    candle, something different is happening." A big zone with a small
    body ratio is still 'weak'; a small zone with a near-marubozu body is
    'strong' -- size isn't the signal, imbalance is.
    """
    bar = df.loc[zone_start_date]
    bar_range = bar["high"] - bar["low"]
    if bar_range <= 0:
        return "weak"

    body_ratio = abs(bar["close"] - bar["open"]) / bar_range
    weak_max, balanced_max, high_max = _ZONE_STRENGTH_THRESHOLDS
    if body_ratio < weak_max:
        return "weak"
    if body_ratio < balanced_max:
        return "balanced"
    if body_ratio < high_max:
        return "high"
    return "strong"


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
            strength=classify_zone_strength(df, dates[found_i]),
        ))

    _mark_mitigation(df, obs)
    return obs


def find_volume_weighted_order_blocks(
    df: pd.DataFrame,
    *,
    swing_lookback: int = 5,
    displacement: float = 1.0,
    atr_period: int = 100,
    vol_window: int = 20,
    min_vol_strength: float = 0.0,
    max_lookback: int = 20,
) -> list[VolumeWeightedOrderBlock]:
    """Volume-Weighted Order Blocks: a raw-pivot order block that only
    "confirms" once price displaces `displacement` * ATR away from the
    pivot, filtered by volume strength at the order-block candle.

    Ported from the documented methodology of the TradingView indicator
    "Volume-Weighted Order Block Zones" [BigBeluga] (the Pine Script source
    itself isn't publicly readable, only its description) -- this is a
    faithful reimplementation of the described mechanism, not a literal
    port, and is a distinct detector from `find_order_blocks` (which is
    driven by BOS/ChoCH `StructureEvent`s, not raw pivots).

    Mechanism:
      1. Find pivots via `structure.find_swings(df, lookback=swing_lookback)`
         -- equivalent to Pine's symmetric `ta.pivothigh`/`ta.pivotlow`.
      2. For each pivot, scan back up to `max_lookback` bars for the last
         opposite-colored candle -- a pivot high's candidate is the last
         bullish candle (bearish OB); a pivot low's is the last bearish
         candle (bullish OB). Same "last opposite candle" rule as
         `find_order_blocks`, just anchored on a raw pivot instead of a
         structure-break bar.
      3. Drop the candidate if its candle's `volume_ratio` (this module's
         `indicators.volume_ratio`, at `vol_window`) is below
         `min_vol_strength` -- "ensuring only high-momentum structural zones
         backed by significant volume are plotted."
      4. `trigger_price = pivot_price -/+ ATR(atr_period) * displacement`
         (minus for a pivot high/bearish candidate, plus for a pivot
         low/bullish candidate) -- the "ATR-based displacement trigger."
         `confirmed` flips True at the first bar (after the pivot) whose
         close crosses the trigger in the breakout direction. Unconfirmed
         candidates are still returned (for charting the pending/dashed
         state) but should not be treated as tradeable.
      5. Invalidation is directional, not full-overlap (`_mark_mitigation`):
         a bullish block dies the first time a later bar's low closes below
         its `bottom`; a bearish block dies the first time a later bar's
         high closes above its `top` -- "automatically deletes order blocks
         when price breaches opposite boundaries." The scan starts strictly
         after the formation candle (never at it) for the same reason
         `find_fair_value_gaps` does: that candle's own low/high define the
         zone boundary, so checking it against itself would trivially
         invalidate every zone immediately. If invalidation happens before
         the trigger is ever reached, `confirmed` stays False -- the
         candidate never got a chance to prove itself.

    Args:
        df: OHLCV DataFrame with 'open', 'high', 'low', 'close', 'volume'.
        swing_lookback: bars on each side required to confirm a pivot.
        displacement: ATR multiple price must travel from the pivot to
            confirm the block.
        atr_period: ATR smoothing window (the indicator's default is 100,
            unusually long -- a deliberate smoothing choice, not a typo).
        vol_window: rolling window for `indicators.volume_ratio`.
        min_vol_strength: minimum volume_ratio to keep a candidate.
        max_lookback: max bars back from the pivot to search for the
            opposite candle.

    Returns:
        All candidates surviving the volume filter, confirmed or not,
        chronological by `start_date`.
    """
    swings = find_swings(df, lookback=swing_lookback)
    if not swings:
        return []

    atr_series = compute_atr(df, window=atr_period)
    vol_ratio_series = volume_ratio(df, window=vol_window)

    dates = df.index
    idx_of = {d: i for i, d in enumerate(dates)}
    closes, highs, lows = df["close"], df["high"], df["low"]
    n = len(df)

    blocks: list[VolumeWeightedOrderBlock] = []

    for swing in swings:
        pivot_i = idx_of.get(swing.date)
        if pivot_i is None:
            continue
        bar_atr = atr_series.iloc[pivot_i]
        if pd.isna(bar_atr) or bar_atr <= 0:
            continue

        is_pivot_high = swing.type == "H"  # pivot high -> bearish OB candidate
        earliest = max(0, pivot_i - max_lookback)
        found_i = None
        for i in range(pivot_i - 1, earliest - 1, -1):
            candle_is_bullish = df["close"].iloc[i] > df["open"].iloc[i]
            candle_is_bearish = df["close"].iloc[i] < df["open"].iloc[i]
            if is_pivot_high and candle_is_bullish:
                found_i = i
                break
            if not is_pivot_high and candle_is_bearish:
                found_i = i
                break
        if found_i is None:
            continue

        vol_strength = vol_ratio_series.iloc[found_i]
        if pd.isna(vol_strength) or vol_strength < min_vol_strength:
            continue

        trigger_price = (
            swing.price - bar_atr * displacement if is_pivot_high else swing.price + bar_atr * displacement
        )
        zone_type = "bearish" if is_pivot_high else "bullish"

        block = VolumeWeightedOrderBlock(
            kind="vwob",
            type=zone_type,
            start_date=dates[found_i],
            bottom=float(df["low"].iloc[found_i]),
            top=float(df["high"].iloc[found_i]),
            trigger_price=float(trigger_price),
            volume_strength=float(vol_strength),
        )

        end_date = dates[-1]
        for j in range(pivot_i + 1, n):
            if not block.confirmed:
                c = closes.iloc[j]
                if is_pivot_high and c <= trigger_price:
                    block.confirmed, block.confirmed_date = True, dates[j]
                elif not is_pivot_high and c >= trigger_price:
                    block.confirmed, block.confirmed_date = True, dates[j]

            if zone_type == "bullish" and lows.iloc[j] < block.bottom:
                end_date, block.filled = dates[j], True
                break
            if zone_type == "bearish" and highs.iloc[j] > block.top:
                end_date, block.filled = dates[j], True
                break
        block.end_date = end_date

        blocks.append(block)

    return blocks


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
                    bottom=ob.bottom, top=ob.top, strength=ob.strength,
                ))
                break
            if ob.type == "bearish" and c > ob.top:
                breakers.append(BreakerBlock(
                    kind="breaker", type="bullish",
                    start_date=dates[j], ob_start_date=ob.start_date,
                    bottom=ob.bottom, top=ob.top, strength=ob.strength,
                ))
                break

    _mark_mitigation(df, breakers)
    return breakers


_ENTRY_CONFIRM_MIN_WICK_RATIO = 0.5  # same rejecting-wick threshold classify_swing_strength uses for "aggressive"


def zone_entry_prices(df: pd.DataFrame, zone: PDArrayZone) -> dict:
    """Aggressive vs. conservative entry price for any PD-array zone (Order
    Block, Breaker Block, ...): "enter as soon as price touches the zone"
    vs. "wait for a rejection candle that confirms it's holding."

    Aggressive: the zone edge price would touch first (top for a bullish/
    demand zone approached from above, bottom for a bearish/supply zone
    approached from below) -- always available immediately, no confirmation
    wait.

    Conservative: the close of the first bar *after* the zone forms whose
    wick pushes into the zone and closes back out the near side, with a
    rejecting-wick ratio >= `_ENTRY_CONFIRM_MIN_WICK_RATIO` (the same
    "aggressive, decisive rejection" heuristic
    `scanning.structure_ext.classify_swing_strength` already uses). `None`
    until such a bar appears.

    Scope: a chart-annotation helper for showing both entry styles on a
    zone, not a backtestable fill simulator -- no slippage/partial-fill
    modeling. See docs/market_concepts_gap_analysis.md, Gap 2.
    """
    aggressive = zone.top if zone.type == "bullish" else zone.bottom

    dates = df.index
    idx_of = {d: i for i, d in enumerate(dates)}
    start_i = idx_of.get(zone.start_date)
    if start_i is None:
        return {"aggressive": float(aggressive), "conservative": None}

    conservative = None
    for j in range(start_i + 1, len(df)):
        bar = df.iloc[j]
        high, low, open_, close = bar["high"], bar["low"], bar["open"], bar["close"]
        bar_range = high - low
        if bar_range <= 0 or not (high >= zone.bottom and low <= zone.top):
            continue

        if zone.type == "bullish":
            wick = min(open_, close) - low
            rejects_out = close > zone.bottom
        else:
            wick = high - max(open_, close)
            rejects_out = close < zone.top

        if wick / bar_range >= _ENTRY_CONFIRM_MIN_WICK_RATIO and rejects_out:
            conservative = float(close)
            break

    return {"aggressive": float(aggressive), "conservative": conservative}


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


def find_zone_confluence(
    zones_a: list[PDArrayZone], zones_b: list[PDArrayZone], *, kind: str
) -> list[PDArrayZone]:
    """Generic same-direction, overlapping-range confluence between any two
    zone lists — "one good signal is useful; two signals overlapping in the
    same place is where real conviction lives." Originally written just for
    Breaker Block + FVG (the "Unicorn" model, see `find_unicorn_setups`);
    generalized so the identical overlap logic also covers plain Order Block
    + FVG confluence (`kind="ob_fvg"`) without duplicating it.
    """
    setups = []
    for a in zones_a:
        for b in zones_b:
            if a.type != b.type:
                continue
            bottom = max(a.bottom, b.bottom)
            top = min(a.top, b.top)
            if bottom >= top:
                continue
            start_date = min(a.start_date, b.start_date)
            end_date = max(a.end_date, b.end_date)
            setups.append(PDArrayZone(
                kind=kind, type=a.type,
                start_date=start_date, end_date=end_date,
                bottom=bottom, top=top,
                filled=bool(a.filled or b.filled),
            ))
    return setups


def find_unicorn_setups(breakers: list[BreakerBlock], fvgs: list[FairValueGap]) -> list[UnicornSetup]:
    """Unicorn model: confluence between a same-direction Breaker Block and
    Fair Value Gap whose price ranges overlap — a higher-probability PD
    Array stack. Thin wrapper over `find_zone_confluence` for backward
    compatibility with existing callers/return type.
    """
    return [
        UnicornSetup(
            kind="unicorn", type=z.type, start_date=z.start_date, end_date=z.end_date,
            bottom=z.bottom, top=z.top, filled=z.filled,
        )
        for z in find_zone_confluence(breakers, fvgs, kind="unicorn")
    ]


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
    "ob_fvg": {"bullish": "#2e8b57", "bearish": "#8b2e57", "linestyle": "-", "label": "OB + FVG Confluence"},
    "ndog": {"bullish": "#7f7f7f", "bearish": "#7f7f7f", "linestyle": "-.", "label": "NDOG"},
    "nwog": {"bullish": "#4d4d4d", "bearish": "#4d4d4d", "linestyle": "-.", "label": "NWOG"},
    # Used by session_volume_profile.py for per-session Value Area boxes --
    # directionless like ndog/nwog, so both keys share the same color.
    "session_va": {"bullish": "#f9a825", "bearish": "#f9a825", "linestyle": "-", "label": "Value Area"},
    "vwob": {"bullish": "#2ca02c", "bearish": "#9467bd", "linestyle": "-", "label": "Volume-Weighted OB"},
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
