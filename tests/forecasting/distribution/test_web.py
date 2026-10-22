from contextlib import contextmanager
from http.client import HTTPConnection
from threading import Thread
import json
import re

import pandas as pd
import pytest

from market_lab.forecasting.distribution.strangle import compare_targets
from market_lab.forecasting.distribution.strangle_cli import synthetic_strangles
from market_lab.forecasting.distribution.web import ResearchServer, run_comparison


def upload_payload():
    quotes, trades, sessions = synthetic_strangles()
    return {"mode": "upload", "targets": [.1, .15], "inputs": {
        "quotes": quotes.to_csv(index=False), "trades": trades.to_csv(index=False), "sessions": sessions.to_csv(index=False)}}


@contextmanager
def running_server(directory):
    with ResearchServer(directory, 0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(timeout=5)


def request(server, path, *, method="GET", payload=None, headers=None, raw=None):
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    body = raw if raw is not None else json.dumps(payload) if payload is not None else None
    defaults = {"Content-Type": "application/json", "X-Market-Lab-Token": server.csrf_token}
    connection.request(method, path, body=body, headers=defaults | (headers or {}))
    response = connection.getresponse()
    result = response.status, response.read(), dict(response.getheaders())
    connection.close()
    return result


def test_web_replay_matches_python_engine_and_keeps_demo_explicit():
    expected, expected_ledger = compare_targets(*[synthetic_strangles()[i] for i in (0, 1, 2)])
    summary, ledger = run_comparison({"mode": "demo", "targets": [.1, .15]})
    assert summary["scores"] == expected["scores"]
    pd.testing.assert_frame_equal(ledger, expected_ledger)
    assert summary["source"] == "synthetic_mechanics_only"
    assert summary["input_symbols"] == ["US.DEMO"]


def test_upload_filter_and_eastern_validation_date():
    payload = upload_payload()
    payload.update(symbols=["DEMO"], validation_date="2026-01-07", rules={"stop_loss": .5, "fee_per_contract": 1.})
    summary, ledger = run_comparison(payload)
    assert str(summary["validation_start"]) == "2026-01-07 05:00:00+00:00"
    assert set(ledger.split) == {"training", "validation"}
    assert summary["rules"]["stop_loss"] == .5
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
])
def test_invalid_browser_requests_raise_actionable_errors(payload):
    with pytest.raises(ValueError):
        run_comparison(payload)


def test_page_assets_existing_reports_and_sample_downloads(tmp_path):
    report = tmp_path / "US.AAPL_forecast.html"
    original = "<!doctype html><html><main><h1>AAPL forecast</h1></main></html>"
    report.write_text(original)
    with running_server(tmp_path) as server:
        status, body, _ = request(server, "/strangle")
        assert status == 200
        assert server.csrf_token.encode() in body
        assert b"US equity options" in body and b"validation-date" in body
        for path in ("/assets/strangle.js", "/assets/strangle.css", "/"):
            assert request(server, path)[0] == 200
        status, body, _ = request(server, "/reports/")
        assert status == 200 and b"US.AAPL_forecast.html" in body
        status, body, _ = request(server, "/US.AAPL_forecast.html")
        assert status == 200 and b"data-market-lab-nav" in body and b"AAPL forecast" in body
        assert report.read_text() == original
        status, body, headers = request(server, "/api/strangle/examples/entries.csv")
        assert status == 200 and b"call_contract" in body
        assert "synthetic_entries.csv" in headers["Content-Disposition"]
        assert request(server, "/api/strangle/examples/secret.csv")[0] == 404


def test_run_save_reload_download_and_multiple_runs_do_not_overwrite(tmp_path):
    with running_server(tmp_path) as server:
        ids = []
        for payload in ({"mode": "demo"}, upload_payload()):
            status, body, _ = request(server, "/api/strangle/run", method="POST", payload=payload)
            assert status == 200
            result = json.loads(body)
            run_id = result["summary"]["run_id"]
            assert re.fullmatch(r"[a-f0-9]{32}", run_id)
            ids.append(run_id)
            status, loaded, _ = request(server, "/api/strangle/runs/" + run_id)
            assert status == 200 and json.loads(loaded) == result
            assert b"net_pnl" in request(server, result["downloads"]["trades"])[1]
            assert json.loads(request(server, result["downloads"]["summary"])[1]) == result["summary"]
        assert ids[0] != ids[1]
        history = json.loads(request(server, "/api/strangle/runs")[1])
        assert {run["run_id"] for run in history} == set(ids)
        assert len(list(tmp_path.glob("strangle/ui_runs/*/summary.json"))) == 2


def test_bad_requests_do_not_save_runs_and_busy_requests_recover(tmp_path):
    with running_server(tmp_path) as server:
        for raw in ('{"mode":"upload"}', '{"mode":"demo","targets":[NaN]}', 'broken json'):
            status, body, _ = request(server, "/api/strangle/run", method="POST", raw=raw)
            assert status == 400 and "error" in json.loads(body)
        assert not list(tmp_path.glob("strangle/ui_runs/*"))
        server.run_lock.acquire()
        try:
            assert request(server, "/api/strangle/run", method="POST", payload={"mode": "demo"})[0] == 409
        finally:
            server.run_lock.release()
        assert request(server, "/api/strangle/run", method="POST", payload={"mode": "demo"})[0] == 200


def test_foreign_origins_hosts_and_unauthorized_writes_are_rejected(tmp_path):
    with running_server(tmp_path) as server:
        for headers in ({"Origin": "https://example.com"}, {"X-Market-Lab-Token": "wrong"}, {"Host": "attacker.example"}):
            assert request(server, "/api/strangle/run", method="POST", payload={"mode": "demo"}, headers=headers)[0] == 403
        assert request(server, "/strangle", headers={"Host": "attacker.example"})[0] == 403
        assert not list(tmp_path.glob("strangle/ui_runs/*"))


def test_paths_cannot_read_outside_report_directory(tmp_path):
    reports = tmp_path / "reports"
    reports.mkdir()
    (tmp_path / "outside.txt").write_text("must stay outside")
    (reports / "escape.txt").symlink_to(tmp_path / "outside.txt")
    with running_server(reports) as server:
        for path in ("/../outside.txt", "/%2e%2e/outside.txt", "/escape.txt", "/.env", "/api/strangle/runs/../../outside.txt"):
            assert request(server, path)[0] == 404


def test_saved_run_download_rejects_file_symlink_outside_run(tmp_path):
    with running_server(tmp_path) as server:
        _, body, _ = request(server, "/api/strangle/run", method="POST", payload={"mode": "demo"})
        run_id = json.loads(body)["summary"]["run_id"]
        file = tmp_path / "strangle" / "ui_runs" / run_id / "trades.csv"
        file.unlink()
        outside = tmp_path / "other.csv"
        outside.write_text("not a trade result")
        file.symlink_to(outside)
        assert request(server, f"/api/strangle/runs/{run_id}/trades.csv")[0] == 404


@pytest.mark.parametrize('strategy,option_type', [('ratio_spread', 'call'), ('ratio_spread', 'put'), ('backspread', 'call'), ('backspread', 'put')])
def test_spread_web_dispatch_matches_core_and_upload_schema(strategy, option_type):
    from market_lab.forecasting.distribution.spreads import SpreadStructure, compare_targets as compare_spreads
    from market_lab.forecasting.distribution.spreads_cli import synthetic_spreads
    structure = SpreadStructure(strategy, option_type)
    inputs = synthetic_spreads(structure)
    expected, expected_ledger = compare_spreads(*inputs, structure=structure)
    payload = {'mode': 'demo', 'strategy': strategy, 'structure': {'option_type': option_type}}
    summary, ledger = run_comparison(payload)
    assert summary['scores'] == expected['scores']
    pd.testing.assert_frame_equal(ledger, expected_ledger)
    payload.update(mode='upload', symbols=['DEMO'], inputs={k: frame.to_csv(index=False) for k, frame in zip(('quotes', 'trades', 'sessions'), inputs)})
    uploaded, ledger = run_comparison(payload)
    assert uploaded['scores'] == expected['scores']
    assert uploaded['source'] == 'user_supplied_contract_quotes'


@pytest.mark.parametrize('settings', [
    {'strategy': 'other'}, {'strategy': 'ratio_spread', 'structure': {'long_count': 2}},
    {'strategy': 'backspread', 'structure': {'capital_basis': 0}},
    {'strategy': 'backspread', 'structure': {'long_count': '2'}},
    {'strategy': 'ratio_spread', 'rules': {'remaining_leg': 'hold'}},
    {'strategy': 'strangle', 'structure': {'capital_basis': 500}},
])
def test_invalid_spread_requests(settings):
    with pytest.raises(ValueError):
        run_comparison({'mode': 'demo', **settings})


def test_spread_examples_save_history_reload_and_download(tmp_path):
    with running_server(tmp_path) as server:
        assert b'id="strategy"' in request(server, '/options')[1]
        query = '?strategy=backspread&option_type=put&long_count=3&short_count=1&capital_basis=1500'
        status, body, _ = request(server, '/api/strangle/examples/entries.csv' + query)
        assert status == 200 and b'long_contract' in body and b'DEMO-put-65' in body
        assert request(server, '/api/strangle/examples/entries.csv?strategy=backspread&long_count=1')[0] == 400
        payload = {'mode': 'demo', 'strategy': 'backspread', 'structure': {'option_type': 'put', 'long_count': 3, 'short_count': 1, 'capital_basis': 1500}}
        status, body, _ = request(server, '/api/strangle/run', method='POST', payload=payload)
        assert status == 200
        result = json.loads(body)
        run_id = result['summary']['run_id']
        assert json.loads(request(server, '/api/strangle/runs/' + run_id)[1]) == result
        history = json.loads(request(server, '/api/strangle/runs')[1])
        assert history[0]['strategy'] == 'backspread'
        assert history[0]['structure'] == result['summary']['structure']
        assert b'short_quantity' in request(server, result['downloads']['trades'])[1]
