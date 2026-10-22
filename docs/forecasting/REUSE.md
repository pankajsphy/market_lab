> **Historical record.** This describes what market_lab_sim copied from market_lab while it was a
> separate project. Since it moved into `market_lab.forecasting.distribution` (2026-10), the copies
> are gone: it imports the originals, and its fixes (flat RSI/MFI = 50, refusing partial option
> history, quote `update_time`) were upstreamed.

# Code imported from market_lab

Source: `/Users/psharma/Documents/personal/market_lab`, working tree based on commit `3586491eb789cd7c42ba04e2fd071f42b81495fe`. Importing the user-owned code was explicitly requested. `reuse-manifest.json` records hashes of the source file bytes used; the working tree may contain changes beyond that commit.

| Source | Destination | Adaptation |
|---|---|---|
| `data/moomoo_frames.py` | `data/moomoo_frames.py` | Numeric/JSON placeholder helpers copied unchanged. |
| `data/moomoo_options.py` | `data/moomoo_options.py` | Namespace changed; SDK import avoided for offline use; option quote timestamps retained; history raises on repeated/exhausted pagination rather than silently returning a partial result. |
| `data/moomoo_limits.py` | `data/moomoo_limits.py` | Rolling limiter and shared registry extracted; conservative quote endpoint budgets; subscription ledger omitted because these calls do not subscribe. |
| `core/indicators.py` | `core/indicators.py` | Selected SMA, EMA, RSI, MACD, stochastic, MFI, ATR, volume ratio and Bollinger helpers. Flat RSI/MFI convention corrected to neutral 50. |
| `probabilities/regimes.py` | `models/regimes.py` | Causal realized-volatility ranking and transition-count helpers copied unchanged. |
| `data/moomoo_client.py` | `data/moomoo_client.py` | Connection/context-manager/return schema pattern adapted; explicit daily QFQ semantics, complete pagination, rate-limited calls, socket preflight and test injection added. |
| `probabilities/squeeze_sim.py` | `models/markov.py` | Whole-day log-move resampling and per-path Dirichlet transition matrix algorithm adapted for general return distributions. Strategy/earnings/implied-measure code omitted; sparse cells use empirical fallback pools. |

The endpoint environment convention comes from `dashboard_api/moomoo_routes.py`. The project imports a snapshot of relevant code into its own namespace, so it does not require importing the whole market_lab application at runtime. Future upstream changes are not automatically inherited. The shell launcher can reuse market_lab's existing Python environment without changing it.
