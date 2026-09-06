---
name: moomoo-derivatives-anomaly
description: Report unusual derivatives activity for one stock via the Moomoo/Futu OpenD gateway — large block options trades with strike, expiry, volume, open interest and premium, implied volatility moves, put/call ratio, and CBBC street ratio. Use when the user asks about options flow, unusual options activity, big call or put buying, smart money positioning, implied volatility changes, or the put/call ratio for a ticker.
---

# Moomoo derivatives anomaly

Unusual **derivatives** activity for one symbol: large block options trades,
implied volatility moves, put/call ratio, and CBBC street ratio. Sibling to
`moomoo-capital-anomaly` and `moomoo-technical-anomaly`.

In practice this is the richest of the three — it returns individual block
trades with side, volume, open interest, V/OI, premium, strike and expiry,
which is information nothing else in this repo has. `market_lab` has no
options data of its own.

## Prerequisites

**The Moomoo OpenD gateway must be running and logged in** (default
`127.0.0.1:11111`; `FUTU_OPEND_HOST` / `FUTU_OPEND_PORT` or `--host` /
`--port`). The script imports `futu`, provided by `market_lab`'s `.venv`.

## Running it

```bash
uv run python .claude/skills/moomoo-derivatives-anomaly/scripts/handle_derivatives_anomaly.py US.NVDA --language-id 2
uv run python .claude/skills/moomoo-derivatives-anomaly/scripts/handle_derivatives_anomaly.py US.NVDA --time-range 30 --language-id 2 --json
```

- `stock_symbol` must be market-qualified (`US.NVDA`, `HK.00700`).
- `--language-id` defaults to **0, Chinese**. Pass `2` for English —
  the options-flow prose is well formed in English and worth reading directly.
- `--time-range` in natural days, default 7.
- `--analysis-dimensions` narrows the dimensions; omit for all.

`err_code: 1` with empty `content` means no anomaly found.

## Reading options flow honestly

This is where it is easiest to over-read, so:

- **A trade's side is not its intent.** A "sell call" line can be a covered
  call, a spread leg, or a closing trade, and the feed cannot tell you which.
  Do not translate one leg into a directional view.
- **V/OI is the useful ratio.** Volume far above open interest suggests new
  positioning rather than closing; volume well below it suggests the opposite.
  The feed reports both — use them, rather than reading raw volume alone.
- **Premium size is not conviction.** A large notional at a far strike can be
  a hedge.
- These are *unusual* trades by construction, so the sample is selected. It
  says nothing about the balance of ordinary flow.
- Report the window, and never present it as investment advice.

## Where this fits

Pair it with a measured setup: `setup-backtest` says what a setup has done on
this ticker, and this says what the options market has been doing lately
around it. The second is context for the first — it enters no measured number.
