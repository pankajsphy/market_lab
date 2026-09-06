import pandas as pd
import pytest

from market_lab.probabilities.matrix import export_csv, rank_setups, to_markdown, to_matrix


def _rows(*specs):
    """specs: (ticker, setup, horizon, variant, win_rate_lb, entered, wins, losses)"""
    return pd.DataFrame([
        {
            "ticker": t, "setup": s, "horizon": h, "variant": v,
            "win_rate_lb": lb, "win_rate": (w / (w + l)) if (w + l) else None,
            "entered": n, "wins": w, "losses": l, "levels": n, "total_r": 0.5 * n, "avg_r": 0.5,
        }
        for t, s, h, v, lb, n, w, l in specs
    ])


@pytest.fixture
def rows():
    return _rows(
        ("AAPL", "unicorn", "swing", "raw", 0.40, 10, 7, 3),
        ("AAPL", "rejection", "swing", "raw", 0.23, 13, 6, 7),
        ("MSFT", "unicorn", "swing", "raw", 0.52, 25, 17, 8),
        ("AAPL", "unicorn", "intraday", "raw", 0.54, 82, 55, 27),
        ("AAPL", "unicorn", "swing", "pd_zone", 0.61, 4, 3, 1),
    )


def test_matrix_is_tickers_by_setups_for_one_horizon(rows):
    matrix = to_matrix(rows, horizon="swing")

    assert list(matrix.index) == ["AAPL", "MSFT"]
    assert set(matrix.columns) == {"unicorn", "rejection"}
    assert matrix.at["AAPL", "unicorn"] == pytest.approx(0.40)
    assert pd.isna(matrix.at["MSFT", "rejection"])  # never measured


def test_horizons_are_separate_matrices_never_blended(rows):
    swing = to_matrix(rows, horizon="swing")
    intraday = to_matrix(rows, horizon="intraday")

    assert swing.at["AAPL", "unicorn"] == pytest.approx(0.40)
    assert intraday.at["AAPL", "unicorn"] == pytest.approx(0.54)


def test_variant_selects_the_filtered_run(rows):
    assert to_matrix(rows, horizon="swing", variant="pd_zone").at["AAPL", "unicorn"] == pytest.approx(0.61)


def test_an_empty_frame_gives_an_empty_matrix():
    assert to_matrix(pd.DataFrame()).empty
    assert to_markdown(pd.DataFrame()) == "_no measurements_"


def test_markdown_cells_carry_the_sample_size(rows):
    table = to_markdown(rows, horizon="swing")

    assert "40% (10)" in table
    assert "52% (25)" in table
    assert "| AAPL |" in table


def test_markdown_marks_a_thin_sample(rows):
    table = to_markdown(rows, horizon="swing", variant="pd_zone", min_sample=10)

    assert "61% (4)?" in table


def test_export_csv_writes_the_matrix(tmp_path, rows):
    path = export_csv(rows, tmp_path / "nested" / "swing.csv", horizon="swing")

    written = pd.read_csv(path, index_col=0)
    assert list(written.index) == ["AAPL", "MSFT"]


def test_rank_setups_pools_across_tickers(rows):
    ranked = rank_setups(rows, horizon="swing")

    assert list(ranked.index)[0] == "unicorn"      # 24/35 pooled beats 6/13
    assert ranked.at["unicorn", "tickers"] == 2
    assert ranked.at["unicorn", "entered"] == 35
    assert ranked.at["unicorn", "win_rate"] == pytest.approx(24 / 35)


def test_rank_setups_flags_thin_pooled_samples():
    ranked = rank_setups(_rows(("AAPL", "rare", "swing", "raw", 0.2, 3, 2, 1)), horizon="swing")

    assert bool(ranked.at["rare", "thin_sample"]) is True


def test_rank_setups_flags_a_setup_that_only_looks_big_when_pooled():
    """A setup firing twice per ticker across 50 tickers pools to ~100 trades
    and looks solid, while no single measurement means anything -- and the few
    levels that filled are the ones price happened to move toward. Observed for
    real: volume_weighted_order_block pooled to 94% from a median of 2.
    """
    rows = _rows(*[
        (f"T{i}", "rare_but_wide", "swing", "raw", 0.8, 2, 2, 0) for i in range(50)
    ])

    ranked = rank_setups(rows, horizon="swing")

    assert ranked.at["rare_but_wide", "entered"] == 100      # looks like plenty
    assert ranked.at["rare_but_wide", "median_per_ticker"] == 2
    assert bool(ranked.at["rare_but_wide", "thin_sample"]) is True


def test_a_setup_with_real_per_ticker_samples_is_not_flagged():
    rows = _rows(*[
        (f"T{i}", "common", "swing", "raw", 0.5, 40, 22, 18) for i in range(10)
    ])

    ranked = rank_setups(rows, horizon="swing")

    assert ranked.at["common", "median_per_ticker"] == 40
    assert bool(ranked.at["common", "thin_sample"]) is False
