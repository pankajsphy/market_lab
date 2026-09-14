# Neural Weight Oscillator (Zeiierman)

A port of Zeiierman's TradingView indicator, and a measurement of it.
`core/neural_weight_oscillator.py`, drawn as the **Neural Weight Oscillator**
subchart, with `nwo_reversal` registered so the signal dots can be measured.

## How the author says to use it

From the published description: the oscillator runs 0–100 with 50 neutral;
above 50 is bullish pressure, below 50 bearish; above 70 is "strong bullish
expansion", below 30 "strong bearish pressure"; and beyond 80 / 20 are
exhaustion zones where "reversals become more likely". Three components —
Trend, Mean Reversion, Momentum — are combined by a Best-Worst Method
weighting the trader controls, and an "Adaptive Neural Training Layer"
"adjusts learned weights over time to amplify high-performing features."

## What reading the source actually shows

Five things, none of which are in that description.

**1. At the shipped weights it is two-thirds trend.** Solving the BWM at the
defaults (Best = Trend, Worst = Momentum, ratios 1/3/6 and 6/3/1) gives

| component | weight |
|---|---|
| Trend | **0.635** |
| Mean Reversion | 0.259 |
| Momentum | 0.106 |

A tool named and sold for reversals is a trend oscillator by construction. Its
reversal character lives entirely in the `<30` / `>70` gate on the *signals* —
which is why the chart draws those two lines solid and the 20/80 extremes
dotted.

**2. The signal dots are three conditions, and the description mentions one.**

```pine
bullSignal = ta.crossover(osc, signalLine) and osc < 30 and bullSweep
```

Neither the zone gate nor the sweep appears in the author's write-up. The
`alertcondition` text is also simply wrong — it reads *"crossed above signal
line above 50"* where the code requires `osc < 30`.

**3. The "sweep" does not sweep a ten-bar low.**

```pine
bullSweepNow = low < low[10] and close > low[10]
```

`low[10]` is the low of the **single bar ten bars ago**, not
`ta.lowest(low, 10)`. It is a reclaim of one arbitrary reference bar. The
practical effect is that in a flat market sitting just under the level of ten
bars ago the condition re-fires every bar and the gate never closes —
measured, **the gate is open on 66.6% of bars** (median across 63 tickers).
The reading the phrasing usually implies is open on 81.6%. Neither is much of
a filter. Both ship as `sweep_mode="literal"` / `"rolling"`.

**4. "Neural" is a three-input linear model.** `pred = w·[trend, mean,
momentum] + b` — no hidden layer, no nonlinearity — fitted with Adam against a
Huber loss, twenty gradient steps per bar over the twenty largest
volatility-normalised moves in a 150-sample buffer. It is online linear
regression on outliers.

**5. The components are not independent, which BWM assumes.** `mean_reversion`
carries `0.5·(100−rsi)` and `momentum` carries `0.35·rsi`, so at the default
weights `d(osc)/d(RSI) = −0.130 + 0.037` — **the momentum term cancels 29% of
the mean-reversion term.** And `trendSlope` and the momentum component's
`emaMomentum` are the same quantity `(emaFast − emaFast[1])/atr` under two
normalisations.

Also dead in the source and not reproduced as dead here: `bwmError`, the BWM
consistency error, is computed and never read, so a self-contradictory
Best/Worst setup silently yields best-fit-to-nonsense weights. The port
returns it. And `bwmSolve` is a closed-form geometric approximation, **not**
Rezaei's minimax Best-Worst Method that it is named after.

## What the adaptive layer actually does

The obvious reading of the defaults is that it barely matters: the line blend
is capped at `0.30 × 1 × 0.25 = 0.075`, worth 7.5 oscillator points. **That
reading is wrong, and I made it before measuring.** The learned weights reach
the oscillator by a *second* path — the feature amplifiers, confined to
`[0.70, 1.30]` — worth up to `0.30 × 50 × Σweights = 15` points more.

Measured across the watchlist on daily bars, training moves the line by a
**median of 4.6 points and a maximum of 16.3**, and changes the signal count
by a median of 2 dots per ticker. It is not a rounding error.

**It also makes the indicator irreproducible.** The trained state carries from
whatever bar the frame begins at, so the same dates computed from a shorter
frame differ by a **median of 3.4 oscillator points**. A value that moves when
you change the lookback is not a function of the data. `use_training=False` is
the reproducible configuration, and it is what the chart panel uses.

## The measurement: no edge, and the filters make it worse

63 tickers, both horizons, one condition removed at a time.

**Swing (daily)**

| variant | filled | win rate | avg R |
|---|---|---|---|
| **as shipped** (all three conditions) | 456 | **48.2%** | −0.030 |
| no zone gate | 1,632 | 49.9% | −0.001 |
| rolling sweep instead of literal | 389 | 44.5% | −0.105 |
| no sweep gate | 771 | 47.9% | −0.038 |
| crossover only | 2,609 | 49.8% | −0.003 |
| training off | 472 | 46.4% | −0.070 |
| **nothing but the line** | 2,014 | **50.0%** | +0.001 |

**Intraday (15-minute)**

| variant | filled | win rate | avg R |
|---|---|---|---|
| **as shipped** | 2,943 | **47.5%** | −0.044 |
| no zone gate | 9,340 | 49.5% | −0.007 |
| rolling sweep | 2,368 | 48.2% | −0.030 |
| no sweep gate | 4,743 | 48.5% | −0.022 |
| crossover only | 14,661 | 50.1% | −0.021 |
| training off | 3,374 | 49.4% | −0.010 |
| **nothing but the line** | 11,992 | **50.3%** | −0.023 |

**Every configuration is a coin flip** — 44.5% to 50.3%, expectancy at or
below zero on both horizons — and this is not a thin sample: the unfiltered
variant alone is 14,661 intraday trades.

**The shipped configuration is the worst of them.** Adding the zone gate and
the sweep to a bare crossover moves swing 49.8% → 48.2% and intraday
50.1% → 47.5%. The two conditions the author's description omits are the two
that hurt. Nothing here survives the cost analysis in
`docs/research_rigour.md` either — swing breakeven at 1:1 R is 50.9% at 5bp,
and the best variant reaches 50.0% gross.

**A null result on a 14,000-trade sample is worth more than a positive one on
100.** This is not "the indicator needs tuning"; the ablation removed every
condition in turn and no arrangement of them produced an edge.

## Why it is still in the repo

Because a measured null is an asset. The chart panel is honest about what the
oscillator is — a trend reading under an unusual normalisation — and the Ask
Claude block carries the null so the assistant cannot present a dot as a
reason to act. The setup stays registered so the claim can be re-measured
rather than re-argued.

## Reproducing it

```
python scripts/measure_nwo.py --gates --training --ablate --horizon swing
python scripts/measure_nwo.py --ablate --horizon intraday
```

## Ported and not ported

Ported: the three component scores, the BWM solve *and* its consistency error,
the training layer (memory, Huber, Adam), the amplifiers and line blend, the
oscillator, signal line, histogram, and both signal conditions.

Not ported: the BWM guide table, the gradient fills, every colour input — the
chart layer owns presentation. Pine's `ta.ema` seeds from an SMA of the first
`length` values while this uses the repo's `indicators.ema`, so the first bars
of each EMA differ before converging.
