import pandas as pd

from scripts.reconcile_direction_forecasts import main
from market_lab.forecasting.direction.store import ForecastStore


def test_reconcile_cli_fills_outcome_without_changing_probability(tmp_path, capsys):
    db = tmp_path / "forecasts.db"
    store = ForecastStore(db)
    store.issue({"symbol": "AAA", "market": "US", "timeframe": "daily",
                 "as_of": "2025-01-02T00:00:00", "target_bar_end": None,
                 "p_up": 0.6, "p_not_up": 0.4, "model_version": "v1",
                 "coverage": 100, "data_freshness": "historical", "no_call_reason": None})
    csv = tmp_path / "aaa.csv"
    pd.DataFrame({"Date": ["2025-01-02", "2025-01-03"], "Open": [100, 101],
                  "High": [101, 103], "Low": [99, 100], "Close": [100, 102],
                  "Volume": [1000, 1200]}).to_csv(csv, index=False)
    assert main(["--bars", f"AAA={csv}", "--db", str(db)]) == 0
    assert "1 reconciled" in capsys.readouterr().out
    assert store.latest("AAA")["p_up"] == 0.6
    assert store.latest("AAA")["outcome_up"] == 1
