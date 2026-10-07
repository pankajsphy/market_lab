"""Market Structure Shift: a change of character that actually displaced.

**Why this exists.** `core.structure` calls every close beyond an active
swing either a BOS or a ChoCH, and a ChoCH -- the first break against the
prevailing trend -- has been this repo's honest stand-in for an MSS ever
since `break_retest.py` said so in writing: *"printing 'MSS' would imply a
detector that does not exist"*. This is that detector.

**The distinction is displacement, and it is the only thing separating the
two.** A ChoCH says price closed through a level. An MSS says it was taken
through *impulsively* -- the move that did it left a Fair Value Gap, or its
break bar's body was large against ATR. A drift through a level and a
violent reclaim of it look identical to a close-only test and are not the
same event.

**Two further facts are recorded but not required**, because which of them
belongs in the definition is exactly the kind of question this repo settles
by measuring rather than by assertion:

- `swept_before` -- whether the leg into the break first took out liquidity
  on the opposite side. The classic reversal is a sweep *then* a shift, and
  a shift with no sweep behind it has nothing to have trapped.
- `broke_protected` -- whether the swing taken out was structurally
  protected (`classify_structural_protection`), rather than a minor swing
  nobody was defending.

`is_mss` is therefore ChoCH + displacement. If measurement later shows a
sweep or protection adds separation, the bar moves and the attribute is
already there; until then, adding it to the definition would be inventing a
rule.

**MEASURED, and it does not mean what the name suggests.** Across 25
watchlist names over two years, forward move ten bars after the break,
priced from the broken level so both populations start at the same price:

    population      n   win rate   Wilson LB   median   mean
    MSS           130      0.631       0.545    1.77%   1.98%
    ChoCH only    157      0.713       0.638    2.48%   3.71%

The stricter label selects the **weaker** population, and not marginally:
plain-ChoCH's lower bound sits above MSS's point estimate. Priced from the
break bar's close instead -- the naive reference, which handicaps MSS
because that bar is large by construction -- the gap is wider still (0.408
against 0.540). Correcting that bias moved MSS from 0.492 to 0.631 and did
not change the ordering.

A reading consistent with it: a break that gaps has already travelled, so
what follows is the rest of a move mostly spent, while a quiet drift
through a level leaves the distance still to cover. Whatever the cause,
**an MSS is not an upgraded ChoCH and must never be presented as one.**
Reproduce with `scripts/measure_mss.py`.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .indicators import atr as compute_atr
from .liquidity import find_liquidity_levels
from .pd_array import FairValueGap, find_fair_value_gaps
from .structure import (
    StructureEvent,
    classify_structural_protection,
    detect_structure_events,
    find_swings,
    label_swings,
)

# How close the displacement evidence has to sit to the break. A gap that
# opened six bars later belongs to a different move.
_DISPLACEMENT_WINDOW_BARS = 3

# A break bar whose *body* spans at least this much ATR counts as displacement
# on its own, for the impulsive close that leaves no gap behind it.
_BODY_ATR = 1.0

# How far back to look for the sweep that set the reversal up.
_SWEEP_LOOKBACK_BARS = 10


@dataclass(frozen=True)
class StructureShift:
    """One change of character, with the evidence for calling it a shift."""

    date: object          # the bar that closed beyond the level
    price: float          # the swing level that was broken
    level_date: object    # when that swing formed
    direction: str        # "bullish" | "bearish"

    displacement_atr: float           # break bar's body, in ATR
    gap: FairValueGap | None          # the FVG the breaking move left, if any
    swept_before: bool                # did the leg in first take opposite liquidity?
    swept_price: float | None
    broke_protected: bool             # was the broken swing structurally protected?

    @property
    def is_mss(self) -> bool:
        """ChoCH **plus displacement**. See the module docstring for why the
        sweep and the protection are recorded rather than required."""
        return self.gap is not None or self.displacement_atr >= _BODY_ATR

    @property
    def label(self) -> str:
        return "MSS" if self.is_mss else "ChoCH"


def _body_atr(df: pd.DataFrame, stamp, atr: pd.Series) -> float:
    try:
        bar = df.loc[stamp]
        width = float(atr.loc[stamp])
    except KeyError:
        return 0.0
    if not width or width != width:
        return 0.0
    return abs(float(bar["close"]) - float(bar["open"])) / width


def _gap_near(gaps: list[FairValueGap], stamp, direction: str, index) -> FairValueGap | None:
    """The FVG the breaking move left, if it left one.

    Direction must agree: a bullish shift is evidenced by a bullish gap. A
    bearish gap printed in the same window is the opposite imbalance and is
    not evidence for this break.
    """
    want = "bullish" if direction == "bullish" else "bearish"
    try:
        position = index.get_loc(stamp)
    except KeyError:
        return None

    for gap in gaps:
        if gap.type != want:
            continue
        try:
            formed = index.get_loc(gap.formed_at)
        except KeyError:
            continue
        if 0 <= formed - position <= _DISPLACEMENT_WINDOW_BARS or 0 <= position - formed <= 1:
            return gap
    return None


def _swept_before(df: pd.DataFrame, stamp, direction: str, levels, index) -> tuple[bool, float | None]:
    """Whether the run into this break first took out the opposite side.

    A bullish shift is set up by sweeping *sellside* liquidity -- the lows
    below -- which is where the stops that fuel the reversal were resting.
    """
    want = "sellside" if direction == "bullish" else "buyside"
    try:
        position = index.get_loc(stamp)
    except KeyError:
        return False, None

    for level in levels:
        if level.side != want or not level.swept or level.swept_date is None:
            continue
        try:
            swept = index.get_loc(level.swept_date)
        except KeyError:
            continue
        if 0 <= position - swept <= _SWEEP_LOOKBACK_BARS:
            return True, float(level.price)
    return False, None


def find_structure_shifts(
    df: pd.DataFrame, swings=None, *, lookback: int = 3
) -> list[StructureShift]:
    """Every change of character, each carrying the evidence for a shift.

    Returns ChoCH events only -- a BOS continues a trend and cannot shift
    it. Read `is_mss` for the stricter classification; the list itself is
    every candidate so a caller can compare the two populations.
    """
    if df is None or df.empty:
        return []

    swings = swings if swings is not None else label_swings(find_swings(df, lookback=lookback))
    if not swings:
        return []

    events: list[StructureEvent] = detect_structure_events(df, swings)
    chochs = [e for e in events if e.label == "ChoCH"]
    if not chochs:
        return []

    atr = compute_atr(df)
    gaps = find_fair_value_gaps(df)
    levels = find_liquidity_levels(df, swings)
    protection = dict(zip((s.date for s in swings), classify_structural_protection(swings, events)))
    index = df.index

    out: list[StructureShift] = []
    for event in chochs:
        gap = _gap_near(gaps, event.date, event.direction, index)
        swept, swept_price = _swept_before(df, event.date, event.direction, levels, index)
        out.append(
            StructureShift(
                date=event.date,
                price=event.price,
                level_date=event.level_date,
                direction=event.direction,
                displacement_atr=_body_atr(df, event.date, atr),
                gap=gap,
                swept_before=swept,
                swept_price=swept_price,
                broke_protected=protection.get(event.level_date) == "strong",
            )
        )
    return out


def latest_shift(shifts: list[StructureShift], *, mss_only: bool = False) -> StructureShift | None:
    """The most recent shift, optionally only a qualifying MSS."""
    candidates = [s for s in shifts if s.is_mss] if mss_only else list(shifts)
    return candidates[-1] if candidates else None
