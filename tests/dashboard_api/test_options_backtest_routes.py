"""Strategy backtests over HTTP -- ported from market_lab_sim's web-server tests.

The engine-equivalence and validation tests carry over unchanged in substance.
The server tests run against the FastAPI routes; its CSRF-token and Host checks
are replaced by the app's own protection (CORS to the app origin), and the
one gap that leaves -- a cross-site "simple" text/plain POST -- is tested.
"""
import json
import re

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from market_lab.dashboard_api import options_backtest_routes as routes
from market_lab.dashboard_api.app import app
from market_lab.options.backtest import service
from market_lab.options.backtest.service import run_comparison
from market_lab.options.backtest.strangle import compare_targets
from market_lab.options.backtest.strangle_cli import synthetic_strangles


def upload_payload():
    quotes, trades, sessions = synthetic_strangles()
    return {"mode": "upload", "targets": [.1, .15], "inputs": {
        "quotes": quotes.to_csv(index=False), "trades": trades.to_csv(index=False), "sessions": sessions.to_csv(index=False)}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "ROOT", tmp_path)
    for fn in ("save_run", "list_runs", "load_run", "run_file"):
        real = getattr(service, fn)
        monkeypatch.setattr(service, fn, lambda *a, _real=real, **k: _real(*a, **k, root=tmp_path))
    return TestClient(app)


# -------------------------------------------------- engine and validation


def test_replay_matches_python_engine_and_keeps_demo_explicit():
    expected, expected_ledger = compare_targets(*synthetic_strangles())
    summary, ledger = run_comparison({"mode": "demo", "targets": [.1, .15]})
    assert summary["scores"] == expected["scores"]
    pd.testing.assert_frame_equal(ledger, expected_ledger)
    assert summary["source"] == "synthetic_mechanics_only" and summary["input_symbols"] == ["US.DEMO"]


def test_upload_filter_and_eastern_validation_date():
    payload = upload_payload()
    payload.update(symbols=["DEMO"], validation_date="2026-01-07", rules={"stop_loss": .5, "fee_per_contract": 1.})
    summary, ledger = run_comparison(payload)
    assert str(summary["validation_start"]) == "2026-01-07 05:00:00+00:00"
    assert set(ledger.split) == {"training", "validation"}
    assert summary["source"] == "user_supplied_contract_quotes"
    assert len(summary["input_files"]["quotes"]["sha256"]) == 64
    payload["symbols"] = ["AAPL"]
    with pytest.raises(ValueError, match="No trade entries"):
        run_comparison(payload)


@pytest.mark.parametrize("payload", [
    {"mode": "demo", "symbols": ["NFLX"]}, {"mode": "live"}, {"mode": "upload"},
    {"mode": "demo", "targets": ["10"]}, {"mode": "demo", "targets": [0]},
    {"mode": "demo", "targets": [.1, .1]}, {"mode": "demo", "rules": {"buy": "everything"}},
    {"mode": "demo", "rules": {"fee_per_contract": "0.65"}},
    {"mode": "demo", "validation_date": "yesterday"},
    {"mode": "demo", "targets": [float("nan")]}, {"mode": "demo", "rules": {"fee_per_contract": float("inf")}},
])
def test_invalid_requests_raise_actionable_errors(payload):
    with pytest.raises(ValueError):
        run_comparison(payload)


@pytest.mark.parametrize("strategy,option_type", [("ratio_spread", "call"), ("ratio_spread", "put"),
                                                  ("backspread", "call"), ("backspread", "put")])
def test_spread_dispatch_matches_core_and_upload_schema(strategy, option_type):
    from market_lab.options.backtest.spreads import SpreadStructure, compare_targets as compare_spreads
    from market_lab.options.backtest.spreads_cli import synthetic_spreads

    structure = SpreadStructure(strategy, option_type)
    inputs = synthetic_spreads(structure)
    expected, expected_ledger = compare_spreads(*inputs, structure=structure)
    payload = {"mode": "demo", "strategy": strategy, "structure": {"option_type": option_type}}
    summary, ledger = run_comparison(payload)
    assert summary["scores"] == expected["scores"]
    pd.testing.assert_frame_equal(ledger, expected_ledger)
    payload.update(mode="upload", symbols=["DEMO"],
                   inputs={k: f.to_csv(index=False) for k, f in zip(("quotes", "trades", "sessions"), inputs)})
    uploaded, _ = run_comparison(payload)
    assert uploaded["scores"] == expected["scores"] and uploaded["source"] == "user_supplied_contract_quotes"


@pytest.mark.parametrize("settings", [
    {"strategy": "other"}, {"strategy": "ratio_spread", "structure": {"long_count": 2}},
    {"strategy": "backspread", "structure": {"capital_basis": 0}},
    {"strategy": "backspread", "structure": {"long_count": "2"}},
    {"strategy": "ratio_spread", "rules": {"remaining_leg": "hold"}},
    {"strategy": "strangle", "structure": {"capital_basis": 500}},
])
def test_invalid_spread_requests(settings):
    with pytest.raises(ValueError):
        run_comparison({"mode": "demo", **settings})


# ------------------------------------------------------------- routes


def test_run_save_reload_download_and_runs_do_not_overwrite(client, tmp_path):
    ids = []
    for payload in ({"mode": "demo"}, upload_payload()):
        r = client.post("/api/options/backtest/run", json=payload)
        assert r.status_code == 200, r.text
        result = r.json()
        run_id = result["summary"]["run_id"]
        assert re.fullmatch(r"[a-f0-9]{32}", run_id)
        ids.append(run_id)
        assert client.get(f"/api/options/backtest/runs/{run_id}").json() == result
        assert b"net_pnl" in client.get(result["downloads"]["trades"]).content
        assert client.get(result["downloads"]["summary"]).json() == result["summary"]
    assert ids[0] != ids[1]
    assert {r["run_id"] for r in client.get("/api/options/backtest/runs").json()} == set(ids)
    assert len(list(tmp_path.glob("runs/*/summary.json"))) == 2


def test_bad_requests_save_nothing_and_a_busy_lock_recovers(client, tmp_path):
    for body in ({"mode": "upload"}, {"mode": "demo", "targets": ["x"]}):
        r = client.post("/api/options/backtest/run", json=body)
        assert r.status_code == 400 and r.json()["detail"]
    assert client.post("/api/options/backtest/run", content="broken json",
                       headers={"content-type": "application/json"}).status_code == 422
    assert not list(tmp_path.glob("runs/*"))
    routes._run_lock.acquire()
    try:
        assert client.post("/api/options/backtest/run", json={"mode": "demo"}).status_code == 409
    finally:
        routes._run_lock.release()
    assert client.post("/api/options/backtest/run", json={"mode": "demo"}).status_code == 200


def test_a_cross_site_simple_post_is_not_parsed(client, tmp_path):
    """text/plain needs no CORS preflight, so it must not be read as JSON."""
    r = client.post("/api/options/backtest/run", content=json.dumps({"mode": "demo"}),
                    headers={"content-type": "text/plain"})
    assert r.status_code == 422 and not list(tmp_path.glob("runs/*"))


def test_examples_follow_the_chosen_strategy(client):
    r = client.get("/api/options/backtest/examples/entries.csv")
    assert r.status_code == 200 and "call_contract" in r.text
    assert "synthetic_entries.csv" in r.headers["content-disposition"]
    assert client.get("/api/options/backtest/examples/secret.csv").status_code == 400
    q = "?strategy=backspread&option_type=put&long_count=3&short_count=1&capital_basis=1500"
    r = client.get("/api/options/backtest/examples/entries.csv" + q)
    assert r.status_code == 200 and "long_contract" in r.text and "DEMO-put-65" in r.text
    assert client.get("/api/options/backtest/examples/entries.csv?strategy=backspread&long_count=1").status_code == 400


def test_saved_run_paths_cannot_escape(client, tmp_path):
    r = client.post("/api/options/backtest/run", json={"mode": "demo"}).json()
    run_id = r["summary"]["run_id"]
    for path in (f"/api/options/backtest/runs/{'z' * 32}", "/api/options/backtest/runs/../../outside",
                 f"/api/options/backtest/runs/{run_id}/ledger.json", f"/api/options/backtest/runs/{run_id}/..%2F..%2F.env"):
        assert client.get(path).status_code == 404, path
    file = tmp_path / "runs" / run_id / "trades.csv"
    file.unlink()
    outside = tmp_path / "other.csv"
    outside.write_text("not a trade result")
    file.symlink_to(outside)
    assert client.get(f"/api/options/backtest/runs/{run_id}/trades.csv").status_code == 404


def test_spread_runs_keep_their_structure_in_history(client):
    payload = {"mode": "demo", "strategy": "backspread",
               "structure": {"option_type": "put", "long_count": 3, "short_count": 1, "capital_basis": 1500}}
    result = client.post("/api/options/backtest/run", json=payload).json()
    history = client.get("/api/options/backtest/runs").json()
    assert history[0]["strategy"] == "backspread" and history[0]["structure"] == result["summary"]["structure"]
    assert b"short_quantity" in client.get(result["downloads"]["trades"]).content


# ------------------------------------------------------ package strategies


def test_the_strategy_list_covers_every_group_and_the_strangle(client):
    body = client.get("/api/options/backtest/strategies").json()
    keys = [s["key"] for s in body["strategies"]]
    assert keys[0] == "strangle" and {"iron_condor", "call_calendar", "bull_put_spread", "short_straddle"} <= set(keys)
    assert {s["group"] for s in body["strategies"]} == set(body["groups"])
    condor = next(s for s in body["strategies"] if s["key"] == "iron_condor")
    assert [r["name"] for r in condor["roles"]] == ["long_put", "short_put", "short_call", "long_call"]
    assert next(s for s in body["strategies"] if s["key"] == "put_diagonal")["time_spread"] is True


@pytest.mark.parametrize("strategy", ["long_straddle", "bear_call_spread", "iron_condor", "put_butterfly", "call_diagonal"])
def test_a_demo_runs_for_a_strategy_in_each_group(client, strategy):
    response = client.post("/api/options/backtest/run", json={"mode": "demo", "strategy": strategy, "targets": [.1, .2]})
    assert response.status_code == 200, response.text
    summary = response.json()["summary"]
    assert summary["strategy"] == strategy and summary["source"] == "synthetic_mechanics_only"
    assert summary["input_trades"] == 40 and summary["paired_complete_trades"] == 40
    assert client.get("/api/options/backtest/runs").json()[0]["strategy"] == strategy


def test_package_uploads_use_role_named_columns(client):
    from market_lab.options.backtest.packages import PackageStructure
    from market_lab.options.backtest.synthetic import synthetic_packages
    quotes, trades, sessions = synthetic_packages(PackageStructure("iron_condor"), days=3)
    payload = {"mode": "upload", "strategy": "iron_condor", "targets": [.1], "inputs": {
        "quotes": quotes.to_csv(index=False), "trades": trades.to_csv(index=False), "sessions": sessions.to_csv(index=False)}}
    summary, ledger = run_comparison(payload)
    assert summary["input_trades"] == 3 and set(ledger.status) == {"closed"}
    payload["inputs"]["trades"] = trades.drop(columns="short_call_strike").to_csv(index=False)
    with pytest.raises(ValueError, match="short_call_strike"):
        run_comparison(payload)


def test_package_examples_carry_every_leg(client):
    text = client.get("/api/options/backtest/examples/entries.csv", params={"strategy": "iron_butterfly"}).text
    header = text.splitlines()[0].split(",")
    assert {"long_put_contract", "short_put_strike", "short_call_contract", "long_call_strike", "expiry_at"} <= set(header)


@pytest.mark.parametrize("structure, message", [
    ({"long_count": 2}, "fixes its contract counts"),
    ({"option_type": "put"}, "fixes its option types"),
    ({"long_count": 1.5}, "positive integer"),
])
def test_package_structures_refuse_settings_that_do_not_apply(structure, message):
    with pytest.raises(ValueError, match=message):
        run_comparison({"mode": "demo", "strategy": "iron_condor", "structure": structure})
