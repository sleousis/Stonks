"""REQ-LEAD-LIB-8: strategies with the same rules, or with daily test returns
correlated above 0.95 over at least 250 shared days, fold under one entry."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import pytest

from stonks.app.strategy_twins import (
    TWIN_CORRELATION,
    TWIN_MIN_DAYS,
    TwinCandidate,
    daily_test_returns,
    find_twins,
    rules_key,
    stored_test_returns,
)

RULE = "stonks.strategies.rule_based:RuleStrategy"


def _days(n: int, start: date = date(2024, 1, 2)) -> list[date]:
    return [start + timedelta(days=i) for i in range(n)]


def _series(seed: int, n: int) -> np.ndarray:
    return np.random.default_rng(seed).normal(0.0005, 0.01, n)


def _candidate(sid: str, returns=None, *, class_path="pkg:Momentum", params=None):
    return TwinCandidate(
        strategy_id=sid,
        class_path=class_path,
        params=params
        if params is not None
        else {"lookback": int(sid[-1]) if sid[-1].isdigit() else 0},
        returns=returns or {},
    )


def _spec(**over):
    spec = {
        "version": 1,
        "name": "Mine",
        "description": "",
        "hypothesis": "Trend",
        "rank": {"by": "x"},
    }
    return {"spec": spec | over}


def test_the_same_rules_fold_whatever_the_words_say():
    a = _candidate("a", class_path=RULE, params=_spec())
    b = _candidate("b", class_path=RULE, params=_spec(name="Copy", hypothesis="Other words"))
    got = find_twins([a, b])
    assert set(got) == {"b"}
    assert got["b"].strategy_id == "a" and got["b"].reason == "same_rules"
    assert got["b"].correlation is None


def test_different_rules_or_classes_stay_apart():
    a = _candidate("a", class_path=RULE, params=_spec())
    b = _candidate("b", class_path=RULE, params=_spec(rank={"by": "y"}))
    c = _candidate("c", class_path="pkg:Other", params=_spec())
    assert find_twins([a, b, c]) == {}
    assert rules_key(RULE, _spec()) != rules_key(RULE, _spec(rank={"by": "y"}))


def test_returns_correlated_above_the_line_over_enough_days_fold():
    days = _days(TWIN_MIN_DAYS)
    base = _series(1, TWIN_MIN_DAYS)
    close = base + _series(2, TWIN_MIN_DAYS) * 0.05
    a = _candidate("a1", dict(zip(days, base, strict=True)))
    b = _candidate("b2", dict(zip(days, close, strict=True)))
    got = find_twins([a, b])
    assert got["b2"].strategy_id == "a1" and got["b2"].reason == "correlated"
    assert got["b2"].correlation is not None and got["b2"].correlation > TWIN_CORRELATION
    assert got["b2"].shared_days == TWIN_MIN_DAYS


def test_one_day_short_of_the_window_never_folds():
    n = TWIN_MIN_DAYS - 1
    days = _days(n)
    base = _series(1, n)
    a = _candidate("a1", dict(zip(days, base, strict=True)))
    b = _candidate("b2", dict(zip(days, base * 1.01, strict=True)))
    assert find_twins([a, b]) == {}


def test_only_shared_days_count():
    base = _series(1, TWIN_MIN_DAYS + 100)
    days = _days(TWIN_MIN_DAYS + 100)
    a = _candidate("a1", dict(zip(days[:TWIN_MIN_DAYS], base[:TWIN_MIN_DAYS], strict=True)))
    # 200 of b's days overlap a's: too few, however alike they are
    b = _candidate("b2", dict(zip(days[50:], base[50:], strict=True)))
    assert find_twins([a, b]) == {}


def test_a_correlation_at_or_under_the_line_stays_apart():
    days = _days(TWIN_MIN_DAYS)
    base = _series(1, TWIN_MIN_DAYS)
    loose = 0.9 * base + _series(3, TWIN_MIN_DAYS) * 0.6
    corr = float(np.corrcoef(base, loose)[0, 1])
    assert corr < TWIN_CORRELATION
    a = _candidate("a1", dict(zip(days, base, strict=True)))
    b = _candidate("b2", dict(zip(days, loose, strict=True)))
    assert find_twins([a, b]) == {}


def test_a_flat_series_never_folds():
    days = _days(TWIN_MIN_DAYS)
    a = _candidate("a1", dict.fromkeys(days, 0.0))
    b = _candidate("b2", dict.fromkeys(days, 0.0))
    assert find_twins([a, b]) == {}


def test_each_entry_folds_under_the_first_listed_one_it_is_almost_the_same_as():
    """The list order decides the entry the others fold under, and an entry
    folds only under one it is itself almost the same as: no chains."""
    days = _days(TWIN_MIN_DAYS)
    base = _series(1, TWIN_MIN_DAYS)
    near = base + _series(2, TWIN_MIN_DAYS) * 0.25  # close to base
    far = near + _series(4, TWIN_MIN_DAYS) * 0.25  # close to near, not to base
    assert np.corrcoef(base, near)[0, 1] > TWIN_CORRELATION
    assert np.corrcoef(near, far)[0, 1] > TWIN_CORRELATION
    assert np.corrcoef(base, far)[0, 1] <= TWIN_CORRELATION
    a = _candidate("a1", dict(zip(days, base, strict=True)))
    b = _candidate("b2", dict(zip(days, near, strict=True)))
    c = _candidate("c3", dict(zip(days, far, strict=True)))
    got = find_twins([a, b, c])
    assert got["b2"].strategy_id == "a1"
    assert "c3" not in got  # its only twin is folded, so it leads its own entry
    assert find_twins([b, a])["a1"].strategy_id == "b2"


def test_daily_test_returns_keep_one_close_a_day():
    stamps = [
        datetime(2024, 1, 2, 15),
        datetime(2024, 1, 2, 21),
        datetime(2024, 1, 3, 21),
        datetime(2024, 1, 4, 21),
    ]
    got = daily_test_returns(stamps, [100.0, 110.0, 121.0, 0.0])
    assert got["days"] == ["2024-01-03", "2024-01-04"]
    assert got["returns"] == pytest.approx([0.1, -1.0])
    assert daily_test_returns([], []) == {"days": [], "returns": []}


def test_stored_test_returns_read_back_and_refuse_bad_shapes():
    stored = {"test_returns": {"days": ["2024-01-03", "2024-01-04"], "returns": [0.1, None]}}
    assert stored_test_returns(stored) == {date(2024, 1, 3): 0.1}
    assert stored_test_returns({}) == {}
    assert stored_test_returns({"test_returns": {"days": ["x"], "returns": [1.0]}}) == {}
    assert stored_test_returns({"test_returns": {"days": ["2024-01-03"], "returns": []}}) == {}
