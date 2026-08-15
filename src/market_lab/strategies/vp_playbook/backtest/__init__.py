"""Bar-by-bar trade simulation for any setup's TradeLevels: `engine.py` walks
each level forward to its entry, applies an exit rule from `exit_rules.py`
bar by bar, and `report.py` aggregates the resulting trades into win
rate/expectancy/drawdown stats.
"""
