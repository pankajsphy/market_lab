from contextlib import contextmanager
from dataclasses import asdict
from threading import Thread
import json

import pandas as pd
import pytest

from market_lab.options.backtest.recordings import OpenDData, Recordings, quote_row, session_for
from market_lab.options.backtest.service import run_comparison


class FakeClient:
    """Quote-only fake matching SDK field names, units, missing values and times."""
    def __init__(self, fixture):
        self.fixture = fixture
    def __enter__(self):
        self.fixture.connections += 1
        return self
    def __exit__(self, *args):
        self.fixture.closed += 1
    def _require_ctx(self):
        return self
    def get_stock_basicinfo(self, **kwargs):
        assert kwargs == {'market': 'US', 'stock_type': 'STOCK'}
        self.fixture.directory_calls += 1
        return 0, pd.DataFrame([{'code': 'US.AAPL', 'name': 'Apple', 'stock_type': 'STOCK'}, {'code': 'US.NFLX', 'name': 'Netflix', 'stock_type': 'STOCK'}])
    def get_option_expiration_date(self, code):
        return 0, pd.DataFrame({'strike_time': ['2026-01-02', '2026-01-23', '2026-01-30']})
    def get_option_chain(self, code, start, end):
        assert start == end
        self.fixture.chain_calls += 1
        # Codes carry the expiry except on the 23rd, so a calendar's two legs are different contracts.
        suffix = '' if start == '2026-01-23' else '-' + start
        return 0, pd.DataFrame([{'code': f'{code}-{kind}-{strike}{suffix}', 'stock_owner': code, 'strike_time': start,
                               'strike_price': strike, 'lot_size': 100, 'option_standard_type': 'STANDARD',
                               'suspension': False, 'option_type': kind} for kind in ['CALL', 'PUT'] for strike in [65, 68, 70, 72, 75]] +
                              [{'code': 'US.ADJUSTED', 'stock_owner': code, 'strike_time': start, 'strike_price': 72,
                                'lot_size': 100, 'option_standard_type': 'NON_STANDARD', 'option_type': 'CALL'}])
    def get_market_snapshot(self, codes):
        if self.fixture.fail_quotes:
            raise RuntimeError('Option quote permission required')
        rows = []
        for code in codes:
            source = (self.fixture.clock - pd.Timedelta(seconds=self.fixture.age)).tz_convert('America/New_York').strftime('%Y-%m-%d %H:%M:%S')
            if code in ('US.AAPL', 'US.NFLX'):
                rows.append({'code': code, 'name': 'Apple test fixture', 'last_price': 70., 'update_time': source,
                             'stock_owner': float('nan'), 'option_valid': False})
            elif code != self.fixture.missing:
                rows.append({'code': code, 'bid_price': self.fixture.bid, 'ask_price': self.fixture.bid + .1,
                             'bid_vol': 10, 'ask_vol': 20, 'update_time': source, 'option_contract_size': self.fixture.size,
                             'option_implied_volatility': 42.5, 'option_delta': .45, 'option_gamma': 'N/A',
                             'option_theta': -.05, 'option_vega': .12, 'option_open_interest': 500, 'volume': 200})
        return rows
    def request_trading_days(self, **kwargs):
        return 0, [{'time': kwargs['start'], 'trade_date_type': self.fixture.session_type}]


class GatewayFixture:
    def __init__(self):
        self.clock = pd.Timestamp('2026-01-05T15:00:00Z')
        self.age, self.bid, self.size = 0, 1.9, 100
        self.fail_quotes, self.missing = False, None
        self.connections = self.closed = self.directory_calls = self.chain_calls = 0
        self.session_type = 'WHOLE'
        self.gateway = OpenDData({'host': '127.0.0.1', 'port': 11111}, client_factory=lambda h, p: FakeClient(self), now=lambda: self.clock)


def selection(strategy='strangle', option_type='call'):
    legs = ('US.AAPL-CALL-72', 'US.AAPL-PUT-68')
    settings = {}
    if strategy != 'strangle':
        low, high = (65, 70) if option_type == 'put' else (70, 75)
        long_lower = (option_type == 'call') == (strategy == 'ratio_spread')
        legs = tuple(f'US.AAPL-{option_type.upper()}-{k}' for k in ((low, high) if long_lower else (high, low)))
        settings = {'option_type': option_type}
    return {'symbol': 'AAPL', 'expiry': '2026-01-23', 'strategy': strategy, 'structure': settings,
            'first_contract': legs[0], 'second_contract': legs[1], 'duration_minutes': 5, 'quantity': 1}


def test_search_expiries_chain_quotes_cache_and_context_cleanup():
    f = GatewayFixture()
    assert f.gateway.stocks('app')['stocks'][0]['symbol'] == 'US.AAPL'
    assert f.gateway.stocks('NFLX')['stocks'][0]['name'] == 'Netflix'
    assert f.directory_calls == 1
    result = f.gateway.expiries('AAPL')
    assert result['spot'] == 70 and result['expiries'] == ['2026-01-23', '2026-01-30']
    result = f.gateway.chain('AAPL', '2026-01-23')
    assert len(result['contracts']) == 10 and 'US.ADJUSTED' not in [r['code'] for r in result['contracts']]
    f.gateway.chain('AAPL', '2026-01-23')
    assert f.chain_calls == 1
    q = f.gateway.preview(selection())['quotes'][0]
    assert q['iv_percent'] == 42.5 and q['gamma'] is None
    assert q['bid_size'] == 10 and q['ask_size'] == 20
    assert q['quote_at'] == '2026-01-05T15:00:00+00:00'
    assert f.connections == f.closed


def test_chain_identity_survives_missing_quote_permissions():
    f = GatewayFixture()
    f.gateway.expiries('AAPL')
    f.fail_quotes = True
    result = f.gateway.chain('AAPL', '2026-01-23')
    assert result['contracts'] and result['warning']
    assert all(c['bid'] is None for c in result['contracts'])
    assert f.connections == f.closed


def test_preview_rejects_contracts_outside_selected_chain_and_adjusted_size():
    f = GatewayFixture()
    p = selection()
    p['first_contract'] = 'US.MSFT-CALL-72'
    with pytest.raises(ValueError, match='selected stock'):
        f.gateway.preview(p)
    f.size = 150
    with pytest.raises(ValueError, match='adjusted'):
        f.gateway.preview(selection())


@pytest.mark.parametrize('source,issue', [('N/A', 'missing_source_timestamp'), ('2026-01-05 10:00:10', 'future_source_timestamp'), ('2026-01-05 09:58:00', 'stale_snapshot')])
def test_quote_timestamp_quality_never_relabels_stale_as_fresh(source, issue):
    now = pd.Timestamp('2026-01-05T15:00:00Z')
    row = quote_row({'update_time': source, 'bid_price': 2, 'ask_price': 2.1, 'bid_vol': 2, 'ask_vol': 3}, 'US.X', now)
    assert row['quality_issue'] == issue
    if issue != 'stale_snapshot':
        assert row['bid'] is None and row['ask'] is None
    else:
        assert pd.Timestamp(row['quote_at']) < now - pd.Timedelta(seconds=60)


def test_us_sessions_handle_dst_and_early_close_and_unknown_calendar():
    winter = session_for([{'time': '2026-01-05', 'trade_date_type': 'WHOLE'}], '2026-01-05')
    summer = session_for([{'time': '2026-07-02', 'trade_date_type': 'MORNING'}], '2026-07-02')
    assert winter['open_at'] == '2026-01-05T14:30:00+00:00'
    assert winter['close_at'] == '2026-01-05T21:00:00+00:00'
    assert summer['open_at'] == '2026-07-02T13:30:00+00:00'
    assert summer['close_at'] == '2026-07-02T17:00:00+00:00'
    with pytest.raises(ValueError):
        session_for([], '2026-01-05')
    with pytest.raises(ValueError):
        session_for([{'time': '2026-01-05', 'trade_date_type': 'AFTERNOON'}], '2026-01-05')


@pytest.mark.parametrize('strategy,kind', [('strangle','call'), ('ratio_spread','call'), ('ratio_spread','put'), ('backspread','call'), ('backspread','put')])
def test_recording_to_existing_replay_for_all_strategies(tmp_path, strategy, kind):
    f = GatewayFixture()
    captures = Recordings(tmp_path, f.gateway, threaded=False)
    record = captures.start(selection(strategy, kind))
    assert record['samples'] == 1
    with pytest.raises(ValueError, match='already running'):
        captures.start(selection())
    with pytest.raises(ValueError, match='finish'):
        captures.frames(record['id'])
    for _ in range(36):
        f.clock += pd.Timedelta(seconds=10)
        record = captures.tick(record['id'])
    assert record['status'] == 'completed' and record['samples'] == 37
    assert captures.active is None
    payload = {'mode': 'opend', 'recording_id': record['id'], 'strategy': strategy, 'structure': record['structure']}
    summary, ledger = run_comparison(payload, recordings=captures)
    assert summary['source'] == 'moomoo_opend_recording' and summary['input_symbols'] == ['US.AAPL']
    assert summary['paired_complete_trades'] == 1
    assert set(ledger.status) == {'closed'}
    assert summary['input_files']['quotes']['sha256']
    assert len(Recordings(tmp_path, f.gateway, threaded=False).history()) == 1
    if strategy != 'strangle':
        payload['structure'] = {**record['structure'], 'capital_basis': 999}
        with pytest.raises(ValueError, match='Restore'):
            run_comparison(payload, recordings=captures)



PACKAGES = {
    'iron_condor': ({'long_put': 'US.AAPL-PUT-65', 'short_put': 'US.AAPL-PUT-68',
                     'short_call': 'US.AAPL-CALL-72', 'long_call': 'US.AAPL-CALL-75'}, None),
    'call_calendar': ({'short_front': 'US.AAPL-CALL-70', 'long_back': 'US.AAPL-CALL-70-2026-01-30'}, '2026-01-30'),
}


def package_selection(strategy):
    legs, back = PACKAGES[strategy]
    return {'symbol': 'AAPL', 'expiry': '2026-01-23', 'back_expiry': back, 'strategy': strategy, 'structure': {},
            'legs': dict(legs), 'duration_minutes': 5, 'quantity': 1}


@pytest.mark.parametrize('strategy', list(PACKAGES))
def test_package_recordings_replay_through_the_package_engine(tmp_path, strategy):
    f = GatewayFixture()
    captures = Recordings(tmp_path, f.gateway, threaded=False)
    preview = f.gateway.preview(package_selection(strategy))
    assert [c['role'] for c in preview['contracts']] == list(PACKAGES[strategy][0])
    assert preview['back_expiry'] == PACKAGES[strategy][1]
    record = captures.start(package_selection(strategy))
    assert record['quote_rows'] == len(PACKAGES[strategy][0]) and record['back_expiry'] == PACKAGES[strategy][1]
    for _ in range(36):
        f.clock += pd.Timedelta(seconds=10)
        record = captures.tick(record['id'])
    assert record['status'] == 'completed'
    entries = pd.read_csv(tmp_path / record['id'] / 'entries.csv')
    assert ('long_back_expiry' in entries) == (strategy == 'call_calendar')
    summary, ledger = run_comparison({'mode': 'opend', 'recording_id': record['id'], 'strategy': strategy,
                                      'structure': record['structure']}, recordings=captures)
    assert summary['strategy'] == strategy and set(ledger.status) == {'closed'}
    assert summary['return_basis_kind'] == ('debit' if strategy == 'call_calendar' else 'max_loss')


@pytest.mark.parametrize('change, message', [
    (lambda p: p['legs'].pop('long_call'), 'every leg'),
    (lambda p: p['legs'].update(long_call='US.AAPL-PUT-75'), 'must be a call'),
    (lambda p: p['legs'].update(short_put='US.AAPL-PUT-75'), 'short_put strike must be below'),
])
def test_package_recordings_refuse_legs_that_do_not_make_the_strategy(tmp_path, change, message):
    f = GatewayFixture()
    payload = package_selection('iron_condor')
    change(payload)
    with pytest.raises(ValueError, match=message):
        Recordings(tmp_path, f.gateway, threaded=False).start(payload)


def test_a_calendar_needs_a_later_back_expiry(tmp_path):
    f = GatewayFixture()
    payload = package_selection('call_calendar')
    payload['back_expiry'] = '2026-01-23'
    with pytest.raises(ValueError, match='later expiry'):
        f.gateway.preview(payload)

def test_early_stop_keeps_original_exit_and_restart_detects_interrupted(tmp_path):
    f = GatewayFixture()
    captures = Recordings(tmp_path, f.gateway, threaded=False)
    record = captures.start(selection())
    restarted = Recordings(tmp_path, f.gateway, threaded=False)
    assert restarted.get(record['id'])['status'] == 'interrupted'
    stopped = captures.stop(record['id'])
    assert stopped['planned_exit_at'] == record['planned_exit_at'] and stopped['status'] == 'stopped'
    summary, ledger = run_comparison({'mode':'opend', 'recording_id':record['id']}, recordings=captures)
    assert set(ledger.status) == {'incomplete'}
    assert ledger.net_return.isna().all()


def test_capture_disconnection_retry_missing_quotes_and_same_time_dedup(tmp_path):
    f = GatewayFixture()
    captures = Recordings(tmp_path, f.gateway, threaded=False)
    record = captures.start(selection())
    assert captures.tick(record['id'])['samples'] == 1
    f.clock += pd.Timedelta(seconds=10)
    f.fail_quotes = True
    r = captures.tick(record['id'])
    assert r['error'] and r['samples'] == 1
    f.fail_quotes, f.missing = False, 'US.AAPL-CALL-72'
    f.clock += pd.Timedelta(seconds=10)
    r = captures.tick(record['id'])
    assert r['samples'] == 2 and r['quality_issues'] == 1 and not r['error']
    captures.stop(record['id'])
    _, frames, _ = captures.frames(record['id'])
    assert len(frames[0]) == 4
    invalid = frames[0].iloc[2]
    assert pd.isna(invalid.bid) and invalid.quality_issue == 'missing_source_timestamp'


@pytest.mark.parametrize('change', ['closed', 'stale', 'late', 'bad_type', 'bad_strike', 'quantity', 'duration'])
def test_recording_rejects_unsafe_or_inapplicable_inputs(tmp_path, change):
    f = GatewayFixture()
    p = selection()
    if change == 'closed': f.clock = pd.Timestamp('2026-01-05T12:00:00Z')
    if change == 'stale': f.age = 120
    if change == 'late': f.clock = pd.Timestamp('2026-01-05T20:58:00Z')
    if change == 'bad_type': p['first_contract'] = 'US.AAPL-PUT-72'
    if change == 'bad_strike': p['first_contract'] = 'US.AAPL-CALL-68'
    if change == 'quantity': p['quantity'] = 1.5
    if change == 'duration': p['duration_minutes'] = 500
    with pytest.raises(ValueError):
        Recordings(tmp_path, f.gateway, threaded=False).start(p)
    assert not list(tmp_path.glob('*/recording.json'))


def test_recording_paths_reject_traversal_and_external_symlinks(tmp_path):
    f = GatewayFixture()
    captures = Recordings(tmp_path/'recordings', f.gateway, threaded=False)
    record = captures.start(selection())
    with pytest.raises(ValueError): captures.get('../private')
    captures.stop(record['id'])
    file = captures.root/record['id']/'quotes.csv'
    file.unlink()
    outside = tmp_path/'private.csv'
    outside.write_text('private')
    file.symlink_to(outside)
    with pytest.raises(ValueError): captures.frames(record['id'])


@contextmanager
def app_client(tmp_path, fixture, monkeypatch):
    """The FastAPI routes with this fixture's gateway and a temp output root."""
    from fastapi.testclient import TestClient

    from market_lab.dashboard_api import options_backtest_routes as routes
    from market_lab.dashboard_api.app import app
    from market_lab.options.backtest import service

    captures = Recordings(tmp_path/'recordings', fixture.gateway, threaded=False)
    monkeypatch.setattr(routes, "_gateway", fixture.gateway)
    monkeypatch.setattr(routes, "_recordings", captures)
    monkeypatch.setattr(service, "ROOT", tmp_path)
    for fn in ("save_run", "list_runs", "load_run", "run_file"):
        real = getattr(service, fn)
        monkeypatch.setattr(service, fn, lambda *a, _real=real, **k: _real(*a, **k, root=tmp_path))
    yield TestClient(app), captures


def test_opend_http_end_to_end(tmp_path, monkeypatch):
    f = GatewayFixture()
    base = "/api/options/backtest"
    with app_client(tmp_path, f, monkeypatch) as (client, captures):
        assert client.get(f"{base}/opend/stocks?query=Apple").json()['stocks'][0]['symbol'] == 'US.AAPL'
        assert client.get(f"{base}/opend/expiries?symbol=AAPL").status_code == 200
        assert client.get(f"{base}/opend/chain?symbol=AAPL&expiry=2026-01-23").status_code == 200
        r = client.post(f"{base}/opend/preview", json=selection())
        assert r.status_code == 200 and len(r.json()['quotes']) == 2
        r = client.post(f"{base}/opend/recordings/start", json=selection())
        assert r.status_code == 200
        rid = r.json()['id']
        f.clock += pd.Timedelta(minutes=5)
        captures.tick(rid)
        f.clock += pd.Timedelta(minutes=1)
        captures.tick(rid)
        r = client.post(f"{base}/run", json={'mode': 'opend', 'recording_id': rid})
        assert r.status_code == 200, r.text
        result = r.json()
        assert result['summary']['recording_id'] == rid and result['ledger'][0]['status'] == 'closed'
        assert client.get(f"{base}/opend/recordings").json()[0]['id'] == rid
        for name in ('quotes', 'entries', 'sessions'):
            assert client.get(f"{base}/opend/recordings/{rid}/{name}.csv").status_code == 200
        assert client.get(f"{base}/opend/recordings/../../private").status_code == 404
        assert client.get(f"{base}/opend/recordings/{rid}/private.csv").status_code == 404
        f.fail_quotes = True
        assert client.post(f"{base}/opend/preview", json=selection()).status_code == 503
