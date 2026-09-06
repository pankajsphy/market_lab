---
name: moomoo-capital-anomaly
description: Report unusual capital-flow activity for one stock via the Moomoo/Futu OpenD gateway — money flow, broker buying and selling, short volume and short ratio — over a recent window. Use when the user asks who is buying or selling a stock, asks about institutional or broker flow, asks about short interest or short volume activity, asks why a stock moved on unusual money flow, or asks for a capital-flow anomaly check.
---

# Moomoo capital anomaly

Unusual **capital-flow** activity for one symbol: money flow, broker buy/sell,
short volume and short ratio. One of three sibling skills over the same API
family — see `moomoo-technical-anomaly` (indicator and candlestick anomalies)
and `moomoo-derivatives-anomaly` (options and CBBC flow).

## Prerequisites

**The Moomoo OpenD gateway must be running and logged in** (default
`127.0.0.1:11111`; override with `FUTU_OPEND_HOST` / `FUTU_OPEND_PORT` or the
`--host` / `--port` flags). Unlike the `moomoo-news-search` and
`moomoo-comment-sentiment` skills, this one cannot work without it.

The script imports `futu`, which `market_lab`'s own `.venv` already provides.

## Running it

```bash
uv run python .claude/skills/moomoo-capital-anomaly/scripts/handle_capital_anomaly.py US.AAPL --language-id 2
uv run python .claude/skills/moomoo-capital-anomaly/scripts/handle_capital_anomaly.py HK.00700 --time-range 30 --language-id 2 --json
```

- `stock_symbol` must be market-qualified: `US.AAPL`, `HK.00700`, `SZ.000001`.
  A bare `AAPL` will not resolve.
- `--language-id` defaults to **0, which is Chinese**. Pass `--language-id 2`
  for English unless the user is writing in Chinese (`0` zh-CN, `1` zh-TW,
  `2` en, `4` th, `5` ja).
- `--time-range` is in natural days, default 7.
- `--analysis-dimensions` narrows which dimensions are analysed; omit for all.
- `--json` emits the raw payload.

## Reading the output

The payload is `{method, stock_symbol, time_range, analysis_dimensions,
language_id, data}`, where `data` carries `err_code`, `retMsg`, `time_range`
and `content`.

**`err_code: 1` with an empty `content` means "no anomaly found", not an
error.** That is the common case, and it is a real answer: nothing unusual
happened in the window. Report it as such rather than as a failure or by
widening the window until something appears.

`content` is prose, not structured data — summarise it, and quote the specific
figures it gives rather than restating them loosely.

## Interpreting it honestly

- An anomaly is **something unusual happened**, not a direction. Heavy broker
  buying is not a buy signal, and a short-volume spike is not a top.
- The window is short by default (7 days). Say which window the answer covers.
- This is one lens. If the user is deciding on a trade, the measured setup
  probabilities (`setup-backtest`, `ticker-analysis`) are the evidence; this
  is context around them.
- Never present it as investment advice.
