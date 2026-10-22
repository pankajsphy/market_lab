# Market Lab Sim

A working US stock probability research project using the same OpenD gateway and data conventions as `market_lab`. It collects prices and historical underlying options data, builds causal daily features, forecasts return distributions, and measures out-of-sample probability quality.

It also includes an independent intraday quote backtester for long call/put strangles on any US stock with standard listed options. See [the strangle module](docs/strangle.md) for inputs, Python usage, execution assumptions and target comparisons.

## Run on this machine

The launcher uses this project's `.venv` if present, otherwise the existing sibling `market_lab/.venv`. It does not change that environment. Python 3.11+ is required.

```bash
cd ~/Documents/personal/market_lab_sim
./scripts/run.sh doctor
./scripts/run.sh collect --symbols AAPL MSFT
./scripts/run.sh snapshot --symbols AAPL
./scripts/run.sh backtest --symbols AAPL
./scripts/run.sh forecast --symbols AAPL
./scripts/run.sh forecast --symbols AAPL --model dtmc
./scripts/run.sh forecast --symbols AAPL --model dtmc2
./scripts/run.sh forecast --symbols AAPL --model hmm
./scripts/run.sh models --symbols AAPL
./scripts/run.sh compare --symbols AAPL
./scripts/run.sh demo --backtest
./scripts/run.sh strangle --demo
```

Forecasts are saved as standalone interactive HTML and strict JSON in `outputs/`. `backtest` now also fits eligible calibration maps and refreshes the forecast report. The report defaults to original estimates and can switch to adjusted estimates. JSON keeps original values at each forecast row's top level, with explicit `raw`, `calibrated` (null when unavailable), and `calibration` evidence fields. Demo files are stored under `outputs/demo/` and clearly marked synthetic. Commands overwrite the latest reports; collected raw datasets and option snapshots are timestamped archives.

For an independent environment:

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install -e '.[moomoo,dev]'
.venv/bin/python -m pytest -q
```

Open the generated HTML file in a browser, or start the local research UI:

```bash
./scripts/run.sh serve --port 8767
```

Then visit http://127.0.0.1:8767/strangle for the **Strangle strategy** page. Run a synthetic demo or upload intraday option quotes, entry instructions and an exchange calendar for any US stock. Set profit targets, stops, costs and a validation date; inspect combined returns and individual leg exits; download results or reopen saved runs.

Existing forecasts are listed at http://127.0.0.1:8767/reports/ and retain their original URLs, such as http://127.0.0.1:8767/US.AAPL_forecast.html. Reports served through this UI link back to the strategy page. See [the strangle guide](docs/strangle.md) for input formats and assumptions. The server listens only on this computer; it does not place trades or fetch a live quote feed.

## Horizons and outputs

The defaults are **1, 2, 3, 5, 10, 20, 60, 126, and 252 trading sessions**. Use any integer daily horizon up to 1260 sessions, provided enough history exists. This version uses daily regular-session data; it has no intraday forecast model.

```bash
./scripts/run.sh forecast --symbols AAPL --horizons 1,5,21,63,126,252
./scripts/run.sh forecast --symbols AAPL --horizons 1:252
./scripts/run.sh forecast --symbols AAPL --model markov
```

Every horizon reports:

- Up, down and exactly flat probabilities, which sum to one.
- Expected simple return and corresponding price; configurable return/price quantiles and central prediction intervals.
- `P(R <= x)`, its exact complement `P(R > x)`, and `P(R >= x)` for configurable thresholds. Inclusive tails can overlap at atoms; they are deliberately named explicitly.
- Probability of touching upper or lower levels within the horizon, using the starting price and daily high/low observations. These are separate from terminal probabilities and do not resolve intraday event ordering.
- Loss VaR and expected shortfall at the configured confidence. A negative loss value means a gain under that estimate. Expected shortfall includes the exact tail mass, including fractional weight at a discrete boundary.
- Training evidence, active/missing features, and Markov regime diagnostics where relevant.

Define `R(t,h) = adjusted_close(t+h) / adjusted_close(t) - 1`. All terminal probability and risk outputs come from one weighted empirical distribution **within each horizon**. Calibration separately corrects the maximum/minimum return distributions for touch events. Analog models and calibration maps are fitted separately across horizons; their marginals need not describe a common joint price path. Raw Markov simulations share the same paths across horizons. Cross-horizon ordering of calibrated touch probabilities is not enforced.

## Models

`markov`: the imported causal volatility classifier assigns calm/elevated/stressed regimes. Transition counts and OHLC pools use the most recent 252 sessions by default (`model.markov_window_sessions`). Counts have a configurable symmetric Dirichlet prior. Each simulated path draws its own transition matrix, then resamples whole historical OHLC days by `(source regime, destination regime)`. Sparse cells fall back to destination/global samples and are reported. This is an observable-state Markov bootstrap, **not a hidden Markov model**. It uses realized volatility, not the optional IV/oscillator features.

`dtmc`: a separate first-order finite-state chain using RSI and lagged historical IV percentile, fitted over the most recent 252 sessions by default. The default rules are:

| State | Rule |
| --- | --- |
| `bear_high_vol` | RSI < 40 and IVP > 65% |
| `neutral_low_vol` | 40 <= RSI <= 60 and IVP < 35% |
| `bull_trending` | RSI > 60 and IVP < 50% |
| `mixed` | Every other combination with finite RSI and IVP |

Missing IV/RSI produces an **unknown** observation, not a mixed state. Only adjacent known sessions contribute transitions; gaps are never compressed into one-day transitions. The IV percentile is the existing causal rolling percentile (up to 252 sessions, minimum 60 available observations), using the configured lagged underlying IV history. Rules and thresholds are configurable in `[dtmc]`; normalized RSI/IVP thresholds use fractions, e.g. `0.40` for RSI 40.

For observed rows, `P[i,j] = count[i,j] / sum(count[i,:])` is the exact MLE by default (`dtmc.transition_prior = 0`). The raw MLE matrix records undefined rows as null. To make simulations possible, rows with no outgoing observations explicitly fall back to pooled observed destination frequencies; a positive configured Dirichlet prior instead supplies regularization. Both the raw MLE and the matrix actually used are reported. Whole-day OHLC returns are bootstrapped by `(source, destination)` with disclosed destination/global fallbacks in sparse cells. The names describe rules: neither mean reversion nor a future trend is established by assigning a state.

`dtmc2`: a separate **second-order** variant with `P(S[t+1] | S[t], S[t-1])`. The four rule states become 16 ordered pair states. Only adjacent known triples inside the same rolling window are counted, and valid pair transitions have the form `(a,b) -> (b,c)`. A 252-session window supplies at most 250 triples, so many pair rows are sparse. `dtmc.order2_prior_strength = 20` shrinks the next-state distribution toward the current base state's first-order row; unseen pairs use that row directly. Setting this strength to zero exposes observed-row MLE while retaining explicit fallback for unseen rows. The report shows 16 pair rows by four next-state columns, and the database also retains the complete 16-by-16 transition matrix. Sparse triple price emissions back off to first-order transition, destination-state and global pools inside the window.

`hmm`: a separate Gaussian-emission HMM fitted with **Baum–Welch EM**, implemented in NumPy without installing or altering the sibling environment. Defaults use three hidden states; daily log return, realized volatility, RSI and MACD are continuous required features, with headline IV and IV percentile added when current and historical availability permits. No manual RSI/IV bins are used. Optional features, state count and fitting settings are configurable in `[hmm]`.

The HMM standardizes emissions using only eligible observations in the current historical prefix and the most recent **252 sessions**, requiring at least 200 complete rows by default. Missing observations split sequences instead of joining nonconsecutive dates. Three K-means++ initializations are refined by scaled forward/backward EM; the fit with the greatest training likelihood is selected. Diagonal covariance floors and positive transition pseudo-counts regularize fitting. The saved diagnostics include convergence, likelihood history, posterior state mass and all restart results. EM can reach local optima; numerical convergence is not forecasting validation.

The current **filtered posterior** supplies initial-state uncertainty. Smoothed responsibilities are used only inside the available training prefix to estimate state-conditioned price emissions. Future latent states evolve according to the fitted transition matrix; prices bootstrap posterior-weighted whole OHLC days. Thus pricing is an empirical emission layer coupled to the Gaussian indicator HMM, **not** direct Gaussian price sampling. Raw paths are shared across horizons and preserve daily high/low bounds. The fitted DTMC/HMM transition matrix stays fixed during simulation; transition-parameter uncertainty and unseen tails are not represented.

HMM state names (`latent_0`, etc.) are ordered by the fitted mean daily log return where available. They are statistical clusters and can change interpretation after refitting. Indicators alone cannot identify an economic mechanism such as institutional accumulation. Diagonal Gaussian emissions also approximate correlated, bounded and heavy-tailed features and do not remove the dependence introduced by rolling indicators.

`analog`: for each horizon, find historical origins with similar standardized daily features. Feature scales are fitted on eligible training rows only. Return distributions use observed subsequent returns and extrema with distance weights. Optional options features are admitted only when available now and in enough historical rows. The output records exactly which features were used. Correlated/overlapping origins mean the effective weight count is not an independent sample count.

`ensemble` (default): a fixed 50/50 probability mixture of Markov and analog distributions, configurable with `model.markov_weight`. The weight is a starting research assumption; it has not been optimized or validated as superior.

`historical`: unconditional empirical forward returns, used as the benchmark at identical evaluation dates and horizons.

Inputs include lagged returns, moving-average distance, RSI, MACD, stochastic, MFI, Bollinger width, ATR, volume ratio, realized volatility, historical headline IV, IV changes/percentile, IV minus realized volatility, and put/call volume and OI ratios. Snapshot-derived ATM IV by tenor, term slope and delta skew become eligible as history accumulates. A few snapshots cannot train these features.

All seven modes use the same horizon/distribution outputs. Model-specific reports, calibration artifacts and backtests use separate filenames: `US.AAPL_dtmc_forecast.html`, `US.AAPL_dtmc2_forecast.html`, `US.AAPL_hmm_forecast.html`, `US.AAPL_markov_forecast.html`, etc. The default ensemble retains `US.AAPL_forecast.html`. Generating an alternative model does not replace the ensemble report or borrow its calibration.

```bash
./scripts/run.sh backtest --symbols AAPL --model dtmc
./scripts/run.sh backtest --symbols AAPL --model dtmc2
./scripts/run.sh backtest --symbols AAPL --model hmm
```

The chronological evaluator skips and records dates on which a sequence model lacks sufficient inputs, together with that date's baseline forecast. DTMC cannot backtest a period before usable IV history exists. HMM can fit the configured price features when optional IV is unavailable; calibration still matches the active feature set. A new model needs its **own** completed backtest before corrections are available.

### Comparing completed models

After running each model's backtest, generate a comparison on identical dates:

```bash
./scripts/run.sh compare --symbols AAPL
# Or compare an explicitly chosen subset:
./scripts/run.sh compare --symbols AAPL --models dtmc dtmc2 hmm
```

The default comparison includes ensemble, volatility Markov, DTMC, second-order DTMC and HMM, plus the historical baseline. All supplied model results must match the current data, model configuration and code; stale backtests are rejected. The command writes `outputs/US.AAPL_model_comparison.html` and `.json`. The HTML lets you choose a horizon and either matching-current-inputs or all-historical-inputs scope.

Original estimates are scored on the intersection of forecast dates across models. A separate original-versus-adjusted table uses dates where **every** compared model had an eligible correction; this can be much smaller than each model's own evaluation sample. Pairwise differences include second-order DTMC minus first-order DTMC and HMM versus DTMC/ensemble, with approximate moving-block intervals when sample sizes permit. Missing/failed fitting dates, overlapping outcomes, calibration eligibility and date ranges are explicit. The comparison does not automatically select a model or tune a window; using it to select a configuration would require another later evaluation period.

### Drift and memory

The Markov property specifies dependence on the current state; **time-homogeneous** transitions are a separate assumption of these implementations. The rolling window is re-fitted when new inputs are supplied on a subsequent forecast command, while each individual forecast still uses a fixed matrix. Configure `dtmc.window_sessions`, `hmm.window_sessions` and `model.markov_window_sessions` independently. State indicators retain their causal lookbacks even when those lookbacks extend before the estimation window.

A 252-session window adapts more quickly but has greater parameter uncertainty and fewer rare-regime observations. A one-year projection from a one-year fit can extrapolate a recent trend too strongly; it is not evidence for highly confident long-horizon probabilities. Longer windows, regime stress periods and chronological model comparisons are needed to assess that trade-off. Changing a fitting window invalidates prior calibration/evaluation; the old correction is not reused.

Second order remembers two state labels. It does **not** distinguish one day in a crash from twenty days in the same crash state. RSI, volatility and IV percentile already summarize some longer history, but explicit run length/drawdown duration or a semi-Markov duration model would be needed to model that distinction directly. Those duration extensions are not implemented here.

The rolling **model fitting** window is also separate from the probability-calibration history. The latter still uses the configured number of previously matured out-of-sample forecasts; shortening the model window does not create more independent calibration outcomes.

## Per-ticker model database

`[model_store].database` defaults to **`data/models.sqlite3`**. The configured `[universe].symbols` list is the watchlist for commands without `--symbols`; no separate moomoo watchlist is imported automatically. Every DTMC/DTMC2/HMM forecast fits or retrieves the model for each requested ticker and stores:

- Ticker, model, as-of session, creation/use timestamps, settings, feature names and an exact input/code fingerprint.
- The transition matrix as queryable JSON, plus transition counts and diagnostics.
- For HMM: feature scaling, Gaussian means/variances, sequence initial probabilities, the current filtered posterior, training responsibilities and the OHLC emission pools needed to generate prices.
- For DTMC: rule settings, state history, counts, empirical return pools and fallback diagnostics.

Full fit payloads are compressed JSON rather than executable pickle. SQLite transactions and a write-ahead log protect writes. `model_fits` retains versioned records; `latest_model_fits` exposes the most recently created fit at the latest session for each ticker/model. Cache reuse requires the exact data, feature values, settings, fitting seed and implementation to match. Different dates, revised input data or relevant changes produce a new version. Changing only forecast horizons or simulation path count can reuse the DTMC/HMM fit. Fits are not updated incrementally or automatically scheduled.

Counting a DTMC transition matrix is cheap. Iterative HMM fitting is the cost worth caching; OHLC simulations and walk-forward evaluation can also be expensive. Saving **only** the transition matrix would be insufficient to reproduce an HMM forecast. The original `markov`/`ensemble` engine also stores its volatility-chain transition diagnostics under model `markov`, with `fit_kind = transition_snapshot`; it recomputes its inexpensive transition counts and simulations.

Inspect saved models for the configured watchlist, or an explicit symbol list:

```bash
./scripts/run.sh models
./scripts/run.sh models --symbols AAPL MSFT
```

For SQL clients, the following query reads matrices without decompressing model payloads:

```sql
SELECT symbol, model, as_of_session, fit_kind, transition_matrix_json
FROM latest_model_fits
ORDER BY symbol, model;
```

## Moomoo conventions and availability

The quote client follows `market_lab`: `US.AAPL` symbol codes, `OpenQuoteContext` with context-managed cleanup, `RET_OK` checking, QFQ adjusted daily RTH bars, numeric placeholder cleaning, 200-contract snapshot batches and rolling request budgets. It retrieves **all pages** for prices and option history and rejects repeated keys/page-limit exhaustion.

Endpoint configuration uses `MOOMOO_OPEND_HOST` and `MOOMOO_OPEND_PORT`. Only these endpoint variables and their owner-suffixed variants are read from the configured sibling `.env`. Precedence is process environment, local `.env`, sibling `.env`, TOML defaults. Set `moomoo.owner` only with a corresponding `MOOMOO_OPEND_PORT_<OWNER>`. This project uses quote contexts only.

`collect` backfills `get_option_underlying_his_volatility` and `get_option_underlying_his_statistic`, reusing the existing project's adapters. Vendor IV is in percentage points and is converted to decimals. Bars are always refetched over the complete requested range so newly downloaded adjustment bases are not appended to an older basis. The current New York calendar date is conservatively excluded, even after the close, to avoid incomplete daily bars.

Historical IV/volume features use a one-session lag; OI uses two sessions by default. These are conservative **availability assumptions**, not proof that downloaded historical values match the vendor's original publication vintage. Revised historical data remain a backtest limitation. Spot price ranges refer to the stored adjusted closing-price basis, not guaranteed future raw quotes after corporate actions.

`snapshot` gets current contracts and quote/Greek snapshots for every available expiry within the configured range. It saves collection timestamps and source quote fields, filters liquidity, and computes ATM total-variance interpolation without extrapolating missing tenor brackets. Features join backward on collection time, with a four-calendar-day freshness bound and a 16:30 New York daily decision cutoff. A snapshot captured today cannot be inserted into a forecast for an earlier date. Vendor last-update timestamps are preserved where supplied, but collection time and spread/OI filters do not guarantee fresh IV.

The SDK writes logs in its standard `~/.com.moomoo.OpenD/Log` directory. Request budgets are local to this process; running multiple collectors or the market_lab dashboard concurrently still shares the account's quotas. History quotas and entitlements depend on the gateway/account. Unsupported options endpoints are reported and price collection still succeeds; use `--price-only` to skip options explicitly.

## Calibration

Calibration is enabled by default. It uses completed **out-of-sample forecasts**, not simulated paths, as observations. At each historical forecast date the base model is refitted, the correction is learned from earlier matured outcomes, and the adjusted forecast is scored on its later outcome. The calibration history satisfies `label_end < forecast_origin`; previous evaluation outcomes can become training observations only after they mature. There is no random split and no fitting a correction to the outcomes used to evaluate that same correction.

The method is a regularized histogram of probability integral transforms (PITs), separately for each horizon and for terminal, maximum, and minimum returns:

1. Record the original forecast CDF at the actual outcome. A deterministic hash supplies reproducible randomization within CDF jumps for tied/discrete observations.
2. Group PIT observations into ten equal-width bins. Add a uniform prior with strength 60. The data's total weight is the number of greedily selected disjoint outcome windows, rather than the number of overlapping forecasts. This is a conservative evidence proxy, **not an estimate of independent sample size**.
3. Integrate these bin masses to form a monotonic, piecewise-linear map `G` with endpoints zero and one. Reweight each unique return atom so the corrected CDF equals `G(F_original(return))`.
4. Correct high and low return marginals separately. Project their CDFs onto `F_max <= F_terminal <= F_min` so touch/terminal bounds, threshold nesting, and certain touches of the starting price are preserved. This does not reconstruct a joint price path or barrier ordering.
5. Recompute terminal probabilities, expected return/price, quantiles, intervals, VaR and expected shortfall from the corrected terminal distribution. Report both original and adjusted values.

Defaults require **100 completed forecasts and 30 disjoint outcome windows**, retaining at most 500 observations per horizon. By default, history must have exactly the same active feature names as today's forecast, so historical price-only forecasts cannot calibrate today's IV-informed estimate. Changing available IV/surface features can temporarily reduce eligibility. Thresholds and smoothing are configuration choices fixed before evaluation; they have not been optimized for the reported AAPL results.

```toml
[calibration]
enabled = true
bins = 10
min_samples = 100
min_disjoint_windows = 30
prior_strength = 60.0
window_samples = 500
match_features = true
```

Insufficient evidence leaves the original distribution unchanged and records a reason. A status of `applied` means a correction was fitted and used; it does **not** mean predictive advantage or reliability has been established. Coverage calibration does not guarantee calibrated probabilities conditional on every indicator/regime, accurate means, or reliable tail loss estimates. Reweighting cannot create unprecedented terminal returns outside the original support. The report gives the fraction of calibration outcomes outside that support.

`forecast` uses the saved backtest only when its full data/configuration/code signature and CSV content hash match. After collecting new data or changing settings/code, rerun `backtest`; stale evidence is not applied. Enabled calibration requires identical `forecast.paths` and `backtest.paths` to keep the forecast producer consistent. No automatic schedule or model/ensemble-weight tuning is introduced.

Generated artifacts for each symbol:

| File in `outputs/` | Contents |
| --- | --- |
| `US.AAPL_forecast.html` / `.json` | Original and adjusted estimates, evidence, and chronological comparisons |
| `US.AAPL_backtest.csv` | Outcomes, dates, feature signatures, original/adjusted scores, raw event probabilities, quantiles, PITs and calibration eligibility |
| `US.AAPL_backtest.json` | Full-history scores, matched-date comparisons, reliability bins, regime breakdowns, PIT histograms and approximate block intervals |
| `US.AAPL_forecast_history.jsonl.gz` | Compressed retrospective forecast ledger: complete raw return/weight/extrema arrays, model evidence, calibration maps, and eventual outcomes; the first line is metadata |
| `US.AAPL_calibration.json` | Current per-horizon correction maps, settings, date cutoffs and evidence counts |

The ledger is streamed to a temporary file and published only when complete. It can be large because distributions are retained at full numeric precision. These are forecasts reconstructed from today's saved historical dataset, not archived contemporaneous vendor vintages. The outcomes stored in the retrospective ledger must always be filtered by `label_end` when used for calibration.

## Backtesting and limitations

Every forecast is refitted using the data prefix ending at its origin. Analog training labels satisfy `label_end < forecast_origin`, so unmatured outcomes are excluded. Feature construction is causal, options inputs are lagged, and snapshots are joined by actual availability. There is no random train/test split or full-sample normalization.

Scores include Brier/log loss for direction, Brier scores for terminal and touch threshold events, CRPS for terminal and extremum distributions, quantile losses, interval coverage/width, mean forecast errors, VaR breaches and reliability bins. Touch outcomes use actual future daily highs/lows and include the starting price. Reliability and coverage assess calibration; Brier/log loss/CRPS also reflect other aspects of forecast quality.

The report prefers matched-date scores: original, adjusted and historical baseline estimates on the **same eligible dates within a horizon**. It defaults to forecasts with today's active feature names; a separate selector exposes all historical inputs, including older price-only forecasts. Matching-input evaluation is saved in `current_feature_evaluation` in forecast JSON. It also saves full-history scores, which cover different dates when a correction is unavailable. Breakdowns by volatility regime and sample counts are retained. Approximate 95% intervals for paired score differences use 1,000 moving-block resamples with block length `max(5, ceil(horizon / step_sessions))` forecast origins. Intervals are omitted unless there are at least 30 paired forecasts and five full blocks. Nonstationarity, feature-availability gaps and longer dependence can still invalidate their coverage; no significance claim is made.

Defaults evaluate up to 500 eligible origins per horizon, **5 sessions apart**, after 756 initial training sessions, with **5,000 paths** per forecast. Longer horizons have fewer matured forecasts and far fewer disjoint outcomes. This is a larger offline computation than the original 12-origin quick check. The result automatically refreshes the report; repeating `forecast` reuses matching saved evidence.

**Applying a correction does not establish calibration, predictive advantage, profitability or production readiness.** The empirical models cannot represent unprecedented tails reliably; the analog model can overemphasize correlated indicators or historical episodes. The engine does not explicitly condition on future earnings, macro releases, dividends, corporate actions, or trade execution costs. More paths reduce Monte Carlo noise, not model error. Ensemble weights remain fixed; selecting them would require an additional chronological model-selection process.

## Project layout

```text
src/market_lab_sim/
  data/         OpenD integration, option history/surfaces, persistence
  core/         imported technical indicators
  models/       causal regimes, Markov bootstrap, analog forecasts, CDF outputs
  features.py   point-in-time joins and daily indicators
  engine.py     forecast orchestration
  model_store.py  SQLite fit cache and transition-matrix history per ticker/model
  comparison.py  matched-date model/calibration comparisons and standalone HTML
  calibration.py  matured-outcome PIT maps and coherent marginal corrections
  backtest.py   chronological evaluation and baseline comparison
  report.py     self-contained interactive HTML
  cli.py        command-line entry points
tests/          numerical, timing, pagination and schema checks
REUSE.md        source provenance and local adaptations
```

Moomoo references: [historical K-lines](https://openapi.moomoo.com/moomoo-api-doc/en/quote/request-history-kline.html), [option chain](https://openapi.moomoo.com/moomoo-api-doc/en/quote/get-option-chain.html), [market snapshots](https://openapi.moomoo.com/moomoo-api-doc/en/quote/get-market-snapshot.html). The installed SDK and market_lab's existing underlying-history implementation also informed the integration; historical headline IV and a historical full option surface are different datasets.

Calibration background: [Kuleshov, Fenner & Ermon (2018)](https://proceedings.mlr.press/v80/kuleshov18a.html) and [scikit-learn's probability calibration guide](https://scikit-learn.org/stable/modules/calibration.html). The histogram regularization, eligibility gates, feature matching and extremum ordering here are project-specific implementation choices; the paper's asymptotic results are not a guarantee for these dependent financial observations.

Sequence-model background: [hmmlearn's HMM and Baum–Welch tutorial](https://hmmlearn.readthedocs.io/en/stable/tutorial.html) and [statsmodels' Markov switching examples](https://www.statsmodels.org/stable/examples/notebooks/generated/markov_regression.html). The local diagonal-Gaussian implementation, rule definitions and empirical OHLC pricing layer are project-specific choices and still require independent forecast evaluation.


## market_lab UI and scheduling

The sibling market_lab dashboard integrates saved reports at `/forecasts`.
Its Forecasts page reads this project's configured report directory directly;
the standalone server remains optional. Use the ticker/report selectors for
model comparison, forecasts, transition matrices and calibration evidence.

The dashboard's Tasks facility includes `refresh_price_forecasts` and
`evaluate_price_forecasts`. Their defaults are Tue–Sat 00:30 New York for daily
refitting and Saturday 02:00 New York for chronological evaluation/calibration.
The after-midnight timing respects the collector's exclusion of today's bar.
These schedules refit the current fixed settings, not a hyperparameter search.

The task runner invokes `market_lab_sim.scheduled` in an isolated process,
reuses results when exact inputs/settings match, records logs in
`work/scheduled_runs`, and stages reports before publishing them. Dry runs
isolate reports and model fits, limit the universe to one ticker and shorten
evaluation to 20 origins. The Tasks review/dry-run/enable gates still apply.
The default universe is `[universe].symbols`; the job can instead use the
market_lab US watchlist or explicit tickers. A failed IV refresh is reported
as a job failure rather than silently using an older IV download.

New data can invalidate stored calibration; daily forecasts then show the
original estimates until a matching evaluation finishes. Previously published
comparisons retain their original data dates. Full evaluations use the configured
backtest history and can occupy the scheduler for a substantial time.

### Ratio spreads and backspreads

The **Options strategies** UI at `/strangle` (also `/options`) supports call and put ratio spreads and backspreads alongside the existing strangle. Choose a strategy, set contracts bought/sold and reference capital per spread unit, then run the synthetic demo or upload historical quotes for any US stock. Targets and stops close the whole spread and use net package profit/loss as a fraction of reference capital. That capital amount is not margin or a loss limit; call ratio spreads have unlimited upside loss.

The Python API is `market_lab_sim.spreads`; the CLI is `./scripts/run.sh spread --demo --strategy backspread --option-type call`. See [the spread guide](docs/spreads.md) for CSV schemas, exact execution assumptions, short-option limitations and examples. Saved strangle comparisons remain compatible.

### Select stocks and options through Moomoo OpenD

In **Your data**, choose **Moomoo OpenD** to search US stocks, load option expiries, select strategy contracts and view bid/ask quotes, IV, Greeks, volume and open interest. The connection uses the existing OpenD configuration and quote permissions. **Upload CSV files** remains available.

Current snapshots can be recorded locally during the US regular session and then used in the existing target comparison for strangles, ratio spreads and backspreads. Saved recordings include downloadable quotes, entries and session files. This is quote-only research: no orders or account operations are performed. See [OpenD UI setup and data limits](docs/opend.md).
