# SMC Course (Lessons 01-11) — Gap Analysis and Measured Results

Companion to [bigbeluga_smc_course_lessons.md](bigbeluga_smc_course_lessons.md).
This doc maps each lesson onto market_lab, says what was built where the repo
differed, and measures the course's checkable claims on the watchlist: 63
tickers, 5 years of daily bars and 1 year of 4h bars.

## Status at a glance

| # | Lesson | Status | Where |
|---|---|---|---|
| 1 | What SMC Is and Isn't | Order of questions adopted | `claude_routes._smc_read_lines` (structure, then liquidity) |
| 2 | Swing vs Internal (20 / 3 bars) | **Built** | `core/smc_course.py::run_layer` (two independent layers) |
| 3 | Protected Levels | **Built**, differs from the existing "protected" | `run_layer`: protected moves only on a BOS; `CHoCH_failed`; `confirmed` |
| 4 | Phases of Price | **Built**; thresholds are ours | `smc_course.efficiency`, `smc_course.phase` |
| 5 | Inducement | **Built**, setup + baseline registered | `smc_course.inducement_at`; `smc_inducement_entry`, `smc_first_pullback_entry` |
| 6 | Multi-Timeframe | Not built as an engine | `run_layer` works on any frame; `core/cli/topdown.py` remains the alignment tool |
| 7 | Types of Liquidity | Already covered (no round numbers) | `core/liquidity.py` |
| 8 | Building Liquidity | Mostly covered (no trendline pools) | `core/liquidity.py` pool size and wick sweeps |
| 9 | Internal vs External | **Built** | `smc_course.dealing_range`, `smc_course.pools` |
| 10 | Sweep or Breakout | **Built** (adds failed breakout) | `smc_course.classify_break` |
| 11 | Premium and Discount | **Built** on the course's range | `smc_course.dealing_range` (protected → weak, plain 50%) |

## What was different, and what was built

**Protected level (Lesson 03).** The repo had two other "protected" ideas:
- `break_retest._protected_level` is the latest *strong* swing below price.
- `detect_structure_events` moves its active level on every new pivot.

The course's protected low is the low the breaking move started from, and it
moves **only on a new BOS**. `run_layer` implements that, along with:
- CHoCH on a close, not a wick
- `confirmed` stays false until a BOS follows the CHoCH
- `CHoCH_failed` when price closes back beyond the new protected level first

The structural read's line is relabelled "invalidation: strong swing" so the
two are never confused.

**Swing vs internal (Lesson 02).** The repo's main structure ran on 3-bar
fractals, which is the course's *internal* length. The only swing/internal
split was LuxAlgo's 50/5, and only on the chart. `run_layer` runs both
layers. Pivots are added at their confirmation bar (`lookback` bars later),
and a test checks that the state at bar t does not depend on later bars.

**Dealing range (Lessons 09 and 11).** `pd_array.compute_dealing_range` spans
only the last leg, with a ±5% equilibrium band. The course anchors the range
on the protected level. The new one is used by the SMC read and the new
setup. The old one is left alone because the `pd_zone` filter's stored
measurements depend on it.

**Sweep vs breakout (Lesson 10).** `liquidity._find_sweep` judges only the
sweeping bar's own close, so it cannot see a failed breakout.
`classify_break` adds the follow-through test (`accept_bars=2`, from the
lesson's own examples).

**Thresholds that are ours:**
- phase: expansion ≥ 40% efficiency over 10 bars; range ≤ 10% over 30 bars
  with no swing event
- equal-level tolerance: 0.1 × median ATR

They were not tuned. The course gives values, not cut-offs.

**Where Claude sees it.** The "SMC course read" block reaches:
- the Research page and briefs (`_gather_research`)
- swing plans and the swing chat's first turn (`swing_routes.context`)
- the chart page's Ask Claude, on the chart's own timeframe (`_measured`)

`claude_bridge._RESEARCH_BODY` carries the calibration:
- protected ≠ strong swing
- an unconfirmed CHoCH is a hypothesis
- internal breaks never flip the bias
- discount is entry quality, not a forecast

## What the measurements say

1. **Lesson 03 holds.** About one CHoCH in three fails back before a BOS
   confirms it: 65% confirmed on daily bars (n=215) and 73% on 4h (n=90). A
   CHoCH alone is not a trend, as the lesson says, and the SMC read reports an
   unconfirmed CHoCH as a hypothesis.
2. **Lesson 11 replicates.** Half of the pullbacks that ended in a new BOS
   went past 50%: 225 of 451 on daily bars, 74 of 165 on 4h. The author found
   37 of 74 on BTC. Depth was spread evenly (123 deep, 113 shallow on daily).
   This agrees with the author's conclusion that discount does not predict
   continuation.
3. **Lesson 10, measured in isolation, gives no edge.** After a sweep, a
   breakout or a failed breakout, the implied direction held about 50% of the
   time over 5 and 10 bars, on both frames and at both pivot sizes. The one
   significant reading runs **against** the reversal reading. After a daily
   20-bar swing was swept, price continued in the sweep's direction 55% of
   the time (n=865, the reversal held 45%, upper bound under 50%). That is
   Osler's cascade, which Lesson 01's FTX example shows. These are *all*
   first breaks of every pivot, with no structure filter, which is not how
   the course reads them. But it means the close alone carries no
   directional information.
4. **Lesson 05 holds on hit rate; neither entry shows an edge.**
   - **Entry A with the course's stop (0.1 ATR under the first pullback
     low):** 95% of trades were stopped out, which matches the lesson. Its
     +0.17R average comes from 5 of 381 trades (201R between them). Without
     them it is −0.37R, and one gap through the tight stop cost 23.8R. It is
     a lottery, not an entry.
   - **The course's entry with its stop and target:** 64% wins (Wilson LB
     58%) at a median planned reward-to-risk of 0.7, for +0.06R on daily and
     +0.01R on 4h. That is roughly breakeven.
   - **Under the sweep's 1 ATR : 1 ATR,** waiting for the inducement wins 49%
     of the time against 52% for buying the first pullback low (n=220 and
     381). Waiting buys a better hit rate under its own stop, not a better
     expectancy.

Both setups are registered so the weekly probability sweep keeps measuring
them on the swing and position horizons.

## Measured tables

Population: 63 watchlist tickers. Rules: `core.smc_course` (20-bar swing, 3-bar internal, close-based). Generated by `scripts/measure_smc_course.py`.

### daily bars (63 tickers measured)

#### Lesson 03: is a CHoCH a trend?

Swing CHoCHs confirmed by a BOS before failing back: 139/215 = 65% (Wilson LB 58%); 23 still open.

#### Lesson 11: how deep pullbacks went before the trend continued

451 pullbacks that ended in a with-trend swing BOS. Past 50% of the dealing range: 225/451 = 50% (Wilson LB 45%). Deepest 30% (>= 70%): 123; shallowest 30% (<= 30%): 113. Median depth 50%. (Author, BTC 4h: 37 of 74 past 50%, 21 deep, 13 shallow.)

#### Lesson 10: sweep, breakout, failed breakout -- what came next

Signed so a positive move is the direction the outcome is read to imply (sweep or failed breakout of a high: down; breakout of a high: up). ATR at the bar the outcome was known.

| Levels | Outcome | n | Mean move, 5 bars | Implied direction held, 5 bars | Mean move, 10 bars | Implied direction held, 10 bars |
|---|---|---|---|---|---|---|
| swing (20-bar) | sweep | 865 | -0.15 ATR | 392/865 = 45% (Wilson LB 42%) | -0.23 ATR | 396/865 = 46% (Wilson LB 42%) |
| swing (20-bar) | breakout | 619 | +0.10 ATR | 302/619 = 49% (Wilson LB 45%) | +0.19 ATR | 312/619 = 50% (Wilson LB 46%) |
| swing (20-bar) | failed breakout | 419 | +0.07 ATR | 211/419 = 50% (Wilson LB 46%) | +0.04 ATR | 200/419 = 48% (Wilson LB 43%) |
| internal (3-bar) | sweep | 6372 | -0.03 ATR | 3092/6372 = 49% (Wilson LB 47%) | -0.06 ATR | 3063/6372 = 48% (Wilson LB 47%) |
| internal (3-bar) | breakout | 4553 | -0.00 ATR | 2217/4553 = 49% (Wilson LB 47%) | +0.05 ATR | 2272/4553 = 50% (Wilson LB 48%) |
| internal (3-bar) | failed breakout | 3131 | -0.02 ATR | 1563/3131 = 50% (Wilson LB 48%) | -0.04 ATR | 1513/3131 = 48% (Wilson LB 47%) |

#### Lesson 05: wait for the inducement, or buy the first pullback low?

Backtested with `probabilities.measure` (30-bar wait, 120-bar hold).

| Entry | Stop/target | Entered | Win rate | Avg R |
|---|---|---|---|---|
| course entry (after inducement) | structural | 220 | 141/220 = 64% (Wilson LB 58%) | +0.06R |
| course entry (after inducement) | 1 ATR : 1 ATR | 220 | 107/220 = 49% (Wilson LB 42%) | -0.01R |
| Entry A (first pullback low) | structural | 381 | 18/381 = 5% (Wilson LB 3%) | +0.17R |
| Entry A (first pullback low) | 1 ATR : 1 ATR | 381 | 198/381 = 52% (Wilson LB 47%) | +0.06R |

### 4h bars (63 tickers measured)

#### Lesson 03: is a CHoCH a trend?

Swing CHoCHs confirmed by a BOS before failing back: 66/90 = 73% (Wilson LB 63%); 18 still open.

#### Lesson 11: how deep pullbacks went before the trend continued

165 pullbacks that ended in a with-trend swing BOS. Past 50% of the dealing range: 74/165 = 45% (Wilson LB 37%). Deepest 30% (>= 70%): 50; shallowest 30% (<= 30%): 50. Median depth 45%. (Author, BTC 4h: 37 of 74 past 50%, 21 deep, 13 shallow.)

#### Lesson 10: sweep, breakout, failed breakout -- what came next

Signed so a positive move is the direction the outcome is read to imply (sweep or failed breakout of a high: down; breakout of a high: up). ATR at the bar the outcome was known.

| Levels | Outcome | n | Mean move, 5 bars | Implied direction held, 5 bars | Mean move, 10 bars | Implied direction held, 10 bars |
|---|---|---|---|---|---|---|
| swing (20-bar) | sweep | 299 | +0.12 ATR | 160/299 = 54% (Wilson LB 48%) | +0.18 ATR | 152/299 = 51% (Wilson LB 45%) |
| swing (20-bar) | breakout | 241 | +0.13 ATR | 117/241 = 49% (Wilson LB 42%) | +0.33 ATR | 120/241 = 50% (Wilson LB 44%) |
| swing (20-bar) | failed breakout | 163 | -0.01 ATR | 81/163 = 50% (Wilson LB 42%) | -0.05 ATR | 81/163 = 50% (Wilson LB 42%) |
| internal (3-bar) | sweep | 2765 | +0.06 ATR | 1394/2765 = 50% (Wilson LB 49%) | +0.09 ATR | 1393/2765 = 50% (Wilson LB 49%) |
| internal (3-bar) | breakout | 2056 | -0.03 ATR | 987/2056 = 48% (Wilson LB 46%) | +0.02 ATR | 1017/2056 = 49% (Wilson LB 47%) |
| internal (3-bar) | failed breakout | 1249 | +0.03 ATR | 615/1249 = 49% (Wilson LB 46%) | -0.00 ATR | 629/1249 = 50% (Wilson LB 48%) |

#### Lesson 05: wait for the inducement, or buy the first pullback low?

Backtested with `probabilities.measure` (30-bar wait, 120-bar hold).

| Entry | Stop/target | Entered | Win rate | Avg R |
|---|---|---|---|---|
| course entry (after inducement) | structural | 85 | 54/85 = 64% (Wilson LB 53%) | +0.01R |
| course entry (after inducement) | 1 ATR : 1 ATR | 85 | 41/85 = 48% (Wilson LB 38%) | +0.04R |
| Entry A (first pullback low) | structural | 164 | 7/164 = 4% (Wilson LB 2%) | +0.09R |
| Entry A (first pullback low) | 1 ATR : 1 ATR | 164 | 74/164 = 45% (Wilson LB 38%) | -0.05R |
