from dataclasses import replace
import json

import numpy as np
import pandas as pd
import pytest

from market_lab.forecasting.distribution.strangle import StrangleRules, StrangleTrade, compare_targets, replay_trade, trades_from_frame
from market_lab.forecasting.distribution.strangle_cli import synthetic_strangles


@pytest.fixture
def market():
    start = pd.Timestamp("2026-01-05T15:00:00Z")
    trade = StrangleTrade("t1", "AAPL", start, start + pd.Timedelta(minutes=3),
                         start + pd.Timedelta(days=14), 70., "AAPL-C72", "AAPL-P68", 72., 68.)
    sessions = pd.DataFrame({"open_at": ["2026-01-05T14:30:00Z", "2026-01-06T14:30:00Z"],
                             "close_at": ["2026-01-05T21:00:00Z", "2026-01-06T21:00:00Z"]})
    return trade, sessions


def quotes_for(trade, pairs):
    return pd.DataFrame([
        {"timestamp": trade.entry_at + pd.Timedelta(minutes=i), "contract": contract,
         "bid": bid, "ask": bid + .10, "bid_size": 10, "ask_size": 10}
        for i, bids in enumerate(pairs)
        for contract, bid in zip((trade.call_contract, trade.put_contract), bids)
    ])


def test_independent_exits_account_for_contracts_spread_and_all_fees(market):
    trade, sessions = market
    trade = replace(trade, quantity=2)
    quotes = quotes_for(trade, [(1.9, 1.9), (2.2, 1.5), (1.0, 2.3), (.5, .5)])
    result, _ = replay_trade(quotes, sessions, trade)
    assert result["status"] == "closed"
    assert result["both_targets_hit"]
    assert result["call_exit_at"] < result["put_exit_at"]
    assert result["entry_debit"] == pytest.approx(802.6)
    assert result["net_pnl"] == pytest.approx(94.8)
    assert result["net_return"] == pytest.approx(94.8 / 802.6)


def test_midpoint_touch_does_not_fill_and_final_exit_does_not_look_ahead(market):
    trade, sessions = market
    quotes = quotes_for(trade, [(1.9, 1.9), (1.95, 1.95), (1.9, 1.9), (1., 1.), (5., 5.)])
    quotes.loc[quotes.timestamp == trade.entry_at + pd.Timedelta(minutes=1), "ask"] = 2.5
    result, _ = replay_trade(quotes, sessions, trade)
    assert result["call_exit_reason"] == result["put_exit_reason"] == "time_exit"
    assert result["net_pnl"] == pytest.approx(-202.6)


def test_after_hours_ignored_and_opening_gap_gets_observed_price(market):
    trade, sessions = market
    trade = replace(trade, exit_at=pd.Timestamp("2026-01-06T14:31:00Z"))
    quotes = quotes_for(trade, [(1.9, 1.9), (9., 9.), (3., 2.5)])
    quotes.loc[quotes.index.isin([2, 3]), "timestamp"] = pd.Timestamp("2026-01-05T22:00:00Z")
    quotes.loc[quotes.index.isin([4, 5]), "timestamp"] = pd.Timestamp("2026-01-06T14:30:00Z")
    result, quality = replay_trade(quotes, sessions, trade)
    assert result["call_exit_price"] == 3.
    assert result["put_exit_price"] == 2.5
    assert result["call_exit_at"] == pd.Timestamp("2026-01-06T14:30:00Z")
    assert quality["outside_session_rows"] == 2


def test_stop_is_not_guaranteed_at_stop_price(market):
    trade, sessions = market
    quotes = quotes_for(trade, [(1.9, 1.9), (.4, 2.2)])
    result, _ = replay_trade(quotes, sessions, trade, StrangleRules(stop_loss=.5))
    assert result["call_exit_reason"] == "stop_loss"
    assert result["call_exit_price"] == .4
    assert result["net_pnl"] == pytest.approx(-142.6)


@pytest.mark.parametrize("policy,expected", [("close", "remaining_close"), ("breakeven", "breakeven_stop")])
def test_remaining_leg_policy_uses_current_bid_after_first_exit(market, policy, expected):
    trade, sessions = market
    quotes = quotes_for(trade, [(1.9, 1.9), (2.2, 1.4), (1.0, 3.0)])
    result, _ = replay_trade(quotes, sessions, trade, StrangleRules(remaining_leg=policy))
    assert result["put_exit_reason"] == expected
    assert result["put_exit_price"] == 1.4
    assert not result["both_targets_hit"]


def test_simultaneous_hits_do_not_depend_on_call_put_processing_order(market):
    trade, sessions = market
    quotes = quotes_for(trade, [(1.9, 1.9), (2.2, 2.3)])
    result, _ = replay_trade(quotes.iloc[::-1], sessions, trade, StrangleRules(remaining_leg="close"))
    assert result["both_targets_hit"]
    assert result["net_pnl"] == pytest.approx(47.4)


def test_remaining_time_exit_has_a_clock_event_even_without_new_quote(market):
    trade, sessions = market
    quotes = quotes_for(trade, [(1.9, 1.9), (2.2, 1.5)])
    result, _ = replay_trade(quotes, sessions, trade, StrangleRules(remaining_max_minutes=.5))
    assert result["put_exit_at"] == trade.entry_at + pd.Timedelta(seconds=90)
    assert result["put_exit_reason"] == "remaining_time_exit"


def test_stale_exit_stays_incomplete_instead_of_fabricating_expiry_loss(market):
    trade, sessions = market
    quotes = quotes_for(trade, [(1.9, 1.9), (2.2, 1.5)])
    result, _ = replay_trade(quotes, sessions, trade)
    assert result["status"] == "incomplete"
    assert result["put_exit_price"] is None
    assert result["net_pnl"] is None
    assert result["realized_closed_leg_pnl"] == pytest.approx(18.7)


@pytest.mark.parametrize("bad", ["crossed", "stale", "no_bid_size", "zero_bid"])
def test_bad_update_invalidates_previous_executable_quote(market, bad):
    trade, sessions = market
    trade = replace(trade, exit_at=trade.entry_at + pd.Timedelta(seconds=90))
    quotes = quotes_for(trade, [(1.9, 1.9), (1.9, 1.9)])
    if bad == "crossed":
        quotes.loc[2:, "bid"] = 3.
    elif bad == "stale":
        quotes["quote_at"] = quotes.timestamp
        quotes.loc[2:, "quote_at"] = trade.entry_at - pd.Timedelta(minutes=2)
    elif bad == "no_bid_size":
        quotes.loc[2:, "bid_size"] = 0
    else:
        quotes.loc[2:, "bid"] = 0
    result, _ = replay_trade(quotes, sessions, trade, StrangleRules(max_quote_age_seconds=120))
    assert result["status"] == "incomplete"


def test_insufficient_ask_size_skips_whole_entry(market):
    trade, sessions = market
    quotes = quotes_for(trade, [(1.9, 1.9), (2.2, 2.2)])
    quotes.loc[quotes.contract == trade.put_contract, "ask_size"] = 0
    result, _ = replay_trade(quotes, sessions, trade)
    assert result["status"] == "skipped"
    assert result["entry_debit"] is None
    assert result["call_entry_price"] is None


def test_slippage_raises_entry_and_lowers_sell_price_before_target_check(market):
    trade, sessions = market
    quotes = quotes_for(trade, [(1.9, 1.9), (2.2, 2.2), (2.4, 2.4)])
    result, _ = replay_trade(quotes, sessions, trade, StrangleRules(slippage_per_share=.05))
    assert result["call_entry_price"] == pytest.approx(2.05)
    assert result["call_exit_price"] == pytest.approx(2.35)
    assert result["call_exit_at"] == trade.entry_at + pd.Timedelta(minutes=2)


def test_exit_grace_uses_first_available_quote_but_not_after_session_close(market):
    trade, sessions = market
    quotes = quotes_for(trade, [(1.9, 1.9), (1.5, 1.5)])
    quotes.loc[2:, "timestamp"] = trade.exit_at + pd.Timedelta(seconds=30)
    result, _ = replay_trade(quotes, sessions, trade)
    assert result["status"] == "closed"
    assert result["call_exit_at"] == trade.exit_at + pd.Timedelta(seconds=30)
    early = sessions.copy()
    early.loc[0, "close_at"] = str(trade.exit_at)
    result, _ = replay_trade(quotes, early, trade)
    assert result["status"] == "incomplete"


@pytest.mark.parametrize("change", [
    {"entry_at": "2026-01-05 15:00:00"}, {"quantity": 1.5}, {"spot": np.nan},
    {"call_strike": 65.}, {"put_strike": 75.}, {"put_contract": "AAPL-C72"},
    {"exit_at": "2026-02-05T15:00:00Z"},
])
def test_invalid_trade_instructions_are_rejected(market, change):
    with pytest.raises(ValueError):
        replace(market[0], **change)


@pytest.mark.parametrize("change", [{"take_profit": 0}, {"take_profit": np.nan}, {"stop_loss": 1.},
                                         {"fee_per_contract": -1}, {"remaining_leg": "magic"}])
def test_invalid_rules_are_rejected(change):
    with pytest.raises(ValueError):
        StrangleRules(**change)


def test_duplicate_and_future_quotes_are_rejected(market):
    trade, sessions = market
    quotes = quotes_for(trade, [(1.9, 1.9)])
    with pytest.raises(ValueError, match="Duplicate"):
        replay_trade(pd.concat([quotes, quotes]), sessions, trade)
    quotes["quote_at"] = quotes.timestamp + pd.Timedelta(seconds=1)
    with pytest.raises(ValueError, match="before"):
        replay_trade(quotes, sessions, trade)


def test_paired_comparison_exposes_incomplete_trades(market):
    trade, sessions = market
    quotes = quotes_for(trade, [(1.9, 1.9), (2.2, 2.2)])
    summary, ledger = compare_targets(quotes, [trade], sessions)
    assert list(ledger.status) == ["closed", "incomplete"]
    assert summary["paired_complete_trades"] == 0
    assert summary["excluded_from_paired_comparison"] == ["t1"]
    assert summary["scores"][0]["completed_metrics"]["trades"] == 1
    assert all(s["paired_metrics"]["trades"] == 0 for s in summary["scores"])


def test_validation_changes_cannot_change_training_target_and_crossing_windows_are_purged():
    quotes, trades, sessions = synthetic_strangles()
    cutoff = "2026-01-06T15:01:00Z"
    summary, ledger = compare_targets(quotes, trades, sessions, validation_start=cutoff)
    assert summary["selected_target_from_training"] == .1
    assert set(ledger[ledger.trade_id == "synthetic-2"].split) == {"purged"}
    revised = quotes.copy()
    revised.loc[revised.timestamp >= pd.Timestamp("2026-01-07T15:00:00Z"), ["bid", "ask"]] *= .5
    other, _ = compare_targets(revised, trades, sessions, validation_start=cutoff)
    assert other["selected_target_from_training"] == summary["selected_target_from_training"]
    assert summary["scores"][0] == other["scores"][0]
    assert summary["selected_target_validation"] is not None


def test_generic_symbols_earnings_groups_and_no_optimization_without_holdout():
    quotes, trades, sessions = synthetic_strangles()
    trades.loc[0, "symbol"] = "MSFT"
    trades.loc[0, "earnings_at"] = "2026-01-05T15:01:00Z"
    summary, ledger = compare_targets(quotes, trades, sessions)
    assert set(ledger.symbol) == {"US.DEMO", "US.MSFT"}
    assert set(ledger.earnings_group) == {"unknown", "inside_planned_window"}
    assert summary["selected_target_from_training"] is None
    assert all(d["interval_95"] is None for d in summary["paired_differences"]["all"])
    assert summary["scores"][0]["paired_metrics"]["disjoint_planned_windows"] == 4


def test_overlapping_trade_drawdown_is_not_presented_as_portfolio_drawdown(market):
    trade, sessions = market
    quotes = quotes_for(trade, [(1.9, 1.9), (2.2, 2.2)])
    summary, _ = compare_targets(quotes, [trade, replace(trade, trade_id="t2")], sessions, targets=[.10])
    metrics = summary["scores"][0]["paired_metrics"]
    assert metrics["overlapping_planned_windows"]
    assert metrics["closed_trade_drawdown_dollars"] is None
    assert metrics["disjoint_planned_windows"] == 1


def test_csv_cli_works_without_gateway_config_and_writes_strict_json(tmp_path):
    from market_lab.forecasting.distribution.cli import main
    assert main(["--config", str(tmp_path / "missing.toml"), "strangle", "--demo", "--output-dir", str(tmp_path)]) == 0
    summary_path = tmp_path / "demo/summary.json"
    assert "NaN" not in summary_path.read_text()
    assert json.loads(summary_path.read_text())["source"] == "synthetic_mechanics_only"
    demo = tmp_path / "demo"
    args = ["strangle", "--quotes", str(demo / "example_quotes.csv"), "--trades", str(demo / "example_entries.csv"),
            "--sessions", str(demo / "example_sessions.csv"), "--symbols", "DEMO", "--output-dir", str(tmp_path / "replay")]
    assert main(args) == 0
    original = pd.read_csv(demo / "trades.csv")
    replayed = pd.read_csv(tmp_path / "replay/trades.csv")
    pd.testing.assert_frame_equal(original, replayed)
    assert main(["strangle"]) == 2


def test_csv_fractional_quantity_rejected():
    _, trades, _ = synthetic_strangles()
    trades["quantity"] = 1.5
    with pytest.raises(ValueError, match="quantity"):
        trades_from_frame(trades)


def test_block_intervals_are_reproducible_with_enough_history():
    entries, sessions, chunks = [], [], []
    for i, day in enumerate(pd.bdate_range("2026-01-05", periods=40, tz="UTC")):
        entry = day + pd.Timedelta(hours=15)
        trade = StrangleTrade(str(i), "MSFT", entry, entry + pd.Timedelta(minutes=3),
                              entry + pd.Timedelta(days=14), 70., "C", "P", 72., 68.)
        entries.append(trade)
        sessions.append({"open_at": entry - pd.Timedelta(minutes=30), "close_at": entry + pd.Timedelta(hours=6)})
        chunks.append(quotes_for(trade, [(1.9, 1.9), (2.2, 1.5), (1.5 + .1 * (i % 3), 2.3), (1., 1.)]))
    quotes = pd.concat(chunks, ignore_index=True)
    calendar = pd.DataFrame(sessions)
    first, _ = compare_targets(quotes, entries, calendar, seed=99)
    second, _ = compare_targets(quotes, entries, calendar, seed=99)
    difference = first["paired_differences"]["all"][0]
    assert difference == second["paired_differences"]["all"][0]
    assert difference["interval_95"] is not None
    assert difference["interval_95"][1] < 0  # Higher target loses on these constructed paths.


def test_exit_retry_window_counts_as_overlapping_exposure(market):
    trade, sessions = market
    second = replace(trade, trade_id="t2", entry_at=trade.exit_at + pd.Timedelta(seconds=30),
                     exit_at=trade.exit_at + pd.Timedelta(minutes=3))
    quotes = pd.concat([quotes_for(trade, [(1.9, 1.9), (2.2, 2.2)]),
                        quotes_for(second, [(1.9, 1.9), (2.2, 2.2)])], ignore_index=True)
    summary, _ = compare_targets(quotes, [trade, second], sessions, targets=[.1])
    assert summary["scores"][0]["paired_metrics"]["overlapping_planned_windows"]
