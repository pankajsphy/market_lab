# market_lab

A unified market-analysis, backtesting, and portfolio-research platform,
consolidated from three previously-separate repos: `moomoo_claude_demo`
(the core `moomoo_analysis` library), `vp_playbook` (a mechanization of
Trader Dale's *Volume Profile* book into a backtester + live scanner), and
`finance` (a much larger, noisier personal research monorepo). See
`CHANGELOG.md` for the phased migration history and the reasoning behind
every de-duplication decision.

## Layout

```
src/market_lab/
├── core/               market-analysis primitives -- the canonical source
│                       of truth for indicators, swing/BOS-ChoCH structure,
│                       the ICT PD-Array toolkit (Fair Value Gaps, Order
│                       Blocks, Breaker Blocks, ...), Volume Profile
│                       (POC/VAH/VAL), trading sessions, and candlestick/
│                       pivot-point patterns (core/patterns/)
├── data/               unified data access: MoomooClient (Futu/Moomoo
│                       OpenD -- US/HK/SH/SZ on this account), yfinance
│                       (everything else, e.g. ASX), a resilient multi-
│                       provider quote fetcher, a news-sentiment client, and
│                       one get_ohlcv() router that picks the right source
├── strategies/         two sibling trading-logic families, deliberately
│                       NOT force-unified (see "Two strategy families" below):
│   ├── core/           generic Strategy/StrategyConfig + BacktestEngine
│   │                   (with grid_search) -- the execution engine for...
│   ├── generic/        ...9 registered strategies (opening-box, Bollinger
│   │                   variants, FVG day-trade/scalping/quantified/opening-
│   │                   box-confluence, price-action reversal-breakout)
│   ├── registry.py     STRATEGY_REGISTRY (generic) + SETUP_REGISTRY
│   │                   (vp_playbook) + list_all_trading_logic() -- one
│   │                   discovery surface across both families
│   └── vp_playbook/    TradeLevel-based setups (volume_accumulation, trend,
│                       rejection, reversal, price_action, fair_value_gap)
│                       + their own bar-by-bar backtest engine
├── scanning/           the vp_playbook-specific layer on top of setups:
│                       scanner (live/replay level scanning), risk (SL/PT/
│                       position sizing), profile_shapes (D/P/b/Thin),
│                       consolidation, structure_ext, io, charts, cli
├── asx/                ASX research pipeline: significant-move detection,
│                       ML model training, trade exploration/visualization
├── portfolio/           SQLite position tracker + anomaly-detection wrapper
├── anomaly_skills/      moomoo/futu unusual-activity skills (capital/
│                       derivatives/technical) + 3 rescued search-skill
│                       templates (comment-sentiment/news-search/stock-digest)
├── screener/            weekend NASDAQ+ASX stock screener (fundamentals
│                       filter, rule-based score, trade plan) + its
│                       Streamlit UI (screener/ui/app.py)
└── dashboard_api/       FastAPI backend for the React indicator-explorer
                        dashboard (frontend/) -- see "React indicator
                        explorer" below

cli/            thin entrypoints (5 from moomoo_claude_demo + vp-backtest/vp-scan)
tests/          64 original vp_playbook tests + new coverage added during
                the consolidation for core/ and strategies/ (previously untested)
scripts/        one-off research scripts (verify_fvg_claim.py, run_au_strategy_rank.py, ...)
docs/           ARCHITECTURE.md, STRATEGIES.md, and the trading_strategies
                design docs/pseudocodes carried over from finance/
frontend/       React + TypeScript indicator-explorer dashboard (Vite,
                react-plotly.js) -- talks to dashboard_api/, not a Python
                package so it lives outside src/
.claude/skills/ multi-timeframe-volume-profile -- a Claude Code skill that
                calls this library directly (rewritten in Phase 6 to stop
                carrying its own from-scratch copy of core/ logic)
```

## Setup

```bash
cd /Users/psharma/Documents/personal/market_lab
uv sync
uv run pytest
```

## Usage

```bash
# scan a CSV for currently-active vp_playbook levels
uv run vp-scan data/US_AAPL_daily.csv

# backtest the vp_playbook core setups (add --include-reversals for the Reversal wrapper)
uv run vp-backtest data/US_AAPL_daily.csv --include-reversals

# the 5 moomoo_claude_demo-origin analysis scripts (quote/analyze/topdown/
# volume_profile/session_volume_profile) -- run directly, no installed
# console command (matches their original convention)
uv run python cli/analyze.py US.AAPL
```

## React web app

Three pages, served by Vite against the FastAPI backend:

- **Dashboard** -- tabs of chart *cards*. Each tab holds an independent set
  of cards and its own ticker; a card is one chart with its own timeframe,
  lookback and indicator selection, resizable by its bottom-right corner
  (height in pixels, width snapped to whole grid columns) and deletable. A
  card follows its tab's ticker unless you pin it to its own, so a
  multi-timeframe study retickers in one edit while two names can still sit
  side by side. Tabs and cards persist in SQLite, so a reload restores the
  layout.
- **Screener** -- a viewer over the runs saved by `scripts/run_screener.py`,
  with the same filters as the Streamlit app (run date, min score,
  market-cap band, market/sector facets). Clicking a row opens that ticker
  as a dashboard card.
- **Portfolio** -- holdings, performance, transactions, dividends, and cash
  split per owner.

The FastAPI backend does all indicator detection and figure composition
(reusing `core.plotly_charts.build_interactive_chart` exactly as the
Streamlit screener does) and hands the finished Plotly figure to React as
JSON -- no indicator-rendering logic is duplicated in JavaScript.

```bash
# backend
uv run uvicorn market_lab.dashboard_api.app:app --reload --port 8000

# frontend (separate terminal)
cd frontend && npm install && npm run dev   # http://localhost:5173
```

No port conflicts with the Streamlit screener (default 8501), which is
still the only place the per-ticker **trade plan** (entry/stop/target/R:R
from `scanning.risk`) is rendered.

## Two strategy families, one registry, not one engine

`strategies/generic/` (`Strategy`/`StrategyConfig` → `BacktestEngine`, with
`grid_search()` parameter sweeps) and `strategies/vp_playbook/`
(`TradeLevel` → `simulate_trades`, R-multiple accounting, confluence
tagging) solve genuinely different problems — one is a generic multi-
strategy harness, the other mechanizes one book's specific setups with a
level-detection-first data contract. They're listed together via
`strategies.registry.list_all_trading_logic()` but run through different
engines. Full unification is an explicit, deliberately deferred future
project, not something this consolidation attempted — see `CHANGELOG.md`'s
Phase 5 entry for the reasoning.

## What's out of scope

- `ess_tax`/`debt_recycling` (personal tax/loan calculators, confirmed zero
  cross-imports with any trading code) were left behind in the old
  `finance/` repo — a different domain from this platform's purpose.
- The copyrighted book PDF and a personal transactions CSV that were sitting
  in `finance/`'s root were relocated out of any repo tree entirely before
  this repo's first commit, and were never migrated here.
- `finance/market_structure/`'s rough, self-admittedly "simplified" duplicate
  of `core.structure`/`core.pd_array` was never migrated (confirmed zero
  external importers in the original repo).

## Provenance

`moomoo_claude_demo`, `vp_playbook`, and `finance` (its migrated parts) are
kept as-is for one verification cycle before being archived/removed — see
`ARCHIVED.md` in each of those repos.
