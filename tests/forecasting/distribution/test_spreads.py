from dataclasses import replace
import json

import numpy as np
import pandas as pd
import pytest

from market_lab.forecasting.distribution.spreads import SpreadStructure, SpreadRules, SpreadTrade, replay_trade, compare_targets, trades_from_frame
from market_lab.forecasting.distribution.spreads_cli import synthetic_spreads
from market_lab.forecasting.distribution.cli import main


def fixture(structure=None):
    q, t, s = synthetic_spreads(structure)
    trade = trades_from_frame(t)[0]
    return q[q.timestamp.dt.date == trade.entry_at.date()].copy(), trade, s.iloc[:1].copy()


def replay(q, trade, sessions, structure=None, **rules):
    return replay_trade(q, sessions, trade, structure, SpreadRules(**rules))[0]


@pytest.mark.parametrize('strategy,kind', [('ratio_spread', 'call'), ('ratio_spread', 'put'), ('backspread', 'call'), ('backspread', 'put')])
def test_all_four_structures_pair_targets_and_select_on_training_only(strategy, kind):
    structure = SpreadStructure(strategy, kind)
    quotes, trades, sessions = synthetic_spreads(structure)
    summary, ledger = compare_targets(quotes, trades, sessions, structure=structure, validation_start='2026-01-07T00:00:00Z')
    assert summary['strategy'] == strategy and summary['structure']['option_type'] == kind
    assert set(ledger.status) == {'closed'} and ledger.paired_eligible.all()
    assert set(ledger.split) == {'training', 'validation'}
    assert (ledger.long_exit_at == ledger.short_exit_at).all()
    assert (ledger.long_exit_reason == ledger.short_exit_reason).all()
    assert np.allclose(ledger.net_pnl, ledger.long_net_pnl + ledger.short_net_pnl)
    assert np.allclose(ledger.net_return, ledger.net_pnl / 1000)
    for score in summary['scores']:
        assert 'package_target_hit_rate' in score['paired_metrics']
        assert 'both_targets_hit_rate' not in score['paired_metrics']
    # Change only later trades; the training choice cannot change.
    later = quotes.timestamp >= pd.Timestamp('2026-01-07T00:00:00Z')
    quotes.loc[later, ['bid', 'ask']] *= 3
    other, _ = compare_targets(quotes, trades, sessions, structure=structure, validation_start='2026-01-07T00:00:00Z')
    assert other['selected_target_from_training'] == summary['selected_target_from_training']


def test_package_profit_uses_short_signs_counts_fees_and_slippage():
    q, t, s = fixture()
    result = replay(q, t, s, take_profit=.1, slippage_per_share=.01)
    # Entry long 4.01, short 1.89 x2; exit long 5.09, short 1.61 x2.
    assert result['long_gross_pnl'] == pytest.approx(108)
    assert result['short_gross_pnl'] == pytest.approx(56)
    assert result['net_pnl'] == pytest.approx(160.1)
    assert result['entry_cashflow'] == pytest.approx(-24.95)
    assert result['net_return'] == pytest.approx(.1601)
    assert result['package_target_hit']
    assert result['exit_at'] == t.entry_at + pd.Timedelta(minutes=1)
    scaled = replay(q, replace(t, quantity=3), s, take_profit=.1, slippage_per_share=.01)
    assert scaled['long_quantity'] == 3 and scaled['short_quantity'] == 6
    assert scaled['net_pnl'] == pytest.approx(3 * result['net_pnl'])
    assert scaled['capital_basis'] == 3000
    assert scaled['net_return'] == pytest.approx(result['net_return'])


@pytest.mark.parametrize('entry_short,credit', [(2., 0.), (2.5, 100.)])
def test_zero_cost_and_credit_entries_use_positive_reference_capital(entry_short, credit):
    q, t, s = fixture()
    mask = (q.timestamp == t.entry_at) & (q.contract == t.short_contract)
    q.loc[mask, ['bid', 'ask']] = [entry_short, entry_short + .1]
    r = replay(q, t, s, fee_per_contract=0)
    assert r['entry_credit_before_fees'] == pytest.approx(credit)
    assert r['net_return'] == pytest.approx(r['net_pnl'] / 1000)
    assert np.isfinite(r['net_return'])


def test_reference_capital_changes_threshold_not_dollar_accounting():
    q, t, s = fixture()
    a = replay(q, t, s, SpreadStructure(capital_basis=1000))
    b = replay(q, t, s, SpreadStructure(capital_basis=10000))
    assert a['package_exit_reason'] == 'take_profit'
    assert b['package_exit_reason'] == 'time_exit'
    assert b['net_return'] == pytest.approx(b['net_pnl'] / 10000)


@pytest.mark.parametrize('strategy,kind,expected', [('ratio_spread', 'call', None), ('ratio_spread', 'put', 6021.95), ('backspread', 'call', 511.95), ('backspread', 'put', 511.95)])
def test_expiry_risk_matches_intact_payoff_extrema(strategy, kind, expected):
    structure = SpreadStructure(strategy, kind)
    q, t, s = fixture(structure)
    r = replay(q, t, s, structure)
    if expected is None:
        assert r['expiry_loss_type'] == 'unlimited' and r['max_expiry_loss'] is None
    else:
        assert r['expiry_loss_type'] == 'finite'
        assert r['max_expiry_loss'] == pytest.approx(expected)


def test_gap_stop_uses_actual_executable_prices_and_not_stop_bound():
    q, t, s = fixture()
    minute = t.entry_at + pd.Timedelta(minutes=1)
    q.loc[(q.timestamp == minute) & (q.contract == t.short_contract), ['bid', 'ask']] = [9., 9.1]
    r = replay(q, t, s, stop_loss=.1)
    assert r['package_exit_reason'] == 'stop_loss'
    assert r['net_pnl'] == pytest.approx(110 - 1440 - 3.9)
    assert r['net_return'] < -1  # Reference capital is not a loss bound.


def test_partial_package_exit_is_never_reported_as_realized():
    q, t, s = fixture()
    q.loc[(q.timestamp > t.entry_at) & (q.contract == t.short_contract), 'ask_size'] = 1
    r = replay(q, t, s)
    assert r['status'] == 'incomplete' and r['net_return'] is None
    assert r['long_exit_price'] is None and r['short_exit_price'] is None
    assert r['long_net_pnl'] is None


@pytest.mark.parametrize('side,contract_leg,size', [('ask', 'long', 0), ('bid', 'short', 1)])
def test_insufficient_entry_size_skips_whole_package(side, contract_leg, size):
    q, t, s = fixture()
    q.loc[q.contract == getattr(t, contract_leg + '_contract'), side + '_size'] = size
    assert replay(q, t, s)['status'] == 'skipped'


def test_invalid_update_invalidates_cached_short_quote():
    q, t, s = fixture()
    t = replace(t, exit_at=t.entry_at + pd.Timedelta(seconds=30))
    q = q[q.timestamp == t.entry_at]
    invalid = q[q.contract == t.short_contract].copy()
    invalid['timestamp'] = t.entry_at + pd.Timedelta(seconds=20)
    invalid['bid'], invalid['ask'] = 20., 1.
    q = pd.concat([q, invalid], ignore_index=True)
    assert replay(q, t, s, exit_window_seconds=0)['status'] == 'incomplete'


def test_stale_exit_is_not_filled_and_later_valid_quote_can_retry():
    q, t, s = fixture()
    q = q[q.timestamp == t.entry_at]
    assert replay(q, t, s, max_quote_age_seconds=10)['status'] == 'incomplete'
    late = q.copy()
    late['timestamp'] = t.exit_at + pd.Timedelta(seconds=20)
    q = pd.concat([q, late], ignore_index=True)
    r = replay(q, t, s, max_quote_age_seconds=10)
    assert r['status'] == 'closed' and r['exit_at'] == t.exit_at + pd.Timedelta(seconds=20)
    assert replay(q, t, s, max_quote_age_seconds=10, exit_window_seconds=10)['status'] == 'incomplete'


def test_time_exit_has_priority_and_cannot_retry_past_session_or_expiry():
    q, t, s = fixture()
    r = replay(q, replace(t, exit_at=t.entry_at + pd.Timedelta(minutes=1)), s)
    assert r['package_exit_reason'] == 'time_exit'
    s['close_at'] = t.exit_at
    late = q[q.timestamp == t.exit_at].copy()
    q = q[q.timestamp < t.exit_at]
    late['timestamp'] += pd.Timedelta(seconds=1)
    q = pd.concat([q, late], ignore_index=True)
    assert replay(q, t, s, max_quote_age_seconds=0, take_profit=10)['status'] == 'incomplete'
    s['close_at'] += pd.Timedelta(hours=1)
    assert replay(q, replace(t, expiry_at=t.exit_at + pd.Timedelta(seconds=1)), s, max_quote_age_seconds=0, take_profit=10)['status'] == 'incomplete'


def test_unpaired_missing_exit_excluded_for_all_targets():
    q, trades, s = synthetic_spreads()
    # First trade hits 10%, but after that all short asks are unavailable for 50%/time exits.
    mask = (q.timestamp > trades.iloc[0].entry_at + pd.Timedelta(minutes=1)) & (q.timestamp <= trades.iloc[0].exit_at) & (q.contract == trades.iloc[0].short_contract)
    q.loc[mask, 'ask_size'] = 0
    summary, ledger = compare_targets(q, trades, s, targets=(.1, .5))
    first = ledger[ledger.trade_id == 'synthetic-1']
    assert set(first.status) == {'closed', 'incomplete'}
    assert not first.paired_eligible.any()
    assert 'synthetic-1' in summary['excluded_from_paired_comparison']


@pytest.mark.parametrize('kwargs', [{'long_count': 2}, {'long_count': True}, {'short_count': 1.5}, {'capital_basis': 0}, {'capital_basis': np.inf}, {'strategy': 'other'}, {'option_type': 'other'}, {'strategy': 'backspread', 'long_count': 1, 'short_count': 2}])
def test_invalid_structure_rejected(kwargs):
    with pytest.raises(ValueError):
        SpreadStructure(**kwargs)


def test_custom_ratios_and_invalid_strikes():
    structure = SpreadStructure(long_count=2, short_count=3)
    q, t, s = fixture(structure)
    r = replay(q, t, s, structure)
    assert r['long_quantity'] == 2 and r['short_quantity'] == 3
    with pytest.raises(ValueError, match='long strike'):
        replay(q, replace(t, long_strike=t.short_strike + 1), s, structure)
    with pytest.raises(ValueError, match='long strike'):
        replay(q, replace(t, long_strike=t.short_strike), s, structure)
    with pytest.raises(ValueError):
        replace(t, quantity=1.5)


def test_cli_saves_spread_and_fixture_schema(tmp_path):
    assert main(['spread', '--demo', '--strategy', 'backspread', '--option-type', 'put', '--output-dir', str(tmp_path)]) == 0
    summary = json.loads((tmp_path/'demo/summary.json').read_text())
    assert summary['structure']['long_count'] == 2
    assert summary['strategy'] == 'backspread'
    assert 'long_contract' in pd.read_csv(tmp_path/'demo/example_entries.csv')
