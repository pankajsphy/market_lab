"""The CONTEXT digest Ask Claude is fed.

These test the *formatting*, not the detectors -- the digest is the only
thing Claude sees, so a block that drops the evidence behind a claim is a
correctness bug even when every detector underneath it is right.
"""

import pytest
import pandas as pd

from market_lab.core.structure import SwingPoint
from market_lab.dashboard_api.claude_routes import _wave_lines
from tests.core.test_waves import _TRUNCATED, _ONE_LEG, _bars_and_swings


def _flat(n=60):
    idx = pd.date_range("2026-01-05", periods=n, freq="D")
    closes = [100.0] * n
    return pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": [1] * n},
        index=idx,
    )


def test_a_truncation_carries_its_shortfall_and_its_sub_count():
    """Lesson 12's confirmation is internal completeness, and the shortfall
    is what separates a clear failure from a near-tie. A digest that said
    only "truncated" would invite exactly the overconfident read the lesson
    warns about.
    """
    df, swings = _bars_and_swings(_TRUNCATED)

    text = "\n".join(_wave_lines(df, swings))

    assert "truncated" in text
    assert "fell short" in text and "%" in text
    assert "sub-waves" in text
    assert "truncation evidence:" in text


def test_an_ordinary_count_carries_no_truncation_lines():
    df, swings = _bars_and_swings(_TRUNCATED, w5_shape=_ONE_LEG)
    # Same prices, but wave 5 doesn't subdivide -- so no count survives and
    # the block must say so rather than going quiet.
    lines = _wave_lines(df, swings)

    assert lines == ["Elliott count: no valid five-wave count over these swings"]


def test_no_count_is_stated_not_omitted():
    """An absent block would leave Claude unable to tell "no valid count"
    from "waves weren't looked at" -- and it will happily fill that gap.
    """
    lines = _wave_lines(_flat(), [])

    assert len(lines) == 1
    assert "no valid five-wave count" in lines[0]


def test_the_label_names_the_frame():
    df, swings = _bars_and_swings(_TRUNCATED)

    assert _wave_lines(df, swings, label=" (4h)")[0].startswith("Elliott count (4h):")


def test_every_pivot_appears_with_its_price():
    df, swings = _bars_and_swings(_TRUNCATED)

    pivots = _wave_lines(df, swings)[1]

    for label in ("0", "1", "2", "3", "4", "5"):
        assert f"{label} " in pivots
    assert "300.0000" in pivots  # wave 3's extreme, the one wave 5 missed


# ---------------------------------------------------------------------------
# The structural read (BigBeluga's BSX write-up)
# ---------------------------------------------------------------------------

from tests.core.test_break_retest import _BREAKOUT, _DOWNTREND, _frame, _leg  # noqa: E402

from market_lab.dashboard_api.claude_routes import _narrative_lines  # noqa: E402


def _held_frame():
    return _frame(_DOWNTREND + _BREAKOUT + _leg(92, 67, 5) + _leg(67, 104, 9))


def _failed_frame():
    return _frame(_DOWNTREND + _BREAKOUT + _leg(92, 55, 9) + _leg(55, 58, 4))


def test_no_setup_is_stated_not_omitted():
    """An absent block leaves Claude unable to tell "no chain found" from
    "structure wasn't looked at", and it will fill that gap.
    """
    lines = _narrative_lines(_frame([(100.0, 100.5, 99.5, 100.0)] * 80))

    assert len(lines) == 1
    assert "no recent break-and-retest" in lines[0]


def test_a_held_retest_and_a_failed_one_read_differently():
    """The distinction the prompt leans on. Both have a valid break behind
    them; only one is a setup.
    """
    held = "\n".join(_narrative_lines(_held_frame()))
    failed = "\n".join(_narrative_lines(_failed_frame()))

    assert "HELD" in held and "FAILED" not in held
    assert "FAILED" in failed


def test_the_invalidation_level_is_always_quoted():
    text = "\n".join(_narrative_lines(_held_frame()))

    assert "invalidation:" in text
    assert "ends the premise" in text


def test_the_shift_is_reported_as_a_choch_and_never_upgraded():
    """The reason changed but the rule did not.

    This used to hold because no MSS detector existed.
    `core.market_structure_shift` now does -- and it measured *weaker* for
    follow-through than a plain ChoCH (71.3% against 63.1%, Wilson 0.638
    against 0.545 over 287 breaks). So the word still stays out of this
    line, now because promoting it would imply a strength the measurement
    denies rather than a detector that is missing.
    """
    text = "\n".join(_narrative_lines(_held_frame()))

    assert "ChoCH" in text
    # Never presented as the stronger event.
    assert "upgrade" not in text.lower()
    if "MSS" in text:
        assert "weaker" in text or "not an upgrade" in text.lower()


def test_the_label_names_the_frame():
    assert _narrative_lines(_held_frame(), label=" (daily)")[0].startswith(
        "Structural read (daily):"
    )


def test_news_timing_is_placed_against_the_break():
    """Handed two separate lists a narrator has to guess the relationship;
    the offset is the whole observation.
    """
    import datetime as dt

    df = _held_frame()
    after = df.index[-1].date() + dt.timedelta(days=5)

    text = "\n".join(_narrative_lines(df, news_dates=[after]))

    assert "news vs structure" in text
    assert "the break came first" in text


# ---------------------------------------------------------------------------
# _divergence_lines -- how divergence is stated to the model
# ---------------------------------------------------------------------------

import numpy as np  # noqa: E402

from market_lab.dashboard_api.claude_routes import _divergence_lines  # noqa: E402


def _diverging_frame() -> pd.DataFrame:
    """A higher high reached on visibly weaker momentum -- regular bearish.

    Built from real bars rather than a hand-written oscillator because this
    block computes all six itself; a synthetic series would test nothing about
    what the digest actually says.
    """
    close = np.concatenate([
        np.linspace(100, 140, 40),
        np.linspace(140, 125, 20),
        np.linspace(125, 143, 40),  # higher high, shallower slope
        np.linspace(143, 138, 20),
    ])
    idx = pd.date_range("2026-01-01", periods=len(close), freq="D")
    return pd.DataFrame(
        {"open": close, "high": close + 1, "low": close - 1, "close": close, "volume": 1e6},
        index=idx,
    )


def test_a_divergence_is_reported_with_its_kind_reading_and_agreement():
    lines = _divergence_lines(_diverging_frame())

    body = "\n".join(lines[1:])
    assert "regular bearish -> reversal" in body
    assert "/6 agree" in body


def test_the_confirmation_lag_is_always_stated():
    """A divergence without its lag reads as live when it is days old, and
    `find_swings` centres its window so it never is.
    """
    lines = _divergence_lines(_diverging_frame())

    assert "knowable" in lines[1] and "bars ago" in lines[1]


def test_agreement_is_framed_as_rarity_and_never_as_edge():
    """The design assumed confluence carried the signal; the measurement said
    48.8% at one oscillator against 50.6% at five. The header has to carry
    that, or a narrator will sell four-of-six as confidence.
    """
    header = _divergence_lines(_diverging_frame())[0].lower()

    assert "not whether it works" in header
    assert "48.8%" in header and "50.6%" in header


def test_no_divergence_is_stated_rather_than_omitted():
    """Silence would read as "not checked". This block always answers."""
    flat = pd.DataFrame(
        {"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0, "volume": 1e6},
        index=pd.date_range("2026-01-01", periods=60, freq="D"),
    )

    lines = _divergence_lines(flat)

    assert len(lines) == 1
    assert "none across RSI/MACD/CVD/OBV/Stochastic/MFI" in lines[0]


def test_stale_divergences_are_dropped_by_the_recency_window():
    """A divergence from 80 bars ago is history, not a read on now."""
    assert "none across" in _divergence_lines(_diverging_frame(), recent_bars=5)[0]


def test_the_label_names_the_frame_for_divergence():
    lines = _divergence_lines(_diverging_frame(), label=" (4h)")

    assert lines[0].startswith("divergence (4h)")


# ---------------------------------------------------------------------------
# _shorts -- ASIC short interest, and the two things it must never omit
# ---------------------------------------------------------------------------

from datetime import date as _date  # noqa: E402

from market_lab.data import asic_shorts as _asic  # noqa: E402
from market_lab.dashboard_api.claude_routes import _shorts, _shorts_block  # noqa: E402


def _trend(percent=12.51, rank=4, lag=4, **kw):
    position = _asic.ShortPosition(
        code="ZIP", name="ZIP CO LTD.. ORDINARY", report_date=_date(2026, 9, 2),
        short_shares=155_912_833.0, shares_on_issue=1_245_921_802.0,
        percent=percent, report_lag_days=lag, rank=rank, reported_products=771,
    )
    base = dict(change_1w=1.73, change_1m=4.93, change_3m=1.77,
                percentile=99.0, observations=276)
    return _asic.ShortTrend(position=position, **{**base, **kw})


def test_the_report_date_and_its_staleness_are_always_stated(monkeypatch):
    """ASIC publishes four business days in arrears. A reading presented
    without that reads as today's positioning, which it never is.
    """
    monkeypatch.setattr(_asic, "short_trend", lambda *a, **k: _trend())

    body = "\n".join(_shorts("ZIP.AX"))

    assert "2026-09-02" in body
    assert "4 business days stale" in body


def test_the_level_is_ranked_against_the_market(monkeypatch):
    """3% is unremarkable in isolation and top-decile on the ASX, so the bare
    percent cannot be read on its own.
    """
    monkeypatch.setattr(_asic, "short_trend", lambda *a, **k: _trend())

    assert "ranked 4 of 771" in "\n".join(_shorts("ZIP.AX"))


def test_direction_is_reported_separately_from_level(monkeypatch):
    """High-and-falling is covering, high-and-rising is conviction. Merging
    them into one number loses the whole distinction.
    """
    monkeypatch.setattr(_asic, "short_trend", lambda *a, **k: _trend())

    body = "\n".join(_shorts("ZIP.AX"))

    assert "1w +1.73pp" in body and "1m +4.93pp" in body
    assert "rising = shorts adding" in body


def test_a_missing_change_is_omitted_rather_than_shown_as_zero(monkeypatch):
    """Zero would read as "unchanged", a claim a short history cannot make."""
    monkeypatch.setattr(
        _asic, "short_trend",
        lambda *a, **k: _trend(change_1w=None, change_1m=None, change_3m=None),
    )

    assert "pp" not in "\n".join(_shorts("ZIP.AX"))


def test_a_percentile_over_too_few_readings_is_withheld(monkeypatch):
    """A percentile over eight observations is not a percentile."""
    monkeypatch.setattr(_asic, "short_trend", lambda *a, **k: _trend(observations=8))

    assert "percentile" not in "\n".join(_shorts("ZIP.AX"))


def test_a_us_ticker_no_longer_falls_through_to_nothing(monkeypatch):
    """This used to assert silence, because ASIC is ASX-only. US names now
    have their own feed, so the block fills in -- and the *separator* still
    travels with it rather than being left dangling.
    """
    monkeypatch.setattr(
        "market_lab.data.moomoo_positioning.us_short_trend",
        lambda ctx, code, **kw: {
            "percent": 0.96, "short_shares": 139.7e6, "days_to_cover": 3.5,
            "report_date": "2026-08-31", "observations": 40,
        },
    )
    monkeypatch.setattr("market_lab.dashboard_api.moomoo_routes._quote", lambda: object())

    assert _shorts("AAPL")
    assert _shorts_block("AAPL")[-1] == ""


def test_an_asx_block_carries_its_own_separator(monkeypatch):
    monkeypatch.setattr(_asic, "short_trend", lambda *a, **k: _trend())

    assert _shorts_block("ZIP.AX")[-1] == ""


def test_nothing_reported_is_not_reported_as_zero(monkeypatch):
    """Only products with a position appear in the file. Absence means the
    position was not reported, which is a different claim from no shorts.
    """
    monkeypatch.setattr(_asic, "short_trend", lambda *a, **k: None)

    assert "not the same as zero shorted" in "\n".join(_shorts("KCN.AX"))


def test_a_feed_failure_reads_as_unknown_not_absent(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("asic down")

    monkeypatch.setattr(_asic, "short_trend", _boom)

    assert "unknown, not absent" in "\n".join(_shorts("ZIP.AX"))


# ---------------------------------------------------------------------------
# _key_level_lines -- lessons 15 and 16 as stated to the model
# ---------------------------------------------------------------------------

from market_lab.dashboard_api.claude_routes import _key_level_lines  # noqa: E402


def _profile_frame(n: int = 260) -> pd.DataFrame:
    """Bars that trade heavily at two levels and barely between them, so the
    node ladder has something real to find.
    """
    rng = np.random.default_rng(7)
    prices, volumes = [], []
    for i in range(n):
        # Alternating long stays at 100 and 120, crossing the gap quickly.
        shelf = 100.0 if (i // 40) % 2 == 0 else 120.0
        crossing = 8 <= (i % 40) < 12
        prices.append(shelf + (10.0 if crossing else 0.0) + rng.normal(0, 0.8))
        volumes.append(2e5 if crossing else 2e6)
    close = np.array(prices)
    idx = pd.date_range("2025-01-01", periods=n, freq="D")
    return pd.DataFrame(
        {"open": close, "high": close + 1.0, "low": close - 1.0, "close": close, "volume": volumes},
        index=idx,
    )


def test_the_node_ladder_names_both_kinds():
    lines = "\n".join(_key_level_lines(_profile_frame()))

    assert "volume nodes" in lines
    assert "HVN" in lines


def test_agreement_is_framed_as_families_and_three_as_the_floor():
    """Two families cover 44% of a chart's price range. Reporting a count
    without that lets a narrator sell the ordinary state of a chart as
    confluence -- the correction divergence needed after the fact.
    """
    lines = "\n".join(_key_level_lines(_profile_frame()))

    if "key level stacks" in lines:
        assert "FAMILIES, not" in lines
        assert "44%" in lines and "19%" in lines


def test_stacks_are_called_decision_points_not_triggers():
    lines = "\n".join(_key_level_lines(_profile_frame()))

    if "key level stacks" in lines and "none" not in lines.split("lesson 16")[1][:40]:
        assert "not triggers" in lines


def test_an_even_profile_is_stated_rather_than_omitted():
    """Silence would read as "not checked"."""
    flat = pd.DataFrame(
        {"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0, "volume": 1e6},
        index=pd.date_range("2026-01-01", periods=80, freq="D"),
    )

    lines = "\n".join(_key_level_lines(flat))

    assert "volume nodes" in lines


def test_the_label_names_the_frame_for_key_levels():
    lines = _key_level_lines(_profile_frame(), label=" (4h)")

    assert lines[0].startswith("volume nodes (4h)")


def test_an_empty_frame_yields_nothing():
    assert _key_level_lines(pd.DataFrame()) == []


# ---------------------------------------------------------------------------
# _opening_range_lines -- lesson 17, and its split result
# ---------------------------------------------------------------------------

from market_lab.dashboard_api.claude_routes import _opening_range_lines  # noqa: E402


def _intraday_session(days: int = 3) -> pd.DataFrame:
    rows, index = [], []
    for d in range(days):
        day = pd.Timestamp("2026-01-05") + pd.Timedelta(days=d)
        stamps = pd.date_range(day + pd.Timedelta(hours=9, minutes=45), periods=26, freq="15min")
        for i, stamp in enumerate(stamps):
            price = 100.0 + (2.5 if i >= 2 else 0.0)
            rows.append((price, price + 0.5, price - 0.5, price))
            index.append(stamp)
    o, h, low, c = zip(*rows)
    return pd.DataFrame(
        {"open": o, "high": h, "low": low, "close": c, "volume": 1e6},
        index=pd.DatetimeIndex(index),
    )


def test_the_opening_range_block_reports_the_range_and_the_break():
    lines = "\n".join(_opening_range_lines(_intraday_session()))

    assert "opening range" in lines
    assert "broke" in lines


def test_the_momentum_grading_is_stated_as_refuted():
    """The naive version of this claim is persuasive and wrong: drifting
    breaks look worse only because "failed" means returning inside the range,
    which a bar that closed just past the edge does more easily. The header
    has to say so, or the model is handed an edge that does not exist.
    """
    header = _opening_range_lines(_intraday_session())[0]

    assert "MEASURED AS WORTHLESS" in header
    assert "nearer it" in header or "nearer the range" in header
    assert "not treat a decisive break as an edge" in header


def test_the_stop_is_quoted_beyond_the_range():
    """"Placing stops inside the range instead of beyond it" is one of the
    four mistakes the lesson names.
    """
    lines = "\n".join(_opening_range_lines(_intraday_session()))

    assert "stop beyond" in lines


def test_a_daily_frame_gets_no_opening_range_block():
    """It is an intraday object. Announcing its absence on every daily chart
    would be noise on most questions this digest serves.
    """
    daily = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1e6},
        index=pd.date_range("2026-01-01", periods=60, freq="D"),
    )

    assert _opening_range_lines(daily) == []


# ---------------------------------------------------------------------------
# _nwo_lines -- the ported oscillator, and what must travel with it
# ---------------------------------------------------------------------------

from market_lab.dashboard_api.claude_routes import _nwo_lines  # noqa: E402


def _nwo_frame(n: int = 400) -> pd.DataFrame:
    rng = np.random.default_rng(5)
    rows, price = [], 100.0
    for _ in range(n):
        price += 0.12 + rng.normal(0, 0.5)
        rows.append((price - 0.1, price + 0.7, price - 0.7, price))
    o, h, low, c = zip(*rows)
    return pd.DataFrame(
        {"open": o, "high": h, "low": low, "close": c, "volume": 1e6},
        index=pd.date_range("2025-01-01", periods=n, freq="D"),
    )


def test_the_block_states_the_null_result():
    """Every configuration measured 44.5-50.0% with expectancy at or below
    zero. A block reporting the reading without that invites the model to
    treat a dot as a signal.
    """
    body = "\n".join(_nwo_lines(_nwo_frame()))

    assert "MEASURED AS NO EDGE" in body
    assert "coin flip" in body
    assert "not present a dot as an edge" in body


def test_the_block_says_it_is_mostly_a_trend_oscillator():
    """0.635 / 0.259 / 0.106 at the shipped weights -- the reversal character
    is only the 30/70 gate, and the name says otherwise.
    """
    body = "\n".join(_nwo_lines(_nwo_frame()))

    assert "mostly a TREND oscillator" in body
    assert "63%" in body


def test_the_reading_is_placed_on_the_zone_scale():
    lines = _nwo_lines(_nwo_frame())

    assert any(
        z in lines[0]
        for z in ("overbought", "oversold", "mid-range")
    )


def test_an_empty_or_short_frame_is_handled():
    assert _nwo_lines(pd.DataFrame()) == []
    short = _nwo_frame(30)
    assert _nwo_lines(short) == [] or "not computable" in _nwo_lines(short)[0]


# ---------------------------------------------------------------------------
# Chain parity
# ---------------------------------------------------------------------------
def test_every_measured_block_is_reachable_from_both_chains():
    """`_measured` feeds Ask Claude on the chart page and `_research` feeds
    the Analysis page. Nothing links them, so a new block routinely lands in
    one and not the other -- it has happened at least twice.

    The allowlist below is the pre-existing gap, recorded rather than fixed
    here: `_narrative_lines` and `_stop_hunt_lines` are research-only today.
    Anything *new* must appear in both.

    **Checked in both directions, after the one-way version missed one.**
    This used to assert only that a research block also fed Ask Claude.
    `_liquidity_pool_lines` then landed in `_measured` alone, passed, and
    reached the Analysis page nowhere -- so briefs reported "the CONTEXT lists
    no unswept liquidity pool" while the detector ran fine on the other path.
    A block absent from either side is now a failure.
    """
    import inspect

    from market_lab.dashboard_api import claude_routes as cr

    # Known research-only, and deliberately so for the first two.
    ALLOWED_RESEARCH_ONLY = {"_narrative_lines", "_stop_hunt_lines"}

    helpers = {
        name for name, obj in vars(cr).items()
        if name.endswith("_lines") and inspect.isfunction(obj)
    }
    assert helpers, "expected to find the _*_lines helpers"

    measured = inspect.getsource(cr._measured)
    # `_research` delegates to per-symbol wrappers, so a helper's name appears
    # in its wrapper rather than in `_research` itself -- hence scanning every
    # function except `_measured` for the research side.
    research = "\n".join(
        inspect.getsource(obj) for name, obj in vars(cr).items()
        if inspect.isfunction(obj) and name != "_measured"
    )

    missing_from_measured = {
        h for h in helpers
        if h not in measured and h in research and h not in ALLOWED_RESEARCH_ONLY
    }
    measured_only = {
        name for name in helpers
        if f"{name}(" in measured and f"{name}(" not in research
    }
    assert not measured_only, (
        "these blocks feed Ask Claude but not the Analysis page: "
        f"{sorted(measured_only)}"
    )

    assert not missing_from_measured, (
        f"these blocks feed the Analysis page but not Ask Claude: {sorted(missing_from_measured)}"
    )


def test_the_shorts_block_stays_silent_where_neither_feed_reaches():
    """A block announcing its own absence on every uncovered name is noise --
    but this must be silence-by-coverage, distinguishable from a failure,
    which still returns a line."""
    from market_lab.dashboard_api.claude_routes import _shorts

    assert _shorts("SH.600000") == []


def test_a_us_shorts_block_separates_the_level_from_the_days_flow(monkeypatch):
    """The two numbers differ by an order of magnitude and are routinely
    conflated. The block must carry both and say they are not comparable."""
    from market_lab.dashboard_api import claude_routes as cr

    monkeypatch.setattr(cr, "_us_shorts", cr._us_shorts)  # keep the real one
    monkeypatch.setattr(
        "market_lab.data.moomoo_positioning.us_short_trend",
        lambda ctx, code, **kw: {
            "percent": 0.96, "short_shares": 139.7e6, "days_to_cover": 3.5,
            "report_date": "2026-08-31", "observations": 40, "percentile": 50.0,
            "change_1w": 0.1, "change_1m": None, "change_3m": None,
            "daily_short_percent": 10.7, "daily_short_date": "2026-09-22",
        },
    )
    monkeypatch.setattr("market_lab.dashboard_api.moomoo_routes._quote", lambda: object())

    body = "\n".join(cr._shorts("AAPL"))

    assert "0.96% of float" in body
    assert "10.7% of volume printed short" in body
    assert "not of the float" in body
    assert "days to cover" in body


# ---------------------------------------------------------------------------
# Gateway research blocks: options, capital flow, company reference
# ---------------------------------------------------------------------------
GATEWAY_BLOCKS = ["_options", "_flow", "_reference"]


@pytest.mark.parametrize("name", GATEWAY_BLOCKS)
def test_a_gateway_block_is_silent_where_the_dataset_does_not_reach(name):
    """Silence-by-coverage. A block announcing its own absence on every
    uncovered name is noise on most questions this page gets."""
    from market_lab.dashboard_api import claude_routes as cr

    assert getattr(cr, name)("ZIP.AX") == []


@pytest.mark.parametrize("name,patch_target", [
    ("_options", "market_lab.data.moomoo_options.underlying_overview"),
    ("_flow", "market_lab.data.moomoo_positioning.capital_distribution"),
    ("_reference", "market_lab.data.moomoo_reference.company_profile"),
])
def test_a_gateway_failure_is_reported_rather_than_read_as_absence(
    name, patch_target, monkeypatch
):
    """The other half of the rule. "The gateway did not answer" and "this
    market has no such feed" must not look the same in a prompt -- one is
    unknown, the other is known-empty, and a model cannot tell them apart if
    both are silence.
    """
    from market_lab.dashboard_api import claude_routes as cr

    def boom(*a, **k):
        raise RuntimeError("gateway down")

    monkeypatch.setattr(patch_target, boom)
    monkeypatch.setattr("market_lab.dashboard_api.moomoo_routes._quote", lambda: object())

    lines = getattr(cr, name)("AAPL")

    assert lines, "a failure must say something"
    assert "did not respond" in lines[0]
    assert "unknown, not absent" in lines[0]


def test_the_options_block_keeps_iv_rank_and_percentile_apart(monkeypatch):
    """They are different questions and are constantly swapped: rank is
    position in the 52-week range, percentile is the share of days lower.
    NFLX read 64 and 84 on the same day.
    """
    from market_lab.dashboard_api import claude_routes as cr

    monkeypatch.setattr(
        "market_lab.data.moomoo_options.underlying_overview",
        lambda ctx, code: {
            "iv": 45.6, "iv_rank": 64.3, "iv_percentile": 84.1,
            "hv_30d": 38.4, "iv_minus_hv30": 7.2,
            "put_call_volume_ratio": 0.65, "put_call_oi_ratio": 0.91,
        },
    )
    monkeypatch.setattr("market_lab.dashboard_api.moomoo_routes._quote", lambda: object())

    body = "\n".join(cr._options("NFLX"))

    assert "IV rank 64" in body and "IV percentile 84" in body
    assert "a different question from rank" in body
    # And the IV-vs-realised spread is stated with a direction, not a bare number.
    assert "above what the stock has actually done" in body


def test_a_symbol_without_listed_options_says_so_rather_than_going_quiet(monkeypatch):
    """Distinct from the coverage case: the market is covered, this name
    simply has no options. Saying nothing would read as "not checked"."""
    from market_lab.dashboard_api import claude_routes as cr

    monkeypatch.setattr(
        "market_lab.data.moomoo_options.underlying_overview", lambda ctx, code: {}
    )
    monkeypatch.setattr("market_lab.dashboard_api.moomoo_routes._quote", lambda: object())

    assert cr._options("BTTC") == ["options: BTTC has no listed options"]


def test_the_flow_block_reports_the_buckets_not_just_the_total(monkeypatch):
    """Net inflow with the big buckets negative is retail buying what
    institutions are selling, and a headline number cannot show that."""
    import pandas as pd

    from market_lab.dashboard_api import claude_routes as cr

    monkeypatch.setattr(
        "market_lab.data.moomoo_positioning.capital_distribution",
        lambda ctx, code: pd.DataFrame([{
            "capital_in_super": 3e6, "capital_out_super": 0.6e6,
            "capital_in_big": 1e6, "capital_out_big": 12.1e6,
            "capital_in_mid": 9e6, "capital_out_mid": 1e6,
            "capital_in_small": 1e6, "capital_out_small": 7.6e6,
        }]),
    )
    monkeypatch.setattr("market_lab.dashboard_api.moomoo_routes._quote", lambda: object())

    body = "\n".join(cr._flow("NFLX"))

    assert "super +2.4M" in body and "big -11.1M" in body
    assert "disagreeing with each other is the signal" in body


# ---------------------------------------------------------------------------
# Research gather caching
# ---------------------------------------------------------------------------
def test_the_measured_gather_is_paid_for_once_per_ticker(monkeypatch):
    """~17s on a US name, and it does not change while someone asks three
    questions about it."""
    from market_lab.dashboard_api import claude_routes as cr

    calls = []
    monkeypatch.setattr(cr, "_gather_research", lambda s: calls.append(s) or ["measured"])
    monkeypatch.setattr(cr, "_prior_research", lambda s: [])
    cr._research_cache.clear()

    cr._research("NFLX")
    cr._research("NFLX")

    assert calls == ["NFLX"], "the second question must not re-gather"


def test_a_note_saved_between_questions_is_visible_immediately(monkeypatch):
    """Prior research sits deliberately outside the cache. A follow-up that
    could not see the answer just given would break exactly the continuity
    the research cache exists for.
    """
    from market_lab.dashboard_api import claude_routes as cr

    notes = []
    monkeypatch.setattr(cr, "_gather_research", lambda s: ["measured"])
    monkeypatch.setattr(cr, "_prior_research", lambda s: list(notes))
    cr._research_cache.clear()

    first = cr._research("NFLX")
    notes.append("an answer given a moment ago")
    second = cr._research("NFLX")

    assert "an answer given a moment ago" not in first
    assert "an answer given a moment ago" in second


def test_different_tickers_do_not_share_a_cached_gather(monkeypatch):
    from market_lab.dashboard_api import claude_routes as cr

    monkeypatch.setattr(cr, "_gather_research", lambda s: [f"measured {s}"])
    monkeypatch.setattr(cr, "_prior_research", lambda s: [])
    cr._research_cache.clear()

    assert "measured NFLX" in cr._research("NFLX")
    assert "measured AAPL" in cr._research("AAPL")


def test_the_cache_is_bounded(monkeypatch):
    """Unbounded, it would hold a frame-derived context per ticker ever asked
    about for the life of the process."""
    from market_lab.dashboard_api import claude_routes as cr

    monkeypatch.setattr(cr, "_gather_research", lambda s: [s])
    monkeypatch.setattr(cr, "_prior_research", lambda s: [])
    cr._research_cache.clear()

    for i in range(50):
        cr._research(f"T{i}")

    assert len(cr._research_cache) <= 33


# ------------------------------------------------- naming the channel figure
from market_lab.dashboard_api.claude_routes import _channel_lines  # noqa: E402


def _converging_frame():
    """Highs falling and lows rising: converging without travelling, which is
    a symmetrical triangle rather than any kind of channel."""
    highs, lows = [], []
    for i in range(60):
        highs.append(120 - i * 0.5)
        lows.append(80 + i * 0.5)
    idx = pd.date_range("2026-01-01", periods=60, freq="B")
    mid = [(h + l) / 2 for h, l in zip(highs, lows)]
    return pd.DataFrame(
        {"open": mid, "high": highs, "low": lows, "close": mid, "volume": [1000] * 60},
        index=idx,
    )


def test_a_converging_pattern_is_named_a_triangle_not_a_channel():
    """The CONTEXT emitted the bare adjective "symmetrical" under a heading
    reading "channel/wedge", and a brief duly called it a symmetrical
    *channel*. It converges without travelling, so it is a triangle --
    `core/channels.py` says exactly that in its own comment."""
    lines = _channel_lines(_converging_frame())

    text = " ".join(lines)
    if "symmetrical" in text:
        assert "symmetrical triangle" in text
        assert "symmetrical channel" not in text
