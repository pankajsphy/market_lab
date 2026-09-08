# ASIC short positions

The only public per-security short-interest series for the ASX, and the one
dataset in this repo that describes *positioning* rather than price or
narrative. Implemented in `data/asic_shorts.py`, surfaced in the Analysis
page's research context, and filled by `scripts/refresh_asic_shorts.py`.

## The feed

ASIC requires short sellers to report their positions and publishes one CSV
per trading day:

```
https://download.asic.gov.au/short-selling/RR{YYYYMMDD}-001-SSDailyAggShortPos.csv
Product, Product Code, Reported Short Positions,
Total Product in Issue, % of Total Product in Issue Reported as Short Positions
```

About 771 products per report, ~45KB, plain CSV. Cached under
`scripts/outputs/asic_shorts/` (gitignored), with a consolidated
`history.parquet` built from them — a past date's file never changes, so the
cache is permanent and the download happens once.

## Four properties that will mislead anyone who treats this as a quote

1. **It runs four business days behind.** The file named for a date holds the
   positions *as at* that date, published four business days later. There is
   no way to make it current. Every result carries `report_lag_days`, and the
   digest block states the report date every time — a reading presented
   without it reads as today's positioning, which it never is. "Are shorts
   covering now?" is a question this feed cannot answer.

2. **A missing report answers 404 with a full HTML error page.** ~100KB of
   markup that passes every size check and that `read_csv` will happily turn
   into a DataFrame rather than raise. The status code is the only usable
   signal. This is the failure the module is built around and the test that
   earns its keep.

3. **"Reported short positions" is not securities-on-loan.** It is what short
   sellers self-report under the ASIC regime. The two usually track and can
   disagree.

4. **Absence is not zero.** Only products with a reported position appear, so
   a code missing from the file means nothing was reported — a different claim
   from nothing being short. `short_position` returns `None`, never `0.0`.

Codes are ASX-native and carry no `.AX`; `is_asx` gates every entry point,
because a bare `ZIP` is also a US ticker (ZipRecruiter) and guessing would
attach Australian short interest to an American company.

## What "high" means, measured

Across all 771 products in the 2026-09-02 report:

| | short % |
|---|---|
| median | 0.29% |
| 75th pct | 1.50% |
| 90th pct | 4.32% |
| 95th pct | 7.20% |
| 99th pct | 11.13% |
| max | 29.52% |

Only **63 products (8.2%) are above 5%** and **16 (2.1%) above 10%**. So a
level is meaningless in isolation — 3% sounds small and is top-15% on the ASX.
That is why `ShortPosition` carries `rank` out of everything reported that day
and the digest never quotes the percent alone.

## Does it predict anything? Not demonstrably, on this sample

Measured the way this repo measures everything else, and reported as it came
out. Watchlist ASX names, one observation per name per report date, forward
20-trading-day return — started **four business days after the report date**,
since that is the first moment the number is public and anything earlier is
lookahead. 3,589 observations across 13 names, 2025-07 to 2026-08, baseline
mean +5.86% / median +1.69%.

By **level**:

| short % | n | mean | median | win% |
|---|---|---|---|---|
| <1% | 1223 | +12.33% | +3.77% | 57.7% |
| 1–3% | 819 | +0.33% | −1.30% | 45.2% |
| 3–5% | 347 | −1.26% | −4.81% | 44.1% |
| 5–10% | 807 | +5.93% | +4.87% | 59.4% |
| >10% | 393 | +3.44% | +3.17% | 52.9% |

Not monotonic in either direction — the worst bucket is in the middle and the
second-best is 5–10%. That is the shape of a few individual names' trajectories,
not an effect.

By **one-month change**:

| change | n | mean | median | win% |
|---|---|---|---|---|
| falling most | 826 | +4.07% | +2.72% | 55.2% |
| falling | 826 | +9.38% | +0.16% | 50.2% |
| rising | 825 | +4.53% | +1.66% | 55.6% |
| rising most | 826 | +1.80% | −2.39% | 46.7% |

The only reading worth anything is the weak one at the extreme: the
fastest-rising quartile is the only bucket with a negative median and a
sub-50% hit rate. Consistent with shorts adding ahead of weakness, and nothing
more than consistent.

**The caveat is larger than the result.** 20-day forward windows on daily
observations overlap ~95%, so those counts are nothing like independent — the
effective sample is 13 names over 14 months. Do not treat any row above as a
rate. Short interest is context for a thesis, not a signal to trade.

## Surfaces

- **Analysis page → Ask Claude.** `_shorts` adds level, rank, 1w/1m/3m change
  in percentage points, and the percentile of its own history. Silent on US
  tickers rather than announcing its own absence on every American name. The
  research prompt carries the qualifying paragraph: stale by construction,
  level and direction are separate readings, and a crowded short side is fuel
  for a squeeze *and* confirmation of the bear case — never bullish or bearish
  on its own.
- **Analysis page panel.** `ShortInterest.tsx` sits beside the word cloud:
  level, rank, the 1w/1m/3m change colour-coded by direction, the percentile,
  and the report date with its staleness on every render. Renders nothing at
  all for a US ticker. Its **Refresh** button is the only control in the app
  that downloads.
- **`scripts/refresh_asic_shorts.py`.** Tops up the cache and prints the
  watchlist ranked by short interest; `--market` prints the most-shorted
  products instead; `--days 400` backfills a year.
- **A daily launchd job**, `com.marketlab.asic-shorts`, running the script at
  09:00 local with `--days 30`. The plist lives in `~/Library/LaunchAgents/`;
  logs go to `scripts/outputs/logs/asic_shorts.{log,err}`. The 30-day window
  is deliberate slack: a Mac asleep for a fortnight still catches up in one
  run. `launchctl unload ~/Library/LaunchAgents/com.marketlab.asic-shorts.plist`
  stops it.

### Routes

`GET /api/shorts?symbol=` reads cache only and is instant. `POST
/api/shorts/refresh?days=` is the one path that downloads, bounded to 800
days. The read/write split is enforced by test: a page load must never be
able to trigger hundreds of requests.

Nothing else downloads these reports. `short_history` reads cache only and
never fetches — a page render must not be able to trigger hundreds of
downloads — so if the history looks thin, the refresh script was not run.

## Watchlist, 2026-09-02

```
ticker      short%   rank      1w      1m  pctile
DRO.AX      15.71%     2/771 -0.14pp +0.64pp    97
ZIP.AX      12.51%     4/771 +1.73pp +4.93pp    98
4DX.AX      12.32%     5/771 +0.03pp -0.66pp    84
PLS.AX      11.25%     8/771 +0.14pp +1.35pp    99
WTC.AX       9.30%    20/771 +0.48pp +1.02pp   100
GMD.AX       8.69%    24/771 -0.59pp -0.87pp    76
```

Five of the watchlist's fourteen names sit in the ASX's 20 most-shorted
products. That is a property of the watchlist, worth knowing before reading
any one of them as a stock-specific story.
