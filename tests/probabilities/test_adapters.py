"""The bridge that lets the 9 registered strategies share the setups' table."""

from datetime import datetime

import pandas as pd
import pytest

from market_lab.horizons import resolve
from market_lab.probabilities.adapters import measure_strategy, to_strategy_frame
from market_lab.strategies.core.base import Strategy, StrategyConfig, TradeRecord
from tests.synth import make_bars

INTRADAY = resolve("intraday", "US")


def _record(entry, exit_price, stop, *, direction="long", target=None, reason="target"):
    return TradeRecord(
        symbol="FAKE", direction=direction,
        entry_time=datetime(2026, 1, 1, 10), exit_time=datetime(2026, 1, 1, 11),
        entry_price=entry, exit_price=exit_price,
        pnl=(exit_price - entry) if direction == "long" else (entry - exit_price),
        reason=reason, stop_loss=stop, target_price=target,
    )


class _Fake(Strategy):
    def __init__(self, records):
        super().__init__(StrategyConfig())
        self.records = records
        self.seen_columns = None

    def generate_signals_full(self, symbol, df):
        self.seen_columns = list(df.columns)
        return list(self.records)


@pytest.fixture
def bars():
    return make_bars([(100.0, 101.0, 99.0, 100.0)] * 30)


def test_r_multiples_come_from_each_trades_own_recorded_risk(bars):
    strategy = _Fake([
        _record(100.0, 102.0, 99.0),                      # +2 on 1 risked -> +2R
        _record(100.0, 99.0, 99.0),                       # -1 on 1 risked -> -1R
        _record(100.0, 98.0, 102.0, direction="short"),   # +2 on 2 risked -> +1R
    ])

    measurement, records = measure_strategy(bars, "FAKE", "fake", strategy, INTRADAY)

    assert len(records) == 3
    assert measurement.entered == 3
    assert measurement.wins == 2 and measurement.losses == 1
    assert measurement.win_rate == pytest.approx(2 / 3)
    assert measurement.total_r == pytest.approx(2.0)
    assert measurement.avg_r == pytest.approx(2 / 3)


def test_trades_without_a_stop_are_excluded_and_counted(bars):
    """No stop means no risk to divide by; inventing one would report a number
    the strategy never actually risked."""
    strategy = _Fake([_record(100.0, 102.0, 99.0), _record(100.0, 103.0, None)])

    measurement, _ = measure_strategy(bars, "FAKE", "fake", strategy, INTRADAY)

    assert measurement.levels == 2      # both trades happened
    assert measurement.entered == 1     # only one is measurable in R
    assert measurement.no_entry == 1
    assert "no stop-loss recorded" in measurement.note


def test_a_strategy_with_no_measurable_trade_says_so(bars):
    strategy = _Fake([_record(100.0, 103.0, None), _record(100.0, 104.0, None)])

    measurement, _ = measure_strategy(bars, "FAKE", "fake", strategy, INTRADAY)

    assert measurement.win_rate is None
    assert "none has an R multiple" in measurement.note


def test_the_strategy_is_fed_the_capitalised_columns_it_expects(bars):
    """Strategies read Open/High/Low/Close/Volume; the router returns lowercase."""
    strategy = _Fake([])

    measure_strategy(bars, "FAKE", "fake", strategy, INTRADAY)

    assert strategy.seen_columns == ["Open", "High", "Low", "Close", "Volume"]
    assert list(to_strategy_frame(bars).columns) == ["Open", "High", "Low", "Close", "Volume"]


def test_exit_parameters_are_reported_as_the_strategys_own(bars):
    """A strategy sets its own stops, so the setups' ATR multiples do not
    describe it -- reporting 1.0 here would misstate what was measured."""
    measurement, _ = measure_strategy(bars, "FAKE", "fake", _Fake([_record(100.0, 102.0, 99.0)]), INTRADAY)

    assert measurement.exit_rule == "strategy"
    assert measurement.stop_atr_mult == 0.0 and measurement.target_atr_mult == 0.0


def test_a_strategy_that_raises_becomes_a_note(bars):
    class Broken(Strategy):
        def __init__(self):
            super().__init__(StrategyConfig())

        def generate_signals_full(self, symbol, df):
            raise RuntimeError("boom")

    measurement, records = measure_strategy(bars, "FAKE", "fake", Broken(), INTRADAY)

    assert "strategy failed: boom" in measurement.note
    assert records == []


def test_an_empty_frame_measures_to_nothing():
    measurement, records = measure_strategy(
        pd.DataFrame(columns=["open", "high", "low", "close", "volume"]),
        "FAKE", "fake", _Fake([]), INTRADAY,
    )

    assert measurement.note == "no data"
    assert records == []
