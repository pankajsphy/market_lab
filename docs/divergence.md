# Divergence

Price and an oscillator disagreeing across two swing pivots. Implemented in
`core/divergence.py` over six oscillators, and measured before being believed.

## The four shapes

| | price does | oscillator does | reads as |
|---|---|---|---|
| **Regular bullish** | lower low | higher low | reversal up |
| **Regular bearish** | higher high | lower high | reversal down |
| **Hidden bullish** | higher low | lower low | continuation up |
| **Hidden bearish** | lower high | higher high | continuation down |

Regular is the trend running out of breath; hidden is the trend catching its
second wind after a pullback. The same geometry mirrored, arguing opposite
things — which is why `kind` is never collapsed into a single "divergence"
flag anywhere in this codebase.

**On CVD and OBV the vocabulary changes** because those are order flow, not
momentum. A regular divergence there is **exhaustion** — price made the new
extreme on less delta, so the move is out of fuel. A hidden one is
**absorption** — delta pushed harder and price refused, so someone is soaking
it up. `Divergence.reading` carries whichever applies.

## The oscillators

`rsi`, `macd` (the **line**, not the histogram — the histogram is a derivative
and crosses so often it diverges nearly everywhere), `cvd`, `obv`, `stoch`,
`mfi`. OBV, Stochastic and MFI were added for this; the rest already existed.

## What the measurements said

Three things, all on the 63-ticker watchlist, and the last two are the ones
that matter:

**1. Divergence is near-universal.** Over 730 daily bars, **62 of 63 tickers
showed a divergence on every one of the six oscillators**, and 40–67% had one
within the last 20 bars. "There is an RSI divergence" is close to always true
and separates nothing.

**2. Agreement separates rare from common.** Of every pivot pair with a
divergence: 38% appear on one oscillator alone, 24% on two, and only 9% on
five or more. So `agreement` is a real measure of how unusual a given
divergence is.

**3. Agreement is not an edge.** This was the design's central assumption and
the measurement does not support it. Backtested on the intraday horizon:

| oscillators agreeing | filled trades | win rate |
|---|---|---|
| 1 | 640 | 48.8% |
| 2 | 600 | 48.5% |
| 3 | 490 | 48.8% |
| 4 | 327 | 49.5% |
| 5 | 176 | 50.6% |

1.8 points for 72% of the sample — inside noise. The standard advice to
confirm a divergence with a second indicator is not supported on these names.

**And divergence alone has no edge either.** `rsi_divergence_reversal` through
the probability sweep: swing 51.9% on 208 filled (+0.03 avg R); intraday 48.8%
on **640 filled** — a genuinely large sample — with −0.06 avg R. A coin flip.

The setup stays registered. "This well-known signal does nothing on these
names" is a result worth being able to re-measure, not a reason to delete the
code.

## Known limitations, all deliberate

- **Pivots are highs and lows; oscillators come off the close.**
  `find_swings` marks a swing high at the bar's `high` while RSI is computed
  from `close`, so the comparison mixes sources. Every charting package does
  the same, and comparing closes at the pivot bars instead would stop matching
  what a trader sees on screen.
- **Confirmed late.** `find_swings` centres its window, so the second pivot is
  not identifiable until `lookback` bars after it printed. `bars_since`
  carries that lag and no surface reports a divergence without it. The
  registered setup dates its level at the bar the divergence became
  *knowable*, never at the pivot.
- **CVD is inferred, not true order flow.** `volume_delta` estimates delta
  from where the close sits in the bar's range; there is no bid/ask feed. Real
  absorption reads want real delta, so the exhaustion/absorption wording is
  being applied to an approximation.
- **Two traces, not one line.** A divergence line cannot span the price panel
  and the oscillator panel — Plotly confines shapes to their row, the same
  limit `plotly_charts.apply_crosshair` documents for the vertical spike. The
  price leg and the oscillator leg are drawn separately with identical
  x-coordinates and matching colour.
- **Stochastic, MFI and OBV have no subchart panel**, so their divergences
  draw the price leg only.
- **The screener's divergence points sit on top of the original 100**, taking
  the cap to 110, rather than being carved out of the other four components —
  rescaling those would silently change every score already in `screener.db`.
