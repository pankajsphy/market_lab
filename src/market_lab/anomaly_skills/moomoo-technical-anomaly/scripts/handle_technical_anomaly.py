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
    parser = argparse.ArgumentParser(description="Call technical anomaly API")
    parser.add_argument("stock_symbol", help="e.g. US.NVDA or HK.00700")
    parser.add_argument("--time-range", type=int, default=7)
    parser.add_argument("--indicator-filters", nargs="*")
    parser.add_argument("--language-id", type=int, default=0, choices=[0, 1, 2, 4, 5])
    parser.add_argument("--host", default=os.getenv("FUTU_OPEND_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("FUTU_OPEND_PORT", "11111")))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    filters = parse_list(args.indicator_filters)
    quote_ctx = OpenQuoteContext(host=args.host, port=args.port)
    try:
        ret, data = quote_ctx.get_technical_unusual(
            args.stock_symbol,
            time_range=args.time_range,
            indicator_filters=filters,
            language_id=args.language_id,
        )
    finally:
        quote_ctx.close()

    if ret != RET_OK:
        print(f"get_technical_unusual error: {data}")
        return 1

    payload = {
        "method": "get_technical_unusual",
        "stock_symbol": args.stock_symbol,
        "time_range": args.time_range,
        "indicator_filters": filters or [],
        "language_id": args.language_id,
        "data": data.to_dict(orient="records") if hasattr(data, "to_dict") else data,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print("get_technical_unusual")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
