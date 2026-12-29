"""Which names of a backtest hold too few bars, before it runs
(REQ-STRAT-CAT-16)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest

from stonks.backtest import short_history as module
from stonks.backtest.short_history import short_history
from stonks.core.interval import Interval

START, END = date(2025, 1, 1), date(2025, 12, 31)


class _Lake:
    def __init__(self, **counts):
        self.counts = counts

    def bar_coverage(self, tickers, interval, start, end):
        rows = [(t, *self.counts[t]) for t in tickers if t in self.counts]
        return pd.DataFrame(rows, columns=["ticker", "n_window", "n_before"])


@pytest.fixture(autouse=True)
def _needs(monkeypatch):
    monkeypatch.setattr(module, "required_history", lambda strategy: strategy.needs)
    monkeypatch.setattr(module, "strategy_interval", lambda strategy, interval: interval)


def _check(lake, names, needs=100):
    return short_history(SimpleNamespace(needs=needs), lake, names, Interval.DAY_1, START, END)


def test_names_that_never_trade_and_names_that_wait_are_told_apart():
    lake = _Lake(NEVER=(60, 39), JUST=(1, 99), WAITS=(250, 98), FULL=(250, 400))
    found = _check(lake, ["NEVER", "JUST", "WAITS", "FULL", "NEVER"])
    assert found is not None
    assert (found.never, found.late) == (("NEVER",), ("WAITS",))
    assert found.as_params() == {
        "required": 100,
        "interval": "1d",
        "start": "2025-01-01",
        "end": "2025-12-31",
        "never": ["NEVER"],
        "n_never": 1,
        "late": ["WAITS"],
        "n_late": 1,
    }


def test_nothing_to_say_or_too_many_names_to_count(monkeypatch):
    lake = _Lake(FULL=(250, 400), NEVER=(5, 5))
    assert _check(lake, ["FULL"]) is None
    assert _check(lake, ["NEVER"], needs=1) is None
    assert _check(lake, []) is None
    monkeypatch.setattr(module, "MAX_CHECKED_NAMES", 1)
    assert _check(lake, ["FULL", "NEVER"]) is None


def test_the_job_lists_a_few_names_and_counts_them_all():
    names = [f"N{i}" for i in range(9)]
    params = _check(_Lake(**dict.fromkeys(names, (1, 1))), names).as_params()
    assert params["never"] == names[:5] and params["n_never"] == 9
