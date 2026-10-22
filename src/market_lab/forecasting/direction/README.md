# Daily direction model: training guide

This package contains an **experimental research baseline**, not a validated trading signal. It estimates whether the next *observed trading session's close* will be above the current completed daily close. Flat returns count as “not up.” It does **not** predict the next executable open-to-close return.

The implementation lives on branch `feature/direction-forecast`. The full roadmap is saved in [`docs/NEXT_BAR_FORECAST_PLAN.md`](../../../docs/NEXT_BAR_FORECAST_PLAN.md). See [`docs/FORECAST_MODEL_CARD.md`](../../../docs/FORECAST_MODEL_CARD.md) for the experiment's evidence and limitations, and [`docs/FORECAST_FEATURES.md`](../../../docs/FORECAST_FEATURES.md) for feature availability.

## Set up and run a dry training experiment

From the repository root:

```bash
uv sync --group dev
uv run python scripts/train_direction_model.py --symbol BHP.AX --symbol CBA.AX --lookback-days 730
```

`--symbol` uses `market_lab.data.router` to fetch daily bars (ASX through yfinance; supported US/HK/CN markets through OpenD). This is a **dry run**: it prints JSON metrics, model version and experimental next-session probabilities, but writes no forecast to the dashboard ledger.

For a reproducible offline run, provide finalized OHLCV CSV files:

```bash
uv run python scripts/train_direction_model.py \
  --bars BHP.AX=/path/to/BHP.csv \
  --bars CBA.AX=/path/to/CBA.csv
```

Each CSV must have `Date,Open,High,Low,Close,Volume` columns, unique increasing exchange-local **daily** sessions and finite positive prices. Use one consistent split/dividend adjustment policy in training and later scoring. The CLI does not certify a file's finality or adjustment policy. It rejects too little history or a one-class training set; do not cure that by filling from future dates.

## What the experiment computes

1. `labels.py`: the next *observed* session's adjusted close relative to today's close; the last row is unlabeled. No calendar-day `shift(1)` assumption is used.
2. `features.py`: lagged returns (1/3/5), current bar range/body, volume/20-bar mean, ATR/price, RSI(14), normalized EMA spread and MACD histogram. Features are causal, but they require a completed bar. They are not “all indicators”; candlesticks, market/sector context, structures, news and options are future gated experiments.
3. `dataset.py`: joins feature and label rows per symbol, normalizes timezone-aware bars to **exchange-local session dates** and keeps targets out of the model matrix.
4. `train.py`: splits by date **across all symbols**, purges training rows whose target reaches the test interval, fits median imputation/scaling and regularized logistic regression on training rows only. The last contiguous date block is an untouched holdout. It reports Brier score, log loss, accuracy and a training-class-frequency baseline. `calibrated: false` means the output is **not** a calibrated probability.
5. `asof.py`: a separate gate for future news/calendar/other data; observations whose publication time is unknown or later than the prediction origin are unavailable. The current model uses only OHLCV, not external data.

**Initial real-data result:** BHP.AX and CBA.AX each provided 507 daily bars (2024-09-26 through 2026-09-25). The model's 204-row holdout Brier score was **0.255046**, *worse* than the simple prevalence baseline's **0.250243**. The CLI output was `published: false`. These numbers are for two selected tickers, not evidence of a general predictive edge.

## Build a frozen dataset and run walk-forward evaluation

The broadest reproducible pilot currently available through the project's ASX watchlist is survivor-selected, **not** a historical point-in-time universe. Snapshotting records that limitation explicitly. The Yahoo adapter pins `auto_adjust=True`; OpenD's adjustment policy is recorded as unverified.

```bash
uv run python scripts/build_forecast_dataset.py \
  --watchlist-market AU --lookback-days 730 \
  --output-root scripts/outputs/forecast_datasets

# Copy the snapshot_path printed by the previous command:
uv run python scripts/evaluate_direction_model.py \
  --snapshot scripts/outputs/forecast_datasets/<snapshot-id> \
  --report scripts/outputs/forecast_evaluations/au-pilot.json \
  --min-train-dates 120 --validation-dates 30 --step-dates 30
```

The snapshot is an immutable directory with raw bars, separate feature/label Parquet files, source/adjustment/universe metadata, symbol/date coverage and per-file SHA-256 checksums. The loader verifies hashes **and recomputes every feature and label from the archived bars**, rejecting altered or future-derived values. The report contains expanding, date-grouped, label-purged **non-overlapping** folds from one market per report; per-row validation predictions; model, training-prevalence and previous-bar-sign baselines; and a five-session moving-block interval for **baseline Brier minus model Brier** (positive favors the model). It does **not** score the reserved final holdout or issue predictions. Re-running the same report path refuses to overwrite it. Use a new path for a new experiment.

**14-name ASX watchlist pilot:** 7,084 labeled rows, 9 pre-holdout validation folds, 3,780 validation rows over 270 dates. Aggregate Brier: model **0.251386**, prevalence **0.250519**; delta **−0.000867**, 95% moving-block interval **[−0.002414, 0.000890]**. This interval spans zero, and the point estimate is worse than baseline. The previous-bar-sign comparator's Brier was 0.510582 under its old hard 0/1 definition; it is now a probabilistic momentum baseline (training up-rate after an up vs a non-up day, Jeffreys prior), so that figure is not comparable and needs re-running. These are current-watchlist survivors, not a market-wide result; there is still no release justification.

For offline CSV snapshots, supply explicit provenance: `--bars SYMBOL=CSV --adjustment-policy user_declared_adjusted --universe-policy manual_current_survivors --output-root ...`. Those are *declarations*, not automatic verification of a CSV's history or adjustment basis.

## Publication and dashboard

`--publish` is **intentionally disabled** in this MVP, even if a future small sample beats the baseline. A time-after-close check cannot prove that a CSV/vendor bar is final, and this model has no independent calibration or forward-period release gate. Do not automate issuance or interpret dry-run probabilities as advice.

The read-only endpoints `/api/forecast/latest?symbol=BHP.AX` and `/api/forecast/history?symbol=BHP.AX` serve only forecasts already issued to the immutable SQLite ledger. Until an approved issuance path exists, the Analysis page's Forecast panel shows **no call**. Historical records remain in history rather than being surfaced as current estimates. `store.py` implements ledger/outcome behavior for future verified issuance; it is not a license to bypass the release gate.

When genuine issued predictions exist and the following completed bar is available, their outcomes can be attached without altering the original probability:

```bash
uv run python scripts/reconcile_direction_forecasts.py \
  --db /path/to/forecasts.db \
  --bars BHP.AX=/path/to/BHP.csv
```

## Verify and extend

```bash
uv run pytest tests/forecasting tests/dashboard_api/test_forecast_routes.py -q
uv run pytest -q
# separate terminal / working directory:
cd frontend && npm run build
```

Before enabling issuance: verify CSV adjustment provenance and vendor revision policy (the yfinance router now pins `auto_adjust=True`); supply authoritative final-bar timestamps; assemble a point-in-time universe; run date-grouped rolling folds with calibration **fit only on past folds**, uncertainty intervals and an untouched final holdout; compare each new signal family by ablation against simple baselines; then record a forward paper period. Intraday requires its own market-session/calendar rules and substantially more archived history. Do not import full-frame chart annotations that repaint (pivot/structure/wave/profile) as if they were known on the historical bar.
