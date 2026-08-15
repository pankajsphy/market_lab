# Portfolio Module

This folder contains the refactored portfolio tracker code from the notebook.

## Structure

- `db.py`: `PortfolioDB` class (SQLite positions, trades, P/L calculations)
- `live_prices.py`: adapter to `moomoo_custom_skills/shared/quote_provider.py`
- `data/portfolio.db`: default SQLite database created automatically

## Notebook usage

The notebook imports:

- `from portfolio import PortfolioDB`
- `from portfolio.db import DEFAULT_DB_PATH`

`PortfolioDB()` uses `portfolio/data/portfolio.db` by default.
