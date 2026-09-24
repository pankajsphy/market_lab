"""The chain archive: what it fetches, what it is missing, and what it exports.

**A fake gateway, not a mocked function.** `tests/conftest.py` makes a real
connection impossible, so `refresh` takes its context factory as an argument.
That is not only for the tests: a download loop that can be exercised solely
through a live socket is one that is never exercised, and the failure handling
inside it -- one bad symbol not ending the run -- is precisely the part that
only shows up when something goes wrong.
"""

import datetime as dt

import pandas as pd
import pytest

from market_lab.options import archive
from market_lab.options.marks_db import OptionMarksDB, export_parquet


@pytest.fixture
def db(tmp_path):
    return OptionMarksDB(db_path=str(tmp_path / "marks.db"))


# --------------------------------------------------------------- a fake gateway
def _chain_frame(symbol: str, expiry: str, strikes=(90.0, 100.0, 110.0)) -> pd.DataFrame:
    """The columns `rows_from_chain` reads, and nothing else."""
    rows = []
    for strike in strikes:
        for right, word in (("C", "CALL"), ("P", "PUT")):
            stamp = expiry.replace("-", "")[2:]
            rows.append({
                "code": f"US.{symbol}{stamp}{right}{int(strike * 1000)}",
                "option_type": word,
                "strike_price": strike,
                "bid_price": 1.0, "ask_price": 1.2, "last_price": 1.1,
                "prev_close_price": 1.05,
                "option_implied_volatility": 30.0,
                "option_delta": 0.5, "option_gamma": 0.01, "option_vega": 0.1,
                "option_theta": -0.02, "option_rho": 0.03,
                "open_interest": 10, "volume": 5,
            })
    return pd.DataFrame(rows)


class FakeContext:
    """Stands in for `OpenQuoteContext`, recording what was asked of it."""

    def __init__(self, *, expiries=("2026-10-02", "2026-10-09", "2027-01-15"),
                 fails: set[str] = frozenset(), spot: float | None = 100.0):
        self.expiries = list(expiries)
        self.fails = set(fails)
        self.spot = spot
        self.fetched: list[tuple[str, str]] = []
        self.closed = False

    def get_market_snapshot(self, codes):
        if self.spot is None:
            return -1, pd.DataFrame()
        return 0, pd.DataFrame([{"last_price": self.spot}])

    def close(self):
        self.closed = True


@pytest.fixture
def gateway(monkeypatch):
    """Patches the two module-level fetchers `archive_symbol` imports."""
    ctx = FakeContext()

    def expirations(context, code):
        return context.expiries

    def chain(context, code, expiry):
        symbol = code.split(".", 1)[-1]
        if symbol in context.fails:
            raise RuntimeError(f"gateway refused {symbol}")
        context.fetched.append((symbol, expiry))
        return _chain_frame(symbol, expiry)

    import market_lab.data.moomoo_options as vendor

    monkeypatch.setattr(vendor, "expirations", expirations)
    monkeypatch.setattr(vendor, "chain", chain)
    # The paced limiter would make the suite sleep for no benefit.
    monkeypatch.setattr(archive._LIMITER, "acquire", lambda: None)
    return ctx


def _refresh(db, gateway, **kw):
    return archive.refresh(db=db, open_context=lambda: gateway, **kw)


# ------------------------------------------------------------------ fetching
def test_a_run_archives_the_nearest_expiries_of_each_watched_symbol(db, gateway):
    result = _refresh(db, gateway, symbols=["NFLX"], expiries=2,
                      as_of=dt.date(2026, 9, 23))

    assert result.rows == 12                       # 2 expiries x 3 strikes x 2 rights
    assert gateway.fetched == [("NFLX", "2026-10-02"), ("NFLX", "2026-10-09")]
    assert result.by_symbol == {"NFLX": 12}


def test_the_gateway_is_closed_even_when_a_symbol_blows_up(db, gateway):
    gateway.fails = {"NFLX"}

    _refresh(db, gateway, symbols=["NFLX"], as_of=dt.date(2026, 9, 23))

    assert gateway.closed


def test_one_bad_symbol_does_not_cost_the_others_their_history(db, gateway):
    """The expensive outcome is losing a day for every ticker because one
    response was bad. Each failure is caught, noted, and the run goes on."""
    gateway.fails = {"NVDA"}

    result = _refresh(db, gateway, symbols=["NFLX", "NVDA", "TSLA"], expiries=1,
                      as_of=dt.date(2026, 9, 23))

    assert result.by_symbol["NFLX"] == 6 and result.by_symbol["TSLA"] == 6
    assert result.by_symbol["NVDA"] == 0
    assert any("NVDA" in note for note in result.notes)


def test_a_missing_spot_is_recorded_as_a_warning_not_a_failure(db, gateway):
    """Rows without a spot cannot be revalued later, which is worth saying --
    but they are still better than no rows at all."""
    gateway.spot = None

    result = _refresh(db, gateway, symbols=["NFLX"], expiries=1,
                      as_of=dt.date(2026, 9, 23))

    assert result.rows == 6
    assert any("no spot" in note for note in result.notes)


def test_re_running_a_day_replaces_rather_than_duplicates(db, gateway):
    """`(code, as_of)` is the primary key, so a half-finished run can simply
    be repeated -- which is the whole recovery story for this script."""
    for _ in range(3):
        _refresh(db, gateway, symbols=["NFLX"], expiries=1, as_of=dt.date(2026, 9, 23))

    assert db.status(today=dt.date(2026, 9, 23)).rows == 6


def test_the_first_run_says_so(db, gateway):
    """History starts today and cannot be backfilled; a caller that does not
    know it is the first run cannot say that."""
    first = _refresh(db, gateway, symbols=["NFLX"], expiries=1, as_of=dt.date(2026, 9, 23))
    second = _refresh(db, gateway, symbols=["NFLX"], expiries=1, as_of=dt.date(2026, 9, 24))

    assert first.first_run is True
    assert second.first_run is False


# --------------------------------------------------------------- the watch list
def test_the_watch_file_survives_its_own_comment_header(tmp_path):
    """The real file opens with six lines of explanation. Stripping them
    after the reader sees them makes the first `#` line the header and every
    field comes back None -- silently, with an empty watch list."""
    path = tmp_path / "option_watch.csv"
    path.write_text("# what this is\n# and why\nsymbol,expiries\nNFLX,3\nAAPL,2\n")

    assert archive.load_watch(path) == [("NFLX", 3), ("AAPL", 2)]


def test_the_shipped_watch_file_parses(tmp_path):
    """The one that actually runs nightly."""
    assert archive.load_watch() == [("NFLX", 3), ("AAPL", 3), ("NVDA", 3), ("TSLA", 2)]


def test_a_held_expiry_is_archived_even_though_it_is_past_the_window(db, gateway, monkeypatch):
    """A position on a longer-dated contract would otherwise sit at its entry
    price forever while everything around it moved, with nothing saying why."""
    monkeypatch.setattr(archive, "held_expiries", lambda: {"NFLX": {"2027-01-15"}})

    result = _refresh(db, gateway, symbols=["NFLX"], expiries=1, as_of=dt.date(2026, 9, 23))

    assert ("NFLX", "2027-01-15") in gateway.fetched
    assert any("paper position" in note for note in result.notes)


def test_a_held_symbol_outside_the_watch_list_joins_the_run(db, gateway, monkeypatch):
    monkeypatch.setattr(archive, "held_expiries", lambda: {"TSLA": {"2026-10-02"}})

    watch, _ = archive.plan(["NFLX"], 1)

    assert ("TSLA", 1) in watch


def test_an_empty_watch_list_is_reported_rather_than_silently_doing_nothing(db, monkeypatch):
    monkeypatch.setattr(archive, "load_watch", lambda *a, **k: [])
    monkeypatch.setattr(archive, "held_expiries", lambda: {})

    result = archive.refresh(db=db, as_of=dt.date(2026, 9, 23))

    assert result.rows == 0
    assert any("nothing to archive" in note for note in result.notes)


# ------------------------------------------------------------ gap reporting
def _record(db, day: str, symbols=("NFLX", "AAPL"), *, price: float = 1.1):
    for symbol in symbols:
        db.record([{
            "code": f"US.{symbol}261002C100000", "symbol": symbol,
            "expiry": "2026-10-02", "right": "C", "strike": 100.0,
            "bid": 1.0, "ask": 1.2, "last_price": price, "underlying_spot": 100.0,
        }], as_of=dt.date.fromisoformat(day))


def test_an_unbroken_week_has_no_gaps(db):
    for day in ("2026-09-21", "2026-09-22", "2026-09-23", "2026-09-24", "2026-09-25"):
        _record(db, day)

    assert db.gaps(today=dt.date(2026, 9, 25)) == []


def test_a_weekend_is_not_a_gap(db):
    """Friday to Monday, with nothing in between, is a complete archive."""
    _record(db, "2026-09-25")      # Friday
    _record(db, "2026-09-28")      # Monday

    assert db.gaps(today=dt.date(2026, 9, 28)) == []


def test_a_missed_run_is_reported_but_not_as_a_certainty(db):
    """Without a trading calendar -- which this repo does not have, tolerating
    holidays everywhere instead -- a missed run and Thanksgiving are the same
    observation. Saying which one it was would be inventing information."""
    _record(db, "2026-09-21")      # Monday
    _record(db, "2026-09-24")      # Thursday

    gaps = db.gaps(today=dt.date(2026, 9, 24))

    assert len(gaps) == 1
    assert (gaps[0].first, gaps[0].last, gaps[0].weekdays) == ("2026-09-22", "2026-09-23", 2)
    assert gaps[0].definite is False
    assert gaps[0].symbol is None


def test_a_symbol_that_drops_out_is_reported_as_certain(db):
    """The failure this is really for. The run happened, the row count kept
    rising, the status line stayed green -- and one ticker quietly stopped
    having a history. Other symbols recording on the same day rules out a
    holiday, so there is nothing ambiguous left."""
    _record(db, "2026-09-21", symbols=("NFLX", "AAPL"))
    _record(db, "2026-09-22", symbols=("NFLX",))          # AAPL fell out
    _record(db, "2026-09-23", symbols=("NFLX",))

    dropped = [g for g in db.gaps(today=dt.date(2026, 9, 23)) if g.definite]

    assert len(dropped) == 1
    assert dropped[0].symbol == "AAPL"
    assert (dropped[0].first, dropped[0].last) == ("2026-09-22", "2026-09-23")


def test_the_gap_to_today_counts(db):
    """An archive that stopped three weeks ago is the case worth shouting
    about, and it is the one a between-days comparison alone would miss."""
    _record(db, "2026-09-02")

    gaps = db.gaps(today=dt.date(2026, 9, 23))

    assert gaps[0].last == "2026-09-23"
    assert gaps[0].weekdays == 15
    assert db.status(today=dt.date(2026, 9, 23)).stale is True


def test_an_empty_archive_reports_no_gaps_rather_than_every_day_since_1970(db):
    assert db.gaps(today=dt.date(2026, 9, 23)) == []


# ------------------------------------------------------------ parquet export
def test_the_export_writes_one_file_per_month(db, tmp_path):
    _record(db, "2026-08-31")
    _record(db, "2026-09-01")

    written = export_parquet(db, out_dir=tmp_path / "export")

    assert sorted(p.name for p in written) == [
        "option_marks_2026-08.parquet", "option_marks_2026-09.parquet",
    ]


def test_the_export_round_trips_every_row(db, tmp_path):
    _record(db, "2026-09-22")
    _record(db, "2026-09-23")

    export_parquet(db, out_dir=tmp_path)
    frame = pd.read_parquet(tmp_path / "option_marks_2026-09.parquet")

    assert len(frame) == 4
    assert set(frame["symbol"]) == {"NFLX", "AAPL"}
    assert frame["as_of"].tolist() == sorted(frame["as_of"].tolist())


def test_a_finished_month_is_not_rewritten(db, tmp_path):
    """A daily export should do one month's work, not the archive's. Nothing
    writes to a past month except a migration, which passes `force`."""
    _record(db, "2026-08-31")
    export_parquet(db, out_dir=tmp_path)

    _record(db, "2026-09-23")
    written = export_parquet(db, out_dir=tmp_path)

    assert [p.name for p in written] == ["option_marks_2026-09.parquet"]


def test_re_archiving_a_session_still_reaches_the_parquet(db, tmp_path):
    """The blind spot in the row-count check, found by running the real job
    twice in one session. Overwriting a day's rows changes their contents and
    not how many there are, so the parquet silently kept the earlier fetch's
    prices while the database held the later one."""
    _record(db, "2026-09-23", price=1.10)
    export_parquet(db, out_dir=tmp_path)

    _record(db, "2026-09-23", price=2.20)          # same session, fresh quotes
    export_parquet(db, out_dir=tmp_path)

    frame = pd.read_parquet(tmp_path / "option_marks_2026-09.parquet")
    assert set(frame["last_price"]) == {2.20}


def test_a_migration_can_force_past_the_skip(db, tmp_path):
    """Re-dating the archive changed no row counts at all, so without this the
    export would have kept every old date. August is the test subject because
    only a month that is *not* the newest is ever skippable."""
    _record(db, "2026-08-31")
    _record(db, "2026-09-23")
    export_parquet(db, out_dir=tmp_path)

    # A plain export leaves August alone and refreshes only the newest month.
    assert [p.name for p in export_parquet(db, out_dir=tmp_path)] == [
        "option_marks_2026-09.parquet"]
    assert sorted(p.name for p in export_parquet(db, out_dir=tmp_path, force=True)) == [
        "option_marks_2026-08.parquet", "option_marks_2026-09.parquet"]


def test_the_current_month_is_rewritten_when_it_grows(db, tmp_path):
    _record(db, "2026-09-22")
    export_parquet(db, out_dir=tmp_path)

    _record(db, "2026-09-23")
    written = export_parquet(db, out_dir=tmp_path)

    assert [p.name for p in written] == ["option_marks_2026-09.parquet"]
    assert len(pd.read_parquet(tmp_path / "option_marks_2026-09.parquet")) == 4


# --------------------------------------------------- dating rows by session
def test_a_run_dates_its_rows_by_trading_session_not_by_the_local_calendar(db, gateway,
                                                                           monkeypatch):
    """The defect this fixes. On a Sydney machine the US close falls the next
    morning, so `date.today()` filed every row under a session it did not come
    from -- a day ahead of the truth, for every price in the archive."""
    monkeypatch.setattr(archive, "last_session", lambda: dt.date(2026, 9, 23))

    result = archive.refresh(["NFLX"], 1, db=db, open_context=lambda: gateway)

    assert result.as_of == "2026-09-23"
    assert db.status(today=dt.date(2026, 9, 23)).last_day == "2026-09-23"


def test_a_correctly_dated_archive_does_not_report_itself_behind(db, gateway, monkeypatch):
    """The other half of the fix, and the easier half to miss. Once rows carry
    the session date, comparing them against the *local* date makes a current
    archive look a day stale every single morning -- which would train
    everyone to ignore the staleness warning."""
    monkeypatch.setattr(archive, "last_session", lambda: dt.date(2026, 9, 23))
    archive.refresh(["NFLX"], 1, db=db, open_context=lambda: gateway)

    # Sydney's clock has already rolled over to the 24th; the session has not.
    import market_lab.options.marks_db as marks

    monkeypatch.setattr(marks, "last_session", lambda: dt.date(2026, 9, 23))

    assert db.status().days_since_last == 0
    assert db.status().stale is False
    assert db.gaps() == []
