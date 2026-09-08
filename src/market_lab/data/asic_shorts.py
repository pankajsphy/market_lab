"""ASIC daily aggregated short positions for ASX-listed products.

The only public, per-security short-interest series for the ASX. ASIC requires
short sellers to report their positions, aggregates them per product, and
publishes one CSV per trading day:

    https://download.asic.gov.au/short-selling/RR{YYYYMMDD}-001-SSDailyAggShortPos.csv
    Product, Product Code, Reported Short Positions,
    Total Product in Issue, % of Total Product in Issue Reported as Short Positions

Four things about this feed that will bite anyone who treats it as a quote:

* **It runs four business days behind.** The file named for a date holds the
  positions *as at* that date, published four business days later. On any given
  morning the newest available report is Monday-of-last-week-ish, never
  yesterday. `report_lag_days` on every result says how stale the number is,
  and nothing in this module pretends to know today's short interest.
* **A missing report answers 404 with a full HTML error page.** The body is
  ~100KB of markup and parses as "a file", so the status code is the only
  usable signal. Checking the body size -- or handing the bytes straight to
  `read_csv` -- silently yields garbage.
* **"Reported short positions" is not securities-on-loan.** It is what short
  sellers self-report under the ASIC regime. The two usually track each other
  and can disagree; this is the reported number and is labelled as such.
* **Codes carry no ".AX".** The feed is ASX-native, so `ZIP.AX` must be
  normalised to `ZIP` before lookup, and US tickers have no entry at all.

Reports are cached under `scripts/outputs/asic_shorts/` (gitignored) because
building any history means one HTTP request per trading day, and the contents
of a past date never change.

**What a level means, and what it predicts.** Across the 771 products in one
report the median is 0.29% and the 99th percentile 11.13%, so a bare percent
cannot be read on its own -- 3% sounds small and is top-15% on the ASX. That
is why every result carries `rank`. Whether the number predicts anything was
measured too, and the answer on this watchlist is no: forward 20-day returns
by short-interest bucket are not monotonic in either direction, and only the
fastest-rising quartile of the one-month change stands out (median -2.39%,
46.7% win) on a sample whose overlapping windows make it 13 effective names.
`docs/asic_shorts.md` has both tables. This is context for a thesis, not a
signal.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import requests

logger = logging.getLogger(__name__)

_URL = "https://download.asic.gov.au/short-selling/RR{stamp}-001-SSDailyAggShortPos.csv"
_CACHE = Path(__file__).resolve().parents[3] / "scripts" / "outputs" / "asic_shorts"
_INDEX = _CACHE / "history.parquet"
_TIMEOUT = 30

# ASIC publishes a date's positions four business days later. Used only to
# bound the search for "the newest report that exists" -- the real answer
# always comes from what actually downloaded, never from this constant.
_PUBLICATION_LAG_BUSINESS_DAYS = 4

# A date with no report is usually a weekend or a holiday, and that will never
# change. But a recent date may simply not be published yet, so a "missing"
# marker is only trusted once the date is old enough that ASIC is done with it.
_MISSING_IS_FINAL_AFTER_DAYS = 10

_COLUMNS = {
    "Product": "name",
    "Product Code": "code",
    "Reported Short Positions": "short_shares",
    "Total Product in Issue": "shares_on_issue",
    "% of Total Product in Issue Reported as Short Positions": "percent",
}


@dataclass(kw_only=True)
class ShortPosition:
    """One product's reported short position on one report date."""

    code: str
    name: str
    report_date: date
    short_shares: float
    shares_on_issue: float
    percent: float
    # Business days between the report date and the day it was asked for --
    # how stale this reading is. Never zero in practice.
    report_lag_days: int
    # Where this percent sits among every product reported that day, 1 = most
    # shorted. Short interest is only meaningful relative to the market: 3% is
    # unremarkable on its own and top-decile on the ASX.
    rank: int
    reported_products: int


def normalise_code(symbol: str) -> str:
    """`"ZIP.AX"` -> `"ZIP"`. The feed is ASX-native and carries no suffix."""
    return symbol.upper().removesuffix(".AX").strip()


def is_asx(symbol: str) -> bool:
    """Whether this feed can say anything about `symbol` at all.

    Only `.AX` counts. A bare "ZIP" is ambiguous -- it is also a US ticker
    (ZipRecruiter) -- and guessing would silently attach Australian short
    interest to an American company.
    """
    return symbol.upper().endswith(".AX")


def _business_days_back(start: date, count: int) -> date:
    day = start
    while count > 0:
        day -= timedelta(days=1)
        if day.weekday() < 5:
            count -= 1
    return day


def _business_days_between(start: date, end: date) -> int:
    if end <= start:
        return 0
    return sum(
        1
        for i in range((end - start).days)
        if (start + timedelta(days=i + 1)).weekday() < 5
    )


def _cache_paths(day: date) -> tuple[Path, Path]:
    stamp = day.strftime("%Y%m%d")
    return _CACHE / f"RR{stamp}.csv", _CACHE / f"RR{stamp}.missing"


def fetch_report(day: date, *, session: requests.Session | None = None) -> pd.DataFrame | None:
    """One day's report as a DataFrame, or None if ASIC published none.

    None is the ordinary answer for a weekend, a public holiday, or a date
    whose four-business-day publication window has not elapsed -- callers walk
    backwards rather than treating it as an error.
    """
    csv_path, missing_path = _cache_paths(day)
    if csv_path.exists():
        return _parse(csv_path.read_bytes(), day)
    if missing_path.exists():
        return None

    url = _URL.format(stamp=day.strftime("%Y%m%d"))
    try:
        get = (session or requests).get
        resp = get(url, timeout=_TIMEOUT)
    except requests.RequestException as exc:
        logger.warning("ASIC short report %s: request failed (%s)", day, exc)
        return None

    # The status code is the only usable signal -- a 404 still returns a
    # ~100KB HTML error page that looks like a file to every size check.
    if resp.status_code != 200:
        if (date.today() - day).days >= _MISSING_IS_FINAL_AFTER_DAYS:
            _CACHE.mkdir(parents=True, exist_ok=True)
            missing_path.touch()
        return None

    body = resp.content
    if not body.lstrip().startswith(b"Product,"):
        logger.warning("ASIC short report %s: 200 but not the expected CSV header", day)
        return None

    _CACHE.mkdir(parents=True, exist_ok=True)
    csv_path.write_bytes(body)
    return _parse(body, day)


def _parse(body: bytes, day: date) -> pd.DataFrame | None:
    from io import BytesIO

    try:
        df = pd.read_csv(BytesIO(body))
    except Exception:
        logger.warning("ASIC short report %s: unparseable", day)
        return None

    missing = set(_COLUMNS) - set(df.columns)
    if missing:
        logger.warning("ASIC short report %s: missing columns %s", day, sorted(missing))
        return None

    df = df.rename(columns=_COLUMNS)[list(_COLUMNS.values())]
    df["code"] = df["code"].astype(str).str.strip().str.upper()
    for col in ("short_shares", "shares_on_issue", "percent"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["percent"])
    df["report_date"] = day
    return df.reset_index(drop=True)


def latest_report(
    *, asof: date | None = None, max_lookback_days: int = 14,
    session: requests.Session | None = None,
) -> tuple[date, pd.DataFrame] | None:
    """The newest report that exists at `asof`, walking backwards.

    Starts at the publication lag rather than today, since the last four
    business days are guaranteed 404s and requesting them each time is four
    wasted round trips per call.
    """
    asof = asof or date.today()
    day = _business_days_back(asof, _PUBLICATION_LAG_BUSINESS_DAYS - 1)
    for _ in range(max_lookback_days):
        if day.weekday() < 5:
            df = fetch_report(day, session=session)
            if df is not None:
                return day, df
        day -= timedelta(days=1)
    return None


def short_position(
    symbol: str, *, asof: date | None = None, session: requests.Session | None = None
) -> ShortPosition | None:
    """The latest reported short position for one ASX symbol.

    None when the symbol is not ASX, no report is reachable, or the product
    simply is not in the file -- only products with a reported position appear,
    so an absent code means "nothing reported", not "zero shorted", and those
    are different claims.
    """
    if not is_asx(symbol):
        return None

    found = latest_report(asof=asof, session=session)
    if found is None:
        return None
    day, df = found

    code = normalise_code(symbol)
    row = df[df["code"] == code]
    if row.empty:
        return None
    row = row.iloc[0]

    ranked = df["percent"].rank(ascending=False, method="min")
    return ShortPosition(
        code=code,
        name=str(row["name"]).strip(),
        report_date=day,
        short_shares=float(row["short_shares"]),
        shares_on_issue=float(row["shares_on_issue"]),
        percent=float(row["percent"]),
        report_lag_days=_business_days_between(day, asof or date.today()),
        rank=int(ranked.iloc[row.name]),
        reported_products=len(df),
    )


def history_frame(*, rebuild: bool = False) -> pd.DataFrame:
    """Every cached report, consolidated into one long frame.

    Built because the per-day CSVs are the wrong shape for a time series: each
    holds ~770 products, so answering "ZIP's last year" from them means
    parsing 280 files to keep 280 rows. The consolidated parquet turns that
    into one read.

    Rebuilt whenever the number of cached CSVs no longer matches the number of
    dates in the parquet -- cheap to check, and correct in the only direction
    that happens, since reports are added and a past date's file never changes.

    Reads only what is on disk. Filling the cache is
    `scripts/refresh_asic_shorts.py`'s job, so no caller of this pays for
    hundreds of HTTP requests by accident.
    """
    csvs = sorted(_CACHE.glob("RR*.csv"))
    if not csvs:
        return pd.DataFrame(columns=["report_date", "code", "name", "short_shares",
                                     "shares_on_issue", "percent"])

    if not rebuild and _INDEX.exists():
        try:
            cached = pd.read_parquet(_INDEX)
            if cached["report_date"].nunique() == len(csvs):
                return cached
        except Exception:
            logger.warning("ASIC short index unreadable; rebuilding")

    frames = []
    for path in csvs:
        try:
            day = datetime.strptime(path.stem[2:], "%Y%m%d").date()
        except ValueError:
            continue
        parsed = _parse(path.read_bytes(), day)
        if parsed is not None:
            frames.append(parsed)

    if not frames:
        return pd.DataFrame(columns=["report_date", "code", "name", "short_shares",
                                     "shares_on_issue", "percent"])

    combined = pd.concat(frames, ignore_index=True)
    combined["report_date"] = pd.to_datetime(combined["report_date"])
    try:
        _INDEX.parent.mkdir(parents=True, exist_ok=True)
        combined.to_parquet(_INDEX, index=False)
    except Exception:
        logger.warning("could not write the ASIC short index; it will rebuild each call")
    return combined


def short_history(symbol: str, *, days: int = 400, asof: date | None = None) -> pd.Series:
    """Reported short percent for one symbol, oldest first, from cache only.

    Never fetches. An empty series means the cache is empty or the product has
    never been reported -- both are "no history here", and neither should make
    a web request happen inside a page render.
    """
    if not is_asx(symbol):
        return pd.Series(dtype=float)

    frame = history_frame()
    if frame.empty:
        return pd.Series(dtype=float)

    code = normalise_code(symbol)
    rows = frame[frame["code"] == code]
    if rows.empty:
        return pd.Series(dtype=float)

    cutoff = pd.Timestamp(asof or date.today()) - pd.Timedelta(days=days)
    rows = rows[rows["report_date"] >= cutoff]
    if rows.empty:
        return pd.Series(dtype=float)

    series = rows.set_index("report_date")["percent"].sort_index()
    return series[~series.index.duplicated(keep="last")]


@dataclass(kw_only=True)
class ShortTrend:
    """A short position plus how it got there.

    The level and the direction answer different questions. A high, falling
    short interest is shorts covering into strength; a high, rising one is
    conviction being added. Quoting the level alone cannot tell them apart.
    """

    position: ShortPosition
    change_1w: float | None  # percentage points, not percent-of-percent
    change_1m: float | None
    change_3m: float | None
    # Where the latest level sits within the history actually loaded -- not a
    # fixed year. `observations` says how many readings that is, because a
    # percentile over eight readings is not a percentile.
    percentile: float | None
    observations: int


def short_trend(
    symbol: str,
    *,
    days: int = 200,
    asof: date | None = None,
    session: requests.Session | None = None,
) -> ShortTrend | None:
    """Latest position plus its 1w/1m/3m change and its own historical percentile."""
    position = short_position(symbol, asof=asof, session=session)
    if position is None:
        return None

    series = short_history(symbol, days=days, asof=asof)
    if series.empty:
        return ShortTrend(
            position=position, change_1w=None, change_1m=None, change_3m=None,
            percentile=None, observations=0,
        )

    latest = float(series.iloc[-1])
    anchor = series.index[-1]

    def _change(calendar_days: int) -> float | None:
        cutoff = anchor - pd.Timedelta(days=calendar_days)
        earlier = series[series.index <= cutoff]
        if earlier.empty:
            return None
        return latest - float(earlier.iloc[-1])

    return ShortTrend(
        position=position,
        change_1w=_change(7),
        change_1m=_change(30),
        change_3m=_change(90),
        percentile=float((series <= latest).mean() * 100),
        observations=len(series),
    )


def refresh_cache(
    *, days: int = 30, asof: date | None = None, session: requests.Session | None = None
) -> dict:
    """Download every trading day in the window that is not already cached.

    The only downloader of history in the repo -- `short_history` reads cache
    only, so nothing else can turn a page render into hundreds of requests.

    Skips cached dates without parsing them: on a warm cache this is a
    directory check per day and no HTTP at all, which is what makes it cheap
    enough to sit behind a button and a daily job.
    """
    session = session or requests.Session()
    day = _business_days_back(asof or date.today(), _PUBLICATION_LAG_BUSINESS_DAYS - 1)

    downloaded = already = unavailable = 0
    for _ in range(days):
        if day.weekday() < 5:
            csv_path, missing_path = _cache_paths(day)
            if csv_path.exists():
                already += 1
            elif missing_path.exists():
                unavailable += 1
            elif fetch_report(day, session=session) is not None:
                downloaded += 1
            else:
                unavailable += 1
        day -= timedelta(days=1)

    frame = history_frame(rebuild=downloaded > 0)
    return {
        "downloaded": downloaded,
        "already_cached": already,
        "unavailable": unavailable,
        "report_dates": int(frame["report_date"].nunique()) if not frame.empty else 0,
        "earliest": str(frame["report_date"].min().date()) if not frame.empty else None,
        "latest": str(frame["report_date"].max().date()) if not frame.empty else None,
    }
