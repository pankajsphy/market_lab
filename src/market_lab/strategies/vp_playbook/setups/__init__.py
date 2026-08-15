"""Setup detectors: each module exposes a `detect(df, **params) -> list[TradeLevel]`
pure function. Both the backtester (`market_lab.strategies.vp_playbook.backtest.engine`) and the
scanner (`market_lab.scanning.scanner`) call these same functions -- see `base.py`
for the shared `TradeLevel` type.
"""
