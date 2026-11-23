# Accumulation report

Is a stock being accumulated or distributed? The Research page's
**Accumulation** panel answers from the tape — money flow, close location,
volume — against the stock's sector, beside who is short. It appears for every
selected ticker, ASX or US. The Claude brief quotes the same numbers, and
`scripts/accumulation_report.py` prints them.

| Piece | Where |
| --- | --- |
| Readings | `src/market_lab/core/accumulation.py` |
| Sector and benchmark | `src/market_lab/data/benchmarks.py` |
| Report, brief text | `src/market_lab/dashboard_api/accumulation_routes.py` (`GET /api/accumulation?symbol=`) |
| Panel | `frontend/src/components/AccumulationReport.tsx` |

## What it reads

All on completed daily sessions, over a 20-session window:

- **Money flow (CMF)** — volume weighted by close location, over total volume.
  Below zero: closes sitting near the lows on volume.
- **Close location (CLV)** — the last session's close in its range, +1 at the
  high, −1 at the low.
- **Up/down volume** — volume on days closing above the previous close over
  volume on days closing below it.
- **Volume 5d / 20d** — below 1 means volume is drying up.
- **Return, sector return, relative to sector** — over the same 20 sessions.

Each reading carries its **percentile within the stock's own past year**. A
CMF of −0.29 means little on its own; "13th percentile of its year" says it is
unusually weak for this stock. Percentiles describe how unusual today is; they
are not a forecast, and nothing in the panel claims one.

**Benchmark.** ASX stocks are compared with their S&P/ASX 200 GICS sector index
(^AXHJ health care, ^AXMJ materials, … all eleven checked to return bars from
yfinance), US stocks with the matching Select Sector SPDR (XLV, XLB, …). The
sector comes from yfinance's profile, cached 30 days in
`scripts/outputs/sectors.json`. A stock with no known sector is compared with
the broad market (S&P/ASX 200 or SPY), and the panel says so.

**Short interest** is drawn over the same months as the price: ASIC's daily
reports for ASX names (from the local cache, four business days behind; see
[asic_shorts.md](asic_shorts.md)), moomoo's twice-monthly settlement-date
series for US names. The Short interest panel above it ranks the latest
reading; this one shows the path.

## Where it came from, and what changed

It began as a standalone script, `asx_accumulation_monitor.py`, with a
companion write-up ([asx_institutional_accumulation_audit.md](asx_institutional_accumulation_audit.md))
on 4DX and LTR. Running the script on 2026-11-23 found:

1. **It read an unfinished session as a finished one.** At 2:31 pm Sydney its
   "latest close" was a half-day. The report now drops a bar whose market has
   not closed (ASX 16:15 Sydney, after the closing auction; US 16:00 New York).
2. **Its ASIC scraper found no report links**, so the short-interest half
   produced nothing while the output looked complete. Replaced by
   `data/asic_shorts`, which downloads each day's CSV directly.
3. **The closing-auction volume share was not measurable**: yfinance's
   5-minute volumes do not reconcile with its daily volumes (LTR's bars were
   3–5M shares a day short). Not carried over.
4. **"20-day" returns spanned 19 sessions** (`iloc[-20]`). Now `shift(20)`.
5. **Up/down volume used close against open** (the candle's colour). Now close
   against the previous close, so a gap-down day that recovered intraday is a
   down day.
6. **Its "diagnostic read"** (CMF > 0.05 and up/down > 1.1 = "accumulation",
   5d/20d < 0.75 = "base building", …) used thresholds nobody had tested
   against outcomes. Replaced by the percentiles, which claim less and are true.

Substantial-holder notices (ASX Forms 603/604/605), which the write-up uses,
have no data source in market_lab yet.
