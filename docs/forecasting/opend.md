# Moomoo OpenD in Your data

The Strategy backtests page (`/options/backtest`) now provides **Your data → Moomoo OpenD**. It uses the quote connection already configured for `market_lab_sim`.

1. Start Moomoo OpenD and sign in. The default connection is `127.0.0.1:11111`; the app uses the host and port resolved by its existing configuration, including supported environment overrides.
2. Open the local UI and choose **Your data → Moomoo OpenD**.
3. Search a US stock ticker or company name, select the stock, and choose **Load expiries**.
4. Choose an expiry and **Load contracts**. Select both strategy legs, then **Refresh selected quotes**.
5. Review bid/ask prices, displayed sizes, IV, delta, gamma, theta, vega, open interest, volume and the source timestamps. Entry cost is an indicative estimate including the selected entry fees and slippage.
6. To test exits, expand **Record quotes for a comparison**, choose position units and a recording window, then **Start quote recording** during the US regular session.
7. After recording completes, choose **Compare recorded quotes**. Reopen older recordings with **Use selected recording**, or download the quotes, entries and session CSVs. Completed comparisons also remain in the existing Saved comparisons list.

**Upload CSV files** remains available in the same Data source selector. Each OpenD recording selects one stock, expiry and pair of contracts; uploaded datasets can contain multiple stocks and entries.

## What data is available

The stock directory comes from `get_stock_basicinfo`, expiries from `get_option_expiration_date`, contract identities from `get_option_chain`, and prices/Greeks from `get_market_snapshot`. The app never opens a trade context, queries accounts, unlocks trading, places orders or buys market-data subscriptions. Available fields depend on the user’s OpenD login and quote entitlements. The UI surfaces connection and entitlement errors; it does not substitute invented quotes.

The [option chain endpoint](https://openapi.moomoo.com/moomoo-api-doc/en/quote/get-option-chain.html) supplies contract metadata. The [snapshot endpoint](https://openapi.moomoo.com/moomoo-api-doc/en/quote/get-market-snapshot.html) supplies current prices and option analytics. A snapshot is not a historical bid/ask path; historical option candles cannot establish which leg crossed its executable target first. This UI records new observations locally instead of presenting candles or a single snapshot as a historical replay.

Stock searches use the US stock directory, cached for 15 minutes, with up to 40 search matches. Expiry/chain data is cached for up to two minutes. The nearest 80 eligible contracts receive snapshot fields when the chain loads; Refresh selected quotes fetches fresh snapshots for the chosen pair, including farther strikes. The existing client rate limits API requests. Only standard, unsuspended 100-share options on the chosen stock and expiry are accepted; adjusted or unknown-standard contracts are excluded. The selector filters leg types and strike order for strangles, ratio spreads and backspreads, and the server validates them again before recording.

IV is displayed in the percentage units supplied by the SDK, without multiplying it by 100 a second time. Missing numeric values, including `N/A`, remain missing. Sizes are carried as contract quantities and validated by the replay. The snapshot’s `update_time` is interpreted in US Eastern time with daylight saving and retained as the freshness proxy; it is not a separate exchange timestamp for each bid and ask. The local observation time is also saved. Unknown or future source timestamps invalidate prices rather than being silently relabeled as fresh quotes.

## Recording and replay

Recording samples the underlying and both options approximately every 10 seconds. The first sample must have a fresh underlying price and usable, recent option data. Quote quality can change thereafter; stale/invalid updates are retained so older quotes cannot silently survive an invalid update. Missing fields are never replaced with last-trade prices, zero premiums or invented sizes.

A recording sets its planned entry and final exit when it starts. Recording continues through a 60-second exit retry window. Both the planned exit and retry window must fit before the US session close and expiry. The [OpenD trading calendar](https://openapi.moomoo.com/moomoo-api-doc/en/quote/request-trading-days.html) determines whether the day trades: US whole sessions use 09:30–16:00 ET and morning-only sessions use 09:30–13:00 ET. Unknown calendar types are rejected. This recorder supports one regular-session window of 1–390 minutes, constrained by the remaining session time; it does not record a multi-day strategy automatically.

Only one recording runs at a time. It continues if the browser closes while the market_lab backend keeps running. Stopping early preserves the original planned exit; absent exits remain incomplete under the configured quote-freshness rules. A server restart does not resume a prior recording: a saved in-progress recording is shown as interrupted. Transport failures are reported and retried on the next sample; gaps are not interpolated.

Files are stored beneath the configured report directory in `opend/recordings/<id>/`: `recording.json`, `quotes.csv`, `entries.csv` and `sessions.csv`. A recording fixes its selected contracts, contract counts, position units and spread reference capital. Reopening it restores those settings. Profit targets, stop policies and costs can then be compared using the same recorded entries. Each saved comparison includes the recording ID, source label and input fingerprints.

This is a forward-recorded sample, not full historical NBBO, a forecast, or proof of a strategy’s optimal target. Ten-second sampling can miss moves between observations. Displayed leg quotes do not guarantee a package fill; the existing replay assumptions and short-option limitations still apply. See the [strangle](strangle.md) and [spread](spreads.md) guides.
