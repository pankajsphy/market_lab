# SMC Course — Lessons 01-11 (BigBeluga, TradingView)

Source: BigBeluga's "Trading Roadmap | SMC Course" on TradingView (BTCUSDT
chart posts, November 2026). It is planned as **24 lessons in five stages**;
**Lessons 01-11 are published and summarized below from their text.** Lessons
12-24 (zones, execution, mastery) were not out when this was written.
Educational content only, not financial advice, as the series itself says.

This course is separate from BigBeluga's *Market Concepts* series
([bigbeluga_market_concepts_lessons.md](bigbeluga_market_concepts_lessons.md)),
which covers the individual tools (order blocks, FVGs, SFPs, basic
liquidity). The course is the *system* that orders them. Companion:
[smc_course_gap_analysis.md](smc_course_gap_analysis.md), which covers what
market_lab built and what was measured.

Series index:
1. [What SMC Is and Isn't](https://www.tradingview.com/chart/BTCUSDT/owwD3Jft-Trading-Roadmap-SMC-Course-Lesson-01-What-SMC-Is-and-Isn-t/)
2. [Swing vs Internal](https://www.tradingview.com/chart/BTCUSDT/Jg1fu785-Trading-Roadmap-SMC-Course-Lesson-02-Swing-vs-Internal/)
3. [Protected Levels](https://www.tradingview.com/chart/BTCUSDT/raLydkNI-Trading-Roadmap-SMC-Course-Lesson-03-Protected-Levels/)
4. [The Phases of Price](https://www.tradingview.com/chart/BTCUSDT/lTBAbIdy-Trading-Roadmap-SMC-Course-Lesson-04-The-Phases-of-Price/)
5. [Inducement](https://www.tradingview.com/chart/BTCUSDT/x465BWKe-Trading-Roadmap-SMC-Course-Lesson-05-Inducement/)
6. [Multi-Timeframe](https://www.tradingview.com/chart/BTCUSDT/5sxkABK0-Trading-Roadmap-SMC-Course-Lesson-06-Multi-Timeframe/)
7. [Types of Liquidity](https://www.tradingview.com/chart/BTCUSDT/Jp7z5N0d-Trading-Roadmap-SMC-Course-Lesson-07-Types-of-Liquidity/)
8. [Building Liquidity](https://www.tradingview.com/chart/BTCUSDT/sj9sMqGT-Trading-Roadmap-SMC-Course-Lesson-08-Building-Liquidity/)
9. [Internal vs External](https://www.tradingview.com/chart/BTCUSDT/lcar6SOg-Trading-Roadmap-SMC-Course-Lesson-09-Internal-vs-External/)
10. [Sweep or Breakout](https://www.tradingview.com/chart/BTCUSDT/luKz7O8w-Trading-Roadmap-SMC-Course-Lesson-10-Sweep-or-Breakout/)
11. [Premium and Discount](https://www.tradingview.com/chart/BTCUSDT/jjbAlt9p-Trading-Roadmap-SMC-Course-Lesson-11-Premium-and-Discount/)

The code is `src/market_lab/core/smc_course.py`. The setup is
`strategies/setups/swing/smc_inducement_entry.py`. The measurement is
`scripts/measure_smc_course.py`. Claude sees it as the "SMC course read" block
(`dashboard_api/claude_routes.py::_smc_read`).

---

## Lesson 01 — What SMC Is and Isn't

**Where it comes from.** SMC adds no new discovery to older ideas. It adds a
vocabulary and a fixed order of questions:
- Dow (trends as higher highs and lows)
- Wyckoff (ranges where large operators build positions, and sweeps)
- supply and demand (order blocks)
- ICT (liquidity sweeps, FVGs, BOS)

**"Smart money" is a model, not a view of bank order books.** A large order
needs counterparties, and those gather where stops rest. The lesson cites
Osler (Journal of Finance, 2003): at an FX dealing bank, take-profits
clustered at round numbers and stops just beyond them. Her 2005 paper adds
that triggered stops can cascade.

**The three questions, in order:**
1. **Structure:** which way is it pointing?
2. **Liquidity:** where is the target?
3. **Zone:** where are the entry and stop?

SMC suggests a trade only when all three align. A zone that points against
the structure is a common source of losses.

**What it cannot do:**
- reveal institutional orders
- know the next direction
- replace sizing and risk management
- explain failures through "manipulation"

Write rules before the move: almost any chart can be explained afterwards.

Failed example: three lows near 20,000 were swept in November 2022 (FTX). The
day closed below them and there was no reversal, which is Osler's cascade.

**In market_lab:** the three questions set the order of the SMC course read
handed to Claude: structure lines first, then liquidity. Zones (Lessons 12+)
are not in it yet.

## Lesson 02 — Swing vs Internal Structure

**Definitions:**
- **Swing (external) structure:** the major highs and lows that started or
  ended a real leg. It sets **direction**.
- **Internal structure:** the smaller highs and lows inside each leg. It sets
  **timing**.
- **Lookbacks:** a swing point needs **20 bars on each side** that do not go
  beyond it, and an internal point needs **3**. Choose once and keep them
  fixed.

**Rules:**
- A pullback in an uptrend is an internal downtrend.
- An internal turn down usually starts a pullback, not a reversal.
- An internal turn back up times the re-entry.
- **The swing bias stays until a swing CHoCH. An internal signal never flips
  it on its own.**
- Swing and internal are relative: one timeframe's internal is another's
  swing.
- Before any counter-trend trade, name the swing point that must break.

**Failed setup:** a short on the 12 May 2025 internal turn-down (BTC 4h). It
looked right for hours, then the swing low held. The stop sat where a
continuing uptrend was likely to go.

> ⚠️ The page does not say whether internal breaks are judged on wicks or
> closes, and it uses 100,718 both as a swing low and as the pullback's
> internal lower low. market_lab judges both layers on closes.

**In market_lab:** `smc_course.run_layer(df, 20, "swing")` and
`run_layer(df, 3, "internal")` are two independent state machines. The swing
bias is read only from the swing layer.

## Lesson 03 — Protected Highs and Lows

**Definitions:**
- **Protected low (uptrend):** the lowest point between the swing high that
  was broken and the candle that broke it, which is the low the breaking move
  started from. A protected high mirrors it in a downtrend.
- **Weak high:** the latest high not yet broken, often the next target.
- **Internal lows:** timing only. Losing one does not change the trend.

**Rules:**
- **The protected low moves only on a new BOS.** A higher low without a BOS
  does not move it.
- **Use closes only.** A wick below the protected low is a warning, whatever
  its size. A close below it is a **CHoCH**.
- After a CHoCH, the new protected high is the highest point between the old
  protected low and the CHoCH candle. A BOS down then confirms the new trend.
- **Until that BOS, the new trend is a hypothesis.** A close back above the
  new protected high cancels it.

**Worked examples (BTC 4h):**
- **May 2025:** the protected low stepped 92,800 → 93,377 → 100,718, one step
  per BOS.
- **Wicks:** a 6,620-point wick on 10 October 2025 did not break structure;
  only the close counts.
- **October-November 2025:** a CHoCH on 16 October (close 108,549 under
  108,620), then BOS down on 4 and 13 November.

**Failed CHoCH:** on 22 June 2025 a close at 98,906 broke the 100,718
protected low. No BOS down followed. A close at 113,302 on 10 July went above
the 111,980 protected high and flipped the bias back up.

**In market_lab:** `run_layer` implements these rules exactly. Its events are
`BOS`, `CHoCH` and `CHoCH_failed`, and a `confirmed` flag sits on every bar.

This is a different level from `break_retest._protected_level` (the latest
"strong" swing), which the structural read now labels "strong swing" so the
two are not confused.

**Measured:** 65% of swing CHoCHs were confirmed by a BOS on daily bars
(n=215), and 73% on 4h (n=90). About one in three fails, so the lesson's
caution stands.

## Lesson 04 — The Phases of Price

**The three phases:**
- **Expansion:** large candles with little overlap, one BOS after another.
- **Pullback:** smaller candles against the leg, with the protected level
  intact.
- **Range:** both edges tested, returning to the middle.

**Measure:** efficiency = |net close-to-close move| ÷ the sum of the absolute
close-to-close moves. BTC 4h, October-November 2024:

| Phase | Efficiency |
|---|---|
| Range | 1% |
| Expansion | 48% |
| Pullback | 8% |
| Expansion | 55% |

The lesson gives **no thresholds**.

**Reading signals by phase:**
- **Expansion:** a BOS confirms; don't chase the fourth or fifth candle.
- **Pullback:** an internal turn is the timing signal.
- **Range:** edges hold liquidity, edge breaks often fail, and the middle is
  noise.
- One close outside a range is not an expansion. It needs follow-through.
- The phase is named on the timeframe the signal is read on.

**Failed breakout:** on 13 August 2025 BTC closed above 123,218, gained about
1%, and fell back into the range. A close under the protected low on 25
August flipped the bias.

**In market_lab:** `smc_course.efficiency` and `smc_course.phase`. The
thresholds are **ours, not the course's**:
- expansion: ≥ 40% efficiency over 10 bars, in the bias direction, with the
  extreme set in the last 3 bars
- range: ≤ 10% over 30 bars with no swing event in them

`giveback` is the share of the leg handed back, which the lesson suggests as
the measure of a pullback's health.

## Lesson 05 — Inducement

**Definition:** the first obvious liquidity a pullback runs into, above the
protected low. It takes one of two forms:
- the **first pullback low after a BOS**
- **equal lows**

It mirrors in a downtrend.

**Rules:**
- **Inducement versus protected low:** the protected low decides the trend.
  The inducement is only early support, and losing it changes nothing.
- **The better entry comes after it is taken:** a reaction deeper in the
  pullback that holds above the protected low, then an internal turn up.
  Invalidation is a close below the protected low.
- **In a strong expansion it is never taken.** Accept the missed entry.

**Entry A vs Entry B (BTC 4h):**
- **Entry A:** a long at the first pullback low with a stop just under it. It
  was stopped within hours.
- **Entry B:** waited for the inducement to be taken and a reaction at
  108,620 with an internal turn up. It entered at 110,338, stop 108,400,
  target 117,900, about 3.9R.

**Failed case:** the inducement was taken but no reaction formed. The bounce
stalled, and a close under the protected low changed the bias.

> ⚠️ No numeric tolerance for "equal lows" and no wick/close rule for
> "taken". market_lab: equal = within 0.1 × median ATR (the `core.liquidity`
> tolerance); taken = traded through (a wick counts), which is the lesson's
> wording.

**In market_lab:**
- `smc_course.inducement_at` finds the inducement.
- The setup `smc_inducement_entry` is Entry B, and the baseline
  `smc_first_pullback_entry` is Entry A.
- **Measured:**
  - With the course's stop, 95% of Entry A trades are stopped out, as the
    lesson says.
  - The course's entry wins 64%, but its target is close (median planned
    R:R 0.7), so it makes only +0.06R.
  - At an equal 1 ATR : 1 ATR, waiting wins 49% against 52%.
  - Waiting improves the hit rate, not the expectancy.

## Lesson 06 — Multi-Timeframe Analysis

**Each timeframe answers one question:**
- **Higher (daily):** which direction is allowed? This comes from the swing
  structure and the protected level.
- **Middle (4h):** where is it worth acting? A pullback that has taken the
  inducement, inside the zone between the inducement and the protected level.
- **Lower (1h):** when to enter, and where is the idea wrong? An internal
  break in the bias direction inside the zone.

Timeframes sit about a factor of five apart (Elder's Triple Screen). Not 1h
and 2h. Pick them before the session and keep them fixed.

**Conflict rule:** a lower-timeframe signal against the higher-timeframe
bias is not a trade. The higher timeframe usually wins. A stop beyond the
higher-timeframe protected level makes risk far too large: in the lesson's
example it was about 11,150 points against 2,360.

**Failed setup:** full alignment, and it still lost 1R. Alignment improves the
odds; it does not guarantee the outcome.

**In market_lab:** not built as a three-timeframe engine. The read is on the
daily frame, and `run_layer` works on any frame, so the 4h measurement uses
it directly. `core/cli/topdown.py` remains the repo's higher/lower-timeframe
alignment tool.

## Lesson 07 — Types of Liquidity

**Definitions:**
- **Liquidity:** resting stops and breakout orders beyond visible levels.
- **Buy-side:** above highs.
- **Sell-side:** below lows. Each is named for the orders resting there.

**Types:**
- swing highs and lows
- equal highs and lows (worked example about 0.1% apart)
- previous day and week highs and lows; one near equal highs or lows makes a
  **stacked pool**
- round numbers: take-profits at the number, stops just beyond it

**A pool is a possible target, not a promise.** Structure, not the pool
alone, decides the logical target. In the failed example, three daily highs
at about 87,300 were never taken.

**In market_lab:** this naming matches `core.liquidity` (ICT naming). Equal
highs and lows are pooled by `find_liquidity_levels`. Round numbers are not
modelled.

## Lesson 08 — Building Liquidity

Pools are **built while you watch**. "Liquidity grows with repetition." At
the third or fourth test, ask how many orders sit behind a level, not only
whether it holds.

**Build-ups:**
1. **Trendlines:** each higher low on one line stacks a stop. The cleaner the
   line, the more obvious the pool. It looks most convincing just before it
   breaks.
2. **Ranges:** liquidity builds on both sides at once. In the example, seven
   highs and five lows came within 500 points of the edges.
3. **Failed moves:** a wick above equal highs that closes back inside traps
   breakout buyers, and their stops add to the sell-side.

**A build-up shows where the fuel is, not which side goes first.** In the
example, the obvious sell-side was never taken and price broke out upwards.

> ⚠️ The page promises "four common build-ups" and names three. It gives no
> touch rule for trendlines and no "taken" rule; that test is deferred to
> Lesson 10.

**In market_lab:** range and failed-move pools are what `core.liquidity`
already marks (pool size for repeated tests, wick sweeps for failed moves).
Trendline liquidity is not modelled.

## Lesson 09 — Internal vs External Liquidity

**Definitions:**
- **Dealing range:** in an uptrend, from the protected low to the latest
  swing high. A downtrend mirrors it.
- **External liquidity:** beyond the range, from 20-bar swings.
- **Internal liquidity:** inside it, from 3-bar swings. "Many SMC traders"
  also count FVGs here; the lesson presents that as a common view, not its
  rule.

**How price alternates:** taking internal liquidity usually leaves the trend
intact (a pullback or a step). Taking external liquidity can end the move or
extend it.

**Timeframe dependence:** on a 4h chart, a close under 76,047 was a CHoCH.
On the 12h chart the same low was internal, and the uptrend held.

**Failed setup:** two highs came within 117 and 176 points of the external
buy-side and did not take it. An external pool in the trend's direction is a
common draw, not a certain one.

> ⚠️ The page's protected low moves between 62,275 and 74,968 across sections
> without saying the phase changed.

**In market_lab:** `smc_course.dealing_range` and `smc_course.pools`. Both
sides appear in the SMC course read.

## Lesson 10 — Sweep or Breakout

**Definitions:**
- **Sweep:** a wick beyond a level, then a close back inside.
- **Breakout:** a close beyond, and the next candles stay beyond.
- **Failed breakout:** a close beyond, then a close back inside soon after.

**Rules:**
- Structure breaks on a close.
- Judge a level with closes from **its own timeframe**.
- A wick is no signal until its candle closes.
- The first pullback after a breakout is its first test.

**Worked examples (BTC 4h):**
- **65,410:** first a sweep, then a 4h close at 68,554 whose pullback held at
  67,825.
- **80,394:** a 1h close below it was only a wick on the 4h chart.
- **84,352:** the close above failed two candles later.

> ⚠️ No candle count for "soon after", and no displacement or volume rule.
> market_lab: `accept_bars=2`, from the lesson's own examples (failure one to
> two candles later).

**In market_lab:** `smc_course.classify_break` returns sweep, breakout,
failed breakout, pending or untouched. `core.liquidity._find_sweep` judges
only the sweeping bar's own close, so it cannot see a failed breakout.

**Measured** (every first break of every pivot, with no structure filter):
- No outcome predicted the next 5 or 10 bars; all were about 50%.
- The exception runs against the reversal reading. After a daily 20-bar
  swing was swept, price continued in the sweep's direction 55% of the time
  (n=865).

## Lesson 11 — Premium and Discount

**Definitions:** in the dealing range (protected level to weak extreme), the
**50% line** is equilibrium. Above it is **premium**, below it **discount**.
Redraw the range on every new swing.

**Rules:**
- **Uptrend:** buy from discount.
- **Downtrend:** sell from premium.
- **Location sets reward-to-risk** for a fixed stop and target. Entry at 25%
  of the range is about 3:1, at 50% 1:1, at 75% about 1:3.
- The stop goes beyond the protected level, not inside the discount.

**The author's own count (BTC 4h, March 2022 to November 2026):**
- 74 pullbacks ended in a new BOS: 37 went past 50% and 37 did not.
- 21 reached the deepest 30%; 13 stopped in the shallowest 30%.
- 12h: 11 of 23.
- Conclusion: **premium and discount did not predict which trends continued;
  they set the entry price.**

**Failures:**
- Strong trends never reached discount.
- Discount buyers still lose when the protected low breaks (a smaller loss).

> ⚠️ The self-check refers to an "April example" the lesson does not contain.

**In market_lab:**
- `smc_course.dealing_range` uses the protected level to the weak extreme and
  a plain 50% line.
- `pd_array.compute_dealing_range` (the last leg only, with a ±5% equilibrium
  band) is left as it was for the `pd_zone` filter, whose measurements depend
  on it.
- **Replicated:** 225 of 451 pullbacks went past 50% on daily bars, and 74
  of 165 on 4h. The author found 37 of 74 on BTC, so his conclusion holds on
  our tickers.

---

## Cross-lesson themes

- **Closes decide; wicks warn.** Lessons 02, 03, 07, 08 and 10 all say it,
  and `smc_course` applies it everywhere.
- **"Confirmed" is a state, not a moment.** A CHoCH needs a BOS (Lesson 03),
  a breakout needs follow-through (Lessons 04 and 10), and an inducement needs
  a reaction (Lesson 05).
- **Every lesson carries a failed example.** The course's own data (Lesson
  11) undercuts one of the field's most repeated rules. That is why
  market_lab measures before it leans on any of it.
