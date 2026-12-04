"""FastAPI routes over the live Moomoo/Futu OpenD gateway.

Separate from `portfolio_routes`, deliberately: that router serves the
hand-entered SQLite portfolio, this one serves whatever the broker says right
now. They will disagree, and the UI shows both rather than pretending one is
the other.

This talks to the moomoo SDK directly instead of going through the MCP
server. MCP is a protocol for Claude clients; the backend already has the
SDK as a dependency and needs no agent in the loop to ask OpenD for a
position list.

Two facts about this gateway are baked in below, both learned the hard way:

* `filter_trdmarket` must be a market present in the SDK's market/env table
  (`MKT_ENV_ENABLE_MAP`). AU is absent from it, so an AU-authorised account
  must be reached through a market it also holds -- US here. The filter
  selects the account context, not which market's holdings come back: AU
  positions are returned in full.
* The GUI build of OpenD has deprecated API unlocking. Trading is unlocked
  with the button in the OpenD window; `unlock_trade` from here fails and is
  not needed for read-only queries.

Two more, learned while adding the history routes:

* **`history_deal_list_query` with no dates returns only ~90 days.** That is
  a default window, not a limit -- passing explicit dates reaches further
  back. So `/deals` always sends a range rather than relying on the default.
  Whether a hard cap exists further back is **untested and unknown**: the
  only account here has no fills before its first trading month, so a wide
  query cannot distinguish "the broker stopped" from "there is nothing
  earlier". `/deals` therefore reports the span it got against the span it
  asked for and declines to explain the difference.
* **Cash flow can only be queried one clearing date at a time.** A ranged
  call is refused outright ("Account ... only supports querying cash flow
  through Clearing Date"), so `/cashflow` walks the range day by day at
  ~0.23s a day. That is the reason it is bounded and cached.

Routes:
    GET /api/moomoo/health
    GET /api/moomoo/account
    GET /api/moomoo/positions
    GET /api/moomoo/deals?start=2026-06-01&end=2026-09-06&code=US.AAPL
    GET /api/moomoo/cashflow?start=2026-08-01&end=2026-09-06&direction=IN
    GET /api/moomoo/orderbook?code=US.AAPL&num=10
    GET /api/moomoo/snapshot?codes=US.AAPL,US.TSLA
"""

from __future__ import annotations

import datetime as dt
import math
import os
import threading
import time
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query

from market_lab.data.moomoo_limits import SubscriptionLedger
from market_lab.portfolio.db import DEFAULT_OWNER

router = APIRouter(prefix="/api/moomoo")

_HOST = os.environ.get("MOOMOO_OPEND_HOST", "127.0.0.1")
_PORT = int(os.environ.get("MOOMOO_OPEND_PORT", "11111"))
_FIRM = os.environ.get("MOOMOO_SECURITY_FIRM", "FUTUAU")
_MARKET = os.environ.get("MOOMOO_TRD_MARKET", "US")


def _endpoint(owner: Optional[str]) -> dict:
    """Which OpenD serves `owner`.

    **One OpenD process serves one moomoo login.** A second person's account
    is not another context against the same gateway -- their login has to be
    running its own OpenD on its own port, and `get_acc_list` on this one
    simply will not show them. So the endpoint is per owner, configured as
    `MOOMOO_OPEND_PORT_<NAME>` (plus optional `_HOST_`, `_SECURITY_FIRM_`,
    `_TRD_MARKET_` overrides), with the unsuffixed variables serving
    whichever owner is the default.

    An owner with no configured port is reported as unconfigured rather than
    silently answered from the default gateway -- returning one person's
    fills under the other's name is the worst failure this module has.
    """
    if owner is None or owner == DEFAULT_OWNER:
        return {"owner": DEFAULT_OWNER, "host": _HOST, "port": _PORT, "firm": _FIRM, "market": _MARKET}

    suffix = owner.upper()
    port = os.environ.get(f"MOOMOO_OPEND_PORT_{suffix}")
    if not port:
        raise HTTPException(
            status_code=501,
            detail=(
                f"No OpenD configured for {owner}. One OpenD process serves one moomoo login, "
                f"so {owner}'s account needs its own OpenD running on its own port; point "
                f"MOOMOO_OPEND_PORT_{suffix} at it."
            ),
        )
    return {
        "owner": owner,
        "host": os.environ.get(f"MOOMOO_OPEND_HOST_{suffix}", _HOST),
        "port": int(port),
        "firm": os.environ.get(f"MOOMOO_SECURITY_FIRM_{suffix}", _FIRM),
        "market": os.environ.get(f"MOOMOO_TRD_MARKET_{suffix}", _MARKET),
    }


# One long-lived context per owner, guarded by a lock. Opening a context
# per request costs a socket handshake plus the account-list push, which is
# what made the CLI probes need a settle delay.
_lock = threading.Lock()
_trade_ctxs: dict[str, Any] = {}
_quote_ctx: Any = None
_quote_endpoint: tuple[str, int] | None = None   # which gateway _quote_ctx talks to

# Subscriptions outlive the request that made them; see `/orderbook`.
_subscriptions = SubscriptionLedger()


def _release_subscription(code: str, subtype: str) -> None:
    """Hand a subscription slot back to the gateway."""
    from moomoo import SubType

    if _quote_ctx is None:
        return
    _quote_ctx.unsubscribe([code], [getattr(SubType, subtype)])


def _clean(value: Any) -> Any:
    """Numpy/NaN -> JSON-safe."""
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    return value


def _rows(df) -> list[dict]:
    if df is None or len(df) == 0:
        return []
    return [{k: _clean(v) for k, v in row.items()} for row in df.to_dict(orient="records")]


def _trade(owner: Optional[str] = None):
    endpoint = _endpoint(owner)
    key = endpoint["owner"]
    from market_lab.data.gateway import reachable

    if not reachable(endpoint["host"], endpoint["port"]):
        raise HTTPException(status_code=503, detail=(
            f"OpenD for {key} is not running at {endpoint['host']}:{endpoint['port']} -- start it to use account data"))
    with _lock:
        if key not in _trade_ctxs:
            from moomoo import OpenSecTradeContext, SecurityFirm, TrdMarket

            _trade_ctxs[key] = OpenSecTradeContext(
                filter_trdmarket=getattr(TrdMarket, endpoint["market"], TrdMarket.US),
                host=endpoint["host"],
                port=endpoint["port"],
                security_firm=getattr(SecurityFirm, endpoint["firm"], SecurityFirm.NONE),
            )
        return _trade_ctxs[key]


def _quote():
    """The shared quote context -- refused at once, as a 503, while no OpenD is up.

    Market data does not depend on whose login it is, so this uses the first
    gateway listening (`gateway.quote_endpoint`): the default, else an owner's.
    Checked on every call, not just at creation: a context made while OpenD was
    up keeps retrying after it stops, and requests through it hang meanwhile --
    so when the gateway it was made on goes away, it is replaced.
    """
    global _quote_ctx, _quote_endpoint
    from market_lab.data.gateway import GatewayUnavailable, require_quote

    try:
        endpoint = require_quote()
    except GatewayUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    with _lock:
        if _quote_ctx is not None and _quote_endpoint != endpoint:
            try:
                _quote_ctx.close()
            except Exception:
                pass
            _quote_ctx = None
            # Subscriptions belonged to the old gateway's session.
            _subscriptions.clear()
        if _quote_ctx is None:
            from moomoo import OpenQuoteContext

            _quote_ctx = OpenQuoteContext(host=endpoint[0], port=endpoint[1])
            _quote_endpoint = endpoint
        return _quote_ctx


def _real_acc_id(owner: Optional[str] = None) -> int:
    from moomoo import RET_OK

    ret, data = _trade(owner).get_acc_list()
    if ret != RET_OK:
        raise HTTPException(status_code=502, detail=f"OpenD account list failed: {data}")
    real = [r for r in _rows(data) if str(r.get("trd_env")).upper() == "REAL"]
    if not real:
        raise HTTPException(
            status_code=404,
            detail=(
                "No REAL account visible. Check OpenD is logged in and that "
                f"MOOMOO_SECURITY_FIRM ({_FIRM}) / MOOMOO_TRD_MARKET ({_MARKET}) match it."
            ),
        )
    return int(real[0]["acc_id"])


@router.get("/health")
def health(owner: Optional[str] = None) -> dict[str, Any]:
    """Is OpenD reachable, and which account are we pointed at?"""
    from moomoo import RET_OK

    try:
        endpoint = _endpoint(owner)
    except HTTPException as exc:
        # An unconfigured second owner is a normal state, not an outage --
        # the panel should say "no gateway" rather than show an error page.
        return {"connected": False, "owner": owner, "configured": False, "error": exc.detail}
    where = f"{endpoint['host']}:{endpoint['port']}"
    try:
        ret, data = _trade(owner).get_acc_list()
    except Exception as exc:  # OpenD down: connection refused surfaces here
        return {"connected": False, "owner": endpoint["owner"], "configured": True,
                "host": where, "error": str(exc)[:200]}
    if ret != RET_OK:
        return {"connected": False, "owner": endpoint["owner"], "configured": True,
                "host": where, "error": str(data)[:200]}
    return {
        "connected": True,
        "owner": endpoint["owner"],
        "configured": True,
        "host": where,
        "security_firm": endpoint["firm"],
        "trd_market": endpoint["market"],
        "accounts": _rows(data),
    }


@router.get("/account")
def account(owner: Optional[str] = None) -> dict[str, Any]:
    from moomoo import RET_OK

    acc_id = _real_acc_id(owner)
    ret, data = _trade(owner).accinfo_query(trd_env="REAL", acc_id=acc_id)
    if ret != RET_OK:
        raise HTTPException(status_code=502, detail=f"accinfo_query failed: {data}")
    rows = _rows(data)
    return {"acc_id": acc_id, "account": rows[0] if rows else {}}


@router.get("/positions")
def positions(owner: Optional[str] = None) -> dict[str, Any]:
    from moomoo import RET_OK

    acc_id = _real_acc_id(owner)
    ret, data = _trade(owner).position_list_query(trd_env="REAL", acc_id=acc_id)
    if ret != RET_OK:
        raise HTTPException(status_code=502, detail=f"position_list_query failed: {data}")
    return {"acc_id": acc_id, "positions": _rows(data)}


def _parse_date(value: str, field: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{field} must be YYYY-MM-DD, got {value!r}")


def _date_range(start: Optional[str], end: Optional[str], *, default_days: int) -> tuple[dt.date, dt.date]:
    today = dt.date.today()
    last = _parse_date(end, "end") if end else today
    first = _parse_date(start, "start") if start else last - dt.timedelta(days=default_days - 1)
    if first > last:
        raise HTTPException(status_code=400, detail=f"start ({first}) is after end ({last})")
    return first, last


@router.get("/deals")
def deals(
    start: Optional[str] = Query(None, description="YYYY-MM-DD; defaults to 90 days back"),
    end: Optional[str] = Query(None, description="YYYY-MM-DD; defaults to today"),
    code: str = Query("", description="Filter to one code, e.g. US.AAPL"),
    owner: Optional[str] = Query(None, description="Whose OpenD to ask; defaults to the primary"),
) -> dict[str, Any]:
    """Executed trades (fills) -- what the broker actually filled, not orders.

    Deals rather than orders because this exists to reconcile against the
    hand-entered portfolio ledger, and a cancelled or rejected order never
    moved any stock. `/api/moomoo/positions` is the same account's current
    state; this is how it got there.

    The response reports `requested` against `returned`, and when the first
    fill is later than the start asked for it says so in `short_by_days`
    **without explaining why**. Two things produce that gap -- the account
    simply had no trades that early, or the broker stopped serving them --
    and one query cannot tell them apart. Naming a cause would mean guessing,
    and either guess is costly: "you made no trades" hides a data limit,
    while "the broker capped it" invents one. The number is the honest
    answer; the caller knows their own history.
    """
    from moomoo import RET_OK

    first, last = _date_range(start, end, default_days=90)
    acc_id = _real_acc_id(owner)
    ret, data = _trade(owner).history_deal_list_query(
        code=code, start=first.isoformat(), end=last.isoformat(), trd_env="REAL", acc_id=acc_id
    )
    if ret != RET_OK:
        raise HTTPException(status_code=502, detail=f"history_deal_list_query failed: {data}")

    rows = _rows(data)
    stamps = sorted(str(r.get("create_time") or "")[:10] for r in rows if r.get("create_time"))
    returned_first = stamps[0] if stamps else None

    # Deliberately *not* a `truncated: true/false`. When the earliest fill is
    # later than the start asked for, there are two explanations -- the
    # account has nothing earlier, or the broker stopped serving it -- and
    # one query cannot tell them apart. A boolean would have to pick one, and
    # both guesses are costly in opposite directions. So the gap is reported
    # as a number and its cause left to the caller, who knows their own
    # trading history.
    short_by = None
    if returned_first and returned_first > first.isoformat():
        short_by = (dt.date.fromisoformat(returned_first) - first).days

    return {
        "acc_id": acc_id,
        "owner": _endpoint(owner)["owner"],
        "requested": {"start": first.isoformat(), "end": last.isoformat()},
        "returned": {"start": returned_first, "end": stamps[-1] if stamps else None},
        "short_by_days": short_by,
        "note": (
            None if short_by is None else
            f"Earliest fill is {short_by} day(s) after the requested start -- either the "
            "account has nothing earlier, or the broker stopped serving it. This query "
            "cannot tell which."
        ),
        "count": len(rows),
        "deals": rows,
    }


# A past clearing date is settled and never changes, so its rows can be held
# for the life of the process. Today's are excluded -- they are still
# settling. This is what makes a repeated 90-day query cheap after the first.
_CASHFLOW_TTL_DATES = 2000
_cashflow_cache: dict[tuple, list[dict]] = {}

# 0.23s per day measured against OpenD, so the cap is a wall-clock budget:
# 400 days is ~90s worst case, and anything larger should be a batch job
# rather than a blocking HTTP request.
_CASHFLOW_MAX_DAYS = 400


@router.get("/cashflow")
def cashflow(
    start: Optional[str] = Query(None, description="YYYY-MM-DD; defaults to 30 days back"),
    end: Optional[str] = Query(None, description="YYYY-MM-DD; defaults to today"),
    direction: str = Query("", description="IN (deposits/credits) | OUT (withdrawals/debits)"),
    skip_weekends: bool = Query(True, description="Clearing dates are business days"),
    owner: Optional[str] = Query(None, description="Whose OpenD to ask; defaults to the primary"),
) -> dict[str, Any]:
    """Cash movements -- deposits, withdrawals, interest, fees.

    **Not only deposits and withdrawals.** `cashflow_type` also carries
    interest, fees and dividends, so filter on it rather than assuming every
    row is a transfer. `direction` narrows to money in or out.

    The broker refuses a ranged query on this account ("only supports
    querying cash flow through Clearing Date"), so this walks the range one
    day at a time. That is why it is bounded to `_CASHFLOW_MAX_DAYS` and why
    settled days are cached for the life of the process.

    A failing day aborts the whole request rather than being skipped. For
    financial data a silently missing day is worse than an error: a gap in
    the middle of a reconciliation looks exactly like "no money moved".
    """
    from moomoo import RET_OK

    first, last = _date_range(start, end, default_days=30)
    span = (last - first).days + 1
    if span > _CASHFLOW_MAX_DAYS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{span} days requested; the broker allows only one clearing date per call, "
                f"so this endpoint is capped at {_CASHFLOW_MAX_DAYS} days (~{_CASHFLOW_MAX_DAYS * 0.23:.0f}s). "
                "Narrow the range, or run it in batches."
            ),
        )

    wanted = direction.strip().upper()
    if wanted not in ("", "IN", "OUT"):
        raise HTTPException(status_code=400, detail=f"direction must be IN, OUT or empty, got {direction!r}")

    acc_id = _real_acc_id(owner)
    ctx = _trade(owner)
    today = dt.date.today()
    started = time.monotonic()

    flows: list[dict] = []
    queried = cached = 0
    day = first
    while day <= last:
        if skip_weekends and day.weekday() >= 5:
            day += dt.timedelta(days=1)
            continue

        key = (acc_id, day.isoformat())
        settled = day < today
        if settled and key in _cashflow_cache:
            rows = _cashflow_cache[key]
            cached += 1
        else:
            ret, data = ctx.get_acc_cash_flow(
                clearing_date=day.isoformat(), trd_env="REAL", acc_id=acc_id
            )
            queried += 1
            if ret != RET_OK:
                raise HTTPException(
                    status_code=502,
                    detail=f"get_acc_cash_flow failed on {day.isoformat()}: {data}",
                )
            rows = _rows(data)
            if settled:
                if len(_cashflow_cache) >= _CASHFLOW_TTL_DATES:
                    _cashflow_cache.pop(next(iter(_cashflow_cache)))
                _cashflow_cache[key] = rows
        flows.extend(rows)
        day += dt.timedelta(days=1)

    if wanted:
        flows = [f for f in flows if str(f.get("cashflow_direction", "")).upper() == wanted]

    by_type: dict[str, int] = {}
    for f in flows:
        label = str(f.get("cashflow_type") or "unknown")
        by_type[label] = by_type.get(label, 0) + 1

    return {
        "acc_id": acc_id,
        "owner": _endpoint(owner)["owner"],
        "range": {"start": first.isoformat(), "end": last.isoformat()},
        "days_fetched": queried,
        "days_from_cache": cached,
        "elapsed_seconds": round(time.monotonic() - started, 2),
        # So a caller can see what kinds of movement are in here before
        # assuming every row is a transfer.
        "types": by_type,
        "count": len(flows),
        "flows": flows,
    }


@router.get("/orderbook")
def orderbook(code: str, num: int = Query(10, ge=1, le=40)) -> dict[str, Any]:
    """Bid/ask ladder.

    Depth needs a *quote* entitlement for the code's market, which is granted
    separately from trading permission -- an AU code raises "Unsupported
    quote market" on a gateway entitled for US/HK only. That is reported as a
    501 rather than a 500: the request is fine, the feed simply isn't sold.
    """
    from moomoo import RET_OK, SubType

    ctx = _quote()
    ret, msg = ctx.subscribe([code], [SubType.ORDER_BOOK])
    if ret != RET_OK:
        raise HTTPException(status_code=501, detail=f"subscribe failed for {code}: {msg}")

    # Depth needs a live subscription, and a subscription persists until it is
    # dropped -- `sub_quota` is 300 on this account and this route is polled.
    # Left unreleased, a session of flicking between symbols silently spends
    # the whole budget and later subscriptions start failing for no visible
    # reason. The ledger evicts the oldest once past its own budget.
    _subscriptions.note(code, "ORDER_BOOK", _release_subscription)

    ret, data = ctx.get_order_book(code, num=num)
    if ret != RET_OK:
        raise HTTPException(status_code=502, detail=f"get_order_book failed: {data}")

    def level(entry) -> dict:
        # SDK yields (price, volume, order_count, details) tuples.
        return {
            "price": _clean(entry[0]),
            "volume": _clean(entry[1]),
            "order_count": _clean(entry[2]) if len(entry) > 2 else None,
        }

    return {
        "code": data.get("code", code),
        "bids": [level(e) for e in data.get("Bid", [])],
        "asks": [level(e) for e in data.get("Ask", [])],
    }


@router.get("/snapshot")
def snapshot(codes: str = Query(..., description="Comma-separated, e.g. US.AAPL,US.TSLA")) -> list[dict]:
    from moomoo import RET_OK

    wanted = [c.strip() for c in codes.split(",") if c.strip()]
    if not wanted:
        raise HTTPException(status_code=400, detail="codes is required")
    ret, data = _quote().get_market_snapshot(wanted)
    if ret != RET_OK:
        # Same entitlement story as the order book.
        raise HTTPException(status_code=501, detail=f"get_market_snapshot failed: {data}")

    keep = [
        "code", "name", "last_price", "open_price", "high_price", "low_price",
        "prev_close_price", "volume", "turnover", "turnover_rate", "amplitude",
        "bid_price", "ask_price", "bid_vol", "ask_vol", "pe_ratio", "pb_ratio",
        "highest52weeks_price", "lowest52weeks_price", "update_time", "sec_status",
    ]

    # US extended hours. These arrive on every snapshot already and were being
    # filtered out -- which mattered most exactly when it was least visible,
    # because a US name that moved overnight looked unchanged until the open.
    # Absent for non-US codes, and `keep` skips what a row does not carry.
    extended = [
        f"{session}_{field}"
        for session in ("pre", "after", "overnight")
        for field in ("price", "high_price", "low_price", "volume", "turnover",
                      "change_val", "change_rate", "amplitude")
    ]

    out = []
    for row in _rows(data):
        item = {k: row.get(k) for k in keep + extended if k in row}
        prev, last = item.get("prev_close_price"), item.get("last_price")
        if isinstance(prev, (int, float)) and isinstance(last, (int, float)) and prev:
            item["change_pct"] = round((last - prev) / prev * 100, 3)
        out.append(item)
    return out


def close_contexts() -> None:
    """Release every OpenD socket. Wired to FastAPI shutdown."""
    global _quote_ctx
    with _lock:
        for ctx in [*_trade_ctxs.values(), _quote_ctx]:
            if ctx is not None:
                try:
                    ctx.close()
                except Exception:
                    pass
        _trade_ctxs.clear()
        _quote_ctx = None
