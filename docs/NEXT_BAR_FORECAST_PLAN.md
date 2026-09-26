# Next-Bar Direction Forecasting Implementation Plan

> **For Hermes:** Implement task-by-task with the available `test-driven-development` and `requesting-code-review` skills; delegate independent reviews when useful. Do not assume any forecast has an edge until the evaluation gate passes.

**Goal:** Produce a calibrated, point-in-time probability that a stock's next completed trading bar closes above its current completed bar, first for daily bars and then for supported intraday timeframes, with an honest no-forecast state.

**Architecture:** Add a `market_lab.forecasting` package beside the existing `asx` significant-event classifier and `probabilities` backtest measurements. Reuse canonical `core` detectors through causal, as-of feature adapters; store versioned training data, model artifacts, evaluation and issued forecasts separately from setup hit-rate tables. Train with chronological, date-grouped walk-forward splits, then expose a small read-only FastAPI route and a dashboard panel only after an untouched holdout and calibration review.

**Tech Stack:** Python 3.10+, pandas/numpy/scikit-learn (already declared), pyarrow/parquet, SQLite for forecast records, pytest, FastAPI, React/TypeScript. Introduce a new dependency only if a reproducible benchmark justifies it.

---

## Existing code and boundaries

- `src/market_lab/asx/model_training.py:350-465` already trains a **single-ticker, significant-event** next-day RandomForest using sentiment and a few price features. It samples event days, not every session; keep it as a benchmark/feature source rather than silently treating it as an all-days forecasting system. `:1060-1155` has chronological CV and threshold tuning that can inform, but not replace, date-grouped pooled evaluation.
- `src/market_lab/core/indicators.py`, `core/patterns/candlestick_patterns.py`, `core/structure.py`, `core/volume_profile.py`, `core/key_levels.py`, `core/channels.py`, `core/sfp_liquidity.py` and `strategies/registry.py` contain candidate features. **A chart annotation is not automatically a historically available signal.** Pivot confirmation, repainting, full-frame profiles and higher-timeframe closes need availability checks.
- `src/market_lab/probabilities/__init__.py` explicitly says setup hit rates are measurements, not forecasts. `src/market_lab/screener/scoring.py:1-8` says its 0–100 score is a heuristic, not a probability. Do not rename either into `P(up)` or feed full-sample win rates into training.
- `src/market_lab/data/router.py` caps ASX/yfinance intraday history (~55 calendar days for 5m/15m/30m and ~7 for 1m); US/HK/CN rely on OpenD. Do **daily first**; intraday requires sufficient independently archived history and session-aware timestamps.
- Current branch has concurrent work in progress. Before implementation, re-read `git status`, current tests and affected functions; avoid overwriting uncommitted changes. This document is the only intended project edit in planning mode.

## Forecast contract (settle before modeling)

1. **Daily origin:** after exchange-local session `t` has fully closed and the OHLCV bar is final. Target `y(t)=1` iff adjusted `close(t+1) > adjusted close(t)` for the **next trading session**; exact ties count as `not-up` and are reported separately. Output `P(up)` and `P(not-up)`, not a promise that a price target will be reached. Do not mix adjusted and unadjusted prices around splits/dividends; document the chosen return basis and vendor revision policy.
2. **Intraday origin (phase 2):** after bar `t` closes, predict the next completed bar of the same ktype. Explicitly choose whether the next bar may be overnight; recommended default is *same regular session only*, with no forecast at the last bar of a session. Exchange calendars/DST, half-days, suspensions, missing bars and extended-hours mode are part of the label contract.
3. **Actionability differs from the label:** a forecast issued after close `t` cannot trade at `close(t)`. If showing a hypothetical strategy, assess entries at the **next executable open/quote**, spreads, slippage, fees and exits independently from close-to-close direction accuracy. Never label a gross direction hit rate as a net trading edge.
4. **As-of contract:** each feature has `source_time`, `available_at`, `value`, `source`, `quality`. Only `available_at <= forecast_origin` is eligible. Late news, revised fundamentals, after-close earnings, published-in-arrears short interest, partial higher-timeframe bars and full-sample pivot labels must never appear early. Missing/late inputs produce missingness indicators or a `no_call_reason`, not silent backfills from the future.
5. **Public response:** `{symbol, market, timeframe, as_of, target_bar_end, p_up, p_not_up, model_version, feature_snapshot_id, coverage, calibration_window, data_freshness, no_call_reason}`. Separate market forecast from the existing screener score and setup statistics. No price target or buy/sell instruction.

## Implementation tasks (TDD: failing test → minimal code → passing test → focused commit)

### Task 1 — Define labels and trading sessions
**Create:** `src/market_lab/forecasting/labels.py`, `tests/forecasting/test_labels.py`.
- Test daily weekends/market holidays, zero return, last unlabeled row, splits, US/ASX timezones and an intraday session's final bar. Define an explicit `ForecastOrigin`/`TargetSpec` data model.
- Implement `make_labels(bars, spec, calendar)` returning origin, target end, future return and binary label. Keep target columns physically separate from feature frames.
- Verify: `uv run pytest tests/forecasting/test_labels.py -q`; inspect three hand-calculated rows.

### Task 2 — Inventory feature availability and build a causal gate
**Create:** `src/market_lab/forecasting/asof.py`, `tests/forecasting/test_asof.py`, `docs/FORECAST_FEATURES.md`.
- Document every source's publication/confirmation lag and price-adjustment convention. Test that `available_at > origin` is rejected (including earnings after close, ASIC delayed publication and a daily RSI drawn on an intraday morning).
- Add a **prefix invariance test**: a feature for `t` computed with data ending at `t` must equal its value when later bars are appended. If a detector fails this, shift its availability to confirmation or quarantine it. This is especially important for centered pivots, AB=CD, divergence, waves, retrospective profile/levels and chart-service cross-timeframe forward fills.
- Verify: `uv run pytest tests/forecasting/test_asof.py -q`; maintain a feature registry with an `available_at` rule and reason for exclusions.

### Task 3 — Establish a small reproducible OHLCV baseline
**Create:** `src/market_lab/forecasting/features.py`, `tests/forecasting/test_features.py`.
- Build one row per `(symbol, completed bar, timeframe)` using only past/current bars: lagged returns (1/3/5/10), gap and overnight return, intraday range/body/wick ratios, volume relative to trailing median, turnover/liquidity, ATR-normalized move, realized volatility/vol-of-vol, RSI, MACD histogram/slope, EMA spread and distance, rolling highs/lows. Use normalized ratios rather than nominal prices so pooling tickers makes sense.
- Compute rolling transformations within each symbol and split; do not fill gaps across tickers or sessions. Require warm-up history and record missing masks; avoid a redundant hundreds-of-features dump.
- Test values and warm-up on synthetic bars, prefix invariance, duplicate timestamps, missing/zero volume and adjusted-price boundaries.
- Verify: `uv run pytest tests/forecasting/test_features.py -q`.

### Task 4 — Build a versioned dataset without survivorship or timestamp leakage
**Create:** `src/market_lab/forecasting/dataset.py`, `tests/forecasting/test_dataset.py`, `scripts/build_forecast_dataset.py`.
- Use watchlist/universe **membership as of each historical date** where available; if unavailable, mark a current-survivor pilot and forbid broad-market claims. Fetch bars once per symbol/timeframe, store raw snapshot metadata and deterministic feature/label parquet with schema version, source, start/end and content digest.
- Join by `(symbol, exchange-local session)` and availability cutoff. Reject duplicate keys, unsorted bars, stale data, implausible corporate-action discontinuities and insufficient history. Keep US and ASX market calendars and results separate initially.
- Test that adding future price/news rows does not alter past features; test a ticker missing history and dates shared by multiple tickers.
- Verify: `uv run pytest tests/forecasting/test_dataset.py -q`; run a **small offline fixture-only** dataset build before using live feeds.

### Task 5 — Train baselines and implement leakage-safe evaluation
**Create:** `src/market_lab/forecasting/train.py`, `src/market_lab/forecasting/evaluate.py`, `tests/forecasting/test_train.py`, `tests/forecasting/test_evaluate.py`, `scripts/train_direction_model.py`.
- Baselines: historical class frequency, previous-bar sign, market-index direction/momentum and regularized logistic regression. Compare with a constrained tree model (`HistGradientBoostingClassifier` or the existing RandomForest) before trying more complex models. Preprocessing/imputation and calibration fit on training data only.
- Split on **calendar date across all symbols** (not row number or random rows): expanding walk-forward train/validation folds, purge overlapping H-bar labels and embargo their publication window; reserve the latest contiguous block as an untouched final test. Tune features/hyperparameters and decision/abstention thresholds only within earlier folds. Use date-block bootstrap for uncertainty; report per-market, per-regime and per-ticker sample sizes.
- Metrics: Brier score, log loss, calibration curve/ECE, ROC/PR where meaningful, balanced accuracy, confusion matrix, coverage at no-call thresholds and performance versus baselines; also a separate next-open executable, cost-aware strategy simulation. Report monthly stability, class prevalence and drift. Gate release on out-of-sample calibration and credible improvement over simple baselines, not merely >50% accuracy.
- Tests include future-label perturbation (past predictions unchanged), shuffled same-date ticker ordering, no scaler fit on test, calibration-only-on-validation and fold-boundary checks. Verify: `uv run pytest tests/forecasting/test_train.py tests/forecasting/test_evaluate.py -q`.

### Task 6 — Add existing technical/structural signal families by ablation
**Modify:** `src/market_lab/forecasting/features.py`, `docs/FORECAST_FEATURES.md`.
**Test:** `tests/forecasting/test_features.py`, `tests/forecasting/test_asof.py`.
- Candidate groups, in this order: (a) candlestick pattern ID/direction **only once the closing candle is complete**; (b) market structure/BOS/ChoCH and confirmed swing distances/age; (c) confirmed FVG/order block/SFP, distance-to-level in ATR and setup stage (detected/retested/held/failed); (d) volume-profile shape plus normalized POC/VAH/VAL distances and HVN/LVN pair; (e) channel slope/break state, divergence type + confirmation lag; (f) multi-timeframe agreement using **last completed** higher-timeframe bar.
- For each group, write a prefix/confirmation-lag test, then add it to one experiment and retain it only if walk-forward holdout and calibration improve. A raw event count or heuristic 0–100 screener score is not itself a probability. Deprioritize neural-weight-oscillator dots and multiple correlated candlestick labels unless ablations find incremental value.
- Report conditional utility (e.g. pattern × volatility/trend regime), not a claim that a named pattern predicts direction universally.

### Task 7 — Trial genuinely new contextual signals, gated by historical availability
**Create/modify:** adapters under `src/market_lab/forecasting/exogenous.py`, tests in `tests/forecasting/test_exogenous.py`.
- **First priority:** relative strength against market and sector over several lags; market breadth/index return/volatility regime; overnight gap × volume surprise; range compression/expansion and ATR regime; liquidity (median dollar volume, spread where historical quotes exist). These have clear timing and plausible independent context beyond a dense indicator set.
- **Second priority only with archived point-in-time data:** earnings proximity and pre/post-market release flag (`data/moomoo_calendars.py`), news volume/sentiment/surprise with actual publication time (`data/news_client.py`), options put/call skew, IV term structure and unusual activity (`data/moomoo_options.py`, `options/marks_db.py`), short-interest level/change with its **publication lag** (`data/asic_shorts.py`), borrow/flow where historically recorded. An API returning today's snapshot is not a historical feature. Explicitly mark unavailable families and never synthesize a past series from current values.
- Test stale/missing source handling, post-close exclusion, timezone conversion and a group-level ablation for each family. Do not ship a feature based solely on feature-importance rank.

### Task 8 — Persist immutable forecasts and make a small read-only API
**Create:** `src/market_lab/forecasting/store.py`, `src/market_lab/dashboard_api/forecast_routes.py`, `tests/forecasting/test_store.py`, `tests/dashboard_api/test_forecast_routes.py`, `scripts/score_direction_forecasts.py`.
**Modify:** `src/market_lab/dashboard_api/app.py`.
- Artifact includes model/schema/data versions, cutoff, feature list, training/test windows, calibration and benchmark metrics; store each issued forecast before the target is known and later join its realized outcome. Never overwrite a past issued forecast with a retrained model's hindsight score.
- Route returns latest and historical issued forecasts, with `unavailable`/`stale` and coverage states. No training or live gateway call in a GET request; background/scheduled scoring produces results. Test missing artifact, unsupported timeframe, stale bar, no-call and model-version rollover.
- Verify: `uv run pytest tests/forecasting/test_store.py tests/dashboard_api/test_forecast_routes.py -q`.

### Task 9 — Add an honest dashboard panel
**Create:** `frontend/src/components/ForecastPanel.tsx`.
**Modify:** `frontend/src/api.ts`, `frontend/src/types.ts`, `frontend/src/pages/AnalysisPage.tsx`, `frontend/src/App.css`.
- Show `P(up)`/`P(not-up)`, origin and target trading session/time, model version, data freshness, calibration and baseline comparison, sample/coverage, main feature *contributions* where defensible, and a prominent **not available/no-call** state. Label it a forecast, not a measured setup win rate or trading recommendation. Provide a history table of **issued** predictions versus outcomes; allow comparison with the screener score without conflating them.
- Test route typing and UI states (loading, no model, stale data, ticker change, pending/realized target, narrow viewport, keyboard/screen-reader labels). Add a Playwright/Vitest test setup only if the repo lacks a suitable frontend test harness; do not claim a frontend unit test ran until one exists.
- Verify: `npm run build` in `frontend/`, backend route tests, browser smoke test on a fixture-backed local server.

### Task 10 — Pilot, benchmark and release gate
- Run daily-only on a documented pilot universe and frozen dates; publish a model card (`docs/FORECAST_MODEL_CARD.md`) with exact label, availability assumptions, excluded features, split dates, baselines, calibration and failure regimes. Do not choose the final model on the untouched test block and then re-report that block as an unbiased final estimate; if selection occurs there, collect a new forward period.
- Run a forward paper period of issued predictions before enabling default dashboard placement. Compare calibration and drift by market, earnings weeks, volatility regime and ticker; alert on stale inputs or no-call rates. If no robust benefit over a simple baseline, ship the baseline or keep the feature experimental rather than presenting precision as knowledge.
- Final verification: `uv run pytest -q`; `npm run build` in `frontend/`; deterministic replay of a fixture dataset; inspect several stored forecasts and outcomes against raw bars; verify zero future features in as-of snapshots and no project-secret exposure. Record latency and memory for a full batch.

## Key risks / decisions

- **Prediction ≠ profitable trade.** A model may forecast close-to-close direction yet be untradeable after the next opening gap and costs. UI and model card must keep the two evaluations separate.
- **False confidence from correlated signals:** dozens of related indicators and 63 watchlist names can inflate an in-sample score; group ablations and chronological, date-blocked uncertainty matter more than raw feature count.
- **Historical data gaps:** point-in-time news, options/flow, earnings and universe membership may not exist for the training window. Omit unavailable features rather than backfilling today's snapshot into the past.
- **Product decision:** default is one pooled daily model per market, with per-ticker diagnostics and a no-call state. Only consider ticker-specific models after a minimum-sample and out-of-sample comparison; the existing significant-event model remains a separately named benchmark. Intraday requires archived depth and distinct session rules before release.
