# Daily Direction Forecast — Experimental Model Card

## Intended output

After a **completed daily bar**, estimate `P(next observed trading-session close > current close)`; a flat close is `not-up`. This is a close-to-close statistical experiment, **not** an executable next-open trading return, price target, trading instruction, or a calibrated probability. The latest bar must be final; the input provider's corporate-action adjustment policy must be consistent across training and inference.

## Current implementation and scope

- `src/market_lab/forecasting/labels.py` uses the next observed bar (not calendar `+1 day`); `features.py` uses current/past OHLCV only. All features are normalized or bounded except RSI (0–100). `asof.py` rejects external observations published after the forecast origin. Additional candlestick/structure/option/news features are **not yet included**; they must pass prefix-invariance and publication-lag tests before addition.
- `dataset.py` keeps labels out of the model matrix, normalizes tz-aware **exchange-local** daily session dates without UTC date rollover and rejects duplicate/unsorted bars. `train.py` splits dates across symbols and purges training rows whose next-session label falls into the final holdout. Median imputation and scaling fit on training rows only.
- The estimator is regularized logistic regression, not the existing ASX significant-event RandomForest. It reports an untouched final date-block Brier/log-loss/accuracy and a training-prevalence Brier baseline; it does **not** tune on or calibrate against that holdout. `calibrated: false` is deliberate.
- The CLI defaults to a **dry run**. `--publish` deliberately fails closed in this MVP: date/clock and positive holdout Brier alone do not prove calibrated probabilities or that a vendor/CSV bar is final. The immutable SQLite store and reconciliation path are implemented and tested, but no production forecast is issued until a verified final-bar source, a calibration stage and a forward evaluation gate exist. Outcomes can then be attached separately by `scripts/reconcile_direction_forecasts.py`; no API GET trains or fetches market data.

## Initial real-data pilot (not a release test)

Executed `uv run python scripts/train_direction_model.py --symbol BHP.AX --symbol CBA.AX --lookback-days 730` against the project OHLCV router. Each symbol returned 507 daily ASX bars spanning 2024-09-26 to 2026-09-25. The date-grouped split trained through 2026-05-01, tested from 2026-05-05: 806 train rows, 204 test rows, 403 train dates, 102 test dates. Holdout Brier was **0.255046**, versus **0.250243** for the class-frequency baseline (model minus baseline = +0.004803, *worse*). Log-loss was 0.703410 vs 0.693641 baseline; direction accuracy 0.509804. No forecasts were published. Those figures describe only two currently selected ASX tickers; they do not establish any broader-market edge and are sensitive to data revisions and sample selection.

A frozen current-watchlist-survivor ASX snapshot then covered **14 symbols, 7,084 labeled rows** with adjusted Yahoo bars and per-file checksums. Nine expanding, purged, pre-holdout folds yielded **3,780 validation rows over 270 dates**. Model Brier **0.251386** versus training-prevalence baseline **0.250519**; improvement (baseline minus model) **−0.000867** with a five-session moving-block 95% interval **[−0.002414, 0.000890]**. The point estimate again loses to baseline and the interval spans zero. The separate final holdout remains unscored; this is not an independent release result. Auditable report: `scripts/outputs/forecast_evaluations/au14_20260926_ci.json` (gitignored research output).

## Data and evaluation limitations

1. Yahoo data are fetched via `data/yfinance_source.py` with `auto_adjust=True` explicitly pinned. CSV inputs still need a declared, consistent split/dividend adjustment policy; the CLI cannot verify a user's CSV provenance or whether a vendor may revise historical bars.
2. Current tickers are a survivor-selected pilot, not a historical point-in-time universe. News, earnings, option skew/IV and ASIC short-interest snapshots are not backfilled as if known earlier. The model currently has no market/sector context, calibration stage, uncertainty interval or economic evaluation after spread and fees.
3. `--publish` is intentionally disabled until both an independent calibration/forward-performance gate and a verifiable final-bar/source timestamp exist. A generic CSV has no proof its last bar is final or adjusted. Do not schedule publication unattended or interpret a historical dry run as an issued forecast.
4. Re-evaluate over a broader point-in-time universe with rolling date-grouped folds, separate market regimes, actual issuance history and an untouched final interval. Select and calibrate using prior folds only, then run a forward paper period. If the model still fails a simple baseline, keep the panel in no-call state.

## How to reproduce

```bash
# From the worktree root. Read-only dry run on live historical bars:
uv run python scripts/train_direction_model.py --symbol BHP.AX --symbol CBA.AX --lookback-days 730

# Or deterministic offline CSV input, Date/Open/High/Low/Close/Volume columns:
uv run python scripts/train_direction_model.py --bars BHP.AX=/path/BHP.csv --bars CBA.AX=/path/CBA.csv

# Publish is deliberately blocked until calibration and final-bar provenance exist:
uv run python scripts/train_direction_model.py --bars BHP.AX=/path/BHP.csv --bars CBA.AX=/path/CBA.csv --publish --db /path/forecasts.db

# Once an issuance path has been independently verified, attach outcomes:
uv run python scripts/reconcile_direction_forecasts.py --db /path/forecasts.db --bars BHP.AX=/path/BHP.csv

uv run pytest tests/forecasting tests/dashboard_api/test_forecast_routes.py -q
uv run pytest -q
cd frontend && npm run build
```

The read-only dashboard endpoint `/api/forecast/latest?symbol=BHP.AX` returns a no-call until a validated forecast has actually been issued. The UI deliberately distinguishes experimental probabilities from measured setup win rates and displays when an item is historical/stale.
