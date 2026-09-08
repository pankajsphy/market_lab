"""The stop-hunt reversal, computed as a chain rather than narrated.

Modelled on BigBeluga's worked analysis of CRM, "The Stop Hunt That Ended The
Downtrend". Sibling to `core.break_retest`, and a different shape of argument:

    a long regime of breaks in one direction
    -> a structure break AGAINST it that immediately failed, and the failure
       took out the lows it was supposed to have ended -- the stop hunt:
       "a fake structural break in one direction to collect the liquidity in
       the other"
    -> from that flush, a genuine break that has not been failed
    -> a gap the reclaim left behind, unfilled, because it moved too fast
    -> resting liquidity above as the draw, and a protected low beneath as
       the thing that ends the premise

The distinction that makes it worth detecting: the first break and the second
look identical when they print. What separates them is what happened *next*,
and only the second one survived it. A detector that flagged bullish ChoChs
would have flagged the trap.

**Position matters as much as direction here.** The source is explicit about
what the trade is *not*: "buying here, mid-air, beneath resting liquidity,
above an unfilled gap." `airborne` reports exactly that condition, because it
is the practical judgement in the piece and it is computable.

**On "MSS".** As in `core.break_retest`: `core.structure` labels only "BOS"
and "ChoCH", so the source's Market Structure Shift is reported as the ChoCH
it actually is, with `shift_is_proxy` saying so.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .break_retest import _protected_level, _runs
from .indicators import atr as compute_atr
from .liquidity import find_liquidity_levels
from .pd_array import find_fair_value_gaps
from .structure import SwingPoint, analyze_structure

# How long a break has to survive before it stops being a trap. The source's
# fake break "failed immediately"; a break that holds for a quarter and then
# fails is a trend that ended, not a hunt.
_TRAP_WINDOW_BARS = 30

# A regime long enough that breaking it means something. The source had four
# consecutive BOS across eighteen months.
_MIN_REGIME_BREAKS = 3

# Beyond this the reversal is the established trend, not a turn. Longer than
# `break_retest`'s bound because this chain needs the *whole* reclaim to have
# happened after the flush, which takes time by construction.
_MAX_BARS_SINCE_REAL = 180

# How far price must have run from the gap, and be short of the pool, to count
# as "mid-air" -- leaning on neither. Calibrated against the source's own
# example rather than picked: CRM at the time of writing sits 0.99 ATR above
# its gap and 1.21 ATR below the first pool, and the analysis calls that
# mid-air explicitly. A round 1.0 would have excluded the very case the idea
# is named for.
_AIRBORNE_ATR = 0.75


@dataclass(kw_only=True)
class StopHuntReversal:
    direction: str  # "bullish" | "bearish" -- the direction of the reversal
    regime_breaks: int
    regime_start: object
    regime_end: object

    trap_event: object | None  # the break that failed
    trap_date: object | None
    flush_price: float | None  # the extreme the failure reached
    flush_date: object | None
    trap_bars: int | None  # how fast it failed

    real_event: object  # the break that has not been failed
    real_date: object
    real_price: float
    shift_is_proxy: bool  # a ChoCH standing in for the source's "MSS"
    bars_since_real: int

    reclaimed: float  # how much of the regime's decline has been taken back, 0..1
    gap: object | None  # the unfilled FVG the reclaim left behind
    draw: list = field(default_factory=list)  # resting pools ahead, nearest first
    gap_atr: float = 0.0  # how far price has run from the gap it left
    draw_atr: float = 0.0  # how far to the first pool overhead
    airborne: bool = False  # run from the gap, not yet at the pool -- mid-air

    invalidation: float | None = None
    invalidation_date: object | None = None


def _failed_within(df: pd.DataFrame, event, *, direction: str, window: int) -> tuple:
    """`(failed, extreme, date, bars)` -- did this break get taken back?

    A bullish break fails when price trades back below the low it broke out
    from, within `window` bars. That is the trap: the break printed, buyers
    positioned, and the move that followed collected them.
    """
    later = df.loc[df.index > event.date]
    if later.empty:
        return False, None, None, None

    window_df = later.iloc[:window]
    if window_df.empty:
        return False, None, None, None

    if direction == "bullish":
        # It broke a high; it fails by losing the low that preceded it.
        floor = float(df.loc[df.index <= event.date, "low"].iloc[-window:].min())
        breached = window_df[window_df["close"] < floor]
    else:
        ceiling = float(df.loc[df.index <= event.date, "high"].iloc[-window:].max())
        breached = window_df[window_df["close"] > ceiling]

    if breached.empty:
        return False, None, None, None

    when = breached.index[0]
    bars = len(df.loc[(df.index > event.date) & (df.index <= when)])
    run = later.loc[later.index >= when]
    extreme = float(run["low"].min() if direction == "bullish" else run["high"].max())
    extreme_date = (run["low"].idxmin() if direction == "bullish" else run["high"].idxmax())
    return True, extreme, extreme_date, bars


def find_stop_hunt_reversal(
    df: pd.DataFrame,
    *,
    swings: list[SwingPoint] | None = None,
    events: list | None = None,
    min_regime_breaks: int = _MIN_REGIME_BREAKS,
    trap_window: int = _TRAP_WINDOW_BARS,
    max_bars_since_real: int = _MAX_BARS_SINCE_REAL,
    swing_lookback: int = 3,
) -> StopHuntReversal | None:
    """The most recent stop-hunt reversal on `df`, or None.

    Returns None freely, and should: the whole point of the pattern is that a
    fake break and a real one look alike, so a detector that found one on
    every chart would be reporting the thing it exists to distinguish.
    """
    if df.empty or len(df) < 6 * swing_lookback:
        return None

    if swings is None or events is None:
        swings, events = analyze_structure(df, lookback=swing_lookback)
    if not events:
        return None

    positions = {stamp: i for i, stamp in enumerate(df.index)}

    for regime_direction in ("bearish", "bullish"):
        reversal = "bullish" if regime_direction == "bearish" else "bearish"
        for regime in _runs(events, regime_direction, minimum=min_regime_breaks):
            after = [
                e for e in events
                if e.direction == reversal and e.date > regime[-1].date and e.date in positions
            ]
            if not after:
                continue

            # Walk the breaks against the regime in order. Any that got taken
            # back is a trap; the first that survived is the real one.
            trap = None
            real = None
            for event in after:
                failed, extreme, extreme_date, bars = _failed_within(
                    df, event, direction=reversal, window=trap_window,
                )
                if failed:
                    trap = (event, extreme, extreme_date, bars)
                    continue
                real = event
                break

            # No trap, no stop hunt. A clean reversal is still a reversal but
            # it is not *this* argument, and `core.break_retest` already
            # covers it -- measured on the watchlist, dropping this test makes
            # the detector fire on 76% of tickers instead of 6%, at which
            # point it stops distinguishing the thing it exists to find.
            if real is None or trap is None:
                continue

            bars_since = len(df) - 1 - positions[real.date]
            if bars_since > max_bars_since_real:
                continue

            last = float(df["close"].iloc[-1])
            regime_from = float(df.loc[df.index <= regime[0].date, "close"].iloc[-1])
            floor = trap[1] if trap else float(
                df.loc[(df.index >= regime[-1].date) & (df.index <= real.date), "low"].min()
            )
            span = abs(regime_from - floor)
            reclaimed = (abs(last - floor) / span) if span > 0 else 0.0

            # The gap the reclaim left behind. Unfilled only -- a filled gap
            # has already done whatever it was going to do.
            gap = None
            try:
                want = "bullish" if reversal == "bullish" else "bearish"
                gaps = [
                    g for g in find_fair_value_gaps(df, max_gaps_per_side=len(df))
                    if g.type == want and not g.filled and g.start_date >= (
                        trap[2] if trap else regime[-1].date
                    )
                ]
                below = [g for g in gaps if (g.top <= last if reversal == "bullish" else g.bottom >= last)]
                gap = max(
                    below, key=lambda g: g.top if reversal == "bullish" else -g.bottom, default=None,
                )
            except Exception:
                gap = None

            draw: list = []
            try:
                pools = [p for p in find_liquidity_levels(df, swings) if not p.swept]
                if reversal == "bullish":
                    draw = sorted((p for p in pools if p.price > last), key=lambda p: p.price)
                else:
                    draw = sorted((p for p in pools if p.price < last), key=lambda p: -p.price)
            except Exception:
                draw = []

            # "What is not the trade: buying here, mid-air, beneath resting
            # liquidity, above an unfilled gap." Both distances have to be
            # real: a gap price is still sitting in is support, not something
            # it has run from, and a pool a tick away is not overhead supply.
            atr = compute_atr(df)
            bar_atr = float(atr.iloc[-1]) if not atr.empty and atr.iloc[-1] == atr.iloc[-1] else 0.0
            gap_atr = draw_atr = 0.0
            if bar_atr > 0 and gap is not None:
                edge = gap.top if reversal == "bullish" else gap.bottom
                gap_atr = abs(last - edge) / bar_atr
            if bar_atr > 0 and draw:
                draw_atr = abs(draw[0].price - last) / bar_atr

            invalidation, invalidation_date = _protected_level(
                swings, events, direction=reversal, price=last,
            )
            # The flush low is the structure anchor when it is the lower of
            # the two -- it is the level the whole premise was built from.
            if trap and trap[1] is not None:
                if invalidation is None or (
                    trap[1] < invalidation if reversal == "bullish" else trap[1] > invalidation
                ):
                    invalidation, invalidation_date = float(trap[1]), trap[2]

            return StopHuntReversal(
                direction=reversal,
                regime_breaks=len(regime),
                regime_start=regime[0].date,
                regime_end=regime[-1].date,
                trap_event=trap[0] if trap else None,
                trap_date=trap[0].date if trap else None,
                flush_price=trap[1] if trap else None,
                flush_date=trap[2] if trap else None,
                trap_bars=trap[3] if trap else None,
                real_event=real,
                real_date=real.date,
                real_price=float(real.price),
                shift_is_proxy=True,
                bars_since_real=bars_since,
                reclaimed=reclaimed,
                gap=gap,
                draw=draw,
                gap_atr=gap_atr,
                draw_atr=draw_atr,
                airborne=bool(gap_atr >= _AIRBORNE_ATR and draw_atr >= _AIRBORNE_ATR),
                invalidation=invalidation,
                invalidation_date=invalidation_date,
            )

    return None
