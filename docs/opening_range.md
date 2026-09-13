# Opening range breakouts

BigBeluga Market Concepts **lesson 17**, implemented as
`core/opening_range.py` and surfaced as the "Opening Range (ORB)" chart
indicator and an Ask Claude block.

## What was already here

Most of the lesson, as it turned out. The repo had **two** opening-range
setups before this:

- `strategies/setups/intraday/opening_range_break_retest.py` — the break,
  entered on a retest of the broken edge, with the range width already gated
  by ATR (which is the measurable part of "Tokyo isn't New York").
- `strategies/setups/intraday/initial_balance_failure.py` — the failed break,
  faded back into the range. Its docstring already argues why the successful
  extension is not measured twice under two names.

So no third setup was registered. `initial_balance_failure` warns in as many
words that "measuring the same rule twice under two names would put a
duplicate column in the probability table rather than a second piece of
evidence", and a break-entry setup would have been exactly that.

What the lesson genuinely added is **one testable claim**, and a shared
primitive neither existing setup exposed.

## The primitive

`core/opening_range.py` gives the range, the break and the failure as objects
rather than inline arithmetic in two setups:

```python
find_opening_ranges(df, *, minutes=30, atr=None) -> list[OpeningRange]
find_opening_range_breaks(df, *, minutes=30, atr=None, min_momentum_atr=0.10)
```

Each of the lesson's four named mistakes is a line of code:

| Mistake | Where it is prevented |
|---|---|
| "Entering the break too early — let the range form fully" | no break is reported before `formed_at` |
| "Chasing weak breaks without momentum" | `momentum_atr` / `decisive` |
| "Placing stops inside the range instead of beyond it" | `stop` is the opposite edge, with no parameter to tighten it |
| "Ignoring session context — Tokyo isn't New York" | `width_atr`, the part that survives on a single-session market |

Three further decisions:

- **A break is a close beyond the edge, never a wick.** The lesson's whole
  complaint about fake-outs is moves that don't hold, and a wick through the
  edge is that by definition.
- **Only the first break of a session.** A day that breaks up, fails, then
  breaks down has one opening-range story; reporting each reversal as a fresh
  breakout would turn a choppy session into a run of signals.
- **The bar count follows the frame's own spacing.** 30 minutes is two bars on
  a 15-min frame and six on a 5-min one; hardcoding either would silently
  measure a different range on the other. On daily bars a "first 30 minutes"
  is the whole session, so both functions return `[]` rather than handing back
  the day's own range dressed as an opening range.

**`momentum_atr` is `None`, not `0.0`, when ATR is not yet computable.** This
was a real bug found by a test: during a frame's warm-up every break graded as
"drifting", so a momentum filter silently dropped every early session for a
reason that had nothing to do with the market. An ungradeable break is now not
excluded by a threshold it cannot be judged against.

## The measurement: the claim does not hold

*"The cleanest breakouts have real momentum behind them. A slow, drifting
break is often a fake-out."* This is the one testable thing lesson 17 adds, so
it was tested. 62 watchlist tickers, 15-min bars, 1,964 gradeable breaks.

**The first answer looked like a confirmation, and was wrong.** Grading a
break by whether price closed back inside the range gives a clean monotone
gradient, significant at z = 5.9:

| momentum (ATR past the edge) | n | closed back inside |
|---|---|---|
| <0.05 | 130 | 86.9% |
| 0.05–0.10 | 146 | 83.6% |
| 0.10–0.20 | 323 | 77.7% |
| 0.20–0.40 | 507 | 71.4% |
| >0.40 | 858 | 61.8% |

**But that comparison is close to arithmetic.** "Failed" means price returned
inside the range, and a bar that closed 0.05 ATR past the edge is 0.05 ATR
from getting back in, while one that closed 0.50 ATR past needs ten times the
move. The definition of failure is mechanically coupled to the definition of
momentum, so the gradient is largely measuring the same quantity twice.

**Controlled — adversity as a fixed distance from the entry, identical for
every break — the effect disappears:**

| momentum | n | 0.5 ATR against entry | 1.0 ATR against entry |
|---|---|---|---|
| <0.05 | 130 | 79.2% | 56.9% |
| 0.05–0.10 | 146 | 80.8% | 56.8% |
| 0.10–0.20 | 323 | 74.6% | 57.0% |
| 0.20–0.40 | 507 | 77.7% | 56.4% |
| >0.40 | 858 | **83.0%** | **65.3%** |

No gradient, and at the extreme it reverses: the most decisive breaks take the
*worst* adverse excursion. And on what a trader actually collects:

| momentum | median favourable | median adverse | favourable > adverse |
|---|---|---|---|
| <0.05 | 0.98 | 1.14 | 47.7% |
| 0.05–0.10 | 1.07 | 1.20 | 51.4% |
| 0.10–0.20 | 1.22 | 1.18 | 50.5% |
| 0.20–0.40 | 1.17 | 1.21 | 48.3% |
| >0.40 | 1.17 | 1.42 | **43.8%** |

Median adverse excursion *rises* with momentum, which makes sense once stated:
closing far beyond the edge means entering at a worse price with more room to
give back.

**So the claim is refuted on these names**, and the earlier reading of it in
this repo — "true about failure, just not tradeable" — was the artifact, not a
finding. It has been corrected everywhere it was asserted.

This also explains the setup result more simply than the story first told
here. Gating `opening_range_break_retest` on momentum moves it 49.0% → 50.4%
across the whole sweep, not because the retest entry cleverly selects for the
failure case, but because momentum was never predictive of anything to begin
with.

| min_momentum_atr | filled | win rate | avg R |
|---|---|---|---|
| 0.00 (default) | 2,057 | 49.0% | −0.022 |
| 0.10 | 1,909 | 48.4% | −0.033 |
| 0.35 | 1,503 | 50.4% | +0.002 |

The parameter stays, defaulted to `0.0` so nothing already measured moves. It
exists so the claim can be re-measured, the same reason `min_agreement`
survives on the divergence setup.

**What does survive:** a break fails — in the plain, back-inside-the-range
sense — around two-thirds of the time on these names regardless of how it
broke. That is consistent with `initial_balance_failure`, the fade, being the
better-founded of the two trades the lesson describes, and it is why the chart
marks failures and the prompts call a failed break the common outcome rather
than the exception.

**A note on method, since it nearly went the other way.** The first write-up of
this lesson reported the naive table as the lesson being true. It was caught
by asking whether the result could be produced by the definitions alone —
which, here, it almost entirely was. Any "X predicts failure" result where
failure is measured as a return to a level should be checked against a
distance-from-entry definition before it is believed.

## Reproducing it

```
python scripts/measure_opening_range.py
```
