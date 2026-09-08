"""A pruned, ranked map of the horizontal levels that actually matter.

Per BigBeluga's "Market Concepts" Lesson 14: most S/R maps are useless
because they mark every swing point. The lesson's map is instead a *small*
set of zones -- "2-4 clear, obvious levels" from Daily, "2-3 intermediate
levels" from 4H, then only what is relevant on the trading timeframe, about
eight lines in total. A level earns its place by having been tested more
than once ("a single touch is a coincidence"), and is ranked on four
observable traits: test count, age, reaction quality and volume.

Two things follow from that framing and shape this whole module:

**Qualification is a gate, strength is a score.** "A single touch is a
coincidence" is not a low score -- it is not a level at all. So `min_tests`
rejects outright, and only survivors get scored.

**Levels are zones, not lines.** The lesson names "treating levels as
razor-thin lines" as one of four common errors, so every level carries
`low`/`high` bounds an ATR fraction either side of its anchor, and a touch
is tested against the zone rather than the price.

Distinct from the four detectors it sits closest to:

- `trendlines.find_swing_trendlines` ("Swing Trendlines (Support/Resistance)")
  fits *sloped* lines through a run of swings. That module owns the words
  support/resistance for diagonals; everything here is horizontal, and every
  level is a price rather than a slope.
- `liquidity.find_liquidity_levels` (Lesson 12) is the near-complement: a
  swing extreme is interesting there precisely because it has *never* been
  traded through, whereas a level is only interesting here once it *has*
  been tested at least twice.
- `smc_luxalgo.find_equal_highs_lows` marks a pair of near-equal pivots with
  no test history, no forward scan and no strength.
- `pd_array.find_breaker_blocks` (Lesson 5) models the same flip idea, but
  for an order-block zone anchored to one candle. Here a flip is a property
  of a multiply-tested horizontal price and has no candle anchor.

See `docs/bigbeluga_market_concepts_lessons.md`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from statistics import median

import pandas as pd

from .fibonacci import band_fit
from .indicators import atr as compute_atr
from .indicators import median_atr
from .structure import SwingPoint, find_swings

# Full credit at this many tests, tapering to zero at `min_tests`. Four is
# the point the lesson stops adding adjectives -- "respected multiple times"
# is satisfied well before it, and nothing in the lesson says a much-tested
# level is *weaker*, so there is no upper penalty.
_TESTS_FULL_CREDIT = 4.0

# A level whose origin sits in the older half of the window gets full marks
# for age. Deliberately a fraction of the frame's own window rather than an
# absolute "weeks": on a 4H frame the whole window is a few months, so an
# absolute threshold would hand every level on it the same score.
_AGE_MATURE = 0.5

# ATRs price must travel away from the zone for the reaction to read as
# decisive. Matches `structure_ext.classify_swing_strength`'s own
# `reversal_atr_mult` default, which is the same idea measured at a pivot.
_DECISIVE_REACTION_ATR = 1.0

# Per-bar volume on the bounce, relative to the frame's median bar, for full
# marks. 0.5x scores zero.
_HEAVY_VOLUME = 1.5
_VOLUME_TOLERANCE = _HEAVY_VOLUME - 0.5

# Score given to a component that cannot be measured at all -- currently
# only volume, on feeds that report none (indices, some FX). Scoring a
# *missing* metric as a *failing* one would cost every level on those
# symbols a quarter of its score, which would be an artefact of the feed
# rather than anything about the level.
_NEUTRAL = 0.5

_DEFAULT_QUOTAS = {"1d": 4, "4h": 3, "chart": 2}


@dataclass(kw_only=True)
class SRTest:
    """One visit to a zone -- a run of bars that touched it, and what price
    did next."""

    start_date: object
    end_date: object
    bars: int                # bars in the visit; 1 is a clean single-bar rejection
    kind: str                # "test" (respected it) | "break" (closed through)
    side: str                # "above" | "below" -- which side price approached from
    reaction_atr: float      # ATRs travelled away from the zone afterwards
    decisive: bool           # this visit's extreme was a "strong" swing
    volume_ratio: float      # per-bar visit volume / the frame's median (NaN if unusable)


@dataclass(kw_only=True)
class SRLevel:
    """One horizontal zone, with its whole test history and its rank."""

    price: float             # the anchor -- the MEAN of the swings that formed it
    low: float               # zone bottom
    high: float              # zone top
    timeframe: str           # the label of the frame it was found on
    role: str                # "support" | "resistance", as of the frame's last close
    flipped: bool
    flip_date: object | None
    swing_count: int         # swings clustered into it; >1 is prior-swing confluence
    round_number: bool
    first_date: object
    last_test_date: object
    tests: list[SRTest] = field(default_factory=list)
    score: float = 0.0
    components: dict[str, float] = field(default_factory=dict)
    absorbed: int = 0        # lower-timeframe levels this one swallowed in the merge

    @property
    def test_count(self) -> int:
        return sum(1 for t in self.tests if t.kind == "test")


def _cluster_swings(swings: list[SwingPoint], tolerance: float) -> list[list[SwingPoint]]:
    """Group swings of *either* type into price clusters no wider than
    `tolerance`.

    Anchor-based, exactly as `liquidity._cluster_by_price`: each candidate is
    measured against the cluster's first member, never against the last one
    added. Chaining off the last member lets a run of swings each just inside
    the tolerance merge into one cluster spanning many times it, which on a
    trending symbol collapses the whole chart into a single absurd level.

    Unlike liquidity, highs and lows cluster *together*. A price that was a
    swing high and later a swing low is not two levels -- it is one level
    that flipped, which is the strongest thing the lesson describes.
    """
    clusters: list[list[SwingPoint]] = []
    for swing in sorted(swings, key=lambda s: s.price):
        if clusters and swing.price - clusters[-1][0].price <= tolerance:
            clusters[-1].append(swing)
        else:
            clusters.append([swing])
    return clusters


def _is_round_number(price: float) -> bool:
    """Does `price` sit on a round number at its own order of magnitude?

    The step scales with the price, so $2.50 and $250 are both judged
    against something a trader would actually call round. Carried as a flag
    and shown in the label, never scored -- see the gap-analysis doc.
    """
    if price <= 0:
        return False
    step = 10 ** (math.floor(math.log10(price)) - 1)
    return abs(price / step - round(price / step)) < 0.02


def _visits(
    df: pd.DataFrame,
    low: float,
    high: float,
    price: float,
    *,
    start_pos: int,
    min_bars_away: int,
    break_atr_price: float,
    break_confirm_bars: int,
    reaction_lookahead: int,
    scale: float,
    strong_dates: set,
    volume_baseline: float,
) -> list[SRTest]:
    """Every visit to the zone from `start_pos` onward, in date order.

    A bar touches when its range intersects the zone -- the wick counts, the
    same reasoning as `liquidity._find_sweep`, since the decisive rejection
    the lesson describes *is* a wick. Contiguous touching bars are one visit,
    and a gap of fewer than `min_bars_away` clear bars does not end it: five
    bars chopping inside a zone are one test, not five, and a one-bar poke
    out and straight back is still the same visit.
    """
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    closes = df["close"].to_numpy()
    volumes = df["volume"].to_numpy() if "volume" in df.columns else None

    touching = [i for i in range(start_pos, len(df)) if lows[i] <= high and highs[i] >= low]
    if not touching:
        return []

    # Group touch positions into visits, allowing a short gap inside one.
    groups: list[list[int]] = [[touching[0]]]
    for pos in touching[1:]:
        if pos - groups[-1][-1] <= min_bars_away:
            groups[-1].append(pos)
        else:
            groups.append([pos])

    # Breaks are found over the whole series, not only inside visits. Price
    # can close decisively through a level on bars whose range never
    # intersects the zone (a gap, or a single fast leg straight past it), and
    # such a break is exactly the one that flips a level's role -- looking
    # only at touching bars would miss it entirely.
    # A break is a *crossing*, not merely being on the far side: price that
    # has sat above a level for fifty bars has not broken it fifty times. So
    # walk the confirmed sides in order and record a break only where the
    # side actually changes.
    upper, lower = high + break_atr_price, low - break_atr_price
    crossings: list[tuple[int, str]] = []
    settled: str | None = None
    run_side: str | None = None
    run = 0
    for i in range(start_pos, len(df)):
        side_now = "above" if closes[i] > upper else "below" if closes[i] < lower else None
        if side_now is not None and side_now == run_side:
            run += 1
        else:
            run_side, run = side_now, 1 if side_now else 0
        if side_now is not None and run == break_confirm_bars:
            if settled is not None and settled != side_now:
                crossings.append((i - break_confirm_bars + 1, side_now))
            settled = side_now

    tests: list[SRTest] = []
    for group in groups:
        first, last = group[0], group[-1]

        # Which side price came from. The bar before the visit is the honest
        # answer; falling back to the visit's own first close covers a visit
        # that starts on the frame's very first bar.
        prior_close = closes[first - 1] if first > 0 else closes[first]
        side = "above" if prior_close > price else "below"

        # A break needs consecutive closes clear of the far edge. One close
        # just past a cushioned zone edge is noise; a wick through with the
        # close back inside is Lesson 11's swing failure -- the most decisive
        # reaction there is -- and must stay a test.
        # Approaching from above, a break is a close *below* the zone; from
        # below, a close above it. The far edge is always the one on the
        # opposite side to where price came from.
        far_edge = low - break_atr_price if side == "above" else high + break_atr_price
        run = 0
        kind = "test"
        for i in range(first, min(last + 1 + reaction_lookahead, len(df))):
            through = closes[i] < far_edge if side == "above" else closes[i] > far_edge
            run = run + 1 if through else 0
            if run >= break_confirm_bars:
                kind = "break"
                break

        # How far price travelled away from the zone afterwards, in ATRs.
        window_end = min(last + 1 + reaction_lookahead, len(df))
        if kind == "test" and window_end > last + 1:
            if side == "above":
                extreme = highs[last + 1:window_end].max()
                travel = extreme - high
            else:
                extreme = lows[last + 1:window_end].min()
                travel = low - extreme
            reaction_atr = float(max(travel, 0.0) / scale) if scale > 0 else 0.0
        else:
            reaction_atr = 0.0

        if volumes is not None and volume_baseline > 0:
            per_bar = float(volumes[first:last + 1].sum()) / len(group)
            ratio = per_bar / volume_baseline
        else:
            ratio = float("nan")

        dates = df.index[first:last + 1]
        tests.append(SRTest(
            start_date=dates[0],
            end_date=dates[-1],
            bars=len(group),
            kind=kind,
            side=side,
            reaction_atr=reaction_atr,
            decisive=any(d in strong_dates for d in dates),
            volume_ratio=ratio,
        ))

    # Fold in any crossing that no visit already accounts for.
    for pos, landed in crossings:
        when = df.index[pos]
        if any(t.start_date <= when <= t.end_date for t in tests):
            continue
        tests.append(SRTest(
            start_date=when,
            end_date=when,
            bars=0,                       # no bar of it touched the zone
            kind="break",
            # The side it came *from*, matching a visit's own convention.
            side="below" if landed == "above" else "above",
            reaction_atr=0.0,
            decisive=False,
            volume_ratio=float("nan"),
        ))

    tests.sort(key=lambda t: t.start_date)
    return tests


def _score(level: SRLevel, df: pd.DataFrame, *, min_tests: int) -> None:
    """Fill `level.score` and `level.components` in place.

    The four components are averaged, not multiplied -- the lesson says
    "when two or three of these traits stack, you're looking at a level
    worth marking", so they are additive evidence rather than a conjunction,
    and one weak trait should weaken a level rather than annihilate it. They
    are also unweighted: the lesson ranks none of them against the others,
    so any weights would be invented. `components` is kept on the level so
    weights can be fitted later against real data instead of guessed now.
    """
    tests = [t for t in level.tests if t.kind == "test"]

    count = band_fit(
        float(level.test_count), _TESTS_FULL_CREDIT, math.inf,
        tolerance=max(_TESTS_FULL_CREDIT - min_tests, 1e-9),
    )

    first_bar, last_bar = df.index[0], df.index[-1]
    span = (last_bar - first_bar).total_seconds() or 1.0
    age_frac = (last_bar - level.first_date).total_seconds() / span
    age = band_fit(age_frac, _AGE_MATURE, 1.0, tolerance=_AGE_MATURE)

    if tests:
        reaction = sum(
            max(
                band_fit(t.reaction_atr, _DECISIVE_REACTION_ATR, math.inf,
                         tolerance=_DECISIVE_REACTION_ATR),
                1.0 if t.decisive else 0.0,
            )
            for t in tests
        ) / len(tests)
    else:
        reaction = 0.0

    # Median across visits, not mean: one blow-off bar must not carry a level.
    ratios = [t.volume_ratio for t in tests if t.volume_ratio == t.volume_ratio]
    if ratios:
        volume = band_fit(median(ratios), _HEAVY_VOLUME, math.inf, tolerance=_VOLUME_TOLERANCE)
    else:
        volume = _NEUTRAL

    level.components = {"tests": count, "age": age, "reaction": reaction, "volume": volume}
    level.score = sum(level.components.values()) / len(level.components)


def find_sr_levels(
    df: pd.DataFrame,
    swings: list[SwingPoint] | None = None,
    *,
    timeframe: str = "chart",
    cluster_atr: float = 0.35,
    zone_atr: float = 0.25,
    min_tests: int = 2,
    break_atr: float = 0.5,
    break_confirm_bars: int = 2,
    min_bars_away: int = 3,
    reaction_lookahead: int = 5,
) -> list[SRLevel]:
    """Qualified S/R zones on one frame, best score first.

    Args:
        df: lowercase-column OHLCV, indexed by timestamp.
        swings: `structure.find_swings` output. `None` means "find them
            yourself", which is what lets `build_sr_map` stay a plain loop
            over frames; pass them when the caller already has them, the
            same option `find_liquidity_levels` offers.
        timeframe: opaque label recorded on each level. This module never
            learns the ktype vocabulary -- `dashboard_api.chart_service`
            owns that.
        cluster_atr: how close two swings must be to form one level.
        zone_atr: half-height of the zone either side of the members.
        min_tests: the gate. 2 means "reacted here more than once", since
            the forming swing is itself visit #1.

    Returns:
        Levels sorted by score descending, then most-recently-tested first.
    """
    if df is None or df.empty or len(df) < 3:
        return []

    if swings is None:
        swings = find_swings(df, lookback=3)
    if not swings:
        return []

    scale = median_atr(df)
    tolerance = scale * cluster_atr
    half = scale * zone_atr
    break_atr_price = scale * break_atr

    # Computed once per frame and shared across every level: the lesson's
    # "decisive reaction" trait is what `classify_swing_strength` already
    # measures (long rejecting wick, then a fast move away).
    strong_dates: set = set()
    try:
        from market_lab.scanning.structure_ext import classify_swing_strength

        strong_dates = {
            r.swing.date for r in classify_swing_strength(df, swings, compute_atr(df))
            if r.label == "strong"
        }
    except Exception:  # a strength failure must not cost the whole map
        strong_dates = set()

    volume_baseline = 0.0
    if "volume" in df.columns:
        med = df["volume"].median()
        if med == med and med > 0:
            volume_baseline = float(med)

    positions = {date: i for i, date in enumerate(df.index)}
    last_close = float(df["close"].iloc[-1])

    levels: list[SRLevel] = []
    for members in _cluster_swings(swings, tolerance):
        prices = [m.price for m in members]
        # The mean, not the extreme. `find_liquidity_levels` uses the extreme
        # because stops rest beyond the furthest swing; the question here is
        # "where did price actually react", and the centre of the reactions
        # is the honest single number for that.
        price = sum(prices) / len(prices)
        low, high = min(prices) - half, max(prices) + half

        # Scanned from the FIRST member, not the last -- the opposite of
        # `liquidity._find_sweep`, deliberately. The later member swings
        # *are* re-tests of this level, and they are exactly the "price
        # reacted here more than once" evidence this detector exists to find;
        # starting at the last member would throw it away.
        first_date = min(m.date for m in members)
        start_pos = positions.get(first_date, 0)

        tests = _visits(
            df, low, high, price,
            start_pos=start_pos,
            min_bars_away=min_bars_away,
            break_atr_price=break_atr_price,
            break_confirm_bars=break_confirm_bars,
            reaction_lookahead=reaction_lookahead,
            scale=scale,
            strong_dates=strong_dates,
            volume_baseline=volume_baseline,
        )
        if not tests:
            continue

        # Obsolete: broken and never revisited. The lesson's "remove
        # outdated levels". A flipped level is by construction broken *then*
        # revisited, so its last visit is a test and it survives this.
        if tests[-1].kind == "break":
            continue

        respected = [t for t in tests if t.kind == "test"]
        if len(respected) < min_tests:
            continue

        flip_date = None
        for i, t in enumerate(tests):
            if t.kind != "break":
                continue
            later = next((n for n in tests[i + 1:] if n.kind == "test" and n.side != t.side), None)
            if later is not None:
                flip_date = t.end_date
                break

        level = SRLevel(
            price=price,
            low=low,
            high=high,
            timeframe=timeframe,
            role="support" if last_close > price else "resistance",
            flipped=flip_date is not None,
            flip_date=flip_date,
            swing_count=len(members),
            round_number=_is_round_number(price),
            first_date=first_date,
            last_test_date=respected[-1].end_date,
            tests=tests,
        )
        _score(level, df, min_tests=min_tests)
        levels.append(level)

    levels.sort(key=lambda lv: (lv.score, lv.last_test_date), reverse=True)
    return levels


def _overlaps(a: SRLevel, b: SRLevel, tolerance: float) -> bool:
    return (a.low <= b.high and b.low <= a.high) or abs(a.price - b.price) <= tolerance


def build_sr_map(
    frames: dict[str, pd.DataFrame],
    *,
    quotas: dict[str, int] | None = None,
    max_levels: int = 8,
    merge_atr: float = 1.0,
    relevance_atr: float = 4.0,
    visible_pad_frac: float = 0.25,
    **level_kwargs,
) -> list[SRLevel]:
    """About `max_levels` levels, merged hierarchically across `frames`.

    `frames` must be ordered **coarsest first** (dicts preserve insertion
    order). The keys are opaque labels used for the per-timeframe quotas and
    recorded on each level.

    The quotas are the lesson's own build process: 2-4 levels from Daily,
    2-3 from 4H, and only what is relevant on the trading timeframe. When a
    lower-timeframe level overlaps one already accepted from a higher one,
    the higher timeframe wins and merely records that it absorbed one -- the
    lower level's own test list is discarded rather than merged, because a
    list mixing 4H and Daily bar counts would make `test_count` and `age`
    meaningless. `absorbed >= 1` is itself the lesson's higher-timeframe
    visibility and confluence traits, which is why nothing else is kept.
    """
    if not frames:
        return []

    quotas = dict(_DEFAULT_QUOTAS if quotas is None else quotas)
    labels = list(frames)
    finest = labels[-1]

    # Every tier is bounded by what the *finest* frame can actually show,
    # padded a little. A higher-timeframe level is worth projecting down only
    # if price could plausibly reach it: one sitting a third of the chart's
    # own range away is not a decision point for this chart, and drawing it
    # drags the y-axis out and squashes the candles into a sliver -- visibly
    # the cluttered-chart failure the lesson argues against.
    chart_frame = frames[finest]
    if chart_frame is not None and not chart_frame.empty:
        seen_low = float(chart_frame["low"].min())
        seen_high = float(chart_frame["high"].max())
        pad = (seen_high - seen_low) * visible_pad_frac
        visible = (seen_low - pad, seen_high + pad)
    else:
        visible = None

    accepted: list[SRLevel] = []
    leftovers: list[SRLevel] = []

    for label in labels:
        frame = frames[label]
        if frame is None or frame.empty:
            continue

        scale = median_atr(frame)
        tolerance = scale * merge_atr
        candidates = find_sr_levels(frame, timeframe=label, **level_kwargs)

        if label == finest and len(labels) > 1:
            # "Only the levels directly relevant to your current setup" --
            # approximated as "near the price", since a chart overlay has no
            # idea what the reader is trading. Named as an approximation in
            # the gap-analysis doc, not as a match.
            last_close = float(frame["close"].iloc[-1])
            candidates = [
                c for c in candidates if abs(c.price - last_close) <= relevance_atr * scale
            ]

        if visible is not None:
            candidates = [c for c in candidates if visible[0] <= c.price <= visible[1]]

        room = quotas.get(label, 0)
        for candidate in candidates:
            owner = next((a for a in accepted if _overlaps(a, candidate, tolerance)), None)
            if owner is not None:
                owner.absorbed += 1
                continue
            if room <= 0:
                leftovers.append(candidate)
                continue
            accepted.append(candidate)
            room -= 1

    # A tier can be missing entirely (a daily chart has only one) or come up
    # short. Backfill from everything left over so the map still fills its
    # budget rather than returning half of it.
    if len(accepted) < max_levels:
        for candidate in sorted(leftovers, key=lambda lv: lv.score, reverse=True):
            if len(accepted) >= max_levels:
                break
            if any(_overlaps(a, candidate, 0.0) for a in accepted):
                continue
            accepted.append(candidate)

    if len(accepted) > max_levels:
        # The finest frame's last close, not the coarsest': "now" is where
        # the chart being drawn ends, and the tiers can end on different bars.
        last_close = float(frames[finest]["close"].iloc[-1])
        ranked = sorted(accepted, key=lambda lv: lv.score, reverse=True)
        # Never return an all-resistance or all-support map: whichever side
        # is unrepresented is the side a reader most needs a level on.
        keep: list[SRLevel] = []
        for above in (True, False):
            best = next((lv for lv in ranked if (lv.price > last_close) is above), None)
            if best is not None:
                keep.append(best)
        for lv in ranked:
            if len(keep) >= max_levels:
                break
            # Identity, not equality: two levels with identical field values
            # are still two levels, and `SRLevel.__eq__` would fold them.
            if not any(lv is kept for kept in keep):
                keep.append(lv)
        accepted = keep

    accepted.sort(key=lambda lv: lv.price)
    return accepted


# Tier labels and their pandas resample rules, coarsest first. Matches the
# labels `dashboard_api.chart_service` uses for its *fetched* tiers so a
# level means the same thing whichever route built it.
_RESAMPLE_TIERS = (("1d", "1D"), ("4h", "4h"))


def frames_from_single(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Build the Daily/4H tiers by resampling one frame upward.

    The chart overlay fetches its higher timeframes, but a *setup* detector
    is handed one frame and cannot fetch -- `probabilities.measure` calls it
    as `detect(df, atr)` and the sweep fetches bars once per (ticker,
    horizon). Resampling is what lets the same hierarchy be built anyway: a
    55-day 15-min frame yields ~120 4H bars and ~40 daily bars, which is
    enough for the Daily and 4H rungs the lesson asks for.

    Only tiers strictly coarser than `df`'s own bar spacing are built -- a
    daily frame cannot produce 4H bars, so a swing-horizon setup gets the
    Daily rung alone, which is the lesson's own step 1 anyway.

    Deliberately plain pandas rather than `data.yfinance_source.resample_ohlcv`:
    nothing in `core/` imports from `data/`, and this is the same three-line
    aggregation.
    """
    if df is None or df.empty or len(df) < 3:
        return {}

    try:
        spacing = pd.Series(df.index).diff().median()
    except (TypeError, ValueError):
        return {"chart": df}
    if spacing is None or spacing != spacing:
        return {"chart": df}

    frames: dict[str, pd.DataFrame] = {}
    for label, rule in _RESAMPLE_TIERS:
        step = pd.Timedelta(rule)
        if step <= spacing:
            continue  # not coarser than the frame itself
        agg = df.resample(rule).agg(
            {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
        ).dropna(subset=["open"])
        if len(agg) >= 20:  # too few bars to find a tested level on
            frames[label] = agg

    frames["chart"] = df
    return frames


def next_obstacle(levels: list[SRLevel], price: float, *, direction: str) -> SRLevel | None:
    """The nearest qualified level standing between `price` and open space.

    **Nearest by price, not best by score.** `find_sr_levels` ranks by
    historical quality, which answers "which levels are worth drawing"; this
    answers "which one does price hit first", and they are rarely the same
    level. A weak zone three cents away obstructs a move that a strong one
    twenty percent away does not.

    `direction` is the trade's, so a long looks up at resistance and a short
    looks down at support. A level whose zone already contains `price` is not
    an obstacle -- price is inside it, not approaching it.
    """
    if direction == "long":
        ahead = [lv for lv in levels if lv.low > price]
        return min(ahead, key=lambda lv: lv.low - price, default=None)
    ahead = [lv for lv in levels if lv.high < price]
    return max(ahead, key=lambda lv: lv.high, default=None)


def clear_run(
    levels: list[SRLevel],
    pools: list,
    price: float,
    *,
    direction: str,
    atr: float,
) -> tuple[SRLevel | None, list, float]:
    """`(next obstacle, untouched pools beyond it, the gap between, in ATR)`.

    The "one level left, then open space" reading: what price has to get
    through, and how much empty room sits behind it before the next thing
    that matters. `pools` are `liquidity.LiquidityLevel`s -- only unswept ones
    count, since a pool already taken is not a destination.

    Measured in **ATR, not percent**. A four-percent run is a long way on an
    index and noise on a small cap; ATR is what makes "open space" mean the
    same thing on a $2 ASX name and a $300 US one. Returns `0.0` for the gap
    when there is nothing beyond the obstacle to run to.
    """
    obstacle = next_obstacle(levels, price, direction=direction)
    edge = price if obstacle is None else (obstacle.high if direction == "long" else obstacle.low)

    resting = [p for p in pools if not p.swept]
    if direction == "long":
        beyond = sorted((p for p in resting if p.price > edge), key=lambda p: p.price)
    else:
        beyond = sorted((p for p in resting if p.price < edge), key=lambda p: -p.price)

    if not beyond or atr <= 0:
        return obstacle, beyond, 0.0
    return obstacle, beyond, abs(beyond[0].price - edge) / atr
