# Channels, wedges and trendlines

BigBeluga Market Concepts **lesson 18**, implemented as `core/channels.py`,
drawn as the **Channel / Wedge** overlay, with `channel_break` registered.

## Why this is not `core/trendlines.py`

`trendlines.py` takes the convex hull of the lows and highs and then
constrains support to be non-descending and resistance to be non-ascending.
Those constraints are right for what it does — they guarantee a line no bar
has closed through, extended safely to the last bar — but together they mean
**it can only ever express a converging pair.** An ascending channel (both
lines sloping up) and a descending channel (both down) are structurally
unrepresentable there, and two of the lesson's three channel types are exactly
those.

The two also answer different questions. A hull edge is the most extreme line
never violated; a fitted line is the one the most pivots actually *touch* —
which is what "three or more clean touches" asks for and what a hull cannot
count.

## The measurement

Walk-forward over 63 tickers on daily bars: the pattern is fitted only on bars
up to each point, and the break looked for strictly after. That matters,
because the lines rest on pivots *including the pattern's most recent one*, so
a channel fitted on a whole frame "predicts" breaks inside its own span.
1,163 patterns, 1,037 of which broke.

### The lesson's directional claim is true — and misattributed

| pattern | n | broke up | broke down |
|---|---|---|---|
| ascending channel | 308 | 30.5% | **69.5%** |
| **rising wedge** | 179 | 34.1% | **65.9%** |
| symmetrical triangle | 218 | 53.2% | 46.8% |
| **falling wedge** | 112 | **74.1%** | 25.9% |
| descending channel | 117 | **83.8%** | 16.2% |
| broadening | 75 | 60.0% | 40.0% |
| horizontal | 28 | 53.6% | 46.4% |

The lesson singles out wedges — a rising one "often bearish (usually breaks
down)", a falling one "often bullish". **Both hold**, and not marginally:
z = 4.25 and z = 5.10 against a coin flip.

**But the patterns the lesson gives no bias at all do it harder.** An
ascending channel breaks down 69.5% of the time against the rising wedge's
65.9%; a descending channel breaks up 83.8% against the falling wedge's 74.1%.

And the control settles it: a **symmetrical triangle** — converging with no net
slope — is 53.2% / 46.8%, which is nothing. Convergence without slope produces
no bias; slope without convergence produces the strongest bias in the table.

**So the slope predicts the break, not the wedge's compression.** That is also
the mechanically unsurprising answer: a rising support line climbs into price
and must eventually be closed below, and the faster it climbs the sooner. The
lesson credits the pattern's tightening for an effect its tilt is producing.

### "The tighter the pattern, the more explosive the resolution" — no

| | n | median excursion after the break |
|---|---|---|
| converging (wedge) | 509 | 3.20 ATR |
| parallel-ish (channel) | 528 | 3.29 ATR |

Identical, marginally the wrong way.

### "Wait for at least 3 touches" — no benefit

| min touches per line | patterns | target hit | failed within 10 bars |
|---|---|---|---|
| 2 | 1,398 | 41.4% | 46.2% |
| 3 (the lesson's rule) | 1,163 | 40.5% | 48.2% |
| 4 | 485 | 39.7% | 50.6% |

More touches is slightly *worse* on both measures. The qualification rule does
not qualify anything.

### The measured move is not the typical outcome

Only **40.5%** of breaks reach a full channel height, and **48.2%** close back
inside within ten bars. The lesson says breakouts "typically produce a full
measured move"; a minority do. The target still ships in `metadata` as a
projection, labelled with its hit rate.

## And yet the break does not trade

This is the part to hold alongside the 65.9% / 74.1%. Through the probability
sweep with the repo's generic 1 ATR stop and target, `channel_break` on the
lesson's own wedges:

| setup | tickers | filled | win rate | Wilson LB | avg R |
|---|---|---|---|---|---|
| `channel_break` | 59 | 261 | **46.7%** | 40.8% | **−0.068** |

**Knowing which way a pattern resolves is not the same as the resolution being
tradeable.** The direction is genuinely predictable; the follow-through is
not, because nearly half of breaks close back inside within ten bars. A 66%
directional hit rate and a 47% win rate at 1:1 are both true of the same
events.

That is the second time this repo has caught a true-sounding claim that does
not survive as an entry, and the reasons differ: lesson 17's momentum gate was
an *artifact of its own definition*, while lesson 18's direction is real and
simply does not pay at this exit.

## What ships

- `find_channel(df)` → one pattern, not a list. The lesson's own advice is
  that "the cleanest patterns are the ones you can spot in three seconds", and
  a detector returning every line that fits something is the "lines that
  require force to fit" mistake in another form.
- `Channel.knowable_at` — the last defining pivot plus `find_swings`' lag.
  Nothing before it is a tradeable break, and the overlay does not draw the
  lines back across the pattern's own span.
- `find_channel_break` → a **close** through either line, never a wick, with
  the measured-move target and whether it landed.
- `channel_break` setup with a `kinds` parameter, so "is it the wedge or the
  slope?" can be re-measured rather than re-argued.

## Reproducing it

```
python scripts/measure_channels.py --claims --touches --horizon swing
python scripts/run_probability_sweep.py --setups channel_break --horizons swing
```
