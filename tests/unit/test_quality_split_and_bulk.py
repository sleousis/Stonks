"""Split cross-check (REQ-DATA-ADJ-5) and the cross-sectional stale bulk
day (REQ-DATA-QUAL-14)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.ingest.quality import BarQualityChecker, previous_closes, stale_bulk_day
from stonks.ingest.quality_config import DataQualityConfig

D1 = Interval.DAY_1


def _frame(closes, *, start=date(2025, 1, 1), ticker="AAA.US"):
    rows = []
    for i, c in enumerate(closes):
        rows.append(
            {
                "ticker": ticker,
                "timestamp": pd.Timestamp(start + timedelta(days=i)),
                "open": c,
                "high": c * 1.01,
                "low": c * 0.99,
                "close": c,
                "adj_close": c,
                "volume": 1000,
            }
        )
    return pd.DataFrame(rows)


def _walk(n, seed=3, start=100.0, vol=0.01):
    rng = np.random.default_rng(seed)
    return list(start * np.exp(np.cumsum(rng.normal(0, vol, n))))


def _warnings(result, code):
    return [w for w in result.warnings if w.code == code]


# ---- REQ-DATA-ADJ-5: split calendar vs price jumps ------------------------------


def test_a_recorded_split_with_its_price_jump_is_not_flagged():
    closes = _walk(30)
    frame = _frame(closes[:20] + [c / 4 for c in closes[20:]])
    splits = pd.DataFrame([{"ex_date": frame.loc[20, "timestamp"].date(), "ratio": 4.0}])
    result = BarQualityChecker().check(frame, interval=D1, splits=splits)
    assert not _warnings(result, "unconfirmed_split")
    assert not _warnings(result, "unrecorded_split")


def test_a_recorded_split_with_no_price_jump_is_flagged():
    frame = _frame(_walk(30))
    ex_date = frame.loc[20, "timestamp"].date()
    splits = pd.DataFrame([{"ex_date": ex_date, "ratio": 4.0}])
    result = BarQualityChecker().check(frame, interval=D1, splits=splits)
    flagged = _warnings(result, "unconfirmed_split")
    assert len(flagged) == 1
    assert flagged[0].ticker == "AAA.US"
    assert ex_date.isoformat() in flagged[0].detail


def test_a_jump_matching_a_common_ratio_with_no_split_record_is_flagged():
    closes = _walk(30)
    frame = _frame(closes[:20] + [c / 2 for c in closes[20:]])
    result = BarQualityChecker().check(frame, interval=D1)
    flagged = _warnings(result, "unrecorded_split")
    assert len(flagged) == 1
    assert "ratio 2" in flagged[0].detail


def test_a_reverse_split_jump_with_no_record_is_flagged():
    closes = _walk(30)
    frame = _frame(closes[:20] + [c * 10 for c in closes[20:]])
    result = BarQualityChecker().check(frame, interval=D1)
    assert len(_warnings(result, "unrecorded_split")) == 1


def test_a_large_move_that_matches_no_split_ratio_is_not_a_split():
    closes = _walk(30)
    frame = _frame(closes[:20] + [c * 0.62 for c in closes[20:]])  # -38%: no common ratio
    result = BarQualityChecker().check(frame, interval=D1)
    assert not _warnings(result, "unrecorded_split")


def test_split_checks_judge_only_the_batch_not_stored_history():
    closes = _walk(40)
    history = _frame(closes[:20] + [c / 2 for c in closes[20:30]])
    frame = _frame([c / 2 for c in closes[30:]], start=date(2025, 1, 31))
    result = BarQualityChecker().check(frame, interval=D1, history=history)
    assert not _warnings(result, "unrecorded_split")


def test_split_checks_skip_non_equity_and_can_be_turned_off():
    closes = _walk(30)
    frame = _frame(closes[:20] + [c / 2 for c in closes[20:]])
    off = BarQualityChecker(DataQualityConfig(split_check_asset_classes=[]))
    assert not _warnings(off.check(frame, interval=D1), "unrecorded_split")
    bond = BarQualityChecker().check(frame, interval=D1, asset_class="bond")
    assert not _warnings(bond, "unrecorded_split")


# ---- REQ-DATA-QUAL-14: a bulk day that repeats yesterday ---------------------------


def _day(closes: dict[str, float]) -> pd.DataFrame:
    return pd.DataFrame({"ticker": list(closes), "close": list(closes.values())})


def test_a_bulk_day_with_most_closes_unchanged_is_flagged():
    prev = {f"T{i}.US": 10.0 + i for i in range(100)}
    today = dict(prev)
    for i in range(10):  # only 10% moved
        today[f"T{i}.US"] += 0.5
    cfg = DataQualityConfig(stale_bulk_share=0.8, stale_bulk_min_tickers=50)
    flag = stale_bulk_day("US", date(2025, 3, 4), _day(today), prev, cfg)
    assert flag is not None
    assert flag.code == "stale_bulk_day"
    assert flag.ticker == "US"
    assert flag.count == 90


def test_a_normal_bulk_day_is_not_flagged():
    prev = {f"T{i}.US": 10.0 + i for i in range(100)}
    today = {t: c * 1.01 for t, c in prev.items()}
    for i in range(30):  # illiquid names do sit still
        today[f"T{i}.US"] = prev[f"T{i}.US"]
    assert stale_bulk_day("US", date(2025, 3, 4), _day(today), prev, DataQualityConfig()) is None


def test_too_few_compared_tickers_are_not_judged():
    prev = {f"T{i}.US": 10.0 for i in range(10)}
    cfg = DataQualityConfig(stale_bulk_min_tickers=50)
    assert stale_bulk_day("US", date(2025, 3, 4), _day(prev), prev, cfg) is None


def test_the_rule_can_be_turned_off():
    prev = {f"T{i}.US": 10.0 for i in range(100)}
    cfg = DataQualityConfig(stale_bulk_share=None)
    assert stale_bulk_day("US", date(2025, 3, 4), _day(prev), prev, cfg) is None


def test_previous_closes_reads_the_last_stored_close_before_the_day(lake):
    frame = pd.DataFrame(
        {
            "ticker": ["A.US", "A.US", "B.US"],
            "timestamp": pd.to_datetime(["2025-03-01", "2025-03-03", "2025-03-04"]),
            "interval": ["1d"] * 3,
            "open": [1.0, 2.0, 3.0],
            "high": [1.0, 2.0, 3.0],
            "low": [1.0, 2.0, 3.0],
            "close": [1.0, 2.0, 3.0],
            "adj_close": [1.0, 2.0, 3.0],
            "volume": [1, 1, 1],
        }
    )
    lake.bar_store.upsert(frame)
    got = previous_closes(lake, ["A.US", "B.US", "C.US"], date(2025, 3, 4))
    assert got == {"A.US": 2.0}


@pytest.mark.parametrize("share", [0.0, 1.5])
def test_the_share_must_be_a_fraction(share):
    with pytest.raises(ValueError):
        DataQualityConfig(stale_bulk_share=share)


def test_naive_datetime_days_are_accepted():
    prev = {f"T{i}.US": 10.0 for i in range(100)}
    flag = stale_bulk_day("US", datetime(2025, 3, 4), _day(prev), prev, DataQualityConfig())
    assert flag is not None and flag.count == 100
