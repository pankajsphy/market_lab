# Session VWAP Profile & Candle Delta (BigBeluga)

Port notes and measurements for `core/vwap_band_profile.py`.

The script draws three things. Two are new to this repo and one turned out to
be a rule it had already measured and rejected.

## What it actually anchors on

"Session" is misleading. The script's auto-timeframe table targets **~200
candles per period**, which on daily bars is **seven months** — so a year of
daily data draws two profiles, not 250. The table, reproduced verbatim in
`pine_anchor_timeframe`:

| chart | anchor | | chart | anchor |
|---|---|---|---|---|
| 1 min | 200 min | | 2 h | 2 weeks |
| 5 min | 720 min | | daily | **7 months** |
| 15 min | 2 days | | weekly | 48 months |
| 1 h | 1 week | | monthly | 240 months |

Verified against the intent: every row lands between 100 and 200 bars per
period on a 400-bar frame.

### The trap this cost

`DatetimeIndex.to_period` accepts a multiplied alias and then **ignores the
multiplier**. Over 400 daily bars:

| call | groups | what you asked for |
|---|---|---|
| `to_period("M")` | 14 | monthly |
| `to_period("7M")` | **14** | 7-monthly — silently identical to monthly |
| `to_period("2D")` | **400** | 2-daily — one group per bar |
| `pd.Grouper(freq="7ME")` | 3 | 7-monthly, correctly |

Nothing raises. `indicators._period_groups` used `to_period`, so a 7-month
anchor would have reset monthly and every band, bin and POC on the chart
would have been wrong by a factor of seven, invisibly. `_period_groups` now
**refuses** a multiplied alias and points at `vwap_bands(groups=...)`, which
takes pre-built `pd.Grouper` labels. Existing callers only ever pass
`D`/`M`/`Y`/`None`, so the guard is a no-op for them — pinned by a test.

## The profile

Bins span the **VWAP bands**, not the price range, so a bar closing outside
them contributes nothing. Volume is smeared with a triangular kernel (50% into
the bar's own bin, 25% into each neighbour) while the **bull/bear candle
counts are not** — a candle closed in exactly one bin, and that integer pair
is the "Candle Delta".

**How much the band-bounding actually bites, measured on 380 days of daily
bars across 8 tickers:** a median of **98.9%** of each period's volume closes
inside the bands. So at the script's own anchor the bound is very nearly a
no-op — it only bites on volatile names (TSLA's oldest period: 87.9%). Worth
knowing before reading the bins as a filtered distribution; mostly they are
just a distribution.

### One ambiguity the source does not resolve

`binStep = (upper - lower) / binCount` is cut from bands that are still
accumulating, so binning as-you-go and binning against the period's final
bands give different answers, and the script does not say which it means.
This port computes each period once from its **closing** bands and flags the
in-progress period with `complete=False`, because its bins and POC still move.
`core/periods.py` already states the position: a reference level taken from an
unfinished period is a level that can move after you have acted on it.

## The signal, measured

The triangles fire when a bar trades beyond a band and closes back **inside**
it. `vwap_band_fade` already existed and fires when a bar *closes outside* —
same anchor, same level, opposite reading of the same bar. Rather than
register a near-duplicate setup (the rule `initial_balance_failure` and
`docs/opening_range.md` both state), the rejection reading became
`trigger="failed_probe"` on the existing detector, defaulted off.

63 tickers, four arms each adding one clause to the last, judged on the Wilson
lower bound. No thin samples anywhere — median 47–126 trades per ticker.

**intraday, 15min**

| arm | n | win | lb | avg R @0 | avg R @5bp |
|---|---|---|---|---|---|
| `close_outside` (default) | 6074 | 50.2% | 48.9% | +0.000 | −0.193 |
| `failed_probe` | 6952 | 50.2% | **49.0%** | +0.002 | −0.185 |
| `+probe 0.25 ATR` | 3556 | 49.1% | 47.5% | −0.020 | −0.214 |
| `+cooldown 10` | 2833 | 49.5% | 47.6% | −0.012 | −0.210 |

**scalp, 5min**

| arm | n | win | lb | avg R @0 | avg R @5bp |
|---|---|---|---|---|---|
| `close_outside` (default) | 3047 | 51.0% | **49.3%** | +0.021 | −0.272 |
| `failed_probe` | 2990 | 48.5% | 46.7% | −0.029 | −0.311 |
| `+probe 0.25 ATR` | 2188 | 48.1% | 46.0% | −0.038 | −0.345 |
| `+cooldown 10` | 1941 | 47.7% | 45.5% | −0.046 | −0.364 |

**The rejection reading is not a second edge.** On 15-minute bars it is
indistinguishable from the extension reading (49.0% vs 48.9% lower bound,
+0.002R vs +0.000R); on 5-minute bars it is clearly worse (46.7% vs 49.3%).
Intraday needs **54.5%** to break even at 5bp, so neither reading pays.

Two details worth keeping:

- **The probe filter makes it worse, not better.** Requiring the bar to trade
  0.25 ATR beyond the band before the rejection counts drops ~half the trades
  and lowers the lower bound on both horizons. This is the same shape as the
  ORB momentum gate in `docs/opening_range.md`: a plausible quality filter
  that costs sample and buys nothing.
- **The cooldown does not rescue it either**, which rules out "the signal is
  fine, it just fires too often".

The default stays `close_outside` with both filters off. Not because it is
better — it is a coin flip too — but because every row in `setup_stats` is a
measurement of that rule and the table has no column recording which detector
version produced it.

## Not ported

Colour, width and offset inputs; the real-time redraw machinery and
`maxSessions` drawing budget (Pine object-limit management, not market
information); and the bin bar length `max(1, round(vol/maxVol * 30))`, which
is measured in chart bars — the renderer here scales bins as a fraction of
their own period's width, which behaves better when periods differ in length.

Bin labels are capped to the last 2 periods and their 12 heaviest bins: with
`auto_bin_count` at 250 bins, six periods would put 1,500 annotations into a
figure that is serialised to JSON on every chart request.
