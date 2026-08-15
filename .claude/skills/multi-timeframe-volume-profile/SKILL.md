---
name: multi-timeframe-volume-profile
description: Fetch OHLCV bars for any stock across 5 timeframes (4h/2mo, 1h/1mo, 30min/2wk, 15min/1wk, 5min/2d) via yfinance (same-day cached, use --force to refetch), then analyze Volume Profile (POC/Value Area/shape) and price action (swing structure, trend bias, unfilled Fair Value Gaps) on each, plus a quick backtest of trading each Fair Value Gap from its starting edge split by volume-profile confluence vs not, with annotated candlestick charts and cross-timeframe summary tables. Use this whenever the user asks to analyze a ticker's volume profile and price action, wants a multi-timeframe read on a stock, or asks for something like "get data for <TICKER> at multiple time intervals and analyze volume profile/price action."
---

# Multi-timeframe Volume Profile + price action analysis

Given any ticker (US bare symbol, ASX `.AX`, or another Yahoo-supported
suffix), this pulls a standard 5-rung timeframe ladder and produces a
Volume-Profile + price-action read on each rung plus a synthesized
cross-timeframe narrative.

Built from the KCN.AX analysis worked through interactively first in the
`finance` repo (this skill's original home, before the finance/
moomoo_claude_demo/vp_playbook -> `market_lab` consolidation) and
generalized into a reusable pair of scripts. As of that consolidation's
Phase 6, both scripts call `market_lab`'s own canonical library
(`core.volume_profile`, `core.structure`, `core.pd_array`,
`strategies.vp_playbook`, `data.yfinance_source`) instead of carrying their
own from-scratch Volume Profile/swing/FVG/backtest/yfinance code -- that
duplication only ever existed because `market_lab` (then `moomoo_analysis`)
wasn't installable from this skill's environment before the consolidation.

## Prerequisites

`market_lab` and its dependencies (`yfinance`, `mplfinance`, `matplotlib`,
`numpy`, `pandas`, `pytz`) are installed via this repo's own `.venv` (run
`uv sync` from the repo root first if you haven't) — this skill now imports
the real library rather than reimplementing it.

Note: the local Moomoo/Futu OpenD gateway used elsewhere in this repo does
**not** carry ASX (AU) market data on this account (`get_global_state`
only lists SZ/SH/US/HK/futures) — that's why this skill uses yfinance
instead, matching the precedent set in `asx/model_training.py`.

## Running an analysis

```bash
cd /Users/psharma/Documents/personal/market_lab

# 1. Fetch the 5 timeframe/lookback CSVs
uv run python .claude/skills/multi-timeframe-volume-profile/scripts/fetch_multi_timeframe.py <TICKER>

# 2. Analyze + chart each one, plus a summary table
uv run python .claude/skills/multi-timeframe-volume-profile/scripts/analyze_multi_timeframe.py <TICKER>
```

Examples: `AAPL`, `KCN.AX`, `NVDA`, `7203.T` (pass `--tz Asia/Tokyo` for a
non-US/ASX exchange — timezone is only auto-detected for bare tickers →
`America/New_York` and `.AX` → `Australia/Sydney`).

Outputs land under `outputs/multi_timeframe_analysis/<TICKER>/` (dots in
the ticker replaced with underscores for the folder name), with `data/`
(5 CSVs) and `charts/` (5 annotated PNGs) subfolders. Both scripts accept
`--out-dir`/`--data-dir`/`--chart-dir` to override.

**Caching**: `fetch_multi_timeframe.py` skips refetching a CSV that was
already written earlier today (checked via file mtime) — reruns within the
same day are instant and don't hit yfinance again. Pass `--force` to
refetch anyway (e.g. if you want the latest intraday bars mid-session
rather than a morning snapshot).

The timeframe ladder is fixed by design (each finer timeframe gets a
shorter lookback, tuned to yfinance's own intraday retention: 60m keeps
~730 days, anything finer keeps ~60 days) — pass different `--tz` or
rerun with edited `DEFAULT_REQUESTS` in `fetch_multi_timeframe.py` if a
one-off different ladder is needed; this isn't exposed as a CLI flag since
the whole point is a consistent, comparable ladder across runs.

## Interpreting the results

- **Volume Profile per timeframe** (`market_lab.core.volume_profile.compute_volume_profile`
  + `market_lab.scanning.profile_shapes.classify_profile_shape`)
  gives POC (heaviest-traded price), Value Area (70% of volume, VAL–VAH),
  and a shape label:
  - **D (balanced/rotational)** — POC centered, volume balanced top/bottom.
  - **P (aggressive buyers)** — POC in the upper part of the range, most
    volume also in the upper half (thin tail below, thick node at the top).
  - **b (aggressive sellers)** — mirror of P, skewed to the lower half.
  - **thin** — Value Area spans most of the window's range; no real
    concentration (a fast, one-directional move, not a basing/rotation).
  - **unclassified** — doesn't cleanly fit the above; read the raw
    POC/VAL/VAH numbers directly instead of leaning on the label.
- **`price is currently {inside/above/below} value area`** is the single
  fastest read per timeframe: *above* means price broke out past where
  that window's volume actually built up (extended, potential
  mean-reversion risk back toward POC); *below* is the mirror; *inside*
  means price is still trading within the zone the market already accepted.
- **Trend bias** (this script's own `trend_bias`, built on swings from
  `market_lab.core.structure.find_swings`) only compares the *last two*
  swings of each type (`lookback=3`) — a short-memory read, not the full
  BOS/ChoCH structure analysis `core.structure.analyze_structure`/
  `current_bias` do. "ranging/mixed" is common and just means the last two
  highs/lows disagree in direction, not that nothing is happening.
- **Unfilled Fair Value Gaps** (`market_lab.core.pd_array.find_fair_value_gaps`)
  are 3-candle imbalances that haven't been retraced into yet — read these as candidate
  support/resistance shelves, weighted by how far they are from current
  price and how recently they formed. A gap far from price on a much
  higher timeframe (e.g. one from a multi-week-old spike) is a much weaker
  near-term signal than a fresh one just below current price.
- **Read timeframes together, high-to-low** (per the KCN.AX walkthrough):
  the 4h/1h view tells you where the *real* accepted value sits and the
  prevailing trend; the 30min/15min/5min views tell you whether the current
  push is extended relative to that value, and whether there's a
  short-term pause/shakeout worth distinguishing from an actual reversal.
  Don't treat a lower-timeframe "downtrend" read as contradicting a higher-
  timeframe "uptrend" one — it usually just means a pullback/consolidation
  inside the bigger move; only a break of the *higher*-timeframe value area
  and swing structure would actually change that read.
- **Sample size caveat, corrected**: the lookback ladder is deliberately
  built so every rung ends up with a *similar bar count* (roughly 80-160
  bars each, observed across both AAPL and KCN.AX runs) — 4h/2mo is not a
  bigger sample than 5min/2d in terms of number of bars, and on some runs
  it's actually the smallest (fewer 4h bars fit in a trading day than 5min
  ones fit in two). So don't read the finer timeframes as "noisier because
  fewer data points" — bar count isn't the axis that differs.
  What actually differs is **calendar span**: 4h/2mo's POC/Value Area
  summarizes ~2 months of trading and is a genuinely multi-week
  support/resistance zone; 5min/2d's POC/Value Area only summarizes the
  last two days and can shift completely by the next session. Both are
  equally well-estimated *for the window they cover* — the finer ones are
  just describing a much narrower, more perishable slice of time, not a
  statistically weaker one.

### Backtest section

Each timeframe also gets a quick backtest, now running through the real
engine: `market_lab.strategies.vp_playbook.setups.fair_value_gap.detect`
turns big-enough gaps (≥ 0.5×ATR) into `TradeLevel`s at their starting edge
— long from a bullish gap's bottom, short from a bearish gap's top, exactly
the rule from the video strategy this skill originated from — and
`strategies.vp_playbook.backtest.engine.simulate_trades` +
`report.summarize` run the 1:1 ATR stop/target simulation. This script
splits the resulting levels into "entry falls inside this timeframe's own
Value Area" ("confluence") vs. not, itself (a whole-window check, not the
per-setup sub-window one below).

- This is a **simplified** version of the confluence check: it tests
  against one whole-timeframe Value Area rather than per-setup sub-window
  profiles (rotations/trend-pauses/rejection ranges) the way
  `market_lab.strategies.vp_playbook.setups.price_action.add_confluences`
  does — a quick sanity check on one ticker, not a rigorous test.
- **The real test of this specific claim already ran** in the `vp_playbook`-
  origin cross-symbol study (`scripts/verify_fvg_claim.py`): 12 symbols × 4
  timeframes, 632 core-setup trades — confluence trades came out
  statistically indistinguishable from (slightly worse than) non-confluence
  trades. Treat any single-ticker result from this skill's backtest as an
  anecdote consistent or inconsistent with that finding, not as independent
  confirmation either way.
- **Sample size caveat, corrected**: this is not just a "finer timeframes
  are thinner" problem — *every* rung is thin on a single ticker, single
  run. A real AAPL run produced entered-trade counts of 3, 7, 6, 2, and 4
  across the 4h/1h/30min/15min/5min timeframes respectively (with the
  confluence/non-confluence split usually leaving single digits, sometimes
  zero, on one side) — the 4h/2mo "long-term" rung was not meaningfully
  better sampled than 5min/2d. Don't read a 100%-or-0%-win-rate result on
  any one timeframe as signal; with n≤5 that's exactly the swing you'd
  expect from noise alone, regardless of which rung it's on. Only the
  vp_playbook cross-symbol study has enough trades (dozens to low hundreds
  per bucket) to say anything with real confidence.
- `no_entry` levels (price never came back to touch the gap's edge) are
  excluded from win-rate/avg-R but counted in `n_levels` vs `n_entered` —
  a timeframe with many detected gaps but few entered trades means most
  gaps just never got retested, not that the strategy is untested.

## File map

| path | what |
|---|---|
| `scripts/fetch_multi_timeframe.py` | pulls the 5 CSVs via `market_lab.data.yfinance_source` (same-day cache via `--force`-overridable mtime check) |
| `scripts/analyze_multi_timeframe.py` | calls `core.volume_profile`/`scanning.profile_shapes`/`core.structure`/`core.pd_array`/`core.indicators` for detection, `strategies.vp_playbook.{setups.fair_value_gap,backtest}` for the quick backtest; this script's own code is just `trend_bias`, chart rendering, and the cross-timeframe summary tables |
| `outputs/multi_timeframe_analysis/<TICKER>/data/*.csv` | per-timeframe OHLCV |
| `outputs/multi_timeframe_analysis/<TICKER>/charts/*.png` | per-timeframe candlestick + POC/VA/swings/FVG annotations |
