"""BigBeluga SMC Course rules: protected levels that move only on a BOS, close-
not wick-based changes, failed CHoCHs, separate swing and internal layers,
phase by efficiency, inducement, the dealing range and sweep vs breakout."""

import numpy as np
import pandas as pd
import pytest

from market_lab.core import smc_course as s


def bars(closes, wicks=None):
    """Bars whose open is the prior close, with 0.2 of wick each side unless overridden."""
    c = np.array(closes, dtype=float)
    o = np.r_[c[0], c[:-1]]
    h, low = np.maximum(o, c) + 0.2, np.minimum(o, c) - 0.2
    for i, (lo, hi) in (wicks or {}).items():
        if lo is not None:
            low[i] = lo
        if hi is not None:
            h[i] = hi
    return pd.DataFrame({"open": o, "high": h, "low": low, "close": c, "volume": 1.0},
                        index=pd.bdate_range("2025-01-01", periods=len(c)))


# up, BOS, higher-low pullback, BOS, pullback, CHoCH down, then a rally through
# the new protected high before any BOS down -- the Lesson 03 sequence.
PATH = [10, 11, 12, 13, 12, 11, 10, 11, 12, 13, 14, 15, 16, 15, 14, 13, 14, 15, 16, 17, 18, 19, 18, 17,
        16, 15, 14, 13.5, 14, 15, 14, 13, 12, 11.5, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22]


@pytest.fixture
def layer():
    df = bars(PATH)
    return df, s.run_layer(df, 2, "swing")


def test_protected_low_moves_only_on_a_bos(layer):
    df, L = layer
    bos = [e for e in L.events if e.kind == "BOS"]
    assert [(e.bar, e.level, e.protected) for e in bos] == [(10, 13.2, 9.8), (19, 16.2, 12.8)]
    # The 13.3 higher low (bar 27) forms between BOSs and never becomes protected.
    assert set(L.frame["protected"].iloc[19:32]) == {12.8}


def test_close_below_protected_is_a_choch_and_sets_the_protected_high(layer):
    _, L = layer
    choch = next(e for e in L.events if e.kind == "CHoCH")
    assert (choch.bar, choch.direction, choch.level, choch.protected) == (32, "down", 12.8, 19.2)
    assert not L.frame["confirmed"].iloc[32]


def test_close_back_above_the_new_protected_high_before_a_bos_fails_the_choch(layer):
    _, L = layer
    failed = L.events[-1]
    assert (failed.kind, failed.direction, failed.bar, failed.level) == ("CHoCH_failed", "up", 42, 19.2)
    assert L.frame["bias"].iloc[-1] == 1 and failed.protected == pytest.approx(11.3)


def test_a_wick_below_the_protected_low_is_not_a_choch():
    path = PATH[:31]
    df = bars(path, wicks={30: (11.0, None)})          # bar 30 wicks to 11.0, closes 14 above 12.8
    L = s.run_layer(df, 2, "swing")
    assert [e.kind for e in L.events] == ["BOS", "BOS"] and L.frame["bias"].iloc[-1] == 1


def test_a_bos_after_a_choch_confirms_the_new_trend():
    df = bars(PATH[:34] + [12, 13, 12.5, 12, 11, 10.5, 10, 9.5, 9, 8.5, 8])
    L = s.run_layer(df, 2, "swing")
    kinds = [(e.kind, e.direction) for e in L.events]
    assert kinds[-2:] == [("CHoCH", "down"), ("BOS", "down")]
    assert L.frame["confirmed"].iloc[-1] and L.frame["bias"].iloc[-1] == -1


def test_internal_breaks_do_not_change_the_swing_bias():
    # A leg with small internal swings, then a pullback that breaks them but
    # stays above the swing protected low (12.8).
    df = bars(PATH[:20] + [18, 17.6, 18.6, 19.6, 19.2, 20.2, 21, 20, 19, 18, 17, 16, 15.5, 16, 17])
    swing, internal = s.run_layer(df, 2, "swing"), s.run_layer(df, 1, "internal")
    choch = [e for e in internal.events if e.kind == "CHoCH"]
    assert [(e.bar, e.direction) for e in choch] == [(29, "down")]
    assert (swing.frame["bias"].iloc[29:] == 1).all() and swing.frame["protected"].iloc[-1] == 12.8


def test_state_at_bar_t_does_not_depend_on_later_bars(layer):
    df, full = layer
    for k in (15, 25, 33, 40):
        part = s.run_layer(df.iloc[:k], 2, "swing").frame
        pd.testing.assert_frame_equal(part, full.frame.iloc[:k])


def test_efficiency_is_one_for_a_straight_line_and_near_zero_for_a_zigzag():
    assert s.efficiency(np.arange(10.0), 0, 9) == 1.0
    assert s.efficiency(np.array([1.0, 2.0] * 10 + [1.0]), 0, 20) == 0.0


def test_phase_reads_expansion_then_pullback(layer):
    df, L = layer
    assert s.phase(df, L, 21)["phase"] == "expansion"
    pull = s.phase(df, L, 27)
    assert pull["phase"] == "pullback" and pull["giveback"] == pytest.approx(0.891, abs=1e-3)


def test_phase_reads_a_range_after_a_long_flat_spell():
    df = bars(PATH[:22] + [18.5, 19, 18.5, 18.8] * 10)
    L = s.run_layer(df, 2, "swing")
    assert s.phase(df, L)["phase"] == "range"


def test_inducement_is_the_first_pullback_low_after_the_bos_and_goes_taken(layer):
    df, L = layer
    assert s.inducement_at(df, L, 1, 27, tol=0.05) is None          # pivot not confirmed yet
    resting = s.inducement_at(df, L, 1, 30, tol=0.05)
    assert (resting.price, resting.bar, resting.status) == (13.3, 27, "resting")
    taken = s.inducement_at(df, L, 1, 31, tol=0.05)
    assert taken.status == "taken" and taken.taken_bar == 31


def test_no_inducement_in_an_unbroken_expansion():
    df = bars(PATH[:22])
    L = s.run_layer(df, 2, "swing")
    assert s.inducement_at(df, L, 1, tol=0.05) is None


def test_dealing_range_runs_from_the_protected_low_to_the_weak_high(layer):
    _, L = layer
    rng = s.dealing_range(L, 13.6, 27)
    assert (rng["low"], rng["high"], rng["equilibrium"]) == (12.8, 19.2, 16.0)
    assert rng["zone"] == "discount" and rng["favourable"] and rng["position_pct"] == pytest.approx(12.5)
    assert s.dealing_range(L, 18.0, 27)["zone"] == "premium"


def test_classify_break_tells_sweep_breakout_and_failed_breakout_apart():
    sweep = bars([10, 10.5, 10.2, 10.4, 10.3, 10.6], wicks={3: (None, 11.5)})
    assert s.classify_break(sweep, 11.0, "above", 0).kind == "sweep"
    failed = s.classify_break(bars([10, 10.5, 11.2, 10.6, 10.4]), 11.0, "above", 0)
    assert (failed.kind, failed.bar, failed.back_bar) == ("failed_breakout", 2, 3)
    held = bars([10, 10.5, 11.2, 11.5, 11.8, 12])
    assert s.classify_break(held, 11.0, "above", 0).kind == "breakout"
    assert s.classify_break(held, 11.0, "above", 0, end=3).kind == "pending"
    assert s.classify_break(held, 20.0, "above", 0).kind == "untouched"
    low = s.classify_break(bars([12, 11.5, 10.8, 10.5, 10.2]), 11.0, "below", 0)
    assert low.kind == "breakout"


def test_read_puts_it_together(layer):
    df, _ = layer
    r = s.read(df, swing_lookback=2, internal_lookback=1)
    assert r.swing.frame["bias"].iloc[-1] == 1 and r.dealing_range is not None
    assert set(r.pools) == {"external", "internal"}
