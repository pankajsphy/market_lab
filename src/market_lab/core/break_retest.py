"""The break-and-retest argument, computed as a chain rather than narrated.

Modelled on BigBeluga's worked analysis of BSX, "Trendline Broken, Order Block
Held, One Level Left". That piece is not a technique like the lesson series --
it is a *shape of argument*, and the order of the argument is its substance:

    a regime of consecutive breaks in one direction, capped by a trendline
    -> a structure shift that breaks the line in the same move
    -> a retrace into the order block that *originated* that move, which held
    -> one obstacle left, then open space to untouched liquidity
    -> a protected swing whose loss ends the premise

Every link is a measurement here, so a write-up built on it cannot invent
levels. The narration is left to whoever reads this -- see
`dashboard_api/claude_routes._narrative_lines`.

**On "MSS".** The source says price printed a bullish *Market Structure
Shift*. `core.structure` has no such label: its vocabulary is exactly
`"BOS"`/`"ChoCH"`. A bullish ChoCH -- the first break against a prevailing
downtrend -- is the honest proxy, and `shift_is_proxy` says so on every
result rather than printing "MSS" and implying a detector that does not
exist.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .indicators import atr as compute_atr
from .liquidity import find_liquidity_levels
from .pd_array import find_order_blocks
from .sr_map import clear_run, find_sr_levels
from .structure import (
    SwingPoint,
    analyze_structure,
    classify_structural_protection,
)
from .trendlines import TrendlineBreak, find_swing_trendlines, find_trendline_break

# How near the trendline break a structure shift has to be for the two to
# count as one event. The source says they happened "simultaneously"; in
# practice the close that clears a sloped line and the close that takes out
# the prior swing high are rarely the same bar, but a fortnight apart is two
# events rather than one.
_SHIFT_WINDOW_BARS = 10

# A regime needs to be a regime. Two same-direction breaks is the least that
# reads as a trend rather than a wobble; the source had four.
_MIN_REGIME_BREAKS = 2

# Beyond this the break is history, not a read on where price is now.
# Measured on the watchlist, an unbounded search finds a chain on 97% of
# tickers -- almost every chart has *some* old trendline it once broke, and a
# block that fires on everything is noise a narrator will dutifully dress up.
# At 90 bars it is 33 of 63, and only 4 of those complete the whole chain.
_MAX_BARS_SINCE_BREAK = 90


@dataclass(kw_only=True)
class BreakRetest:
    direction: str  # "bullish" | "bearish" -- the direction of the break
    regime_breaks: int
    regime_start: object
    regime_end: object

    trendline_break: TrendlineBreak
    shift_event: object | None  # the ChoCH standing in for the source's "MSS"
    shift_is_proxy: bool  # always True while `structure` has no MSS label
    shift_gap_bars: int | None  # between the line break and the shift

    origin_block: object | None  # the OrderBlock whose event_date is the shift
    retested: bool  # price returned into the block
    held: bool  # ...and was rejected from it rather than closing through
    retest_date: object | None
    reaction_atr: float  # how far it travelled away, in ATR
    bars_since_break: int  # how stale the setup is -- a year-old break is history

    next_obstacle: object | None  # nearest SRLevel in the way
    open_space: list = field(default_factory=list)  # untouched pools beyond it
    space_atr: float = 0.0

    invalidation: float | None = None  # the protected swing that ends the premise
    invalidation_date: object | None = None

    # How far along the chain this one actually got. The source's setup runs
    # the full length; most do not, and "the line broke but nothing has come
    # back to test it" is a real and different statement from "the block
    # held". Reporting the stage is what stops a partial chain being narrated
    # as a complete one.
    stage: str = "break"  # "break" | "shift" | "retest" | "held"


def _runs(events: list, direction: str, *, minimum: int) -> list[list]:
    """Every maximal run of same-direction breaks, most recent first.

    `detect_structure_events` flips its trend on every break, so a run is
    simply a stretch with no opposite-direction event interleaved -- no
    lookahead or state of our own needed.

    Ordered by recency rather than length on purpose. The longest run on a
    two-year frame is usually an old one, and a break-and-retest from
    eighteen months ago is history, not a read on what price is doing now.
    The caller walks these newest-first and stops at the first that yields a
    complete chain.
    """
    runs: list[list] = []
    current: list = []
    for event in events:
        if event.direction == direction:
            current.append(event)
        else:
            if len(current) >= minimum:
                runs.append(current)
            current = []
    if len(current) >= minimum:
        runs.append(current)
    return list(reversed(runs))


def _protected_level(
    swings: list[SwingPoint], events: list, *, direction: str, price: float
) -> tuple[float | None, object | None]:
    """The still-protected swing whose loss would end the premise.

    `classify_structural_protection` returns bare strings parallel to
    `swings`, so this zips them back by index. For a bullish premise that is
    the most recent *low* below price still labelled "strong": a low whose
    protector has already been taken out cannot invalidate anything, because
    structurally it is already gone.
    """
    if not swings:
        return None, None
    labels = classify_structural_protection(swings, events)
    want = "L" if direction == "bullish" else "H"
    for swing, label in reversed(list(zip(swings, labels))):
        if swing.type != want or label != "strong":
            continue
        if direction == "bullish" and swing.price < price:
            return float(swing.price), swing.date
        if direction == "bearish" and swing.price > price:
            return float(swing.price), swing.date
    return None, None


def _retest(df: pd.DataFrame, block, *, direction: str, after, reaction_atr: float, atr) -> tuple:
    """`(retested, held, date, reaction in ATR)` for a return into `block`.

    The distinction this exists to make: `OrderBlock.filled` says the zone was
    *touched*, which is not the claim "it held". A touch that closes through
    the zone is the setup failing. So a hold needs three things -- price
    entered the zone, closed back out on the right side, and then travelled
    `reaction_atr` away without a close through it.
    """
    if block is None:
        return False, False, None, 0.0

    later = df.loc[df.index > after]
    if later.empty:
        return False, False, None, 0.0

    touched = None
    for stamp, bar in later.iterrows():
        if float(bar["low"]) <= block.top and float(bar["high"]) >= block.bottom:
            touched = stamp
            break
    if touched is None:
        return False, False, None, 0.0

    forward = df.loc[df.index >= touched]
    edge = block.bottom if direction == "bullish" else block.top
    best = 0.0
    for stamp, bar in forward.iterrows():
        close = float(bar["close"])
        bar_atr = float(atr.loc[stamp]) if stamp in atr.index else 0.0
        if bar_atr > 0:
            travel = (close - block.top) if direction == "bullish" else (block.bottom - close)
            best = max(best, travel / bar_atr)

        # Reaching the target ends the question, and it is checked BEFORE the
        # failure test on purpose. Otherwise a breakdown months later
        # retroactively fails a retest that had already done its job -- the
        # zone held, and what price did after a full reaction away from it is
        # a different move, not evidence about this one.
        if best >= reaction_atr:
            return True, True, touched, best

        through = close < edge if direction == "bullish" else close > edge
        if through:
            return True, False, touched, best

    return True, False, touched, best


def find_break_retest(
    df: pd.DataFrame,
    *,
    swings: list[SwingPoint] | None = None,
    events: list | None = None,
    min_regime_breaks: int = _MIN_REGIME_BREAKS,
    max_bars_since_break: int = _MAX_BARS_SINCE_BREAK,
    retest_reaction_atr: float = 1.0,
    swing_lookback: int = 3,
) -> BreakRetest | None:
    """The most recent break-and-retest chain on `df`, or None.

    Returns None freely. Most charts most of the time are not a
    break-and-retest, and a detector that always finds one would just be
    supplying material for a story.
    """
    if df.empty or len(df) < 4 * swing_lookback:
        return None

    if swings is None or events is None:
        swings, events = analyze_structure(df, lookback=swing_lookback)
    if not events:
        return None

    # A bullish setup is preceded by a bearish regime and vice versa. Try
    # every qualifying run newest-first and keep the first that actually
    # produced a trendline break -- a regime nobody broke out of is not a
    # break-and-retest.
    candidates = [
        (run, "bullish" if run[0].direction == "bearish" else "bearish")
        for run in _runs(events, "bearish", minimum=min_regime_breaks)
        + _runs(events, "bullish", minimum=min_regime_breaks)
    ]
    candidates.sort(key=lambda pair: pair[0][-1].date, reverse=True)

    regime = direction = line = hit = None
    for run, way in candidates:
        # The line has to be found on a frame that ENDS AT THE REGIME, not on
        # the whole chart. `find_swing_trendlines` anchors on the frame's
        # extremes and extends to its last bar, so on the full frame the hull
        # re-anchors past the break and the line that did the capping simply
        # is not returned. Removing this slice does not simplify the
        # detector, it stops it working.
        capped = df.loc[df.index <= run[-1].date]
        if capped.empty:
            continue
        want_kind = "resistance" if way == "bullish" else "support"
        candidate = next(
            (ln for ln in find_swing_trendlines(capped) if ln.kind == want_kind), None
        )
        if candidate is None:
            continue
        broke = find_trendline_break(df, candidate, after=run[-1].date)
        if broke is None:
            continue
        regime, direction, line, hit = run, way, candidate, broke
        break

    if hit is None:
        return None

    positions = {stamp: i for i, stamp in enumerate(df.index)}
    break_i = positions[hit.date]
    bars_since = len(df) - 1 - break_i
    if bars_since > max_bars_since_break:
        return None

    # The shift: the first break *against* the regime near the line break.
    shift = None
    gap = None
    for event in events:
        if event.direction != direction or event.date not in positions:
            continue
        distance = positions[event.date] - break_i
        if abs(distance) <= _SHIFT_WINDOW_BARS:
            shift, gap = event, distance
            break

    # The order block that originated the breaking move. `event_date` on an
    # OrderBlock *is* a StructureEvent.date, so this link needs no matching
    # heuristic -- which is the whole reason "the block that broke the line"
    # is recoverable rather than guessed at from proximity.
    origin = None
    if shift is not None:
        try:
            blocks = find_order_blocks(df, events)
            origin = next((b for b in blocks if b.event_date == shift.date), None)
        except Exception:
            origin = None

    atr = compute_atr(df)
    retested, held, retest_date, reaction = _retest(
        df, origin, direction=direction, after=hit.date,
        reaction_atr=retest_reaction_atr, atr=atr,
    )

    last = float(df["close"].iloc[-1])
    bar_atr = float(atr.iloc[-1]) if not atr.empty and atr.iloc[-1] == atr.iloc[-1] else 0.0
    trade_side = "long" if direction == "bullish" else "short"
    try:
        levels = find_sr_levels(df, swings)
        pools = find_liquidity_levels(df, swings)
        obstacle, space, space_atr = clear_run(
            levels, pools, last, direction=trade_side, atr=bar_atr,
        )
    except Exception:
        obstacle, space, space_atr = None, [], 0.0

    invalidation, invalidation_date = _protected_level(
        swings, events, direction=direction, price=last,
    )

    if held:
        stage = "held"
    elif retested:
        stage = "retest"
    elif shift is not None and origin is not None:
        stage = "shift"
    else:
        stage = "break"

    return BreakRetest(
        direction=direction,
        regime_breaks=len(regime),
        regime_start=regime[0].date,
        regime_end=regime[-1].date,
        trendline_break=hit,
        shift_event=shift,
        shift_is_proxy=True,
        shift_gap_bars=gap,
        origin_block=origin,
        retested=retested,
        held=held,
        retest_date=retest_date,
        reaction_atr=reaction,
        bars_since_break=bars_since,
        next_obstacle=obstacle,
        open_space=space,
        space_atr=space_atr,
        invalidation=invalidation,
        invalidation_date=invalidation_date,
        stage=stage,
    )
