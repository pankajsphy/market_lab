import pandas as pd

from market_lab.screener.filters import FundamentalFilters, apply_filters


def _row(**overrides):
    base = dict(
        ticker="TEST", market="NASDAQ", price=50.0, market_cap=1_000_000_000,
        float_shares=50_000_000, shares_outstanding=60_000_000, trailing_eps=2.0,
        forward_eps=2.2, sector="Technology", avg_dollar_volume_30d=5_000_000,
        fetched_at="2026-01-01T00:00:00+00:00", error=None,
    )
    base.update(overrides)
    return base


def test_apply_filters_keeps_a_row_that_passes_every_threshold():
    df = pd.DataFrame([_row()])
    out = apply_filters(df)
    assert len(out) == 1


def test_apply_filters_drops_small_market_cap():
    df = pd.DataFrame([_row(market_cap=50_000_000)])
    out = apply_filters(df, FundamentalFilters(min_market_cap=300_000_000))
    assert out.empty


def test_apply_filters_drops_low_float():
    df = pd.DataFrame([_row(float_shares=1_000_000)])
    out = apply_filters(df, FundamentalFilters(min_float_shares=10_000_000))
    assert out.empty


def test_apply_filters_drops_negative_eps_when_required():
    df = pd.DataFrame([_row(trailing_eps=-0.5)])
    out = apply_filters(df, FundamentalFilters(require_positive_eps=True))
    assert out.empty


def test_apply_filters_keeps_negative_eps_when_not_required():
    df = pd.DataFrame([_row(trailing_eps=-0.5)])
    out = apply_filters(df, FundamentalFilters(require_positive_eps=False))
    assert len(out) == 1


def test_apply_filters_drops_low_liquidity():
    df = pd.DataFrame([_row(avg_dollar_volume_30d=10_000)])
    out = apply_filters(df, FundamentalFilters(min_avg_dollar_volume=1_000_000))
    assert out.empty


def test_apply_filters_drops_penny_stock():
    df = pd.DataFrame([_row(price=0.50)])
    out = apply_filters(df, FundamentalFilters(min_price=2.0))
    assert out.empty


def test_apply_filters_drops_rows_with_fetch_error():
    df = pd.DataFrame([_row(error="HTTPError: 404")])
    out = apply_filters(df)
    assert out.empty


def test_apply_filters_drops_rows_missing_required_field():
    df = pd.DataFrame([_row(market_cap=None)])
    out = apply_filters(df)
    assert out.empty


def test_apply_filters_on_empty_dataframe_returns_empty():
    df = pd.DataFrame(columns=["ticker", "market_cap", "float_shares", "trailing_eps", "avg_dollar_volume_30d", "price", "error"])
    out = apply_filters(df)
    assert out.empty
