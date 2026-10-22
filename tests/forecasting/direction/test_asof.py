import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from market_lab.forecasting.direction.asof import asof_gate


def test_asof_gate_includes_boundary_but_excludes_later_or_missing():
    frame = pd.DataFrame({
        "available_at": pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03", None]),
        "value": [1, 2, 3, 4],
    }, index=list("abcd"))
    result = asof_gate(frame, pd.Timestamp("2026-01-02"))
    assert_frame_equal(result, frame.loc[["a", "b"]])


def test_asof_gate_accepts_timezone_aware_origin_and_custom_column():
    timestamps = pd.to_datetime(["2026-01-02 10:00:00+00:00", "2026-01-02 11:00:00+00:00"])
    frame = pd.DataFrame({"published": timestamps, "value": [1, 2]})
    assert asof_gate(frame, "2026-01-02 10:00:00+00:00", available_at_col="published")["value"].tolist() == [1]


def test_asof_gate_rejects_missing_availability_column():
    with pytest.raises(ValueError, match="available_at"):
        asof_gate(pd.DataFrame({"value": [1]}), "2026-01-01")


def test_asof_gate_rejects_invalid_availability_instead_of_guessing():
    with pytest.raises(ValueError, match="available_at"):
        asof_gate(pd.DataFrame({"available_at": ["not-a-date"]}), "2026-01-01")
