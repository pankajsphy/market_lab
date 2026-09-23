"""Coverage gating, rate limiting and reply normalisation.

The properties worth pinning are the ones that fail silently: a market that
quietly returns nothing instead of saying it is not covered, a rolling window
that bursts after a sleep, and `'N/A'` surviving into a numeric column.
"""

import time

import numpy as np
import pandas as pd
import pytest

from market_lab.data import coverage as cov
from market_lab.data.moomoo_frames import as_frame, numeric, records, scrub, unpack
from market_lab.data.moomoo_limits import RateLimiter, SubscriptionLedger, is_rate_limited

DATASETS = [
    cov.SHORT_INTEREST, cov.DAILY_SHORT_VOLUME, cov.CAPITAL_FLOW,
    cov.OPTIONS, cov.TAPE, cov.EXTENDED_HOURS, cov.REFERENCE, cov.CALENDARS,
]


# ---------------------------------------------------------------- coverage
@pytest.mark.parametrize("dataset", DATASETS)
def test_no_moomoo_dataset_covers_an_asx_symbol(dataset):
    """This account has no AU quote entitlement at all. Every dataset must
    say so rather than sending a request that returns nothing."""
    result = cov.coverage(dataset, "ZIP.AX")

    assert result.covered is False
    assert result.reason, "an uncovered dataset must explain itself"


@pytest.mark.parametrize("dataset", DATASETS)
def test_every_dataset_covers_a_us_symbol(dataset):
    assert cov.coverage(dataset, "AAPL").covered is True


def test_extended_hours_is_us_only():
    """The SDK's `session`/`extended_time` flags are documented as applying
    to US subscriptions and US history only."""
    assert cov.coverage(cov.EXTENDED_HOURS, "AAPL").covered is True
    assert cov.coverage(cov.EXTENDED_HOURS, "HK.00700").covered is False


def test_short_interest_covers_us_and_hk_but_not_the_mainland():
    assert cov.coverage(cov.SHORT_INTEREST, "AAPL").covered is True
    assert cov.coverage(cov.SHORT_INTEREST, "HK.00700").covered is True
    assert cov.coverage(cov.SHORT_INTEREST, "SH.600000").covered is False


def test_a_retired_dataset_is_uncovered_everywhere():
    """`get_holding_change_list` was retired by moomoo's upstream provider.
    Recording it here keeps it a documented absence rather than something
    rediscovered as a bug and retried."""
    for symbol in ("AAPL", "HK.00700", "ZIP.AX"):
        result = cov.coverage(cov.INSTITUTIONAL_HOLDING_CHANGES, symbol)
        assert result.covered is False
        assert "retired" in result.reason


def test_an_uncovered_result_carries_the_detail_key_routes_return():
    """`shorts_routes` already returns `{covered, detail}` and
    `ShortInterest.tsx` renders it -- the contract must not fork."""
    payload = cov.coverage(cov.OPTIONS, "ZIP.AX").as_dict()

    assert payload["covered"] is False
    assert payload["detail"]
    assert "detail" not in cov.coverage(cov.OPTIONS, "AAPL").as_dict()


# ------------------------------------------------------------ rate limiter
def test_the_window_rolls_rather_than_resetting():
    """Clearing the window instead of pruning it would let the next burst go
    straight out after one sleep, while the server still counted the last."""
    limiter = RateLimiter(3, 0.5)
    started = time.monotonic()
    for _ in range(4):
        limiter.acquire()

    assert time.monotonic() - started >= 0.5


def test_a_limiter_under_its_budget_does_not_block():
    limiter = RateLimiter(5, 10.0)
    started = time.monotonic()
    for _ in range(5):
        limiter.acquire()

    assert time.monotonic() - started < 0.1


def test_rate_limit_refusals_are_recognised_by_message():
    """There is no error code for it -- the message is all the gateway gives."""
    assert is_rate_limited("request failed due to high frequency. Maximum 10 times per 30 seconds")
    assert not is_rate_limited("no such code")


# -------------------------------------------------------- subscription LRU
def test_the_ledger_evicts_the_oldest_subscription_over_budget():
    """`sub_quota` is 300 and a subscription lives until dropped, so a page
    that polls the order book leaks the budget away without this."""
    released = []
    ledger = SubscriptionLedger(budget=2)
    for code in ("A", "B", "C"):
        ledger.note(code, "TICKER", lambda c, s: released.append(c))

    assert released == ["A"]
    assert [s.code for s in ledger.live()] == ["B", "C"]


def test_re_noting_a_subscription_refreshes_it_rather_than_duplicating():
    released = []
    ledger = SubscriptionLedger(budget=2)
    for code in ("A", "B", "A", "C"):
        ledger.note(code, "TICKER", lambda c, s: released.append(c))

    # A was used most recently of the first two, so B is the one to go.
    assert released == ["B"]
    assert len(ledger) == 2


def test_a_failing_unsubscribe_does_not_break_the_ledger():
    """The gateway may already have dropped it. Losing the callback must not
    leave the ledger thinking the slot is still held."""
    def boom(code, subtype):
        raise RuntimeError("gateway gone")

    ledger = SubscriptionLedger(budget=1)
    ledger.note("A", "TICKER", boom)
    ledger.note("B", "TICKER", boom)

    assert [s.code for s in ledger.live()] == ["B"]


# ------------------------------------------------------------ normalisation
def test_the_sdks_placeholder_does_not_survive_as_data():
    """`'N/A'` in a numeric column makes it object dtype, and then a
    comparison against it quietly succeeds instead of raising."""
    frame = pd.DataFrame([{"oi": "N/A", "iv": "45.5"}, {"oi": "12", "iv": "N/A"}])

    out = numeric(frame, ["oi", "iv"])

    assert str(out["oi"].dtype) == "float64"
    assert str(out["iv"].dtype) == "float64"
    assert out["oi"].isna().iloc[0]


def test_scrub_makes_a_value_json_safe():
    assert scrub(np.int64(7)) == 7
    assert scrub(float("nan")) is None
    assert scrub(float("inf")) is None
    assert scrub("N/A") is None
    assert scrub("AAPL") == "AAPL"


def test_a_dict_of_scalars_is_one_record():
    """An analyst consensus comes back as a bare dict, not a frame."""
    assert as_frame({"highest": 400.0, "average": 347.98, "lowest": 245.0}).shape == (1, 3)


def test_a_dict_wrapping_a_frame_is_unwrapped():
    """Several option calls return `{'event_list': <frame>}`."""
    payload = {"event_list": pd.DataFrame([{"a": 1}, {"a": 2}])}

    assert len(as_frame(payload)) == 2
    assert len(as_frame({"next_key": "x", "structure_list": [{"a": 1}]}, key="structure_list")) == 1


def test_a_three_value_reply_unpacks():
    """`get_option_market_statistic` returns three values where nearly
    everything else returns two -- blind unpacking raises."""
    ret, data = unpack((0, "frame", "extra"))

    assert ret == 0
    assert data == ("frame", "extra")


def test_records_are_json_safe():
    frame = pd.DataFrame([{"a": np.float64("nan"), "b": np.int64(3), "c": "N/A"}])

    assert records(frame) == [{"a": None, "b": 3, "c": None}]


def test_an_empty_payload_is_an_empty_frame_not_a_crash():
    assert as_frame(None).empty
    assert as_frame({}).empty
    assert records(pd.DataFrame()) == []


# ------------------------------------------------------------------ options
def test_iv_rank_and_percentile_are_carried_separately():
    """They answer different questions and are routinely swapped: rank is
    position in the 52-week range, percentile is the share of days lower."""
    from market_lab.data.moomoo_options import underlying_overview

    class Ctx:
        def get_option_underlying_overview(self, codes):
            return 0, pd.DataFrame([{
                "code": "US.NFLX", "iv": 45.589, "iv_rank": 64.302,
                "iv_percentile": 84.127, "hv_30d": 38.411,
                "call_volume": 180812, "put_volume": 117162,
                "call_open_interest": 2499832, "put_open_interest": 2283221,
            }])

    out = underlying_overview(Ctx(), "US.NFLX")

    assert out["iv_rank"] != out["iv_percentile"]
    assert out["iv_minus_hv30"] == pytest.approx(7.18, abs=0.01)
    assert out["put_call_volume_ratio"] == pytest.approx(0.648, abs=0.001)
    assert out["put_call_oi_ratio"] == pytest.approx(0.913, abs=0.001)


def test_a_zero_call_side_does_not_divide_by_zero():
    """A thinly traded name can have no calls at all."""
    from market_lab.data.moomoo_options import underlying_overview

    class Ctx:
        def get_option_underlying_overview(self, codes):
            return 0, pd.DataFrame([{
                "code": "US.X", "iv": 20.0, "call_volume": 0, "put_volume": 5,
                "call_open_interest": 10, "put_open_interest": 3,
            }])

    assert underlying_overview(Ctx(), "US.X")["put_call_volume_ratio"] is None


def test_a_snapshot_of_many_contracts_is_batched():
    """The gateway caps a snapshot at 400 codes and a multi-expiry chain
    passes that easily. Batching here means no caller has to remember."""
    from market_lab.data.moomoo_options import option_snapshot

    seen = []

    class Ctx:
        def get_market_snapshot(self, codes):
            seen.append(len(codes))
            return 0, pd.DataFrame([{"code": c} for c in codes])

    option_snapshot(Ctx(), [f"US.X{i}" for i in range(450)])

    assert len(seen) > 1
    assert max(seen) <= 200
