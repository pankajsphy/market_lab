"""Elliott wave counting, per BigBeluga's "Trading Roadmap | Wave Analysis"
series.

A five-wave impulse runs with the trend (labelled 1-5) and a three-wave
correction against it (A-B-C). This module finds impulses, rejects the ones
Elliott's rules forbid, and scores the survivors on how closely they match
the Fibonacci relationships the series cites.

**Candidates are windows of six *consecutive* swings, never arbitrary
subsets.** `structure.find_swings` already guarantees strict H/L
alternation, and an impulse alternates by construction -- in an uptrend,
origin low, wave 1 high, wave 2 low, wave 3 high, wave 4 low, wave 5 high --
so the swing sequence *is* the candidate space. Letting a count skip pivots
would find a wave in essentially any series, which is the standard and fair
criticism of automated Elliott tools.

**One degree only, with exactly one exception.** Elliott is fractal: every
wave subdivides into smaller waves. Counting nested degrees is where
automation becomes combinatorial and unfalsifiable, so this counts a single
degree over the chart's own swings -- honouring Lesson 01's "never mix
degrees in the same analysis" by never attempting two.

The exception is `_completes_internally`, which looks one degree down inside
wave 5 and nowhere else. Lesson 12 makes internal completeness *the*
confirmation of a truncation -- calling one while wave 5 is still
subdividing is, in the lesson's words, "one of the more expensive mistakes"
-- so a truncation that skipped the sub-count would be exactly the failure
the lesson warns about. It needs bars, which is why `find_wave_counts` takes
an optional `bars` frame, and without them truncation is simply not
available.

Rules are from Lesson 04, ratios from Lesson 06, diagonals from Lesson 10,
truncation from Lesson 12; see `docs/bigbeluga_wave_analysis_lessons.md`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .fibonacci import band_fit, projection_ratio, retracement
from .structure import SwingPoint, find_swings

# Lesson 06's cited zones, as (low, high, tolerance). The tolerance is how
# far outside the zone still earns partial credit, sized so the lesson's own
# "also seen" values land mid-score rather than at zero -- Wave 2 at 0.382
# or 0.786, Wave 4 at 0.5, Wave 3 beyond 2.618.
_W2_BAND = (0.5, 0.618, 0.30)
_W4_BAND = (0.236, 0.382, 0.25)
_W3_BAND = (1.618, 2.618, 0.80)
_W5_BAND = (0.618, 1.0, 0.60)

# How much longer than its rivals a wave must be to be called *the* extended
# one (Lesson 07). Set above 1.618 deliberately: Lesson 06 calls 1.618 "the
# ratio most often associated with a third wave" -- i.e. ordinary -- and
# reserves "2.618 and beyond" for when wave 3 is genuinely the extended one.
# A tighter margin would label every textbook impulse as extended.
_EXTENSION_MARGIN = 1.8

# The sub-count inside wave 5 (Lesson 12). Finer than the chart's own swing
# detection, or it would find nothing one degree down.
_SUBCOUNT_LOOKBACK = 2
# `find_swings` uses a *centered* window, so the first and last bars of a
# span can never be pivots. A clean five-leg advance therefore shows four
# interior swings, not five -- measured, not assumed: synthetic zigzags of
# 2-4 bars per leg return exactly 4 at every lookback that resolves them.
_SUBCOUNT_MIN_SWINGS = 4
# Below this the five legs cannot resolve at all, and "no sub-swings" would
# mean "too short to tell" rather than "not subdivided". Rejecting on a span
# this short is the honest answer: unresolvable, not un-truncated.
_SUBCOUNT_MIN_BARS = 12

# Lesson 12's own credibility cues. The shortfall band starts at 0.05 so a
# near-tie -- wave 5 missing wave 3 by a hair, indistinguishable from an
# ordinary marginal fifth -- cannot present as confidently as a clear
# failure. The lesson gives no threshold for *whether* it is a truncation,
# and none is invented: any shortfall qualifies, size only ranks it.
_SHORTFALL_BAND = (0.05, 1.0, 0.05)
# "Usually shorter than wave one ... often around 0.618 or less" is a
# ceiling, not a target -- credit for being under it, which is the opposite
# direction from `_W5_BAND` above. Both are right: the band scores the
# *impulse*, this scores the *truncation*.
_W5_CEILING = (0.0, 0.618, 0.40)
# "The lowest volume" of the impulse. Full credit once wave 5 trades at 0.7x
# wave 3 or less.
_VOLUME_FADE = (0.0, 0.7, 0.5)
# A missing metric is not a failing one. Indices and some feeds carry no
# usable volume, and scoring that 0.0 would penalise every count on those
# symbols for the data's shortcoming rather than the structure's.
_NEUTRAL = 0.5


@dataclass(kw_only=True)
class WavePoint:
    label: str  # "0".."5"
    date: object
    price: float


@dataclass(kw_only=True)
class WaveCount:
    points: list[WavePoint]  # six: the origin plus waves 1-5
    direction: str  # "bullish" | "bearish"
    kind: str  # "impulse" | "diagonal" | "truncated"
    extended_wave: str | None  # "1" | "3" | "5", or None when proportionate
    ratios: dict[str, float] = field(default_factory=dict)
    score: float = 0.0
    # Why a truncation was believed, component by component, so the ranking
    # is auditable and the weights can be fitted later against real data.
    # Empty for impulses and diagonals.
    evidence: dict[str, float] = field(default_factory=dict)

    @property
    def start_date(self):
        return self.points[0].date

    @property
    def end_date(self):
        return self.points[-1].date


def _wave_lengths(prices: list[float]) -> tuple[float, float, float]:
    """Absolute price travel of waves 1, 3 and 5."""
    return (
        abs(prices[1] - prices[0]),
        abs(prices[3] - prices[2]),
        abs(prices[5] - prices[4]),
    )


def _rule_violation(prices: list[float], bullish: bool) -> str | None:
    """Which of Elliott's three rules this count breaks, or None.

    Returns the rule rather than a bare bool so a rejection can be explained
    -- and so tests can pin *which* rule fired rather than only that
    something did.
    """
    p0, p1, p2, p3, p4, p5 = prices
    # Sign flip is all that separates a bearish count from a bullish one, so
    # every comparison below is written once against `direction`.
    ahead = (lambda a, b: a > b) if bullish else (lambda a, b: a < b)

    if not ahead(p1, p0):
        return "wave 1 does not travel with the trend"

    # Rule 1 -- "Wave 2 cannot retrace all of Wave 1": it may not trade back
    # through where wave 1 began.
    if not ahead(p2, p0):
        return "rule 1: wave 2 retraced beyond wave 1's origin"

    # Wave 4 must be a pullback and wave 5 must make progress, or this is
    # not a five-wave advance at all.
    if not ahead(p3, p2):
        return "wave 3 does not travel with the trend"
    if ahead(p4, p3):
        return "wave 4 does not retrace wave 3"

    # Rule 2 -- "Wave 3 is not the shortest" of waves 1, 3 and 5.
    len1, len3, len5 = _wave_lengths(prices)
    if len3 < len1 and len3 < len5:
        return "rule 2: wave 3 is the shortest of waves 1, 3 and 5"

    # Rule 3 -- "Wave 4 does not enter Wave 1 territory". Checked before the
    # truncation test so a count failing only this one can be reconsidered
    # as a diagonal, which is the documented exception (Lesson 10). A count
    # that both overlaps *and* truncates therefore reports the overlap and
    # goes down the diagonal path -- the right answer, since a truncated
    # ending diagonal is a diagonal first.
    if not ahead(p4, p1):
        return "rule 3: wave 4 overlaps wave 1's territory"

    # Not one of Elliott's rules -- this is the module's own "did wave 5
    # make progress" test, and Lesson 12 is what makes failing it something
    # other than a rejection. Checked last so a truncated count has already
    # passed all three rules, which is exactly what the lesson requires of
    # one.
    if not ahead(p5, p3):
        return "truncation: wave 5 fails to exceed wave 3"

    return None


def _is_contracting_wedge(prices: list[float]) -> bool:
    """Whether waves 1, 3 and 5 shrink in turn -- the converging shape that
    separates a diagonal from a plain broken count.

    Wave 3 still may not be the shortest even here, so the test is
    `len1 > len3 > len5`: contracting, yet rule 2 intact.
    """
    len1, len3, len5 = _wave_lengths(prices)
    return len1 > len3 > len5


def _slice(bars, start_date, end_date):
    """The bars spanning one wave, inclusive of both pivots.

    `.loc` slicing rather than positional so it works whatever the frame's
    index granularity is, and guarded because a swing date that isn't in
    this frame is a caller error rather than something to crash on.
    """
    try:
        return bars.loc[start_date:end_date]
    except (KeyError, TypeError):
        return bars.iloc[0:0]


def _completes_internally(bars, start_date, end_date) -> bool:
    """Whether wave 5 finished its own five sub-waves (Lesson 12).

    **The one place this module looks a degree down**, and the lesson's
    essential confirmation: a truncation is a fifth that completed its
    internal five and still failed to exceed wave 3. Without this test the
    detector would label any short fifth a truncation, including ones still
    subdividing -- the mistake the lesson singles out as expensive.

    Five legs means four *interior* pivots, because `find_swings` centres
    its window and cannot mark the first or last bar of a span. A span too
    short to resolve five legs returns False: unresolvable, not
    un-truncated.
    """
    span = _slice(bars, start_date, end_date)
    if len(span) < _SUBCOUNT_MIN_BARS:
        return False
    return len(find_swings(span, lookback=_SUBCOUNT_LOOKBACK)) >= _SUBCOUNT_MIN_SWINGS


def _median_volume(bars, start_date, end_date) -> float:
    """Median per-bar volume over one wave, or NaN when unusable.

    Median rather than mean so a single blow-off bar cannot decide whether
    a wave "faded".
    """
    span = _slice(bars, start_date, end_date)
    if span.empty or "volume" not in span.columns:
        return float("nan")
    vol = span["volume"].dropna()
    if vol.empty:
        return float("nan")
    median = float(vol.median())
    return median if median > 0 else float("nan")


def _truncation_credibility(prices, ratios, bars, window) -> dict[str, float]:
    """How convincing this truncation is, component by component (0..1 each).

    The components are the context Lesson 12 itself cites: an extended
    third, wave 5 under the 0.618 ceiling, and the impulse's lowest volume
    -- plus the size of the shortfall, which is what separates an
    unambiguous failed fifth from a near-tie.

    Momentum divergence is *not* here despite the lesson listing it. In a
    truncation `p5` is already short of `p3` by definition, so an RSI
    comparison at the two pivots is near-universally "diverging" -- it would
    score ~1.0 on every candidate and dilute the three components that
    actually discriminate.
    """
    evidence = {
        "shortfall": band_fit(ratios["w5_shortfall"], *_SHORTFALL_BAND),
        "extended_third": 1.0 if _extended_wave(prices) == "3" else 0.4,
        "w5_ceiling": band_fit(ratios["w5_projection"], *_W5_CEILING),
    }

    v3 = _median_volume(bars, window[2].date, window[3].date)
    v5 = _median_volume(bars, window[4].date, window[5].date)
    if v3 != v3 or v5 != v5:  # NaN either side
        evidence["volume_fade"] = _NEUTRAL
    else:
        evidence["volume_fade"] = band_fit(v5 / v3, *_VOLUME_FADE)
    return evidence


def _extended_wave(prices: list[float]) -> str | None:
    """Which of waves 1, 3 or 5 is *the* extended one (Lesson 07), or None
    when the impulse is proportionate.
    """
    lengths = dict(zip(("1", "3", "5"), _wave_lengths(prices)))
    longest = max(lengths, key=lambda k: lengths[k])
    rivals = [v for k, v in lengths.items() if k != longest]
    if max(rivals) <= 0:
        return None
    return longest if lengths[longest] >= max(rivals) * _EXTENSION_MARGIN else None


def _measure(prices: list[float]) -> dict[str, float]:
    """Each wave as a ratio of the one the series compares it against."""
    p0, p1, p2, p3, p4, p5 = prices
    return {
        # Wave 2 against wave 1, wave 4 against wave 3 -- both retracements.
        "w2_retrace": retracement(p0, p1, p2),
        "w4_retrace": retracement(p2, p3, p4),
        # Waves 3 and 5 as multiples of wave 1, anchored where each began.
        "w3_projection": projection_ratio(p0, p1, p2, p3),
        "w5_projection": projection_ratio(p0, p1, p4, p5),
        # How far wave 5 fell short of wave 3's extreme, as a fraction of
        # wave 3 (Lesson 12). Zero for every ordinary impulse -- none of the
        # four ratios above says anything about `p5` against `p3`, since
        # `w5_projection` measures wave 5 from the wave 4 pivot and is
        # perfectly capable of scoring well on a truncated count.
        "w5_shortfall": _shortfall(prices),
    }


def _shortfall(prices: list[float]) -> float:
    p2, p3, p5 = prices[2], prices[3], prices[5]
    len3 = abs(p3 - p2)
    if len3 == 0:
        return float("nan")
    # Signed so it is positive only when wave 5 genuinely fell short, in
    # either direction: a bullish p5 below p3, a bearish p5 above it.
    missed = (p3 - p5) if p3 > p2 else (p5 - p3)
    return max(0.0, missed / len3)


def _score(ratios: dict[str, float]) -> float:
    """Mean fit across the four measurements, 0..1.

    Averaged rather than multiplied so one unusual wave lowers the score
    instead of zeroing it -- a count with three textbook ratios and one odd
    one is worth showing, flagged as a weaker fit.
    """
    fits = (
        band_fit(ratios["w2_retrace"], *_W2_BAND),
        band_fit(ratios["w4_retrace"], *_W4_BAND),
        band_fit(ratios["w3_projection"], *_W3_BAND),
        band_fit(ratios["w5_projection"], *_W5_BAND),
    )
    return sum(fits) / len(fits)


def find_wave_counts(
    swings: list[SwingPoint],
    *,
    bars=None,
    allow_diagonal: bool = True,
    allow_truncation: bool = True,
    min_score: float = 0.0,
) -> list[WaveCount]:
    """Valid five-wave counts over `swings`, best fit first.

    Takes swings rather than re-detecting them, matching
    `core.liquidity.find_liquidity_levels` -- `chart_service` already
    computes them for the whole structure family.

    `bars` is the frame those swings came from, and it is what makes
    truncation available: Lesson 12's confirmation is a sub-count inside
    wave 5, which needs the bars. **Without `bars`, truncated counts are
    rejected** exactly as they were before Lesson 12 -- the conservative
    reading of the lesson's warning against calling a truncation early, and
    the reason every existing caller keeps its behaviour until it opts in.

    Counts are returned sorted by `score` descending; the caller usually
    wants only the first. `min_score` drops weak fits entirely.
    """
    counts: list[WaveCount] = []

    for start in range(len(swings) - 5):
        window = swings[start : start + 6]
        # An impulse starts from the extreme opposite its direction: a rally
        # begins at a low, a decline at a high.
        bullish = window[0].type == "L"
        prices = [s.price for s in window]

        violation = _rule_violation(prices, bullish)
        kind = "impulse"
        if violation is not None:
            # Rule 3 is the one diagonals are allowed to break, and only
            # when the structure actually wedges (Lesson 10).
            if (
                allow_diagonal
                and violation.startswith("rule 3")
                and _is_contracting_wedge(prices)
            ):
                kind = "diagonal"
            # A fifth that failed to exceed wave 3 is a truncation only if
            # it finished its own five sub-waves (Lesson 12).
            elif (
                allow_truncation
                and violation.startswith("truncation")
                and bars is not None
                and _completes_internally(bars, window[4].date, window[5].date)
            ):
                kind = "truncated"
            else:
                continue

        ratios = _measure(prices)
        score = _score(ratios)
        evidence: dict[str, float] = {}
        if kind == "truncated":
            # Applied as a multiplier rather than a fifth term in `_score`:
            # a fifth term would change that mean's divisor and shift every
            # score in the repo. Capped at 1.0, so a truncation can only
            # ever *lower* a count's score -- which is the direct answer to
            # the old gap-analysis worry that admitting truncation "admits
            # noticeably more noise". It cannot push anything past a
            # `min_score` gate a clean impulse would fail.
            evidence = _truncation_credibility(prices, ratios, bars, window)
            score *= sum(evidence.values()) / len(evidence)
        if score < min_score:
            continue

        counts.append(
            WaveCount(
                points=[
                    WavePoint(label=str(i), date=s.date, price=s.price)
                    for i, s in enumerate(window)
                ],
                direction="bullish" if bullish else "bearish",
                kind=kind,
                extended_wave=_extended_wave(prices),
                ratios=ratios,
                score=score,
                evidence=evidence,
            )
        )

    # Best fit first, then the more recent of equal fits -- a live count
    # matters more than an old one that scores the same.
    counts.sort(key=lambda c: (c.score, c.end_date), reverse=True)
    return counts
