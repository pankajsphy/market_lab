import pytest

from market_lab import horizons


def test_intraday_and_swing_differ_in_the_ways_that_matter():
    intraday = horizons.resolve("intraday", "US")
    swing = horizons.resolve("swing", "US")

    assert intraday.ktype == "15min" and swing.ktype == "daily"
    assert intraday.flat_at_session_close
    assert not swing.flat_at_session_close
    assert intraday.max_hold_bars < swing.lookback_days  # sanity: bars vs days aren't confused


def test_us_intraday_keeps_its_full_lookback():
    """US goes through OpenD, which serves months of intraday history."""
    resolved = horizons.resolve("intraday", "US")

    assert resolved.lookback_days == horizons.HORIZONS["intraday"].lookback_days
    assert resolved.note == ""


def test_au_intraday_degrades_to_what_yfinance_serves():
    resolved = horizons.resolve("intraday", "AU")

    assert resolved.lookback_days == 55
    assert resolved.lookback_days < horizons.HORIZONS["intraday"].lookback_days
    assert "smaller sample" in resolved.note


def test_au_swing_is_unaffected():
    """Only intraday yfinance windows are capped -- daily history is not."""
    resolved = horizons.resolve("swing", "AU")

    assert resolved.lookback_days == horizons.HORIZONS["swing"].lookback_days
    assert resolved.note == ""


def test_resolve_rejects_an_unknown_horizon():
    with pytest.raises(KeyError, match="Unknown horizon"):
        horizons.resolve("overnight", "US")
