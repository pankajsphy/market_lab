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

## The measurement, which splits

Both halves matter and they point opposite ways. 62 watchlist tickers, 15-min
bars.

**The lesson's claim is true about failure.** *"A slow, drifting break is often
a fake-out"*:

| break | count | failed (closed back inside) |
|---|---|---|
| decisive (≥0.10 ATR past the edge) | 4,607 | **65.7%** |
| drifting (<0.10 ATR past the edge) | 978 | **79.4%** |

13.7 points on 5,585 breaks, in exactly the direction the lesson says.

**But filtering on it does not make the break tradeable.** The same momentum
gate applied to `opening_range_break_retest`:

| min_momentum_atr | filled | win rate | avg R |
|---|---|---|---|
| 0.00 (default) | 2,057 | 49.0% | −0.022 |
| 0.05 | 1,985 | 48.5% | −0.030 |
| 0.10 | 1,909 | 48.4% | −0.033 |
| 0.20 | 1,762 | 48.6% | −0.031 |
| 0.35 | 1,503 | 50.4% | +0.002 |

A quarter of the trades discarded for 1.4 points — inside noise.

**Why both can be true.** That setup enters on the *retest* of the broken
edge, and a drifting break that fails is precisely one that comes back to the
edge. The retest entry is already selecting for the case the momentum gate
would exclude. Momentum predicts failure without making the break tradeable
through this entry, and any surface reporting the first table without the
second would be selling an edge that is not there.

The parameter stays, defaulted to `0.0` so every measurement already stored
against that key remains comparable. It exists so the claim can be re-measured,
the same reason `min_agreement` survives on the divergence setup.

**The wider result worth noticing:** a break fails roughly two-thirds of the
time on these names. That is consistent with `initial_balance_failure` — the
fade — being the better-founded of the two trades the lesson describes, and it
is why the chart marks failures and the prompts call a failed break the common
outcome rather than the exception.

## Reproducing it

```
python scripts/measure_opening_range.py
```
