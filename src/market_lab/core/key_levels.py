"""Where several independent things agree on one price.

BigBeluga's "Market Concepts" Lesson 16: *"When multiple reference levels stack
near each other (weekly and monthly aligning), the combined level becomes
extremely strong"*, and *"a PDH that aligns with an order block or FVG is much
stronger than the PDH alone"*. The lesson's own summary of what to do with
that is the constraint on this module: *"Two or three well-chosen reference
levels beat a dozen scattered lines every time."*

Everything here already existed as a level somewhere in `core/`. What did not
exist is a way to ask **how many unrelated kinds of evidence land on the same
price** -- so this module is adapters plus one aggregator, and adds no new
level type of its own.

**Independence is counted in families, not members.** Three FVGs at one price
is one observation with a stutter, not three: `find_fair_value_gaps` alone
yields 157-230 gaps on a 506-bar frame (measured in `sfp_liquidity`), so
counting members would let the chattiest detector decide the score. Every
example the lesson gives is cross-family -- a PDH near a PWH, a PDH aligning
with an order block -- so families are what it is actually describing.

**Time-anchored levels decay; structural ones do not.** Lesson 16 says the
cleanest reaction is the first and that "a week later, it's much less
relevant". Lesson 14 says the opposite about S/R: more tests and more age make
a level *stronger*. Both are right about their own object. A PDH is defined by
the calendar -- it needed no tests to exist, gains nothing from having existed
longer, and its whole claim is "this is the number everyone has on screen
today", which expires. An `SRLevel` is defined by its test history: its age is
the span over which it accumulated evidence, and its tests are what qualified
it. Age is a proxy for *attention* in the first case and for *sample size* in
the second, so it decays in one and accrues in the other. `sr_map._score` is
therefore not touched, and `SRLevel`s pass through here undecayed.

**Why not `pd_array.find_zone_confluence`.** It pairs exactly two lists when
this needs N; it keys on `.bottom`/`.top` and rejects zero-width bands, so a
PDH could never participate; and it dates its result at the *earlier* input,
which is the wrong bar for anything a backtest reads. `core/sfp_liquidity.py`
and `strategies/setups/swing/unicorn.py` both re-implemented overlap for those
reasons already; this follows them.

See `docs/key_levels.md` and `docs/bigbeluga_market_concepts_lessons.md`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .fibonacci import band_fit
from .periods import PERIOD_LABELS, coarser_periods, completed_periods

# How far a level's own band is widened before overlap is tested, in ATR.
# Deliberately tighter than `sr_map`'s merge_atr=1.0: that merges what it
# believes is the *same* level seen on two tiers, whereas the claim here is
# that two *different* kinds of thing landed on one price. A loose tolerance
# makes that claim vacuous.
_MERGE_ATR = 0.25

# Full credit for independence at this many distinct families.
_FULL_INDEPENDENCE = 3

# **Two families agreeing is not confluence, and the census is why.** Asking
# whether a confluent price exists *anywhere* on a chart is meaningless -- a
# two-year daily frame carries ~50 levels and the answer was 100% of tickers
# at every tolerance tried. Measured properly, as the share of the price range
# a cluster covers, over 62 watchlist tickers with the pruned lesson-14 S/R
# map as input and merge_atr=0.25:
#
#     >=2 families   44% of the range   -- half the chart; carries nothing
#     >=3 families   19% of the range   -- a real minority tier, ~4 per chart
#     >=4 families    0% of the range   -- median zero clusters; too rare
#
# So 3 is the floor, and it lands near `sfp_liquidity`'s own 10.6% "real
# minority tier" precedent. Anything reporting a 2-family cluster must call it
# common. See docs/key_levels.md.
_MIN_INDEPENDENCE = 3

# Half-life of a reference level's relevance, in units of its OWN period. The
# only formulation where one constant means the same thing for D, W and M: at
# 5 sessions a PDH is at ~50% after a week and ~25% after two, while a PMH at
# one week has barely moved -- which is the lesson's own ordering ("prior
# week/month carry even more weight ... a week later, it's much less relevant").
_HALF_LIFE_PERIODS = {"D": 5.0, "W": 4.0, "M": 3.0}
_HALF_LIFE_BARS = 20.0  # for window-anchored levels, which have no calendar

# Each test after the first multiplies relevance by this. "The cleanest
# reactions happen on the first test": 1.0, 0.6, 0.36 puts a thrice-tested
# reference level effectively off the map.
_RETEST_PENALTY = 0.6

# Families, and which of them decay. A family is "a kind of evidence" -- two
# levels from the same family are not independent confirmation of each other.
FAMILIES = ("period", "structure", "zone", "profile", "range")
_DECAYING = {"period", "profile", "range"}


@dataclass(kw_only=True)
class KeyLevel:
    """One level from one detector, in the shape the aggregator can read."""

    price: float
    low: float  # == price for a single-price level; widened at overlap time
    high: float
    source: str  # "pdh" | "pwh" | "sr" | "order_block" | "hvn" | "poc" | ...
    family: str  # one of FAMILIES
    # The bar this became knowable. Not the bar it refers to -- a prior week's
    # high is not knowable until the week has closed. Every adapter below sets
    # this differently and the docstrings say why.
    known_from: object
    period: str | None = None  # "D" | "W" | "M" for calendar levels
    side: str | None = None  # "high" | "low"
    live: bool = True
    tests: int = 0
    last_test: object | None = None
    detail: dict = field(default_factory=dict)


@dataclass(kw_only=True)
class LevelCluster:
    """A price several independent families of evidence agree on."""

    price: float
    low: float
    high: float
    members: list[KeyLevel]
    sources: tuple[str, ...]
    families: tuple[str, ...]
    independence: int  # len(families) -- the number the lesson is about
    known_from: object  # the LATEST member's, so the whole cluster is knowable
    coarsest_period: str | None
    strength: float
    components: dict[str, float]
    side: str | None


def _bars_between(index, start, end) -> int:
    try:
        return max(0, index.get_loc(end) - index.get_loc(start))
    except (KeyError, TypeError):
        return 0


def relevance(level: KeyLevel, *, as_of, index=None) -> float:
    """How much attention this level still commands, 0..1.

    Structural levels return 1.0 unchanged: their age and test count are what
    qualified them, and penalising either would contradict `sr_map`'s own gate.
    Everything else decays with age and with each test after the first.
    """
    if level.family not in _DECAYING:
        return 1.0

    if level.period:
        elapsed_days = (pd.Timestamp(as_of) - pd.Timestamp(level.known_from)).days
        half_life_days = _HALF_LIFE_PERIODS[level.period] * {"D": 1, "W": 7, "M": 30}[level.period]
        age = elapsed_days / half_life_days if half_life_days else 0.0
    elif index is not None:
        age = _bars_between(index, level.known_from, as_of) / _HALF_LIFE_BARS
    else:
        age = 0.0

    return float(0.5**age * (_RETEST_PENALTY**max(0, level.tests)))


# ---------------------------------------------------------------- adapters
#
# One-way adapters rather than a Protocol the seven existing dataclasses
# implement. A Protocol would mean editing `smc_luxalgo`, `structure`,
# `sr_map`, `liquidity`, `pd_array` and `volume_profile` to serve one consumer
# -- and it would scatter the `known_from` decisions, which are the subtlest
# part of this module, across six files where they cannot be compared.


def from_prior_period(df: pd.DataFrame, *, periods: tuple[str, ...] | None = None,
                      max_per_period: int = 2) -> list[KeyLevel]:
    """PDH/PDL, PWH/PWL, PMH/PML for every completed period worth computing.

    `known_from` is the first bar strictly *after* the period closed. A chart
    may draw the level from the period's last bar; nothing a backtest reads
    may, because the high is not final until the period is.
    """
    if df.empty:
        return []

    wanted = coarser_periods(df) if periods is None else periods
    index = list(df.index)
    position = {stamp: i for i, stamp in enumerate(index)}

    out: list[KeyLevel] = []
    for period in wanted:
        high_label, low_label = PERIOD_LABELS[period]
        for _key, window in completed_periods(df, period)[-max_per_period:]:
            end_i = position.get(window.index[-1])
            if end_i is None or end_i + 1 >= len(index):
                continue
            known_from = index[end_i + 1]
            after = df.iloc[end_i + 1 :]
            for price, label, side in (
                (float(window["high"].max()), high_label, "high"),
                (float(window["low"].min()), low_label, "low"),
            ):
                touched = [
                    stamp
                    for stamp, low, high in zip(after.index, after["low"], after["high"])
                    if float(low) <= price <= float(high)
                ]
                out.append(
                    KeyLevel(
                        price=price, low=price, high=price,
                        source=label.lower(), family="period", known_from=known_from,
                        period=period, side=side, tests=len(touched),
                        last_test=touched[-1] if touched else None,
                        detail={"period_start": window.index[0], "period_end": window.index[-1]},
                    )
                )
    return out


def from_period_pocs(records: list) -> list[KeyLevel]:
    """`volume_nodes.PocRecord`s as levels. A POC is a bin, so it has a band."""
    return [
        KeyLevel(
            price=r.price, low=r.low, high=r.high,
            source="poc", family="profile", known_from=r.known_from,
            period=r.period, tests=r.touches, last_test=r.first_revisit,
            detail={"volume_frac": r.volume_frac, "revisited": r.revisited},
        )
        for r in records
    ]


def from_volume_nodes(nodes: list, *, known_from) -> list[KeyLevel]:
    """HVNs as levels. LVNs are deliberately excluded -- an LVN is a place
    price does *not* stop, so counting one as agreement at a price would
    invert its meaning.
    """
    return [
        KeyLevel(
            price=n.price, low=n.low, high=n.high,
            source="hvn", family="profile", known_from=known_from,
            detail={"volume_frac": n.volume_frac, "is_poc": n.is_poc},
        )
        for n in nodes
        if n.kind == "hvn"
    ]


def from_profile(profile, *, known_from) -> list[KeyLevel]:
    """The value-area edges. VAH/VAL "act as support/resistance on tests from
    outside", which is a level; the POC arrives through `from_period_pocs`.
    """
    if profile is None:
        return []
    return [
        KeyLevel(price=profile.vah, low=profile.vah, high=profile.vah, source="vah",
                 family="profile", known_from=known_from, side="high"),
        KeyLevel(price=profile.val, low=profile.val, high=profile.val, source="val",
                 family="profile", known_from=known_from, side="low"),
    ]


def from_sr_levels(levels: list) -> list[KeyLevel]:
    """`sr_map.SRLevel`s, undecayed.

    `known_from` is the second respecting visit: `min_tests=2` is the gate, so
    before that it is not a level at all. The level's `score` is carried in
    `detail` for labelling and never read by the scorer here -- it is computed
    over the whole frame including visits after any bar being judged, which is
    right for drawing and lookahead for anything else.
    """
    out: list[KeyLevel] = []
    for lv in levels:
        visits = [t for t in lv.tests if t.kind == "test"]
        if len(visits) < 2:
            continue
        out.append(
            KeyLevel(
                price=lv.price, low=lv.low, high=lv.high,
                source="sr", family="structure", known_from=visits[1].end_date,
                side="high" if lv.role == "resistance" else "low",
                tests=len(visits), last_test=lv.last_test_date,
                detail={"score": lv.score, "timeframe": lv.timeframe, "flipped": lv.flipped},
            )
        )
    return out


def from_liquidity(levels: list, *, swing_lookback: int = 3, index=None) -> list[KeyLevel]:
    """Resting liquidity pools. Swept ones are dropped -- the pool's whole
    claim is that it has *not* been taken.

    `known_from` is `swing_lookback` bars after the anchoring swing, because
    `find_swings` centres its window and a pivot is not identifiable until
    then. Same lag `rsi_divergence_reversal` carries.
    """
    out: list[KeyLevel] = []
    for lv in levels:
        if lv.swept:
            continue
        known_from = lv.start_date
        if index is not None:
            try:
                i = list(index).index(lv.start_date) + swing_lookback
                if i >= len(index):
                    continue
                known_from = index[i]
            except ValueError:
                pass
        out.append(
            KeyLevel(
                price=lv.price, low=lv.price, high=lv.price,
                source="liquidity", family="structure", known_from=known_from,
                side="high" if lv.side == "buyside" else "low",
                detail={"pool_size": lv.pool_size},
            )
        )
    return out


def from_zones(zones: list, *, as_of) -> list[KeyLevel]:
    """Order blocks, FVGs and breakers that are still live at `as_of`.

    Liveness is `end_date >= as_of`, never `filled` -- `filled` is true if the
    zone was *ever* filled, including after the bar being judged. That is
    `sfp_liquidity._confluent_zone`'s rule and the single most likely place a
    lookahead bug would hide.
    """
    out: list[KeyLevel] = []
    for z in zones:
        known_from = getattr(z, "event_date", None) or getattr(z, "formed_at", None) or z.start_date
        if known_from > as_of:
            continue
        if z.end_date is not None and z.end_date < as_of:
            continue
        out.append(
            KeyLevel(
                price=(z.bottom + z.top) / 2, low=z.bottom, high=z.top,
                source=z.kind, family="zone", known_from=known_from,
                side="low" if z.type == "bullish" else "high",
                detail={"strength": getattr(z, "strength", None)},
            )
        )
    return out


def from_dealing_range(dealing_range, *, known_from) -> list[KeyLevel]:
    """The range midpoint -- the lesson's "pivot, a magnet that price returns
    to before continuing". The premium and discount halves themselves are not
    levels and are already handled by `strategies.setups.filters.pd_zone`.
    """
    if dealing_range is None:
        return []
    return [
        KeyLevel(
            price=dealing_range.equilibrium, low=dealing_range.equilibrium,
            high=dealing_range.equilibrium, source="equilibrium", family="range",
            known_from=known_from,
            detail={"high": dealing_range.high, "low": dealing_range.low},
        )
    ]


# -------------------------------------------------------------- aggregation

_PERIOD_RANK = {"M": 3, "W": 2, "D": 1}
_TIMEFRAME_CREDIT = {"M": 1.0, "W": 0.7, "D": 0.4, None: 0.2}


def build_key_levels(
    levels: list[KeyLevel],
    *,
    atr: float,
    as_of,
    index=None,
    merge_atr: float = _MERGE_ATR,
    min_independence: int = _MIN_INDEPENDENCE,
) -> list[LevelCluster]:
    """Cluster levels that land on the same price, strongest first.

    Every level is a band; a single-price one is a zero-width band. Each is
    widened by `merge_atr * atr` before overlap is tested, which is what lets
    a PDH and an order block cluster at all -- the case
    `find_zone_confluence` rejects outright.

    Clustering is anchor-based: each candidate is measured against the
    cluster's first member, never its last. Chaining off the last member lets
    a run of levels each just inside the tolerance merge into one cluster
    spanning many times it. `sr_map._cluster_swings` settled this already.

    `min_independence` defaults to 3 on measurement, not taste -- see the
    constant's comment. Pass 1 to get every cluster including the singletons,
    which is what the base-rate scripts do.

    Feed this the **pruned** `sr_map.build_sr_map` output rather than raw
    `find_sr_levels`: lesson 14's whole point is that most swing levels do not
    deserve marking, and the unpruned list contributes 18 of ~62 levels for no
    gain in what survives to 3 families.
    """
    if not levels or atr is None or atr <= 0:
        return []

    usable = [lv for lv in levels if lv.known_from is None or lv.known_from <= as_of]
    if not usable:
        return []

    pad = merge_atr * atr
    usable.sort(key=lambda lv: lv.price)

    groups: list[list[KeyLevel]] = []
    for level in usable:
        if groups:
            anchor = groups[-1][0]
            if level.low - pad <= anchor.high + pad and anchor.low - pad <= level.high + pad:
                groups[-1].append(level)
                continue
        groups.append([level])

    clusters: list[LevelCluster] = []
    for members in groups:
        families = tuple(sorted({m.family for m in members}))
        if len(families) < min_independence:
            continue

        weights = [relevance(m, as_of=as_of, index=index) for m in members]
        total = sum(weights)
        price = (
            sum(m.price * w for m, w in zip(members, weights)) / total
            if total > 0
            else sum(m.price for m in members) / len(members)
        )
        periods = [m.period for m in members if m.period]
        coarsest = max(periods, key=lambda p: _PERIOD_RANK[p]) if periods else None
        sides = {m.side for m in members if m.side}

        components = {
            # Distinct families, not member count -- see the module docstring.
            "independence": band_fit(len(families), _FULL_INDEPENDENCE, float("inf"), 2.0),
            "timeframe": _TIMEFRAME_CREDIT[coarsest],
            # A cluster is as fresh as its freshest ingredient.
            "freshness": max(weights) if weights else 0.0,
            # "The cleanest reactions happen on the first test."
            "untested": band_fit(-min(m.tests for m in members), 0.0, float("inf"), 3.0),
        }
        clusters.append(
            LevelCluster(
                price=price,
                low=min(m.low for m in members),
                high=max(m.high for m in members),
                members=members,
                sources=tuple(sorted({m.source for m in members})),
                families=families,
                independence=len(families),
                known_from=max(m.known_from for m in members),
                coarsest_period=coarsest,
                strength=sum(components.values()) / len(components),
                components=components,
                side=sides.pop() if len(sides) == 1 else None,
            )
        )

    clusters.sort(key=lambda c: (c.strength, c.independence), reverse=True)
    return clusters


def top_key_levels(clusters: list[LevelCluster], price: float, *, max_levels: int = 6) -> list[LevelCluster]:
    """The strongest clusters, with at least one either side of `price`.

    Capped because the lesson's own conclusion is a cap: "two or three
    well-chosen reference levels beat a dozen scattered lines every time". The
    guarantee of one on each side follows `build_sr_map` and its reason -- the
    unrepresented side is the one a reader most needs.
    """
    if not clusters:
        return []

    chosen = list(clusters[:max_levels])
    for side in (lambda c: c.price > price, lambda c: c.price < price):
        if not any(side(c) for c in chosen):
            extra = next((c for c in clusters if side(c)), None)
            if extra is not None:
                chosen = chosen[: max_levels - 1] + [extra]
    return sorted(chosen, key=lambda c: c.price)


def nearest_cluster(clusters: list[LevelCluster], price: float, *, direction: str) -> LevelCluster | None:
    """Nearest by price, not strongest -- what price meets first.

    Mirrors `sr_map.next_obstacle`, including that a cluster whose band
    already contains `price` is not ahead of it.
    """
    if direction == "up":
        above = [c for c in clusters if c.low > price]
        return min(above, key=lambda c: c.low - price, default=None)
    below = [c for c in clusters if c.high < price]
    return max(below, key=lambda c: c.high, default=None)
