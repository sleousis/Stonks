"""Every data source keeps one contract (REQ-DATA-SRC-15, P12, P43).

The sources come from their package and the methods from the seam, so a new
source or a new method is tested with no list to edit. A source needs one
file of recorded answers (``tests/contract/sources/<source_id>.py``) and
fails here until it has one.

The contract:

- a method gives rows of the type the seam names, or says
  :class:`UnsupportedCapabilityError`;
- rows are for the ticker, day range and source that were asked;
- numbers are finite, times are UTC, currencies are three capitals (a minor
  unit has its own code: ``GBX``, ``ZAC``, ``ILA``);
- daily prices are as traded and ``adj_close`` carries splits and dividends;
- an answer with nothing in it is no rows, and never an error;
- a refused connection or an unreadable answer is an error the ingest
  pipeline skips one ticker for, and never "no rows".
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd
import pytest
from pydantic import BaseModel

from stonks.core.interval import Interval
from stonks.fx.rates import MINOR_UNITS
from stonks.ingest.pipeline import _SOFT_FAIL_EXCEPTIONS as SOFT_FAILS
from stonks.ingest.sources.base import UnsupportedCapabilityError
from stonks.ingest.sources.registry import SOURCE_IDS
from tests.contract.sources.kit import (
    arguments,
    ask,
    capabilities,
    case_for,
    declared_row,
    may_be_none,
    overridden,
    rows_of,
    serves,
    source_classes,
)

SOURCES = source_classes()
#: Every method a source defines itself.
OWN = [(s, m) for s, cls in sorted(SOURCES.items()) for m in capabilities() if overridden(cls, m)]
SERVED = [(s, m) for s, m in OWN if serves(s, m)]
#: The methods a source refuses, its own and the seam's.
REFUSED = [(s, m) for s in sorted(SOURCES) for m in capabilities() if (s, m) not in SERVED]
_CURRENCY = re.compile(r"^[A-Z]{3}$")
#: The columns that hold the day a row is about, for the range check.
_DAY = ("date", "observation_date", "filing_date", "as_of", "timestamp", "known_at")


def _recorded(source_id: str, method: str) -> list[Any]:
    case = case_for(source_id)
    return list(rows_of(ask(case.make("recorded"), case, method)))


def test_every_source_the_app_builds_is_covered() -> None:
    assert set(SOURCE_IDS) <= set(SOURCES)


@pytest.mark.parametrize(("source_id", "method"), REFUSED)
def test_what_a_source_does_not_serve_is_no_rows_or_says_so(source_id: str, method: str) -> None:
    """One error for "not offered" across sources, or the seam's empty default."""
    case = case_for(source_id)
    try:
        answer = ask(case.make("recorded"), case, method)
    except UnsupportedCapabilityError:
        return
    if method not in {"fetch_metadata_parts", "fetch_company_data"}:
        assert not overridden(SOURCES[source_id], method)
        assert answer is None or not list(rows_of(answer)) or method == "list_symbols"


@pytest.mark.parametrize(("source_id", "method"), SERVED)
def test_rows_have_the_type_the_seam_names(source_id: str, method: str) -> None:
    case = case_for(source_id)
    answer = ask(case.make("recorded"), case, method)
    items = answer if isinstance(answer, list) else [answer]
    assert list(rows_of(answer)), f"{source_id} answered {method} with nothing: record an answer"
    assert all(isinstance(item, declared_row(method)) for item in items)


@pytest.mark.parametrize(("source_id", "method"), SERVED)
def test_values_are_finite_utc_and_in_a_known_currency_code(source_id: str, method: str) -> None:
    bad: list[str] = []
    for row in _recorded(source_id, method):
        if not isinstance(row, BaseModel):
            continue
        for name, value in vars(row).items():
            where = f"{type(row).__name__}.{name}={value!r}"
            if isinstance(value, float) and not math.isfinite(value):
                bad.append(where)
            if isinstance(value, datetime) and value.utcoffset() not in (None, timedelta(0)):
                bad.append(where)
            if name == "currency" or name.endswith("_currency"):
                bad += [where] if value is not None and not _CURRENCY.match(str(value)) else []
    assert not bad, bad[:5]


@pytest.mark.parametrize(("source_id", "method"), SERVED)
def test_rows_are_what_was_asked_for(source_id: str, method: str) -> None:
    asked = arguments(case_for(source_id), method)
    rows = [r for r in _recorded(source_id, method) if isinstance(r, BaseModel)]
    for row in rows:
        values = vars(row)
        if "ticker" in asked and "ticker" in values:
            assert values["ticker"] == asked["ticker"]
        if "source" in values:
            assert values["source"] == source_id
        if "since" in asked:
            day = next((values[c] for c in _DAY if values.get(c) is not None), None)
            assert day is not None, f"{type(row).__name__} has no day column"
            day = day.date() if isinstance(day, datetime) else day
            assert day >= asked["since"]
            assert "until" not in asked or day <= asked["until"]


@pytest.mark.parametrize("mode", ["down", "garbage", "refusal"])
@pytest.mark.parametrize(("source_id", "method"), SERVED)
def test_a_failed_request_is_never_an_empty_answer(source_id: str, method: str, mode: Any) -> None:
    case = case_for(source_id)
    source = case.make(mode)
    try:
        answer = ask(source, case, method)
    except SOFT_FAILS:
        return
    # a list the source holds itself needs no request
    assert answer == ask(case.make("recorded"), case, method), (
        f"{source_id}.{method} answered {answer!r} without reaching the vendor"
    )


@pytest.mark.parametrize(("source_id", "method"), SERVED)
def test_an_empty_answer_is_no_rows(source_id: str, method: str) -> None:
    case = case_for(source_id)
    answer = ask(case.make("empty"), case, method)
    assert answer is not None or may_be_none(method)
    if isinstance(answer, pd.DataFrame):
        assert answer.empty
    if isinstance(answer, list):
        assert answer == [] or answer == ask(case.make("down"), case, method)


@pytest.mark.parametrize("source_id", [s for s, m in SERVED if m == "fetch_trades"])
def test_trades_are_in_order_and_inside_the_window_asked_for(source_id: str) -> None:
    case = case_for(source_id)
    asked = arguments(case, "fetch_trades")
    trades = ask(case.make("recorded"), case, "fetch_trades")
    assert list(trades.columns) == ["timestamp", "price", "size", "seq"]
    assert trades["timestamp"].is_monotonic_increasing
    assert trades["timestamp"].min() >= asked["start"].replace(tzinfo=None)
    assert trades["timestamp"].max() < asked["end"].replace(tzinfo=None)
    assert (trades[["price", "size"]] > 0).all(axis=None)


# ---- bars ----------------------------------------------------------------------------


@pytest.mark.parametrize("source_id", [s for s, m in SERVED if m == "fetch_intraday_bars"])
@pytest.mark.parametrize("interval", Interval.STANDARD, ids=lambda i: i.code)
def test_a_bar_size_a_source_lacks_costs_one_ticker_not_the_run(
    source_id: str, interval: Interval
) -> None:
    case = case_for(source_id)
    try:
        bars = ask(case.make("recorded"), case, "fetch_intraday_bars", interval=interval)
    except SOFT_FAILS:
        return
    stamps = [b.timestamp for b in bars]
    assert stamps == sorted(set(stamps))


DAILY = [s for s, m in SERVED if m == "fetch_prices"]


@pytest.mark.parametrize("source_id", DAILY)
def test_daily_prices_are_as_traded_and_adj_close_is_adjusted(source_id: str) -> None:
    """Apple split 4 for 1 on 2020-08-31: it closed at 499.23 the session
    before, and at 129.04 on the day."""
    bars = {b.date: b for b in _recorded(source_id, "fetch_prices")}
    assert list(bars) == sorted(bars)
    before, after = bars[date(2020, 8, 28)], bars[date(2020, 8, 31)]
    assert before.close == pytest.approx(499.23, abs=0.01)
    assert after.close == pytest.approx(129.04, abs=0.01)
    assert before.open == pytest.approx(504.05, abs=0.01)
    ratio = (before.adj_close / before.close) / (after.adj_close / after.close)
    assert ratio == pytest.approx(0.25, abs=0.001)


@pytest.mark.parametrize("source_id", DAILY)
def test_volume_is_as_traded_like_the_prices(source_id: str) -> None:
    """46.9 million Apple shares changed hands the session before the split."""
    bars = {b.date: b for b in _recorded(source_id, "fetch_prices")}
    assert bars[date(2020, 8, 28)].volume == pytest.approx(46_907_479, rel=0.01)


@pytest.mark.parametrize("source_id", [s for s in DAILY if (s, "fetch_metadata") in SERVED])
def test_splits_are_new_shares_per_old_on_the_first_day_at_the_new_price(source_id: str) -> None:
    case = case_for(source_id)
    bundle = case.make("recorded").fetch_metadata("AAPL.US")
    assert {s.date: s.ratio for s in bundle.splits}[date(2020, 8, 31)] == 4.0


def test_a_minor_unit_has_the_same_code_from_every_source() -> None:
    """Yahoo writes pence as ``GBp``. Upper-cased that is pounds, a hundred
    times too much, so an adapter gives the lake's own code."""
    source = case_for("yahoo").make("recorded")
    codes = {
        t: source.fetch_metadata(t).profile.currency for t in ("VOD.LSE", "NPN.JSE", "TEVA.TA")
    }
    assert codes == {"VOD.LSE": "GBX", "NPN.JSE": "ZAC", "TEVA.TA": "ILA"}
    assert set(codes.values()) <= set(MINOR_UNITS)
