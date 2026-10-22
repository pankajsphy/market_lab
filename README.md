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
│                       OpenD -- US/HK/SH/SZ on this account), moomoo_extras
│                       (K-line quota, watchlist groups, market state,
│                       capital flow), yfinance (everything else, e.g. ASX),
│                       a resilient multi-provider quote fetcher, a news +
│                       community sentiment client, and one get_ohlcv()
│                       router that picks the right source
├── horizons.py         what "intraday" and "swing" mean -- ktype, lookback,
│                       hold limits, flat-by-the-close -- read by everything
│                       that measures, so a stored result says which question
│                       it answers
├── watchlist.py        config/watchlist.csv, the probability sweep's universe
├── probabilities/      measure.py (one setup + one ticker + one horizon ->
│                       one measured row, with a Wilson lower bound),
│                       adapters.py (the generic strategies read into the same
│                       shape), db.py, matrix.py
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
│   ├── vp_playbook/    TradeLevel-based setups (volume_accumulation, trend,
│   │                   rejection, reversal, price_action, fair_value_gap)
│   │                   + their own bar-by-bar backtest engine
│   ├── trade_level.py  the TradeLevel contract every setup family shares
│   └── setups/         swing/ (order block, breaker, unicorn, liquidity
│                       sweep, SFP-at-liquidity, S/R map, SMC order block,
│                       value-area fade) and
│                       intraday/ (opening range, VWAP band, VWAP reclaim,
│                       prior-day levels, intraday FVG, initial balance),
│                       plus filters.py -- the context gates that turn a
│                       setup into a high-probability setup, measured rather
│                       than asserted
├── scanning/           the vp_playbook-specific layer on top of setups:
│                       scanner (live/replay level scanning), risk (SL/PT/
│                       position sizing), profile_shapes (D/P/b/Thin),
│                       consolidation, structure_ext, io, charts, cli
├── asx/                ASX research pipeline: significant-move detection,
│                       ML model training, trade exploration/visualization
├── portfolio/           SQLite position tracker + anomaly-detection wrapper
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
.claude/skills/ ticker-analysis and setup-backtest (both call this library
                directly), multi-timeframe-volume-profile, and the six moomoo
                vendor skills -- three news/community search skills needing
                only HTTPS, and three unusual-activity skills needing OpenD.
                The moomoo ones previously sat under src/ where Claude could
                not load them.
```

## Setup

```bash
cd /Users/psharma/Documents/personal/market_lab
uv sync
uv run pytest
```

## Usage

```bash
# measure every setup on the watchlist, per horizon, into probabilities.db
uv run python scripts/run_probability_sweep.py --horizons swing,intraday

# one setup on one ticker, with the levels still live and their prices
uv run python .claude/skills/setup-backtest/scripts/backtest_setup.py AAPL unicorn
uv run python .claude/skills/setup-backtest/scripts/backtest_setup.py AAPL vwap_band_fade --horizon intraday

# scan a CSV for currently-active vp_playbook levels
uv run vp-scan data/US_AAPL_daily.csv

# backtest the vp_playbook core setups (add --include-reversals for the Reversal wrapper)
uv run vp-backtest data/US_AAPL_daily.csv --include-reversals

# the 5 moomoo_claude_demo-origin analysis scripts (quote/analyze/topdown/
# volume_profile/session_volume_profile) -- run directly, no installed
# console command (matches their original convention)
uv run python cli/analyze.py US.AAPL
```

## Analysis notebooks

Exploratory work lives in [`notebooks/`](notebooks/README.md) — `uv sync --group notebook`,
then `uv run jupyter lab`. `00_start_here.ipynb` loads bars and runs the detectors against
them. A finding only counts once it is a script with its result written down beside the
thing it qualifies; the notebook is how you found out, not where the finding lives.

## Experimental direction forecasting

The daily next-session direction model is a **research baseline, not a trading signal**. Its dry-run training command, input format, holdout evaluation, no-call publication gate, and outcome reconciliation are documented in [`src/market_lab/forecasting/direction/README.md`](src/market_lab/forecasting/direction/README.md). The [implementation roadmap](docs/NEXT_BAR_FORECAST_PLAN.md), [model evidence](docs/FORECAST_MODEL_CARD.md), and [feature availability registry](docs/FORECAST_FEATURES.md) explain what remains. No forecast is issued to the dashboard until calibration, verified final-bar provenance and forward evaluation are in place.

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
scripts/start_market_lab.sh            # OpenD + MCP server + backend + frontend
scripts/start_market_lab.sh --status   # what's up, without changing anything
scripts/start_market_lab.sh --stop     # stop the servers (OpenD is left alone)
```

One command brings up all four pieces -- the **moomoo OpenD gateway**, the
backend, the Vite dev server, and the **moomoo MCP server**. Without OpenD
the backend can't serve US/HK symbols at all (they route through the
gateway; only AU/ASX falls back to yfinance) and every `/api/moomoo` route
times out. The script is idempotent: each piece starts only if its port is
free, so re-running it after one dies restarts just that one. Logs land in
`scripts/outputs/logs/`.

The MCP server runs over **streamable-http on :8765** rather than the usual
stdio, so it is a real service this script can own and start *after* OpenD.
Under stdio the MCP client spawns it, which means it inherits whatever the
client saw at startup -- that is how a session ends up with a dead `moomoo`
server after OpenD happened to be down at launch. The trade-off is that
`.mcp.json` now points at a URL, and **a client cannot start a URL-based
server itself**: run this script before Claude Code connects. To go back to
the self-starting stdio arrangement, restore
`scripts/outputs/logs/mcp.json.stdio-backup` over `.mcp.json`.

Each service is started in its own session, so a Ctrl-C during startup --
or anything that signals the launcher by process group -- leaves them
running. `--stop` matches on the command name, so it still reaches them.

OpenD is a GUI app, so the script can launch it and wait for its port but
cannot log you in, and **trading stays locked until you press Unlock in the
OpenD window** -- its GUI build has deprecated API unlocking. Read-only
quotes and positions work without that.

To run the pieces by hand instead:

```bash
# backend
uv run uvicorn market_lab.dashboard_api.app:app --reload --port 8000

# frontend (separate terminal)
cd frontend && npm install && npm run dev   # http://localhost:5173
```

Note Vite binds to IPv6 `[::1]` on some machines, so use `localhost:5173`
rather than `127.0.0.1:5173`.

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

## Moomoo MCP server

`.mcp.json` registers the local `moomoo-api-mcp` checkout
(`/Users/psharma/Documents/personal/moomoo-api-mcp`) as a project-scoped MCP
server, so Claude Code sessions in this repo can reach the gateway's market
data directly: `get_stock_quote`, `get_market_snapshot`, `get_order_book`,
`get_historical_klines`, and the watchlist groups (`get_user_security_group`,
`get_user_security`). It needs OpenD running; without a
`MOOMOO_TRADE_PASSWORD` it starts in SIMULATE-only mode.

**That server also exposes account and order-placement tools which default to
`trd_env="REAL"`.** Nothing in this repo calls them and nothing should — the
Python side is analysis only. Treat them as out of scope.


## Option strategy backtests

**Options → Strategy backtests** (`/options/backtest`) compares profit targets for
long strangles, ratio spreads and backspreads on the synthetic demo, uploaded
historical quotes, or quotes recorded through OpenD (read-only; no orders).
Engines: `market_lab.options.backtest`; guides in [`docs/forecasting/`](docs/forecasting/).

## Saved price forecasts and scheduled model refreshes

Open **Research → Forecasts** (`/forecasts`) for the probability model
comparison and the separate ensemble, Markov, DTMC, second-order DTMC and HMM
reports. Choose a ticker and a report; the original horizon, distribution,
transition matrix and calibration controls remain interactive. Ticker and
report selections are linkable, e.g. `/forecasts?symbol=US.AAPL&report=hmm`.
Reports follow the dashboard theme. “Refresh reports” reloads saved results.

Reports are produced by `market_lab.forecasting.distribution` (formerly the
sibling `market_lab_sim`) into `outputs/forecasting/`, the report directory in
`config/forecasting.toml`; set `MARKET_LAB_FORECAST_REPORT_DIR` to override it.
The API only serves recognised US forecast/comparison HTML files; datasets and
model stores are never exposed. The page also shows the experimental
next-session **direction** forecaster (`market_lab.forecasting.direction`) with
its measured result. See
[`src/market_lab/forecasting/distribution/README.md`](src/market_lab/forecasting/distribution/README.md)
for the models and the CLI.

Two task kinds are available in **Tasks → New task**, also linked from Forecasts:

| Task | Suggested schedule | Work |
| --- | --- | --- |
| Refresh price forecasts and matrices | Tue–Sat, 00:30 America/New_York | Collect completed daily bars and IV, refit rolling matrices/HMM fits, save forecasts. |
| Evaluate and calibrate price forecasts | Saturday, 02:00 America/New_York | Collect inputs, run chronological backtests, fit eligible probability corrections and publish a fresh comparison. |

The collector excludes the current New York calendar date, so the daily task
runs after midnight following each US weekday. The scheduler follows New York
time across daylight-saving changes. These are weekday schedules, not an
exchange-holiday calendar: unchanged data/settings reuse existing results.
Schedules, tickers, models, data collection and time limits are editable.
The default universe is `[universe].symbols` in `config/forecasting.toml`; the
market_lab US watchlist or explicit tickers can be selected instead.

Jobs use the existing review → dry run → enable lifecycle and Runs history.
Dry runs use one ticker, isolated report/model storage, and at most 20
forecast origins for evaluation. They may collect real data but do not replace
published forecasts. A dry run checks the workflow, not forecast accuracy.
The runner uses a stoppable child process and a shared forecast-job lock.
Logs/results are saved under `outputs/forecasting/work/scheduled_runs/<run-id>`.
Reports are staged per ticker and each published file is replaced atomically
only after its requested model set succeeds. Failed ticker runs keep the
previous published reports; completed tickers remain available.

**These jobs refit fixed configurations; they do not optimize hyperparameters.**
A daily data change invalidates earlier calibration under the simulation
project's exact provenance rules; corrections become available again after
a matching evaluation completes. The older comparison remains a dated
historical result until then, with a notice when newer forecasts exist.
The scheduler runs one job at a time, so full watchlist evaluations can delay
other tasks. No tasks are created or enabled just by importing the new kinds.
