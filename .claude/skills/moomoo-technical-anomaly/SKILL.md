---
name: moomoo-technical-anomaly
description: Report unusual technical activity for one stock via the Moomoo/Futu OpenD gateway — candlestick patterns and indicator anomalies across MACD, RSI, KDJ, BOLL, CCI, BIAS, ARBR, VR, PSY, OSC, WMSR and moving averages — over a recent window. Use when the user asks whether a stock is showing unusual technical signals, asks about indicator crossovers or overbought/oversold anomalies, or asks for a technical anomaly check.
---

# Moomoo technical anomaly

Unusual **technical** activity for one symbol: K-line patterns plus anomalies
across MACD, RSI, KDJ, BOLL, CCI, BIAS, ARBR, VR, PSY, OSC, WMSR and moving
averages. Sibling to `moomoo-capital-anomaly` and `moomoo-derivatives-anomaly`.

## Prerequisites

**The Moomoo OpenD gateway must be running and logged in** (default
`127.0.0.1:11111`; `FUTU_OPEND_HOST` / `FUTU_OPEND_PORT` or `--host` /
`--port`). The script imports `futu`, provided by `market_lab`'s `.venv`.

## Running it

```bash
uv run python .claude/skills/moomoo-technical-anomaly/scripts/handle_technical_anomaly.py US.NVDA --language-id 2
uv run python .claude/skills/moomoo-technical-anomaly/scripts/handle_technical_anomaly.py US.NVDA --indicator-filters MACD,RSI --time-range 30 --language-id 2
```

- `stock_symbol` must be market-qualified (`US.NVDA`, `HK.00700`).
- `--language-id` defaults to **0, Chinese**. Pass `2` for English.
- `--time-range` in natural days, default 7.
- `--indicator-filters` narrows to specific indicators; omit for all.

`err_code: 1` with empty `content` means **no anomaly found** — a real answer,
not a failure.

## Relationship to market_lab's own indicators

This reports Moomoo's view. `market_lab.core.indicators` and
`core.trend_matrix` compute RSI, MACD, Bollinger Bands and structure locally,
on bars this repo fetched, and those are what every backtested number here is
built from. When the two disagree, say so — different data windows and
different parameter choices are the usual reason, and neither is authoritative.

Use this as a second opinion or a "what is Moomoo flagging today?" check, not
as the source of truth for anything measured.

## Interpreting it honestly

- An anomaly is unusual, not directional.
- Indicator anomalies are the noisiest category here; a stack of them is not
  a confluence in the sense `market_lab`'s filters mean.
- State the window. Never present it as investment advice.
