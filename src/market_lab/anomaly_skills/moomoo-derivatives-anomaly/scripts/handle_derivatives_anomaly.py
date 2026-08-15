#!/usr/bin/env python3
import argparse
import json
import os

from futu import OpenQuoteContext, RET_OK


def parse_list(values):
    if not values:
        return None
    out = []
    for v in values:
        for part in str(v).split(","):
            part = part.strip()
            if part:
                out.append(part)
    return out or None


def main() -> int:
    parser = argparse.ArgumentParser(description="Call derivatives anomaly API")
    parser.add_argument("stock_symbol", help="e.g. HK.00700 or US.AAPL")
    parser.add_argument("--time-range", type=int, default=7)
    parser.add_argument("--analysis-dimensions", nargs="*")
    parser.add_argument("--language-id", type=int, default=0, choices=[0, 1, 2, 4, 5])
    parser.add_argument("--host", default=os.getenv("FUTU_OPEND_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("FUTU_OPEND_PORT", "11111")))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    dimensions = parse_list(args.analysis_dimensions)
    quote_ctx = OpenQuoteContext(host=args.host, port=args.port)
    try:
        ret, data = quote_ctx.get_derivative_unusual(
            args.stock_symbol,
            time_range=args.time_range,
            analysis_dimensions=dimensions,
            language_id=args.language_id,
        )
    finally:
        quote_ctx.close()

    if ret != RET_OK:
        print(f"get_derivative_unusual error: {data}")
        return 1

    payload = {
        "method": "get_derivative_unusual",
        "stock_symbol": args.stock_symbol,
        "time_range": args.time_range,
        "analysis_dimensions": dimensions or [],
        "language_id": args.language_id,
        "data": data.to_dict(orient="records") if hasattr(data, "to_dict") else data,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print("get_derivative_unusual")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
