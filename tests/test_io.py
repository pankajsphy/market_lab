from pathlib import Path

from market_lab.scanning.io import load_ohlcv_csv, resample_ohlcv

FIXTURE = Path(__file__).parent / "fixtures" / "sample_ohlcv.csv"


def test_load_normalizes_columns_and_dedups():
    df = load_ohlcv_csv(FIXTURE)

    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert df.index.is_monotonic_increasing
    # the fixture has a duplicated 03:00 row -> should collapse to one
    assert len(df) == 5
    assert df["close"].iloc[0] == 1.1005


def test_resample_to_coarser_bars():
    df = load_ohlcv_csv(FIXTURE)
    daily = resample_ohlcv(df, "1D")

    assert len(daily) == 1
    row = daily.iloc[0]
    assert row["open"] == df["open"].iloc[0]
    assert row["close"] == df["close"].iloc[-1]
    assert row["high"] == df["high"].max()
    assert row["low"] == df["low"].min()
    assert row["volume"] == df["volume"].sum()


def test_load_with_resample_shortcut_matches_separate_call():
    direct = load_ohlcv_csv(FIXTURE, resample="1D")
    separate = resample_ohlcv(load_ohlcv_csv(FIXTURE), "1D")
    assert direct.equals(separate)
