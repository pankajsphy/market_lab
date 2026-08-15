from tests.synth import make_bars
from market_lab.scanning import scanner


def test_scan_detects_a_volume_accumulation_level_and_reports_it():
    df = make_bars([
        (100.2, 100.5, 100.0, 100.3, 100),
        (100.3, 100.6, 100.1, 100.4, 100),
        (100.4, 100.7, 100.2, 100.5, 5000),
        (100.5, 100.8, 100.3, 100.6, 100),
        (100.6, 101.0, 100.4, 100.7, 100),  # rotation: 100.0-101.0
        (100.7, 102.6, 100.6, 102.5, 100),  # breakout
        (102.5, 102.7, 102.3, 102.6, 100),  # trailing bar, never revisits the level
    ])

    active = scanner.scan(
        df,
        setups=("volume_accumulation",),
        include_reversals=False,
        atr_window=3,
        setup_kwargs={"volume_accumulation": {"max_range_atr_mult": 2.0}},
    )

    assert len(active) == 1
    [entry] = active
    assert entry.level.setup_kind == "volume_accumulation"
    assert entry.status == "untouched"
    assert entry.bars_since_created == 1  # one bar (idx6) has passed since the level's timestamp (idx5)

    report = scanner.format_report(active, code="TEST")
    assert "TEST" in report
    assert "volume_accumulation" in report
    assert "untouched" in report


def test_scan_marks_a_level_touched_once_price_returns_to_it():
    df = make_bars([
        (100.2, 100.5, 100.0, 100.3, 100),
        (100.3, 100.6, 100.1, 100.4, 100),
        (100.4, 100.7, 100.2, 100.5, 5000),
        (100.5, 100.8, 100.3, 100.6, 100),
        (100.6, 101.0, 100.4, 100.7, 100),  # rotation: 100.0-101.0
        (100.7, 102.6, 100.6, 102.5, 100),  # breakout
        (102.5, 102.7, 100.3, 100.5, 100),  # dips back through the rotation's POC -> touched
    ])

    [entry] = scanner.scan(
        df,
        setups=("volume_accumulation",),
        include_reversals=False,
        atr_window=3,
        setup_kwargs={"volume_accumulation": {"max_range_atr_mult": 2.0}},
    )

    assert entry.status == "touched"


def test_scan_with_no_setups_returns_nothing():
    df = make_bars([
        (100.0, 100.2, 99.8, 100.1),
        (100.1, 100.3, 99.9, 100.2),
    ])

    assert scanner.scan(df, setups=()) == []
    assert scanner.format_report([]) == "Active levels:\n  (none)"
