# The structural read — BigBeluga's worked analyses

Two published analyses, two shapes of argument:

- **[BSX — Trendline Broken, Order Block Held, One Level Left](https://www.tradingview.com/chart/BSX/BBm1huRk-BSX-Trendline-Broken-Order-Block-Held-One-Level-Left/)**
  → `core/break_retest.py`
- **[CRM — The Stop Hunt That Ended The Downtrend](https://www.tradingview.com/chart/CRM/hjSpf5KI-CRM-The-Stop-Hunt-That-Ended-The-Downtrend/)**
  → `core/stop_hunt.py`

Both can be true of one chart; the digest reports whichever it finds.
Educational content only, not financial advice — the same disclaimer the
original carries.

Companion to [bigbeluga_market_concepts_lessons.md](bigbeluga_market_concepts_lessons.md)
and [bigbeluga_wave_analysis_lessons.md](bigbeluga_wave_analysis_lessons.md).

> ### These are not lessons
>
> The two series this repo already implements teach *techniques*. These pieces
> teach nothing — each is a worked analysis of one ticker. What was worth
> importing is the **shape of the argument**, and the order of that argument
> is its substance: each step earns the right to the next one.

---

# BSX — trendline broken, order block held

## The argument

1. **Regime.** Since April, four consecutive BOS to the downside, contained by
   a descending trendline that "repeatedly capped recovery attempts".
2. **The break.** In late July price printed a bullish MSS *and* penetrated
   the trendline in the same move — removing the structural ceiling and
   interrupting the sequence of lower highs together.
3. **The retest.** Price rallied to $52.50, then retraced into the order block
   at $44.90–$46.10 — "the origin of the move that broke the trendline" — and
   held. The lesson of the piece is in that sentence: *"a break that gets
   retested and defended is another"* thing entirely from a break alone.
4. **What is left.** $49.75 is "the last structural obstacle between current
   price and open space". Untouched liquidity waits at $58.67 and $66.81,
   "neither of which has been revisited since the decline began", with
   minimal structure between them.
5. **Invalidation.** The Protected Low at $42.23 "holds the entire premise
   together"; a decisive close beneath it "ends the bullish case entirely",
   meaning the trendline break was false.
6. **Tension.** An August 26 cyber incident cut 6% and lowered guidance, yet
   the chart broke the trendline *weeks before* it — so the structure absorbed
   the bad news rather than breaking on it.

## What market_lab computes

`core/break_retest.py::find_break_retest` returns the chain as data;
`dashboard_api/claude_routes._narrative_lines` formats it; the research prompt
tells Claude how to qualify it. Trusted code measures, Claude narrates — so a
write-up built on it cannot invent levels.

| Step | Where |
|---|---|
| Regime run | `_runs` over `structure.detect_structure_events` |
| Trendline | `trendlines.find_swing_trendlines`, on a frame **truncated to the regime** |
| The break | `trendlines.find_trendline_break` (new) — a *close* through, never a wick |
| The shift | the nearest opposing ChoCH within 10 bars |
| Origin block | `OrderBlock.event_date == shift.date` — an exact link, not proximity |
| Held | touched, closed back out, and travelled ≥1 ATR away before any close through |
| Last obstacle | `sr_map.next_obstacle` (new) — nearest by **price**, not best by score |
| Open space | `sr_map.clear_run` (new) — gap to the first unswept pool, in **ATR** |
| Invalidation | most recent still-`"strong"` swing from `classify_structural_protection` |
| News timing | publish dates offset against the break date |

## Known limitations, all deliberate

- **There is no MSS detector.** `core.structure`'s vocabulary is exactly
  `"BOS"`/`"ChoCH"`. A bullish ChoCH — the first break against a prevailing
  downtrend — is the honest proxy. `shift_is_proxy` is `True` on every result
  and the output says so, rather than printing "MSS" and implying machinery
  that does not exist. The prompt forbids Claude upgrading the word.
- **The line is chosen by a convex hull, not by a person.** It is the most
  defensible line over the regime window, not necessarily the one you would
  draw. And because `find_swing_trendlines` re-anchors on the frame's
  extremes, the line must be found on a frame *truncated to the regime* — on
  the full frame a line price has already broken is usually not returned at
  all.
- **Bounded to ~90 bars since the break.** Measured on the watchlist, an
  unbounded search finds a chain on **97% of tickers** — almost every chart
  has some old line it once broke, and a block that fires on everything is
  noise a narrator will dutifully dress up. At 90 bars: 33 of 63.
- **The stage is reported, not just the levels.** Across the watchlist the
  chain reaches `break` 10×, `shift` 10×, `retest` 9× and `held` only **4×**
  — the complete argument is a 6% event, which is what makes the source's
  setup worth writing about. Reporting a partial chain as a complete one
  would be the whole failure mode of this feature.
- **News timing is a coincidence measure, not a causal one.** It reports how
  many days separate the break from the earliest headline. That a break
  preceded bad news is a fact; that the structure "absorbed" it is a reading,
  and belongs to the narrator rather than the detector.


---

# CRM — the stop hunt that ended the downtrend

## The argument

1. **Regime.** Eighteen months bearish: a top above $365, then four
   consecutive BOS down to $146.50. "That is not a correction."
2. **The stop hunt.** In June price broke a previous swing high and looked
   like a bullish CHoCH. Buyers positioned. "Price failed immediately and
   dropped, taking out the lows" — *"a fake structural break in one direction
   to collect the liquidity in the other."*
3. **The real reversal.** From that flush price turned, reclaimed the whole
   range, and printed a genuine bullish CHoCH above $225.
4. **What the rally left.** An unfilled FVG at $208–$232, created by the
   speed of the expansion. "Gaps of that size do not get ignored."
5. **The draw.** Resting liquidity at $268.90, $295.79 and $365 — the last
   the origin of the whole decline.
6. **Invalidation.** The Protected Low at $146.50. Beneath it, "the CHoCH was
   another failed break and the eighteen-month downtrend was never actually
   interrupted."
7. **What is *not* the trade.** "Buying here, mid-air, beneath resting
   liquidity, above an unfilled gap."

**Governing rule, stated outright:** *"a break is a candle close, not a wick.
This chart already contains one fake break that cost people their positions."*
Both detectors here are close-based for exactly that reason.

## Measured against the source

Run on CRM's own daily bars the detector reproduces the published numbers
independently — a check that the chain measures what the analysis describes
rather than something that merely sounds like it:

| the analysis says | `find_stop_hunt_reversal` finds |
|---|---|
| price 259.23 | 259.23 |
| Protected Low $146.50 | flush **146.32** |
| stop hunt in June | fake break 2026-05-29, failed in 12 bars, flushed 2026-06-22 |
| unfilled FVG $208–$232 | **206.44–249.00** |
| liquidity $268.90 / $295.79 / $365 | **271.70 / 293.10 / 362.86** |
| "mid-air" | `airborne=True` |

## Known limitations, all deliberate

- **The trap is required.** A clean reversal with no failed break before it is
  still a reversal, but it is not this argument — and `break_retest` already
  covers it. Without the requirement the detector fires on **76%** of the
  watchlist; with it, **26%** (17 of 64), of which 9 are mid-air.
- **`airborne` was calibrated against the source, not chosen.** CRM sits 0.99
  ATR above its gap and 1.21 below the first pool, and the analysis calls that
  mid-air explicitly. A round 1.0 ATR threshold would have excluded the very
  case the idea is named for; 0.75 is what admits it.
- **The reclaim can exceed 100%**, and that is information rather than a bug:
  price has taken back the whole decline and gone beyond where the regime
  started.
- **The fundamentals are not modelled.** The source weighs a genuine
  fundamental turn against a stock already extended. The detector reports
  structure and position; news is a separate block, and connecting them is the
  narrator's job.
