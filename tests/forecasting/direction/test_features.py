import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from market_lab.core.indicators import atr, ema, macd, rsi
from market_lab.forecasting.direction.features import make_price_features


FEATURES = ["ret_1", "ret_3", "ret_5", "range_pct", "body_pct", "volume_rel20", "atr_pct", "rsi14", "ema_spread", "macd_hist"]


def bars(n=60, capital=False):
    idx = pd.bdate_range("2026-01-01", periods=n)
    close = np.array([100 + i * .22 + np.sin(i / 2) * 3 for i in range(n)])
    frame = pd.DataFrame({"open": close - .5, "high": close + 1, "low": close - 2, "close": close, "volume": 1000 + np.arange(n) * 11}, index=idx)
    return frame.rename(columns=str.capitalize) if capital else frame


def test_price_features_match_trailing_indicator_definitions():
    source = bars()
    got = make_price_features(source)
    assert got.index.equals(source.index)
    assert list(got.columns) == FEATURES
    assert all(pd.api.types.is_numeric_dtype(dtype) for dtype in got.dtypes)
    assert got.loc[source.index[5], "ret_5"] == pytest.approx(source.close.iloc[5] / source.close.iloc[0] - 1)
    assert got.loc[source.index[30], "range_pct"] == pytest.approx(3 / source.close.iloc[30])
    assert got.loc[source.index[30], "body_pct"] == pytest.approx(.5 / source.open.iloc[30])
    assert got.loc[source.index[30], "volume_rel20"] == pytest.approx(source.volume.iloc[30] / source.volume.iloc[11:31].mean())
    assert got.loc[source.index[30], "atr_pct"] == pytest.approx(atr(source).iloc[30] / source.close.iloc[30])
    assert got.loc[source.index[30], "rsi14"] == pytest.approx(rsi(source.close).iloc[30])
    assert got.loc[source.index[30], "ema_spread"] == pytest.approx((ema(source.close, 12).iloc[30] - ema(source.close, 26).iloc[30]) / source.close.iloc[30])
    assert got.loc[source.index[30], "macd_hist"] == pytest.approx(macd(source.close).histogram.iloc[30] / source.close.iloc[30])
    assert pd.isna(got.iloc[0].ret_1)
    assert pd.isna(got.iloc[18].volume_rel20)


def test_uppercase_columns_yield_same_features():
    assert_frame_equal(make_price_features(bars()), make_price_features(bars(capital=True)))


def test_appending_future_bars_does_not_change_past_features():
    source = bars(100)
    assert_frame_equal(make_price_features(source.iloc[:45]), make_price_features(source).iloc[:45])


@pytest.mark.parametrize("dates", [["2026-01-02", "2026-01-01"], ["2026-01-01", "2026-01-01"]])
def test_rejects_unsorted_or_duplicate_index(dates):
    source = bars(2)
    source.index = pd.to_datetime(dates)
    with pytest.raises(ValueError, match="unique.*increasing"):
        make_price_features(source)


@pytest.mark.parametrize("column,value", [("close", 0.), ("open", -1.), ("low", 0.), ("high", float("nan")), ("volume", -1.)])
def test_rejects_invalid_price_or_volume(column, value):
    source = bars()
    source.loc[source.index[3], column] = value
    with pytest.raises(ValueError, match=column):
        make_price_features(source)


def test_rejects_missing_column():
    with pytest.raises(ValueError, match="volume"):
        make_price_features(bars().drop(columns="volume"))


def test_empty_frame_retains_feature_schema():
    source = bars(0)
    output = make_price_features(source)
    assert output.empty
    assert output.index.equals(source.index)
    assert list(output.columns) == FEATURES


def test_flat_zero_volume_window_never_generates_infinity():
    source = bars(30)
    source.loc[:, "volume"] = 0
    output = make_price_features(source)
    assert output.volume_rel20.isna().all()
    assert not np.isinf(output.to_numpy()).any()
