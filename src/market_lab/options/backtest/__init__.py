"""Intraday backtests of two-leg option strategies on recorded or uploaded quotes.

Long strangles, ratio spreads and backspreads, replayed against option quotes
-- uploaded CSVs, the synthetic demo, or a local OpenD recording -- with a
target comparison that is chosen on earlier trades and judged on later ones.
Brought in from market_lab_sim, where it ran on its own web server; here it
is served by `dashboard_api.options_backtest_routes` and the Options page.
"""
