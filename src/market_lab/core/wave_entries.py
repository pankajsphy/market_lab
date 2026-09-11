"""Turning a wave count into an entry with a defined invalidation.

BigBeluga's "Trading Roadmap" Wave Analysis Lesson 13. The lesson's own
framing is the reason this module can exist at all: *"a wave count is not a
signal -- it is a map of where you are"*, and its value is that it *"identifies
invalidation levels before entry, allowing defined risk rather than
opinion-based stops"*. So every entry here carries the level that kills it,
and none is emitted without one.

**The zones are computed forward, not backward, and that is the whole design.**
A completed `waves.WaveCount` has waves 2 and 4 already in the past -- reading
an entry off one would be pricing a trade with knowledge of wave 5. But the
wave-2 zone is a retracement of wave 1, and wave 1 is finished and confirmed
before price ever reaches it. So this module never asks `find_wave_counts` for
anything. It takes two confirmed pivots, projects the zone the next
retracement *should* reach, and waits. That is also exactly the lesson's
"aggressive" entry -- *"enter while wave two is forming"* -- and it is the only
version of it that a backtest may honestly fill.

**"The zone says where. Structure says when."** Reaching the zone is not the
trade. The lesson asks for *"a change of character on a lower degree -- the
first break of a swing against the direction the correction was travelling"*,
so an entry moves to `confirmed` only once a minor swing breaks back with the
larger trend. `status` distinguishes reached from confirmed and nothing
collapses them.

**Three things the lesson refuses to trade, and this module refuses with it:**
late fifth waves ("the move is maturing, the risk is asymmetric against you"),
anywhere inside a correction's overlapping legs, and a truncation called early.
There is no wave-5 entry here, the A-B-C entry fires only at C and never at A
("the most common failure here is acting at the end of wave A"), and a count
whose fifth wave truncated is excluded -- Lesson 12 built that detector, and
Lesson 13 is explicit that a prematurely identified truncation is not a trade.

**Position sizing is not this module's job, and the lesson says why.** *"When
the invalidation level sits far from the entry, the answer is a smaller
position, not a closer stop. Moving the stop inside the level the rules gave
you removes the only objective part of the idea."* So `invalidation` is
reported as the rules give it, never trimmed to flatter the risk.

Distinct from `core/waves.py`, which answers "what is this structure" and
emits no levels, and from `core/fibonacci.py`, which owns the arithmetic and
knows nothing about Elliott. See `docs/bigbeluga_wave_analysis_lessons.md`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from . import fibonacci as fib
from .structure import SwingPoint, find_swings

# Lesson 6's zones, which Lesson 13 trades. "50%-61.8% of wave one, sometimes
# 78.6% on sharper second waves" and "23.6%-38.2% of wave three, occasionally
# 50%". The "sometimes" edge is carried separately rather than widening the
# zone: a 78.6% second wave is a different, deeper trade and flattening the
# two would hide that.
_WAVE_TWO_ZONE = (0.500, 0.618)
_WAVE_TWO_DEEP = 0.786
_WAVE_FOUR_ZONE = (0.236, 0.382)
_WAVE_FOUR_DEEP = 0.500

# Lesson 6's projections, which Lesson 13 uses as targets: wave 3 at 1.618 of
# wave 1, wave 5 at equality with wave 1, wave C at equality with wave A.
_WAVE_THREE_TARGET = 1.618
_WAVE_FIVE_TARGET = 1.000
_WAVE_C_TARGET = 1.000

# The lower degree a change of character is read on. Smaller than the count's
# own `swing_lookback` by construction -- "a lower degree" is the lesson's
# phrase, and a ChoCH at the same degree as the count is just the count.
_CONFIRM_LOOKBACK = 2

# How far beyond the C-equality projection an A-B-C entry is invalidated.
# The lesson says "a level just beyond the end of wave C"; prospectively the
# end of C is not known, so the next standard extension is used instead.
_WAVE_C_INVALIDATION = 1.618


@dataclass(kw_only=True)
class WaveEntry:
    """One entry zone, with the level that invalidates it."""

    kind: str  # "wave_two" | "wave_four" | "correction_c"
    direction: str  # "long" | "short"

    zone_low: float
    zone_high: float
    # The "sometimes"/"occasionally" edge -- 78.6% of wave 1, 50% of wave 3.
    # Price beyond the zone but short of this is deeper than typical and still
    # inside the rules; past it the read is wrong before the stop is hit.
    deep_edge: float
    invalidation: float  # as the rules give it, never trimmed
    target: float
    target_basis: str

    # The leg being retraced, and the pivots that define it.
    origin: float
    extreme: float
    origin_date: object
    extreme_date: object

    # The bar the zone became computable: the defining pivot's confirmation,
    # never the pivot itself. `find_swings` centres its window, so a pivot is
    # not identifiable until `swing_lookback` bars after it printed.
    knowable_at: object
    reached_at: object | None = None  # first bar to trade into the zone
    confirmed_at: object | None = None  # lower-degree ChoCH after reaching
    invalidated_at: object | None = None
    depth: float | None = None  # how far price actually retraced, 0..1+
    status: str = "pending"  # pending | reached | confirmed | invalidated
    detail: dict = field(default_factory=dict)


def _ahead(bullish: bool):
    return (lambda a, b: a > b) if bullish else (lambda a, b: a < b)


def _zone_prices(origin: float, extreme: float, low_ratio: float, high_ratio: float):
    """The two price bounds of a retracement zone, ordered low-to-high.

    `fib.projection` is not used: a retracement runs back from the extreme
    toward the origin, so the anchor is the extreme and the sign handles
    itself when the results are sorted.
    """
    a = extreme - (extreme - origin) * low_ratio
    b = extreme - (extreme - origin) * high_ratio
    return (min(a, b), max(a, b))


def _confirmation(df: pd.DataFrame, start, direction: str, *, lookback: int) -> object | None:
    """The first lower-degree change of character after `start`.

    "The first break of a swing against the direction the correction was
    travelling" -- so for a long, the first close above the most recent minor
    swing high formed since price entered the zone. Read on a shorter
    `lookback` than the count itself, because the lesson asks for a *lower*
    degree; at the same degree this would just be the count restating itself.
    """
    after = df.loc[df.index > start] if start is not None else df
    if len(after) < lookback * 2 + 2:
        return None

    minor = find_swings(after, lookback=lookback)
    want = "H" if direction == "long" else "L"
    pivots = [s for s in minor if s.type == want]
    if not pivots:
        return None

    ahead = _ahead(direction == "long")
    stamps = list(after.index)
    at = {stamp: i for i, stamp in enumerate(stamps)}
    for pivot in pivots:
        # Only bars after the pivot was *identifiable*, not after it printed.
        # `find_swings` centres its window, so a minor pivot is not knowable
        # until `lookback` bars later -- breaking it before then would be a
        # break of a level nobody could yet see.
        i = at.get(pivot.date)
        if i is None or i + lookback >= len(stamps):
            continue
        visible = after.loc[after.index > stamps[i + lookback]]
        if visible.empty:
            continue
        broke = visible[
            visible["close"] > pivot.price if direction == "long" else visible["close"] < pivot.price
        ]
        if not broke.empty:
            return broke.index[0]
    return None


def _walk(df: pd.DataFrame, entry: WaveEntry, *, confirm_lookback: int) -> None:
    """Fill in what happened after the zone became computable.

    Order matters: invalidation is tested on every bar, including bars before
    the zone was reached, because a count can be killed before the trade ever
    triggers. Reaching the zone after that point is not an entry.
    """
    bullish = entry.direction == "long"
    after = df.loc[df.index >= entry.knowable_at]
    if after.empty:
        return

    for stamp, low, high in zip(after.index, after["low"], after["high"]):
        low, high = float(low), float(high)
        # Invalidation first: beyond the level the rules gave, the count is
        # wrong regardless of where price sits relative to the zone.
        if (not bullish and high > entry.invalidation) or (bullish and low < entry.invalidation):
            entry.invalidated_at = stamp
            entry.status = "invalidated"
            return
        if entry.reached_at is None and low <= entry.zone_high and high >= entry.zone_low:
            entry.reached_at = stamp
            entry.status = "reached"
            # Depth is how far the *named wave* retraced, so it only means
            # anything where the zone is a retracement. A correction-C zone is
            # a projection past wave A's own range, where the same arithmetic
            # yields ratios over 100% that describe nothing.
            if entry.kind in ("wave_two", "wave_four"):
                span = entry.extreme - entry.origin
                touch = max(low, entry.zone_low) if bullish else min(high, entry.zone_high)
                entry.depth = abs((entry.extreme - touch) / span) if span else None

    if entry.reached_at is not None:
        entry.confirmed_at = _confirmation(
            df, entry.reached_at, entry.direction, lookback=confirm_lookback
        )
        if entry.confirmed_at is not None:
            entry.status = "confirmed"


def find_wave_entries(
    df: pd.DataFrame,
    swings: list[SwingPoint] | None = None,
    *,
    swing_lookback: int = 3,
    confirm_lookback: int = _CONFIRM_LOOKBACK,
    kinds: tuple[str, ...] = ("wave_two", "wave_four", "correction_c"),
) -> list[WaveEntry]:
    """Prospective wave entries over `df`, oldest first.

    Every zone is projected from pivots that were confirmed before price could
    reach it, so each entry is honestly tradeable at `knowable_at`. Nothing
    here consults `find_wave_counts`: a finished count knows how wave 5 ended,
    and an entry priced with that knowledge is not an entry.

    Args:
        swings: from `structure.find_swings`. Computed if omitted.
        swing_lookback: the degree the count is read at, and the confirmation
            lag applied to every pivot.
        confirm_lookback: the lower degree the change of character is read at.
        kinds: which setups to look for. Wave 5 is deliberately absent -- the
            lesson refuses it.
    """
    if df is None or df.empty:
        return []
    if swings is None:
        swings = find_swings(df, lookback=swing_lookback)
    if len(swings) < 3:
        return []

    index = list(df.index)
    position = {stamp: i for i, stamp in enumerate(index)}

    def knowable(pivot: SwingPoint):
        """The bar a pivot became identifiable: `swing_lookback` bars late."""
        i = position.get(pivot.date)
        if i is None:
            return None
        j = i + swing_lookback
        return index[j] if j < len(index) else None

    out: list[WaveEntry] = []

    for start in range(len(swings) - 1):
        p0, p1 = swings[start], swings[start + 1]
        bullish = p1.type == "H"
        direction = "long" if bullish else "short"
        ahead = _ahead(bullish)
        if not ahead(p1.price, p0.price):
            continue

        known = knowable(p1)
        if known is None:
            continue

        # --- Wave two: retrace of wave 1, invalidated beyond wave 1's origin.
        if "wave_two" in kinds:
            lo, hi = _zone_prices(p0.price, p1.price, *_WAVE_TWO_ZONE)
            entry = WaveEntry(
                kind="wave_two", direction=direction,
                zone_low=lo, zone_high=hi,
                deep_edge=_zone_prices(p0.price, p1.price, _WAVE_TWO_DEEP, _WAVE_TWO_DEEP)[0],
                # Rule 1 exactly: wave 2 may not trade through wave 1's start.
                invalidation=p0.price,
                target=fib.projection(p0.price, p1.price, p1.price, _WAVE_THREE_TARGET),
                target_basis="wave 3 at 1.618 x wave 1",
                origin=p0.price, extreme=p1.price,
                origin_date=p0.date, extreme_date=p1.date,
                knowable_at=known,
                detail={"rule": "rule 1: wave 2 cannot retrace all of wave 1"},
            )
            _walk(df, entry, confirm_lookback=confirm_lookback)
            out.append(entry)

        # --- Wave four: needs waves 1-3, so a five-pivot window.
        if "wave_four" in kinds and start + 3 < len(swings):
            p2, p3 = swings[start + 2], swings[start + 3]
            # Waves 2 and 3 must themselves be well-formed before a wave-4
            # zone means anything: rule 1 holds, and wave 3 made progress.
            if ahead(p2.price, p0.price) and ahead(p3.price, p1.price):
                known4 = knowable(p3)
                if known4 is not None:
                    lo, hi = _zone_prices(p2.price, p3.price, *_WAVE_FOUR_ZONE)
                    entry = WaveEntry(
                        kind="wave_four", direction=direction,
                        zone_low=lo, zone_high=hi,
                        deep_edge=_zone_prices(p2.price, p3.price, _WAVE_FOUR_DEEP, _WAVE_FOUR_DEEP)[0],
                        # Rule 3: wave 4 may not enter wave 1's territory.
                        invalidation=p1.price,
                        target=fib.projection(p0.price, p1.price, p3.price, _WAVE_FIVE_TARGET),
                        target_basis="wave 5 at equality with wave 1",
                        origin=p2.price, extreme=p3.price,
                        origin_date=p2.date, extreme_date=p3.date,
                        knowable_at=known4,
                        detail={
                            "rule": "rule 3: wave 4 does not enter wave 1 territory",
                            # The lesson's own sizing warning, carried so a
                            # caller cannot quietly expect a third wave.
                            "note": "target is wave 5, usually smaller than wave 3",
                        },
                    )
                    _walk(df, entry, confirm_lookback=confirm_lookback)
                    out.append(entry)

        # --- Correction C: emitted at C only, never at A.
        if "correction_c" in kinds and start + 2 < len(swings):
            a_end, b_end = swings[start + 1], swings[start + 2]
            # A runs against the prior trend, B retraces it. The C zone is A's
            # length projected from B -- computable once B is confirmed, which
            # is what keeps this out of "acting at the end of wave A".
            known_c = knowable(b_end)
            if known_c is not None and a_end.price != p0.price:
                # C travels the way A did, so the trade is the *reversal*
                # once C completes: B ending at a high means A fell and C
                # falls, and the entry at C's end is a long. Getting this sign
                # backwards silently produces a setup that never confirms,
                # because the change-of-character test then looks for a break
                # in the wrong direction.
                c_target = fib.projection(p0.price, a_end.price, b_end.price, _WAVE_C_TARGET)
                deep = fib.projection(p0.price, a_end.price, b_end.price, _WAVE_C_INVALIDATION)
                width = abs(c_target - b_end.price) * 0.1
                entry = WaveEntry(
                    kind="correction_c", direction="long" if b_end.type == "H" else "short",
                    zone_low=c_target - width,
                    zone_high=c_target + width,
                    deep_edge=deep,
                    invalidation=deep,
                    target=b_end.price,
                    target_basis="wave C equality with wave A; target the B pivot",
                    origin=p0.price, extreme=a_end.price,
                    origin_date=p0.date, extreme_date=a_end.date,
                    knowable_at=known_c,
                    detail={
                        "b_pivot": b_end.price,
                        "note": "fires at C only -- acting at the end of wave A is the common failure",
                    },
                )
                _walk(df, entry, confirm_lookback=confirm_lookback)
                out.append(entry)

    out.sort(key=lambda e: e.knowable_at)
    return out


def live_entries(entries: list[WaveEntry]) -> list[WaveEntry]:
    """Those still in play -- pending or reached, never invalidated."""
    return [e for e in entries if e.status in ("pending", "reached", "confirmed")]
