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

**One degree only.** Elliott is fractal: every wave subdivides into smaller
waves. Counting nested degrees is where automation becomes combinatorial
and unfalsifiable, so this counts a single degree over the chart's own
swings -- which also honours Lesson 01's "never mix degrees in the same
analysis" by never attempting two.

Rules are from Lesson 04, ratios from Lesson 06; see
`docs/bigbeluga_wave_analysis_lessons.md`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .fibonacci import band_fit, projection_ratio, retracement
from .structure import SwingPoint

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


@dataclass(kw_only=True)
class WavePoint:
    label: str  # "0".."5"
    date: object
    price: float


@dataclass(kw_only=True)
class WaveCount:
    points: list[WavePoint]  # six: the origin plus waves 1-5
    direction: str  # "bullish" | "bearish"
    kind: str  # "impulse" | "diagonal"
    extended_wave: str | None  # "1" | "3" | "5", or None when proportionate
    ratios: dict[str, float] = field(default_factory=dict)
    score: float = 0.0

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
    if not ahead(p5, p3):
        return "wave 5 fails to exceed wave 3"

    # Rule 2 -- "Wave 3 is not the shortest" of waves 1, 3 and 5.
    len1, len3, len5 = _wave_lengths(prices)
    if len3 < len1 and len3 < len5:
        return "rule 2: wave 3 is the shortest of waves 1, 3 and 5"

    # Rule 3 -- "Wave 4 does not enter Wave 1 territory". Checked last so a
    # count failing only this one can be reconsidered as a diagonal, which
    # is the documented exception (Lesson 10).
    if not ahead(p4, p1):
        return "rule 3: wave 4 overlaps wave 1's territory"

    return None


def _is_contracting_wedge(prices: list[float]) -> bool:
    """Whether waves 1, 3 and 5 shrink in turn -- the converging shape that
    separates a diagonal from a plain broken count.

    Wave 3 still may not be the shortest even here, so the test is
    `len1 > len3 > len5`: contracting, yet rule 2 intact.
    """
    len1, len3, len5 = _wave_lengths(prices)
    return len1 > len3 > len5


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
    }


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
    allow_diagonal: bool = True,
    min_score: float = 0.0,
) -> list[WaveCount]:
    """Valid five-wave counts over `swings`, best fit first.

    Takes swings rather than re-detecting them, matching
    `core.liquidity.find_liquidity_levels` -- `chart_service` already
    computes them for the whole structure family.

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
            is_overlap = violation.startswith("rule 3")
            if not (allow_diagonal and is_overlap and _is_contracting_wedge(prices)):
                continue
            kind = "diagonal"

        ratios = _measure(prices)
        score = _score(ratios)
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
            )
        )

    # Best fit first, then the more recent of equal fits -- a live count
    # matters more than an old one that scores the same.
    counts.sort(key=lambda c: (c.score, c.end_date), reverse=True)
    return counts
