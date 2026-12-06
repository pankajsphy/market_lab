"""The SMC course read handed to Claude: course order, course words, and the
structural read's invalidation no longer called 'protected'."""

import numpy as np
import pandas as pd

from market_lab.dashboard_api.claude_routes import _smc_read_lines


def _trend(n=320, slope=0.25):
    t = np.arange(n)
    close = 100 + slope * t + 8 * np.sin(t / 9)
    o = np.r_[close[0], close[:-1]]
    return pd.DataFrame({"open": o, "high": np.maximum(o, close) + 0.6, "low": np.minimum(o, close) - 0.6,
                         "close": close, "volume": 1.0}, index=pd.bdate_range("2025-01-01", periods=n))


def test_read_reports_structure_then_liquidity_in_course_order():
    text = "\n".join(_smc_read_lines(_trend()))
    order = ["swing bias: up", "protected low", "weak high", "phase:", "dealing range"]
    positions = [text.index(k) for k in order]
    assert positions == sorted(positions)
    assert "moves only on a new BOS" in text and "a wick through it is only a warning" in text
    assert "the course gives none" in text           # our phase thresholds are labelled as ours


def test_read_marks_a_downtrend_from_a_choch_as_unconfirmed():
    df = _trend()
    crash = df.iloc[-1]["close"] - np.linspace(1, 60, 25)
    tail = pd.DataFrame({"open": crash + 0.5, "high": crash + 1, "low": crash - 1, "close": crash, "volume": 1.0},
                        index=pd.bdate_range(df.index[-1] + pd.offsets.BDay(), periods=25))
    text = "\n".join(_smc_read_lines(pd.concat([df, tail])))
    assert "swing bias: down, NOT confirmed" in text and "a hypothesis until one prints" in text


def test_short_history_gives_no_read():
    assert _smc_read_lines(_trend(n=30)) == []


def test_structural_read_invalidation_is_called_strong_swing_not_protected():
    import inspect

    from market_lab.dashboard_api import claude_routes

    src = inspect.getsource(claude_routes._narrative_lines)
    assert "invalidation: strong swing" in src and "invalidation: protected" not in src
