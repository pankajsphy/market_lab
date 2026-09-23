"""Compare our Black-Scholes against the vendor's own Greeks, live.

A **script, not a test**, because `tests/conftest.py` forbids a live gateway
connection in the suite -- the same split `refresh_asic_shorts.py` follows.
Run it when you suspect drift; run it with `--record` to capture a fixture
the test suite can check against forever.

    uv run python scripts/check_option_greeks.py NFLX
    uv run python scripts/check_option_greeks.py NFLX --record

**Why a recorded fixture does not go stale.** It freezes the inputs *and*
the vendor's outputs together, so it remains a valid test of our arithmetic
however far the market moves. It needs re-recording only to cover a new
convention, never for correctness -- re-recording it routinely would turn a
deterministic test into a flaky one.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.options.pricing import greeks, implied_vol, years_to  # noqa: E402
from market_lab.portfolio.contracts import parse_option_symbol  # noqa: E402

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "options"

# The rate that best fits the vendor's own Greeks, measured rather than
# assumed -- see `compare`, which reports the fit at several rates.
ASSUMED_RATE = 0.04


def capture(symbol: str, expiry: str | None = None) -> dict:
    """A chain, its spot and the day, in one consistent snapshot."""
    from moomoo import OpenQuoteContext

    from market_lab.data.moomoo_options import chain, expirations

    code = f"US.{symbol.upper()}"
    ctx = OpenQuoteContext(host="127.0.0.1", port=11111)
    try:
        chosen = expiry or (expirations(ctx, code) or [None])[1]
        if chosen is None:
            raise SystemExit(f"{symbol} has no listed expiries")
        ret, spot_frame = ctx.get_market_snapshot([code])
        spot = float(spot_frame.iloc[0]["last_price"])
        rows = chain(ctx, code, chosen).to_dict("records")
    finally:
        ctx.close()

    return {
        "symbol": symbol.upper(),
        "expiry": chosen,
        # Captured in the same breath as the chain: without it nothing here
        # can be recomputed or checked.
        "spot": spot,
        "as_of": dt.date.today().isoformat(),
        "note": (
            "Frozen inputs AND vendor outputs. This stays a valid test of our "
            "maths however far the market moves -- do not re-record it to "
            "'refresh' it, which would only make the test flaky."
        ),
        "contracts": [
            {k: r.get(k) for k in (
                "code", "option_type", "option_strike_price", "bid_price", "ask_price",
                "last_price", "volume", "option_implied_volatility",
                "option_delta", "option_gamma", "option_vega", "option_theta", "option_rho",
            )}
            for r in rows
            if (r.get("option_implied_volatility") or 0) > 0 and (r.get("volume") or 0) > 0
        ],
    }


def compare(snapshot: dict, rate: float = ASSUMED_RATE) -> dict:
    """Deviation per Greek, on that Greek's own scale."""
    spot = snapshot["spot"]
    as_of = dt.date.fromisoformat(snapshot["as_of"])
    devs: dict[str, list[float]] = {"delta": [], "gamma": [], "vega": [], "theta": []}

    for row in snapshot["contracts"]:
        contract = parse_option_symbol(str(row["code"]).split(".", 1)[-1])
        if contract is None:
            continue
        t = years_to(contract.expiry, as_of=as_of)
        sigma = float(row["option_implied_volatility"]) / 100.0
        ours = greeks(spot, contract.strike, t, rate, 0.0, sigma, contract.right)
        for name in devs:
            vendor = row.get(f"option_{name}")
            if vendor is not None:
                devs[name].append(abs(float(vendor) - getattr(ours, name)))

    return {
        name: {"max": max(values), "median": statistics.median(values), "n": len(values)}
        for name, values in devs.items() if values
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbol")
    parser.add_argument("--expiry")
    parser.add_argument("--record", action="store_true", help="write a test fixture")
    args = parser.parse_args()

    snapshot = capture(args.symbol, args.expiry)
    print(f"{snapshot['symbol']} {snapshot['expiry']}, spot {snapshot['spot']}, "
          f"{len(snapshot['contracts'])} liquid contracts\n")

    # Several rates, because the vendor does not publish the one it uses and
    # the fit is how we find out.
    for rate in (0.0, 0.02, 0.04, 0.06):
        stats = compare(snapshot, rate)
        line = "  ".join(f"{k} med {v['median']:.4f}" for k, v in stats.items())
        print(f"  r={rate:.2f}  {line}")

    reachable = sum(
        1 for row in snapshot["contracts"]
        if row.get("bid_price") and row.get("ask_price")
        and implied_vol(
            (row["bid_price"] + row["ask_price"]) / 2, snapshot["spot"],
            float(row["option_strike_price"]),
            years_to(parse_option_symbol(str(row["code"]).split(".", 1)[-1]).expiry,
                     as_of=dt.date.fromisoformat(snapshot["as_of"])),
            ASSUMED_RATE, 0.0,
            "C" if row["option_type"] == "CALL" else "P",
        ) is not None
    )
    quoted = sum(1 for r in snapshot["contracts"] if r.get("bid_price") and r.get("ask_price"))
    print(f"\n  implied vol recoverable from the mid: {reachable} of {quoted} quoted")

    if args.record:
        FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
        path = FIXTURE_DIR / f"chain_{snapshot['symbol']}_{snapshot['as_of']}.json"
        path.write_text(json.dumps(snapshot, indent=1))
        print(f"\n  recorded {path.relative_to(Path.cwd())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
