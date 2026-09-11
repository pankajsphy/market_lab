# Wave Analysis — BigBeluga "Trading Roadmap" series (TradingView)

Source: BigBeluga's "Trading Roadmap | Wave Analysis" educational series on
TradingView. Summarized from the published lesson text for use as a
reference when reviewing/extending market_lab's wave detectors. Educational
content only, not financial advice — same disclaimer the original series
carries.

Companion to [bigbeluga_market_concepts_lessons.md](bigbeluga_market_concepts_lessons.md),
which covers the same author's earlier Market Concepts series.

> ### ⚠️ This series is still being published, and only part of it is summarized here
>
> Lesson 01 states "new lessons will be added here as they are published",
> and Lesson 06 refers forward to Lesson 07 as upcoming. Lessons 01-10 are
> confirmed to exist by title, and Lessons 12 and 13 have since been published.
> **Lesson 11's title is not known** — it is listed below as a gap rather
> than skipped, so the numbering stays honest.
>
> **Only lessons 01, 04, 06 and 12 below are summarized from their actual
> text** — those are the ones read in full. The rest are listed by title
> only, deliberately left un-summarized rather than guessed at. Fill them in
> when read; the detector in `core/waves.py` implements only what 01, 04,
> 06 and 12 actually say.

Series index:
1. [Wave Analysis Foundations](https://www.tradingview.com/chart/BTCUSDT/OkhQhOI0-Trading-Roadmap-Wave-Analysis-Lesson-01/)
2. Impulse Waves (5-Wave Structure)
3. Corrective Waves (A-B-C)
4. [The Rules of Elliott](https://www.tradingview.com/chart/BTCUSDT/2CRJ77eZ-Trading-Roadmap-Wave-Analysis-Lesson-04-The-Rules-of-Elliott/)
5. Wave Personality
6. [Fibonacci with Elliott](https://www.tradingview.com/chart/ETHUSDT/dSL40cIX-Trading-Roadmap-Wave-Analysis-Lesson-06-Fibonacci-with-Elliott/)
7. Extended Waves
8. Corrective Triangles
9. Combinations and Complex Corrections
10. Leading and Ending Diagonals
11. *(title not known — not yet located)*
12. [Truncation](https://www.tradingview.com/chart/ETHUSDT/9mtnrgzY-Trading-Roadmap-Wave-Analysis-Lesson-12-Truncation/)

---

## Lesson 01 — Wave Analysis Foundations

**Definition:** classical wave theory splits all price movement into two
kinds — "impulsive moves in the dominant direction" and "corrective moves
that pause or partially reverse". A complete cycle is "5 waves in the
direction of the larger trend — labeled 1, 2, 3, 4, 5" followed by "3 waves
against it as a correction — labeled A, B, C".

**Impulsive moves:** travel with the higher-timeframe trend, "strong,
decisive, with clear expansion", and subdivide into five sub-waves with
**no overlap**.

**Corrective moves:** travel against it, "move slower, in overlapping /
choppy structure", and subdivide into three.

**The overlap test** is the objective way to tell them apart: "Clean
impulses rarely overlap. Corrections overlap constantly." In an uptrend
the wave 4 low must stay above the wave 1 high.

**Degree consistency:** "Never mix degrees in the same analysis." Waves are
fractal — each subdivides into smaller waves — so a count is only
meaningful at one degree at a time.

**Common mistakes:** mixing degrees within one count; forcing a five-wave
label onto overlapping, choppy price; treating a count as a prediction
rather than a framework that invalidates cleanly.

---

## Lesson 02 — Impulse Waves (5-Wave Structure)

*Not yet summarized — lesson text not read.*

---

## Lesson 03 — Corrective Waves (A-B-C)

*Not yet summarized — lesson text not read.*

---

## Lesson 04 — The Rules of Elliott

**Definition:** three rules that "separate a valid count from an invalid
one". Unlike guidelines these are absolute — breaking one invalidates the
count outright rather than weakening it.

**Rule 1 — "Wave 2 cannot retrace all of Wave 1".** Wave 2 may not trade
beyond the point where wave 1 began. Invalidation occurs if price passes
that origin level.

**Rule 2 — "Wave 3 is not the shortest".** Among waves 1, 3 and 5, wave 3
cannot be the shortest measured in price. Note this is *not* the same as
saying wave 3 is the longest — that is a guideline, not this rule.

**Rule 3 — "Wave 4 does not enter Wave 1 territory".** Wave 4's endpoint
should not overlap the price area covered by wave 1 — **except in diagonal
structures**, which are the documented exception (see Lesson 10).

**Guidelines (non-binding tendencies), explicitly distinguished from the
rules above:** alternation between waves 2 and 4; channeling; wave 3 often
being the extended wave.

**Common mistakes:** treating the guidelines as rules; forgetting the
diagonal exception to rule 3 and discarding a valid count; reading rule 2
as "wave 3 is longest".

---

## Lesson 05 — Wave Personality

*Not yet summarized — lesson text not read.*

---

## Lesson 06 — Fibonacci with Elliott

**Core concept:** wave counting and Fibonacci measurement "answer two
different questions" — the count says where you are in the structure, the
ratios say how far the next leg might travel.

**Wave 2, retracing wave 1:** 50%–61.8% is "the zone that comes up most
often"; 78.6% on sharper second waves; 38.2% on shallower ones, "worth a
second look". 100% is the invalidation level — that is rule 1.

**Wave 4, retracing wave 3:** 23.6%–38.2% is "the range most commonly
cited"; 50% on deeper fourth waves. It must still stay above the wave 1
high, per rule 3.

**Wave 3, projected from wave 1 and anchored at the end of wave 2:** 1.618
is "the ratio most often associated with a third wave"; 2.618 and beyond
when wave 3 is the extended wave. The minimum is that it must exceed 1.0.

**Wave 5, projected from the wave 4 low against wave 1:** 1.0 (equality) is
"used most often"; 0.618 is common when wave 5 has "thinner participation".
Alternatively 0.382 or 0.618 of the wave 1-to-3 distance.

**A-B-C corrections:** wave B retraces 38.2%–61.8% of wave A in a zigzag,
but "can reach 90% or more" in a flat. Wave C runs 1.0 (equality) or 1.618
of wave A.

**Common mistakes:** treating the typical zones as requirements rather than
tendencies; measuring from the wrong anchor; using ratios to justify a
count that already breaks one of the three rules.

---

## Lesson 07 — Extended Waves

*Not yet summarized — lesson text not read.* Known from Lesson 06's
forward reference: "one motive wave in an impulse is usually longer than
the others", and the measurements shift once an extension is underway.

---

## Lesson 08 — Corrective Triangles

*Not yet summarized — lesson text not read.*

---

## Lesson 09 — Combinations and Complex Corrections

*Not yet summarized — lesson text not read.*

---

## Lesson 10 — Leading and Ending Diagonals

*Not yet summarized — lesson text not read.* Known from Lesson 04: diagonals
are the documented exception to rule 3, the one structure in which wave 4
may enter wave 1's territory.

---

## Lesson 11 — *(title not known)*

*Not located.* Listed only so the numbering between Lesson 10 and Lesson 12
is visibly a gap rather than an omission.

---

## Lesson 12 — Truncation

**Definition:** a truncation is a fifth wave that *completes its own internal
five waves* but "fails to exceed the extreme of wave three". The advance
finishes structurally without finishing in price.

**All three of Elliott's rules still apply.** Truncation is not a fourth
exception alongside diagonals — a truncated count that breaks rule 1, 2 or 3
is simply an invalid count. The only thing it relaxes is the *progress* test
(wave 5 must travel beyond wave 3), which was never one of the rules.

**The essential confirmation is internal completeness** — "five smaller
waves, finished". The lesson is emphatic that calling a truncation while
wave 5 is still subdividing is "one of the more expensive mistakes" in wave
analysis: the count says the move is over while the move is still going.

**Context that makes a truncation credible:**
- an **extended third** — the impulse spent its energy earlier
- momentum **divergence** into the fifth
- the **lowest volume** of the impulse

**More frequent on lower timeframes**, where a fifth has less room to
complete.

**Proportion:** wave 5 is "usually shorter than wave one … often around
0.618 or less". Stated as a *ceiling*, not a target — a truncated fifth
being under 0.618 of wave 1 is unremarkable; being above it is evidence
against the reading.

**Corrective equivalent:** a **failed wave C**, which stops short of wave A's
extreme by the same logic.

**Aftermath:** a sharp reversal that retests the impulse's origin quickly —
the market makes up the distance it declined to make in wave 5.

---

## Lesson 13 — Wave Entries

**The framing, which is the lesson:** *"a wave count is not a signal — it is a
map of where you are."* Its value is that it "identifies invalidation levels
before entry, allowing defined risk rather than opinion-based stops".

**Three entries, and only three:**

| | zone | invalidation | target |
|---|---|---|---|
| **Wave 2** | "50% – 61.8% of wave one, sometimes 78.6% on sharper second waves" | a breach beyond the start of wave one (rule 1) | wave 3 at 1.618 of wave 1 |
| **Wave 4** | "23.6% – 38.2% of wave three, occasionally 50%" | the wave one high (rule 3, outside diagonals) | wave 5 at equality with wave 1 |
| **Correction C** | "wave C reaching equality with wave A, inside a retracement zone of the larger impulse" | "a level just beyond the end of wave C" | equality with A, or 1.618 when the correction is sharp |

**Timing:** "Aggressive traders enter while wave two is forming; conservative
traders wait for price to reclaim the wave one high before treating the count
as confirmed." Deep second waves, "uncomfortable as they feel, tend to offer
the better defined risk" — the stop is nearer.

**Confirmation:** *"The zone says where. Structure says when."* An entry should
align with "a change of character on a lower degree — the first break of a
swing against the direction the correction was travelling". And "when a
Fibonacci zone and one of those areas overlap, two unrelated methods are
pointing at the same place — a firmer read than either alone."

**Sizing:** "When the invalidation level sits far from the entry, the answer is
a smaller position, not a closer stop. Moving the stop inside the level the
rules gave you removes the only objective part of the idea."

**Exit:** "when the structure you were trading completes, the reason for the
position is finished, regardless of price."

**Where NOT to trade:** late fifth waves ("the move is maturing, the risk is
asymmetric against you"); inside a correction during overlapping legs; counts
requiring constant relabeling; and truncations identified prematurely — which
points straight back at Lesson 12.

**Warnings worth keeping:** "Size the fourth wave trade for what it is.
Expecting third-wave behaviour from a fifth-wave move is one of the more
common ways a good entry turns into a poorly managed trade." And for the
correction: "the most common failure here is acting at the end of wave A."

**In market_lab:** `core/wave_entries.py` (`find_wave_entries`,
`live_entries`), drawn as the "Wave Entries" chart indicator, with
`wave_entry` as the measured setup. It is also a panel on the Analysis page
(`GET /api/wave-entries`) and a block in both Ask Claude prompts.

The panel sorts by **distance from price, not by status**, which is worth
stating because the obvious ordering is wrong: a *confirmed* entry is one that
already fired -- price has left the zone by definition -- so ranking confirmed
first buries the pending zone next to price under historical ones 20% away.
Status is what makes a zone worth taking; distance is what makes it worth
watching, and the panel shows both.

**The one structural decision this lesson forced.** A finished
`waves.WaveCount` has waves 2 and 4 already in the past, so reading an entry
off one prices a trade with knowledge of how wave 5 ended. `find_wave_entries`
therefore never calls `find_wave_counts`: it projects each zone forward from a
prior wave that was confirmed before price could reach it. That is also
exactly the lesson's aggressive entry, and the only version a backtest may
honestly fill.

**And the lesson's own aphorism measured true.** Across 62 watchlist tickers:
taking the zone as a resting order wins **49.6% over 7,821 trades (−0.01R)**;
waiting for the lower-degree change of character wins **63.0% over 308 trades
(+0.26R)**. By kind, confirmed: correction C 65.7% (166), wave 2 63.5% (115),
wave 4 44.4% (27) — the last thin and negative, which is the lesson's own
warning about fourth-wave trades showing up in the data.

---

## Cross-lesson themes worth noting

- **The rules invalidate; the ratios only rank.** Lesson 04's three rules
  are binary and are the only things that can reject a count. Lesson 06's
  ratios never reject anything — they say how *typical* a surviving count
  looks. `core/waves.py` keeps that separation exactly: rules gate,
  Fibonacci scores.
- **The overlap test appears twice, at different strengths.** Lesson 01
  uses it descriptively to tell impulses from corrections; Lesson 04 hardens
  it into rule 3. Lesson 10 then carves out diagonals as the exception —
  so the same measurement is a heuristic, a rule, and a classifier
  depending on context.
- **The wave-5 progress test does the same thing, one lesson later.** "Wave
  5 exceeds wave 3" reads as a structural requirement everywhere up to
  Lesson 10, and Lesson 12 turns it into a classifier: failing it is a
  *truncation* when wave 5 is internally complete and a rejection when it is
  not. Note what changes and what doesn't — the same price comparison, now
  qualified by evidence from a lower degree. It is the second measurement in
  this series to graduate from test to label.
- **"Wave 3 is not the shortest" (rule) is weaker than "wave 3 is usually
  extended" (guideline).** Conflating them rejects perfectly valid counts
  where wave 1 or 5 is the extended one.
- **Fractal structure is the reason automation is hard.** Lesson 01's
  "never mix degrees" is easy to state and hard to enforce mechanically:
  nesting is what makes automated counting combinatorial. `core/waves.py`
  sidesteps it by counting one degree only, over the chart's own swings.
