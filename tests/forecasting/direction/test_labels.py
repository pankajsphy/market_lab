import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from market_lab.forecasting.direction.labels import make_daily_labels


def test_daily_labels_use_next_trading_bar_and_omit_last():
    idx = pd.to_datetime(["2026-01-02", "2026-01-05", "2026-01-06"])
    bars = pd.DataFrame({"Close": [100.0, 110.0, 99.0]}, index=idx)
    labels = make_daily_labels(bars)
    assert labels.index.equals(idx[:-1])
    assert list(labels.columns) == ["target_close", "target_date", "next_return", "up"]
    assert labels["target_close"].tolist() == [110.0, 99.0]
    assert labels["target_date"].tolist() == list(idx[1:])
    assert labels["next_return"].tolist() == pytest.approx([0.1, -0.1])
    assert labels["up"].tolist() == [True, False]


def test_flat_return_is_not_up_and_lowercase_close_works():
    bars = pd.DataFrame({"close": [5.0, 5.0]}, index=pd.date_range("2026-01-01", periods=2))
    assert make_daily_labels(bars)["up"].tolist() == [False]


def test_one_bar_has_empty_typed_output():
    bars = pd.DataFrame({"close": [5.0]}, index=pd.date_range("2026-01-01", periods=1))
    labels = make_daily_labels(bars)
    assert labels.empty
    assert list(labels.columns) == ["target_close", "target_date", "next_return", "up"]


@pytest.mark.parametrize("dates", [["2026-01-02", "2026-01-01"], ["2026-01-01", "2026-01-01"]])
def test_rejects_non_chronological_or_duplicate_dates(dates):
    bars = pd.DataFrame({"close": [1.0, 2.0]}, index=pd.to_datetime(dates))
    with pytest.raises(ValueError, match="unique.*increasing"):
        make_daily_labels(bars)


@pytest.mark.parametrize("values", [[0.0, 2.0], [2.0, -1.0], [2.0, float("nan")]])
def test_rejects_invalid_closes(values):
    bars = pd.DataFrame({"close": values}, index=pd.date_range("2026-01-01", periods=2))
    with pytest.raises(ValueError, match="close"):
        make_daily_labels(bars)


def test_rejects_ambiguous_case_colliding_columns():
    bars = pd.DataFrame({"close": [1., 2.], "Close": [1., 2.]}, index=pd.date_range("2026-01-01", periods=2))
    with pytest.raises(ValueError, match="ambiguous"):
        make_daily_labels(bars)


def test_appending_future_bar_preserves_existing_labels():
    idx = pd.date_range("2026-01-01", periods=4)
    bars = pd.DataFrame({"close": [10., 11., 9., 12.]}, index=idx)
    previous = make_daily_labels(bars.iloc[:3])
    assert_frame_equal(previous, make_daily_labels(bars).loc[previous.index])
