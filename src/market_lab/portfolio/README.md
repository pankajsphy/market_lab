# Portfolio Module

This folder contains the refactored portfolio tracker code from the notebook.

## Structure

- `db.py`: `PortfolioDB` class (SQLite positions, trades, P/L calculations)
- `ledger.py`: pure replay of the trade ledger into positions and realized P&L
- `contracts.py`: option symbols and the contract multiplier
- `currency.py`: which currency a ticker is denominated in
- `live_prices.py`: adapter to `moomoo_custom_skills/shared/quote_provider.py`
- `data/portfolio.db`: default SQLite database created automatically

## Two things quantity x price does not tell you

Both were bugs before they were modules, and both are silent -- the numbers
look like money either way.

**An option is not a share.** `shares` counts *contracts* for an OCC symbol
like `NFLX261002P69000`, each over 100 underlying shares, so 2 at 0.53 costs
$106 rather than $1.06. `contracts.contract_multiplier` is the single place
that distinction becomes arithmetic. Prices stay per underlying share, so
`avg_cost` remains comparable to `last_price`; only the aggregates scale.

**An ASX dollar is not a US dollar.** `currency.currency_of` reads the
ticker (`.AX` is AUD, everything else USD), and totals are taken strictly
within a currency -- `get_summary` returns one block per currency and no
combined figure. Nothing is converted, so no total depends on a fetched FX
rate. Cash carries its own `currency` column, backfilled to AUD.

## Notebook usage

The notebook imports:

- `from portfolio import PortfolioDB`
- `from portfolio.db import DEFAULT_DB_PATH`

`PortfolioDB()` uses `portfolio/data/portfolio.db` by default.
