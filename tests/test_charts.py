from tests.synth import make_bars
from market_lab.scanning import charts
from market_lab.strategies.vp_playbook.setups.base import TradeLevel


def test_plot_candle_chart_writes_a_nonempty_png(tmp_path):
    df = make_bars([
        (100.0, 100.5, 99.5, 100.2, 1000),
        (100.2, 100.8, 99.9, 100.6, 1200),
        (100.6, 101.2, 100.3, 101.0, 900),
        (101.0, 101.5, 100.7, 101.3, 1100),
    ])
    levels = [
        TradeLevel(timestamp=df.index[1], price=100.3, direction="long", setup_kind="volume_accumulation"),
        TradeLevel(timestamp=df.index[2], price=101.0, direction="short", setup_kind="rejection", confluences=["sr_flip"]),
    ]
    output_path = tmp_path / "chart.png"

    charts.plot_candle_chart(df, levels, str(output_path), title="TEST")

    assert output_path.exists()
    assert output_path.stat().st_size > 0
