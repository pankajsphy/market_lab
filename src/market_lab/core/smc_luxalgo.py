"""Faithful port of LuxAlgo's "Smart Money Concepts" Pine Script indicator
(© LuxAlgo, CC BY-NC-SA 4.0 -- https://creativecommons.org/licenses/by-nc-sa/4.0/).

This is a distinct market-structure model from both `core.structure` (this
repo's own BOS/ChoCH detector) and `core.trend_matrix` (BigBeluga's Market
Structure Trend Matrix) -- each uses genuinely different pivot rules:

- `core.structure.find_swings` uses a *symmetric* fractal window (N bars on
  both sides of the pivot).
- `core.trend_matrix` tracks the single latest pivot high/low independently
  (no alternation) via a symmetric window too, just without collapsing.
- This module uses Pine's "leg" mechanism: a persistent 0/1 state that flips
  when a bar `size` bars back turns out to have gone unmatched by anything
  in the `size` bars *since* -- a one-sided, delayed confirmation with no
  left-side lookback requirement at all. See `_leg_series`.

Covers: internal structure (size=5) and swing structure (size=`swings_length`,
default 50) BOS/ChoCH; internal/swing order blocks; Equal Highs/Lows;
a LuxAlgo-specific auto-thresholded Fair Value Gap variant; prior-period
Daily/Weekly/Monthly high/low levels; Strong/Weak High/Low; and the
Premium/Discount/Equilibrium thin-band zones.

Not ported: `showTrendInput`'s trend-colored candles. Plotly's Candlestick
trace has no per-candle arbitrary-color hook the way Pine's `plotcandle`
does; faking it would need one overlapping candlestick trace per trend-bias
run, which was judged not worth the complexity for a cosmetic-only feature.

Simplifications from the original script (each noted where relevant below):
- The internal-structure "skip if internal level == swing level" dedup
  filter and the wick-dominance confluence filter are both off by default
  in the source script; this port doesn't implement either (so it matches
  the script's own default configuration).
- Fair Value Gaps are computed on the chart's own timeframe only -- the
  source script's `request.security` cross-timeframe FVG option isn't
  ported (a different mechanism from this repo's `indicator_ktype`, which
  reindexes/forward-fills a *value* onto the main chart; an FVG is a price
  *box* spanning a date range on its own timeframe, which doesn't reindex
  the same way).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from market_lab.core.indicators import atr as compute_atr

BULLISH_LEG = 1
BEARISH_LEG = 0


def _leg_series(df: pd.DataFrame, size: int) -> np.ndarray:
    """0=bearish leg, 1=bullish leg -- Pine's persistent `var leg`.

    At each bar `i` (once `size` bars have accumulated): the leg flips to
    bearish if `high[i-size]` exceeds the highest high of the `size` bars
    since it (bar `i-size` never got taken out -- a delayed, one-sided
    "this was a high" confirmation), or flips to bullish mirror-wise on
    lows. Whichever fires first wins if both could (Pine checks the high
    case first via if/else-if); if neither fires, the leg holds its last
    value.
    """
    n = len(df)
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    roll_high = df["high"].rolling(window=size, min_periods=size).max().to_numpy()
    roll_low = df["low"].rolling(window=size, min_periods=size).min().to_numpy()

    leg = np.zeros(n, dtype=int)
    current = BEARISH_LEG
    for i in range(n):
        if i >= size and not np.isnan(roll_high[i]):
            if highs[i - size] > roll_high[i]:
                current = BEARISH_LEG
            elif lows[i - size] < roll_low[i]:
                current = BULLISH_LEG
        leg[i] = current
    return leg


@dataclass(kw_only=True)
class LegPivot:
    date: object  # the bar this pivot is *confirmed* on
    level_date: object  # the pivot bar's own date
    price: float
    type: str  # "H" | "L"


def find_leg_pivots(df: pd.DataFrame, size: int) -> list[LegPivot]:
    """Every leg flip, chronologically -- always alternates H/L (a leg is a
    binary state, so consecutive flips can't repeat the same type), unlike
    `core.trend_matrix`'s independent high/low tracking.
    """
    if len(df) <= size:
        return []
    leg = _leg_series(df, size)
    dates = df.index
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()

    pivots: list[LegPivot] = []
    for i in range(1, len(df)):
        if leg[i] == leg[i - 1]:
            continue
        if leg[i] == BULLISH_LEG:
            pivots.append(LegPivot(date=dates[i], level_date=dates[i - size], price=float(lows[i - size]), type="L"))
        else:
            pivots.append(LegPivot(date=dates[i], level_date=dates[i - size], price=float(highs[i - size]), type="H"))
    return pivots


@dataclass(kw_only=True)
class SmcStructureEvent:
    date: object  # the breakout (crossover/crossunder) bar
    level_date: object  # the crossed pivot's own bar
    price: float
    label: str  # "BOS" | "CHoCH"
    direction: str  # "bullish" | "bearish"


def detect_structure_events(df: pd.DataFrame, pivots: list[LegPivot]) -> list[SmcStructureEvent]:
    """BOS/ChoCH via `close` crossing the active (not-yet-crossed) high/low
    leg pivot -- same continuation-vs-reversal trend bookkeeping as
    `core.structure.detect_structure_events`, just fed by leg pivots
    instead of a symmetric fractal. Used for both internal (size=5) and
    swing (size=`swings_length`) structure -- pass each's own `pivots`.
    """
    events: list[SmcStructureEvent] = []
    if not pivots:
        return events

    trend: str | None = None
    active_high: dict | None = None
    active_low: dict | None = None
    closes = df["close"]
    pivot_idx = 0
    n_pivots = len(pivots)

    for date in df.index:
        while pivot_idx < n_pivots and pivots[pivot_idx].date <= date:
            p = pivots[pivot_idx]
            if p.type == "H":
                active_high = {"level_date": p.level_date, "price": p.price, "crossed": False}
            else:
                active_low = {"level_date": p.level_date, "price": p.price, "crossed": False}
            pivot_idx += 1

        close = closes.loc[date]
        if active_high is not None and not active_high["crossed"] and close > active_high["price"]:
            active_high["crossed"] = True
            label = "CHoCH" if trend == "bearish" else "BOS"
            trend = "bullish"
            events.append(SmcStructureEvent(
                date=date, level_date=active_high["level_date"], price=active_high["price"],
                label=label, direction="bullish",
            ))
        elif active_low is not None and not active_low["crossed"] and close < active_low["price"]:
            active_low["crossed"] = True
            label = "CHoCH" if trend == "bullish" else "BOS"
            trend = "bearish"
            events.append(SmcStructureEvent(
                date=date, level_date=active_low["level_date"], price=active_low["price"],
                label=label, direction="bearish",
            ))

    return events


def _volatility_measure(df: pd.DataFrame, *, method: str = "atr", atr_length: int = 200) -> pd.Series:
    """`orderBlockFilterInput`'s two options. "cumulative mean range"
    (`ta.cum(ta.tr)/bar_index`) is inherently an *absolute-chart-position*
    average in Pine; since this repo only ever has a windowed fetch (not
    the symbol's full history), it's approximated here as a running
    average of true range over *this window's* own bar position instead
    -- a documented approximation, not an exact match. ATR is the script's
    own default, unaffected by this.
    """
    if method == "atr":
        return compute_atr(df, window=atr_length)

    prev_close = df["close"].shift(1)
    true_range = pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    true_range.iloc[0] = (df["high"] - df["low"]).iloc[0]
    position = pd.Series(range(1, len(df) + 1), index=df.index)
    return true_range.cumsum() / position


def _parsed_high_low(df: pd.DataFrame, volatility: pd.Series) -> tuple[pd.Series, pd.Series]:
    """A bar whose own range is unusually wide (>= 2x the volatility
    measure) has its high/low *swapped* before being considered as a
    potential order-block anchor -- "ensuring only high-momentum
    structural zones... " per the script's own filter description; an
    outlier-range bar effectively disqualifies itself from ever being the
    most extreme candle in a window.
    """
    high_low_range = df["high"] - df["low"]
    high_vol_bar = high_low_range >= 2 * volatility
    parsed_high = df["low"].where(high_vol_bar, df["high"])
    parsed_low = df["high"].where(high_vol_bar, df["low"])
    return parsed_high, parsed_low


@dataclass(kw_only=True)
class SmcOrderBlock:
    start_date: object  # the anchor (most-extreme parsed) candle's own date
    top: float
    bottom: float
    bias: str  # "bullish" | "bearish"
    end_date: object  # always the chart's last bar -- LuxAlgo redraws the box out to "now" every bar until mitigated


def find_order_blocks(
    df: pd.DataFrame,
    events: list[SmcStructureEvent],
    *,
    volatility_method: str = "atr",
    atr_length: int = 200,
    mitigation: str = "highlow",
    max_blocks: int = 5,
) -> list[SmcOrderBlock]:
    """One order block per structure event: the most-extreme *parsed*
    candle between the crossed pivot's own bar (inclusive) and the
    breakout bar (exclusive) -- a bullish event anchors to the lowest
    `parsed_low` in that window, a bearish event to the highest
    `parsed_high` -- i.e. the origin of the whole impulse leg, not
    (unlike `core.pd_array.find_order_blocks`) just the last
    opposite-colored candle immediately before it.

    Mitigation removes a block outright (matching the source script's
    `deleteOrderBlocks`, which deletes the line object entirely) rather
    than keeping it drawn fainter the way `core.pd_array` zones do:
    a bearish block is mitigated once `high` (or `close`, if
    `mitigation="close"`) trades back above its `top`; a bullish block
    once `low` (or `close`) trades back below its `bottom`.

    Args:
        mitigation: "highlow" (default, matches the source's own default)
            or "close".
        max_blocks: only the `max_blocks` most recent *still-active*
            blocks are returned (source default: 5), most-recent last.

    Returns:
        Chronological list of still-active (unmitigated) SmcOrderBlock.
    """
    volatility = _volatility_measure(df, method=volatility_method, atr_length=atr_length)
    parsed_high, parsed_low = _parsed_high_low(df, volatility)
    idx_of = {d: i for i, d in enumerate(df.index)}
    dates = df.index

    blocks: list[SmcOrderBlock] = []
    for e in events:
        start_i = idx_of.get(e.level_date)
        end_i = idx_of.get(e.date)
        if start_i is None or end_i is None or end_i <= start_i:
            continue
        if e.direction == "bullish":
            window = parsed_low.iloc[start_i:end_i].to_numpy()
            anchor_i = start_i + int(window.argmin())
        else:
            window = parsed_high.iloc[start_i:end_i].to_numpy()
            anchor_i = start_i + int(window.argmax())

        blocks.append(SmcOrderBlock(
            start_date=dates[anchor_i], top=float(parsed_high.iloc[anchor_i]), bottom=float(parsed_low.iloc[anchor_i]),
            bias=e.direction, end_date=dates[-1],
        ))

    closes, highs, lows = df["close"], df["high"], df["low"]
    still_active: list[SmcOrderBlock] = []
    for block in blocks:
        start_i = idx_of[block.start_date]
        mitigated = False
        for j in range(start_i + 1, len(df)):
            source_high = closes.iloc[j] if mitigation == "close" else highs.iloc[j]
            source_low = closes.iloc[j] if mitigation == "close" else lows.iloc[j]
            if block.bias == "bearish" and source_high > block.top:
                mitigated = True
                break
            if block.bias == "bullish" and source_low < block.bottom:
                mitigated = True
                break
        if not mitigated:
            still_active.append(block)

    return still_active[-max_blocks:] if max_blocks else still_active


@dataclass(kw_only=True)
class SmcEqualLevel:
    first_date: object
    first_price: float
    second_date: object
    second_price: float
    type: str  # "EQH" | "EQL"


def find_equal_highs_lows(
    df: pd.DataFrame, *, size: int = 3, threshold: float = 0.1, atr_length: int = 200,
) -> list[SmcEqualLevel]:
    """Consecutive same-type leg pivots (see `find_leg_pivots`, run at
    `size` -- the source script's own default EQH/EQL confirmation length
    is 3, deliberately shorter than swing structure's 50) whose prices are
    within `threshold * ATR(atr_length)` of each other -- an "equal
    highs/lows" liquidity-pool marker. Each new pivot is compared only to
    the *immediately preceding pivot of the same type* (leg pivots always
    alternate H/L, so that's always exactly two positions back in the
    pivot stream) -- matching the source's own `equalHigh`/`equalLow`
    single-slot trailing comparison.
    """
    pivots = find_leg_pivots(df, size)
    if len(pivots) < 2:
        return []
    atr_series = compute_atr(df, window=atr_length)
    idx_of = {d: i for i, d in enumerate(df.index)}

    results: list[SmcEqualLevel] = []
    last_high: LegPivot | None = None
    last_low: LegPivot | None = None
    for p in pivots:
        bar_atr = atr_series.iloc[idx_of[p.date]]
        if p.type == "H":
            if last_high is not None and pd.notna(bar_atr) and abs(p.price - last_high.price) < threshold * bar_atr:
                results.append(SmcEqualLevel(
                    first_date=last_high.level_date, first_price=last_high.price,
                    second_date=p.level_date, second_price=p.price, type="EQH",
                ))
            last_high = p
        else:
            if last_low is not None and pd.notna(bar_atr) and abs(p.price - last_low.price) < threshold * bar_atr:
                results.append(SmcEqualLevel(
                    first_date=last_low.level_date, first_price=last_low.price,
                    second_date=p.level_date, second_price=p.price, type="EQL",
                ))
            last_low = p
    return results


@dataclass(kw_only=True)
class SmcFairValueGap:
    start_date: object  # the middle candle ("last") of the 3-candle gap
    end_date: object  # mitigation bar, or the chart's last bar if still open
    top: float
    bottom: float
    bias: str  # "bullish" | "bearish"
    filled: bool = False


def find_fair_value_gaps(df: pd.DataFrame, *, auto_threshold: bool = True) -> list[SmcFairValueGap]:
    """LuxAlgo's FVG variant -- stricter than `core.pd_array.
    find_fair_value_gaps`'s plain 3-candle gap: the *middle* candle must
    also have closed decisively past the third-candle-back's opposite
    extreme, and its own move size must clear a running "auto threshold".

    `bar_delta_pct` is the source's own literal (oddly-scaled) formula,
    `(close - open) / (open * 100)`, not a true percentage. The auto
    threshold is `cumsum(abs(bar_delta_pct)) / bar_index * 2` -- a running
    average move size, scaled 2x; `bar_index` is approximated here by
    position within this window (the source's is chart-absolute, which
    isn't recoverable from a windowed fetch -- the same class of
    approximation `_volatility_measure`'s cumulative-mean-range option
    makes). `auto_threshold=False` uses a flat 0 threshold instead (any
    move in the gap's direction qualifies).

    Same-timeframe only -- the source script's cross-timeframe FVG option
    isn't ported (see module docstring).
    """
    n = len(df)
    if n < 3:
        return []
    opens, closes = df["open"].to_numpy(), df["close"].to_numpy()
    highs, lows = df["high"].to_numpy(), df["low"].to_numpy()
    dates = df.index

    bar_delta_pct = (closes - opens) / (opens * 100)
    cum_abs = np.cumsum(np.abs(bar_delta_pct))

    gaps: list[SmcFairValueGap] = []
    for i in range(2, n):
        last_close = closes[i - 1]
        last2_high, last2_low = highs[i - 2], lows[i - 2]
        current_high, current_low = highs[i], lows[i]
        delta = bar_delta_pct[i - 1]
        threshold = (cum_abs[i - 1] / i * 2) if auto_threshold else 0.0

        if current_low > last2_high and last_close > last2_high and delta > threshold:
            gaps.append(SmcFairValueGap(
                start_date=dates[i - 1], end_date=dates[-1],
                top=float(current_low), bottom=float(last2_high), bias="bullish",
            ))
        elif current_high < last2_low and last_close < last2_low and -delta > threshold:
            gaps.append(SmcFairValueGap(
                start_date=dates[i - 1], end_date=dates[-1],
                top=float(last2_low), bottom=float(current_high), bias="bearish",
            ))

    idx_of = {d: i for i, d in enumerate(dates)}
    lows_s, highs_s = df["low"], df["high"]
    for gap in gaps:
        start_i = idx_of[gap.start_date]
        for j in range(start_i + 1, n):
            if gap.bias == "bullish" and lows_s.iloc[j] < gap.bottom:
                gap.end_date, gap.filled = dates[j], True
                break
            if gap.bias == "bearish" and highs_s.iloc[j] > gap.top:
                gap.end_date, gap.filled = dates[j], True
                break

    return gaps


@dataclass(kw_only=True)
class SmcPriorPeriodLevel:
    high: float
    low: float
    period_start: object
    period_end: object


def compute_prior_period_high_low(df: pd.DataFrame, period: str) -> SmcPriorPeriodLevel | None:
    """The most recent *fully completed* Day/Week/Month's high/low --
    "PDH/PDL", "PWH/PWL", "PMH/PML" per the source script's own labels,
    drawn projected forward. Same grouping convention as
    `structure.compute_previous_week_high_low` (which this generalizes to
    D/M as well as W) -- a plain per-bar key list rather than a `pd.Index`
    of tuples, since elementwise `==`/`!=` against a tuple scalar on an
    Index of tuples is not reliably elementwise in pandas.

    Args:
        period: "D" | "W" | "M".

    Returns:
        None if `df` doesn't span at least 2 of the given period.
    """
    if df.empty:
        return None

    if period == "D":
        keys = [d.normalize() for d in df.index]
    elif period == "W":
        keys = [d.isocalendar()[:2] for d in df.index]
    elif period == "M":
        keys = [(d.year, d.month) for d in df.index]
    else:
        raise ValueError("period must be 'D', 'W', or 'M'")

    current = keys[-1]
    earlier = [k for k in keys if k != current]
    if not earlier:
        return None
    prev_period = max(earlier)

    mask = [k == prev_period for k in keys]
    window = df.loc[mask]
    return SmcPriorPeriodLevel(
        high=float(window["high"].max()), low=float(window["low"].min()),
        period_start=window.index[0], period_end=window.index[-1],
    )


@dataclass(kw_only=True)
class SmcStrongWeakLevel:
    price: float
    date: object  # the anchoring swing pivot's own bar
    type: str  # "H" | "L"
    label: str  # "Strong High" | "Weak High" | "Strong Low" | "Weak Low"


def _trailing_extremes(df: pd.DataFrame, swing_pivots: list[LegPivot]) -> tuple[float, float, object, object]:
    """Shared by `compute_strong_weak_high_low` and
    `compute_premium_discount_zones` -- the source script's own single
    `trailing` state is used by both features. Resets top/bottom to the
    latest confirmed swing pivot's price, then keeps extending bar-by-bar
    via the running max/min of `high`/`low` until the next swing pivot
    resets it again -- price making an even more extreme high/low
    *before* the next official pivot still counts (the source's live
    `updateTrailingExtremes`).

    Returns:
        (trailing_top, trailing_bottom, top_anchor_date, bottom_anchor_date)
        -- either anchor date is `None` if no pivot of that type has
        confirmed yet, and the corresponding extreme is NaN.
    """
    if df.empty:
        return float("nan"), float("nan"), None, None

    dates = df.index
    highs, lows = df["high"], df["low"]

    trailing_top = float("nan")
    trailing_bottom = float("nan")
    top_anchor_date = None
    bottom_anchor_date = None

    pivot_idx = 0
    n_pivots = len(swing_pivots)
    for date in dates:
        while pivot_idx < n_pivots and swing_pivots[pivot_idx].date <= date:
            p = swing_pivots[pivot_idx]
            if p.type == "H":
                trailing_top = p.price
                top_anchor_date = p.level_date
            else:
                trailing_bottom = p.price
                bottom_anchor_date = p.level_date
            pivot_idx += 1

        h, l = highs.loc[date], lows.loc[date]
        if np.isnan(trailing_top) or h > trailing_top:
            trailing_top = h
        if np.isnan(trailing_bottom) or l < trailing_bottom:
            trailing_bottom = l

    return trailing_top, trailing_bottom, top_anchor_date, bottom_anchor_date


def compute_strong_weak_high_low(
    df: pd.DataFrame, swing_pivots: list[LegPivot], swing_events: list[SmcStructureEvent],
) -> tuple[SmcStrongWeakLevel | None, SmcStrongWeakLevel | None]:
    """Real-time trailing top/bottom (see `_trailing_extremes`), labeled by
    the swing trend bias *as of the last bar only* (this is a single
    current snapshot, not a historical series): a top is a "Strong High"
    while the swing trend is bearish (it's resisting the prevailing trend,
    so a break of it is more significant) and merely a "Weak High" during
    a bullish trend (unremarkable -- new highs are expected in an
    uptrend). Mirrored for the bottom.

    Args:
        swing_pivots: `find_leg_pivots(df, size=swings_length)`.
        swing_events: `detect_structure_events(df, swing_pivots)` -- only
            its last entry's direction is used, for the trend bias.

    Returns:
        (top_level, bottom_level), either `None` if no pivot of that type
        has confirmed yet.
    """
    trailing_top, trailing_bottom, top_anchor_date, bottom_anchor_date = _trailing_extremes(df, swing_pivots)
    bias = swing_events[-1].direction if swing_events else None

    top_level = None
    if top_anchor_date is not None:
        top_level = SmcStrongWeakLevel(
            price=float(trailing_top), date=top_anchor_date, type="H",
            label="Strong High" if bias == "bearish" else "Weak High",
        )
    bottom_level = None
    if bottom_anchor_date is not None:
        bottom_level = SmcStrongWeakLevel(
            price=float(trailing_bottom), date=bottom_anchor_date, type="L",
            label="Strong Low" if bias == "bullish" else "Weak Low",
        )
    return top_level, bottom_level


@dataclass(kw_only=True)
class SmcZone:
    kind: str  # "premium" | "discount" | "equilibrium"
    top: float
    bottom: float
    label_price: float  # y-position for the zone's own text label
    start_date: object  # left edge of the box -- shared between all 3 zones


def compute_premium_discount_zones(df: pd.DataFrame, swing_pivots: list[LegPivot]) -> list[SmcZone] | None:
    """Premium/Discount/Equilibrium *thin bands* -- a very different
    convention from a classic 50/50 split (which is what
    `pd_array.compute_dealing_range`/`plotly_charts._add_pd_zone`
    implement): only the top 5% of the trailing range is "Premium", only
    the bottom 5% is "Discount", and Equilibrium is a thin +-2.5%-of-range
    band centered on the midpoint -- leaving roughly 85% of the range
    entirely unshaded in between. See the source script's
    `drawPremiumDiscountZones`.

    Shares the *same* trailing top/bottom mechanism as
    `compute_strong_weak_high_low` (`_trailing_extremes`) -- the source
    script's two features read the same underlying `trailing` state. The
    box's left edge (`start_date`) is whichever swing pivot -- high or low
    -- confirmed most recently (the source's single shared
    `trailing.barTime`, overwritten by either type).

    Returns:
        `[premium, equilibrium, discount]` zones, or `None` if no swing
        pivot of either type has confirmed yet.
    """
    trailing_top, trailing_bottom, top_anchor, bottom_anchor = _trailing_extremes(df, swing_pivots)
    if top_anchor is None or bottom_anchor is None:
        return None

    shared_anchor = max(top_anchor, bottom_anchor)
    top, bottom = trailing_top, trailing_bottom
    equilibrium = (top + bottom) / 2

    return [
        SmcZone(kind="premium", top=top, bottom=0.95 * top + 0.05 * bottom, label_price=top, start_date=shared_anchor),
        SmcZone(
            kind="equilibrium", top=0.525 * top + 0.475 * bottom, bottom=0.525 * bottom + 0.475 * top,
            label_price=equilibrium, start_date=shared_anchor,
        ),
        SmcZone(kind="discount", top=0.95 * bottom + 0.05 * top, bottom=bottom, label_price=bottom, start_date=shared_anchor),
    ]
