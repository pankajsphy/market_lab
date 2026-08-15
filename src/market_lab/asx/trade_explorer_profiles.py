from __future__ import annotations

from typing import Any

# strategy label -> result variable + plotting profile
STRATEGY_PROFILES: dict[str, dict[str, Any]] = {
    "Opening Box": {
        "result_var": "result",
        "interval": "5m",
        "pre_mins": 180,
        "post_mins": 120,
    },
    "Double Bollinger": {
        "result_var": "db_result",
        "interval": "1d",
        "pre_mins": 60 * 24 * 40,
        "post_mins": 60 * 24 * 20,
    },
    "Bollinger Directed": {
        "result_var": "bollinger_directed_result",
        "interval": "1d",
        "pre_mins": 60 * 24 * 40,
        "post_mins": 60 * 24 * 20,
    },
    "Quick Flip Scalper": {
        "result_var": "qfs_result",
        "interval": "5m",
        "pre_mins": 120,
        "post_mins": 120,
    },
    "FVG Scalping": {
        "result_var": "fvg_scalp_result",
        "interval": "1m",
        "pre_mins": 45,
        "post_mins": 30,
    },
    "FVG Day Trade": {
        "result_var": "fvg_day_result",
        "interval": "5m",
        "pre_mins": 90,
        "post_mins": 60,
    },
    "FVG Opening Box Confluence": {
        "result_var": "confluence_result",
        "interval": "5m",
        "pre_mins": 180,
        "post_mins": 120,
    },
}
