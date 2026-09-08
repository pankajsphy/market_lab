"""ASIC short-position feed.

No network anywhere here: every test builds the CSV bytes ASIC would return
and hands them to a fake session, so the suite pins the parsing and the
staleness arithmetic rather than the ASX's uptime.

The case that earns its keep is the 404. ASIC answers a missing report with a
~100KB HTML error page, which is a plausible-looking file by every measure
except its status code -- and handing that to `read_csv` yields a frame, not
an exception. That is the failure this module was written around.
"""

from datetime import date

import pandas as pd
import pytest

from market_lab.data import asic_shorts

HEADER = (
    "Product,Product Code,Reported Short Positions,Total Product in Issue,"
    "% of Total Product in Issue Reported as Short Positions\r\n"
)
ROWS = (
    "ZIP CO LTD.. ORDINARY,ZIP,155912833,1245921802,12.51385382\r\n"
    "PILBARA MIN LTD ORDINARY,PLS,340000000,3020000000,11.25\r\n"
    "COMMONWEALTH BANK ORDINARY,CBA,38000000,1670000000,2.28\r\n"
)


class FakeResponse:
    def __init__(self, status_code: int, content: bytes):
        self.status_code = status_code
        self.content = content


class FakeSession:
    """Serves prepared bodies by URL and counts what was asked for."""

    def __init__(self, bodies: dict[str, FakeResponse], default: FakeResponse | None = None):
        self.bodies = bodies
        self.default = default or FakeResponse(404, b"<!DOCTYPE html><html>Not found</html>")
        self.requested: list[str] = []

    def get(self, url, timeout=None):
        self.requested.append(url)
        for stamp, resp in self.bodies.items():
            if stamp in url:
                return resp
        return self.default


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(asic_shorts, "_CACHE", tmp_path)
    monkeypatch.setattr(asic_shorts, "_INDEX", tmp_path / "history.parquet")


def _report(rows: str = ROWS) -> FakeResponse:
    return FakeResponse(200, (HEADER + rows).encode())


# ------------------------------------------------------------------ symbols
def test_only_asx_symbols_are_covered():
    """A bare "ZIP" is also a US ticker, and guessing would attach Australian
    short interest to an American company.
    """
    assert asic_shorts.is_asx("ZIP.AX")
    assert not asic_shorts.is_asx("ZIP")
    assert not asic_shorts.is_asx("AAPL")


def test_the_suffix_is_stripped_for_lookup():
    assert asic_shorts.normalise_code("ZIP.AX") == "ZIP"
    assert asic_shorts.normalise_code("zip.ax") == "ZIP"


def test_a_us_symbol_never_reaches_the_network():
    session = FakeSession({})

    assert asic_shorts.short_position("AAPL", session=session) is None
    assert session.requested == []


# -------------------------------------------------------------- the 404 trap
def test_an_html_error_page_is_not_mistaken_for_a_report():
    """The body is large and parses; only the status code says it is an error."""
    html = b"<!DOCTYPE html>" + b"<div>padding</div>" * 5000
    session = FakeSession({}, default=FakeResponse(404, html))

    assert asic_shorts.fetch_report(date(2026, 9, 3), session=session) is None


def test_a_200_that_is_not_the_expected_csv_is_rejected():
    """A redirect to a landing page answers 200 with HTML. Trusting the status
    code alone would cache that as a report.
    """
    session = FakeSession({"20260902": FakeResponse(200, b"<html>maintenance</html>")})

    assert asic_shorts.fetch_report(date(2026, 9, 2), session=session) is None


def test_a_rejected_body_is_never_cached(tmp_path):
    session = FakeSession({"20260902": FakeResponse(200, b"<html>maintenance</html>")})
    asic_shorts.fetch_report(date(2026, 9, 2), session=session)

    assert list(tmp_path.glob("*.csv")) == []


# ------------------------------------------------------------------ parsing
def test_a_report_is_parsed_into_named_columns():
    session = FakeSession({"20260902": _report()})

    df = asic_shorts.fetch_report(date(2026, 9, 2), session=session)

    assert list(df.columns) == ["name", "code", "short_shares", "shares_on_issue",
                                "percent", "report_date"]
    assert len(df) == 3
    assert df.loc[df["code"] == "ZIP", "percent"].iloc[0] == pytest.approx(12.5138538)


def test_a_cached_report_is_not_requested_again():
    session = FakeSession({"20260902": _report()})
    asic_shorts.fetch_report(date(2026, 9, 2), session=session)
    asic_shorts.fetch_report(date(2026, 9, 2), session=session)

    assert len(session.requested) == 1


# ----------------------------------------------------------------- position
def test_the_position_carries_its_rank_and_its_staleness():
    """Neither is optional. 12.5% means nothing without the market it sits in,
    and no reading from this feed is current.
    """
    session = FakeSession({"20260902": _report()})

    p = asic_shorts.short_position("ZIP.AX", asof=date(2026, 9, 8), session=session)

    assert p.percent == pytest.approx(12.5138538)
    assert (p.rank, p.reported_products) == (1, 3)
    assert p.report_date == date(2026, 9, 2)
    assert p.report_lag_days == 4


def test_a_code_absent_from_the_report_is_none_not_zero():
    """Only products with a reported position appear. "Nothing reported" and
    "zero shorted" are different claims and must not be merged.
    """
    session = FakeSession({"20260902": _report()})

    assert asic_shorts.short_position("KCN.AX", asof=date(2026, 9, 8), session=session) is None


def test_the_search_starts_at_the_publication_lag():
    """The last four business days are guaranteed 404s; requesting them would
    be four wasted round trips on every call.
    """
    session = FakeSession({"20260902": _report()})

    asic_shorts.short_position("ZIP.AX", asof=date(2026, 9, 8), session=session)

    assert not any("20260908" in url or "20260907" in url for url in session.requested)


# ------------------------------------------------------------------ history
def test_history_reads_the_cache_and_never_fetches():
    """A page render must not be able to trigger hundreds of downloads."""
    session = FakeSession({"20260902": _report()})
    asic_shorts.fetch_report(date(2026, 9, 2), session=session)
    before = len(session.requested)

    series = asic_shorts.short_history("ZIP.AX", asof=date(2026, 9, 8))

    assert len(series) == 1
    assert len(session.requested) == before


def test_history_is_empty_when_nothing_is_cached():
    assert asic_shorts.short_history("ZIP.AX").empty


def test_the_index_rebuilds_when_a_new_report_is_cached():
    session = FakeSession({
        "20260901": _report("ZIP CO LTD.. ORDINARY,ZIP,100000000,1245921802,8.0\r\n"),
        "20260902": _report(),
    })
    asic_shorts.fetch_report(date(2026, 9, 1), session=session)
    assert asic_shorts.history_frame()["report_date"].nunique() == 1

    asic_shorts.fetch_report(date(2026, 9, 2), session=session)

    assert asic_shorts.history_frame()["report_date"].nunique() == 2


# -------------------------------------------------------------------- trend
def test_the_change_is_in_percentage_points_and_signed_toward_adding():
    """Rising must mean shorts adding. A sign flip here would invert every
    reading built on top of it.
    """
    # 36 calendar days apart: `change_1m` looks for the last reading at or
    # before 30 days ago, so a pair inside that window has no answer to give.
    session = FakeSession({
        "20260728": _report("ZIP CO LTD.. ORDINARY,ZIP,90000000,1245921802,7.5\r\n"),
        "20260902": _report(),
    })
    asic_shorts.fetch_report(date(2026, 7, 28), session=session)
    asic_shorts.fetch_report(date(2026, 9, 2), session=session)

    trend = asic_shorts.short_trend("ZIP.AX", days=400, asof=date(2026, 9, 8), session=session)

    assert trend.change_1m == pytest.approx(12.5138538 - 7.5, abs=1e-6)
    assert trend.observations == 2


def test_a_change_with_no_earlier_reading_is_none_rather_than_zero():
    """Zero would read as "unchanged", which is a claim the data cannot make."""
    session = FakeSession({"20260902": _report()})
    asic_shorts.fetch_report(date(2026, 9, 2), session=session)

    trend = asic_shorts.short_trend("ZIP.AX", asof=date(2026, 9, 8), session=session)

    assert trend.change_1m is None
    assert trend.change_3m is None


def test_the_percentile_is_over_the_history_actually_loaded():
    session = FakeSession({
        f"202608{d:02d}": _report(f"ZIP CO LTD.. ORDINARY,ZIP,90000000,1245921802,{d}.0\r\n")
        for d in (3, 4, 5, 6, 7)
    })
    for d in (3, 4, 5, 6, 7):
        asic_shorts.fetch_report(date(2026, 8, d), session=session)

    series = asic_shorts.short_history("ZIP.AX", asof=date(2026, 8, 12))

    assert list(series) == [3.0, 4.0, 5.0, 6.0, 7.0]
    assert isinstance(series.index, pd.DatetimeIndex)
