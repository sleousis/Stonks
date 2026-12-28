"""Share volume on the one stored basis: as traded (REQ-DATA-ADJ).

The recorded answers in ``tests/fixtures/eodhd/split_windows.json`` show the
fault: before a split EODHD sends the close as traded, and the volume already
in the shares of after the split. Close times volume is then too high by the
split ratio."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import requests

from stonks.core.corporate_actions import Split
from stonks.features.price_adjustment import later_split_ratio
from stonks.ingest.schemas import IntradayBar, RawPriceBar
from stonks.ingest.share_volume import applied_splits, volume_as_traded
from stonks.ingest.sources.eodhd import (
    EodhdDataSource,
    EodhdFreeTierError,
    parse_bulk_eod_response,
    parse_intraday_response,
    parse_prices_response,
)

RECORDED = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "eodhd" / "split_windows.json").read_text("utf-8")
)

#: What the exchanges reported for the day before each split.
LAST_DAY_BEFORE = {
    "AAPL.US": (date(2020, 8, 28), 46_907_479, 4),
    "AMZN.US": (date(2022, 6, 3), 4_880_166, 20),
    "TSLA.US": (date(2022, 8, 24), 19_086_590, 3),
}


class _Response:
    def __init__(self, payload: Any, status: int = 200) -> None:
        self.status_code = status
        self._payload = payload
        self.text = payload if isinstance(payload, str) else json.dumps(payload)
        self.headers: dict[str, str] = {}

    def json(self) -> Any:
        if isinstance(self._payload, str):
            raise ValueError("not JSON")
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)  # type: ignore[arg-type]


class _Session:
    """Answers each path with its payload and notes what was asked."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.asked: list[tuple[str, dict[str, str]]] = []

    def get(self, url: str, params: dict[str, str], timeout: int) -> _Response:
        path = url.split("/api", 1)[1]
        self.asked.append((path, {k: v for k, v in params.items() if k != "api_token"}))
        answer = self.answers.get(path, [])
        if isinstance(answer, _Response):
            return answer
        if callable(answer):
            answer = answer(params)
        return _Response(answer)

    @property
    def paths(self) -> list[str]:
        return [path for path, _ in self.asked]


def _source(answers: dict[str, Any]) -> tuple[EodhdDataSource, _Session]:
    session = _Session(answers)
    return EodhdDataSource(api_key="k", session=session, max_retries=1), session  # type: ignore[arg-type]


def _recorded(ticker: str) -> tuple[EodhdDataSource, _Session]:
    held = RECORDED[ticker]
    return _source({f"/eod/{ticker}": held["eod"], f"/splits/{ticker}": held["splits"]})


# ---- the fault, on recorded answers ---------------------------------------------------


@pytest.mark.parametrize("ticker", sorted(LAST_DAY_BEFORE))
def test_the_vendor_volume_is_in_post_split_shares(ticker: str) -> None:
    day, traded, ratio = LAST_DAY_BEFORE[ticker]
    rows = {r.date: r for r in parse_prices_response(ticker, RECORDED[ticker]["eod"])}
    assert rows[day].volume == pytest.approx(traded * ratio, rel=1e-6)
    assert rows[day].volume_basis == "split_adjusted"


@pytest.mark.parametrize("ticker", sorted(LAST_DAY_BEFORE))
def test_fetch_prices_returns_the_volume_as_traded(ticker: str) -> None:
    day, traded, _ = LAST_DAY_BEFORE[ticker]
    source, _session = _recorded(ticker)

    rows = {r.date: r for r in source.fetch_prices(ticker)}

    assert rows[day].volume == pytest.approx(traded, abs=1)
    assert {r.volume_basis for r in rows.values()} == {"as_traded"}


@pytest.mark.parametrize("ticker", sorted(LAST_DAY_BEFORE))
def test_dollar_volume_does_not_jump_at_a_split(ticker: str) -> None:
    source, _session = _recorded(ticker)
    split_day = date.fromisoformat(RECORDED[ticker]["splits"][-1]["date"])
    rows = list(source.fetch_prices(ticker))

    def money(before: bool) -> float:
        picked = [r for r in rows if (r.date < split_day) is before]
        return float(np.median([(r.close or 0) * (r.volume or 0) for r in picked]))

    assert 0.4 < money(True) / money(False) < 2.5


def test_bars_on_and_after_the_split_keep_their_volume() -> None:
    source, _session = _recorded("AAPL.US")
    sent = {r["date"]: r["volume"] for r in RECORDED["AAPL.US"]["eod"]}
    got = {r.date.isoformat(): r.volume for r in source.fetch_prices("AAPL.US")}
    assert {d: v for d, v in got.items() if d >= "2020-08-31"} == {
        d: v for d, v in sent.items() if d >= "2020-08-31"
    }


def test_two_later_splits_multiply() -> None:
    held = RECORDED["TSLA.US"]
    source, _session = _source(
        {"/eod/TSLA.US": held["eod_before_two_splits"], "/splits/TSLA.US": held["splits"]}
    )
    rows = {r.date: r for r in source.fetch_prices("TSLA.US")}
    # five for one on 2020-08-31, then three for one on 2022-08-25
    assert rows[date(2020, 8, 28)].volume == round(301_217_979 / 15)
    assert rows[date(2020, 8, 31)].volume == round(355_123_588 / 3)


# ---- when the splits are asked for ------------------------------------------------------


def _bar(day: str, close: float, adj: float | None, volume: int | None) -> dict[str, Any]:
    row: dict[str, Any] = {"date": day, "open": close, "high": close, "low": close}
    return {**row, "close": close, "adjusted_close": adj, "volume": volume}


def test_an_answer_nothing_moved_since_costs_one_request() -> None:
    source, session = _source(
        {"/eod/A.US": [_bar("2026-12-21", 10, 10, 100), _bar("2026-12-22", 11, 11, 120)]}
    )
    rows = list(source.fetch_prices("A.US"))
    assert [r.volume for r in rows] == [100, 120]
    assert {r.volume_basis for r in rows} == {"as_traded"}
    assert session.paths == ["/eod/A.US"]


def test_a_quarterly_dividend_costs_no_extra_request() -> None:
    source, session = _source(
        {"/eod/A.US": [_bar("2026-12-21", 10, 9.9, 100), _bar("2026-12-22", 9.9, 9.9, 120)]}
    )
    assert [r.volume for r in source.fetch_prices("A.US")] == [100, 120]
    assert session.paths == ["/eod/A.US"]


def test_many_small_dividends_are_not_taken_for_a_split() -> None:
    """Years of them add up to a large ratio, one small step at a time."""
    bars = [_bar(f"2026-{m:02d}-01", 100, 100 * 0.99 ** (12 - m), 5) for m in range(1, 13)]
    source, session = _source({"/eod/A.US": bars})
    assert {r.volume for r in source.fetch_prices("A.US")} == {5}
    assert session.paths == ["/eod/A.US"]


def test_a_large_dividend_is_looked_up_and_leaves_the_volume() -> None:
    source, session = _source(
        {"/eod/A.US": [_bar("2026-12-21", 10, 9.5, 100), _bar("2026-12-22", 9.5, 9.5, 120)]}
    )
    assert [r.volume for r in source.fetch_prices("A.US")] == [100, 120]
    assert session.paths == ["/eod/A.US", "/splits/A.US"]


def test_crypto_has_no_splits_to_ask_for() -> None:
    source, session = _source({"/eod/BTC-USD.CC": [_bar("2026-12-21", 10, 9, 100)]})
    (row,) = source.fetch_prices("BTC-USD.CC")
    assert row.volume == 100 and row.volume_basis == "as_traded"
    assert session.paths == ["/eod/BTC-USD.CC"]


def test_a_ticker_the_split_list_does_not_know_has_no_splits() -> None:
    source, _session = _source(
        {
            "/eod/A.US": [_bar("2026-12-21", 10, 9.5, 100)],
            "/splits/A.US": _Response("Ticker Not Found.", 404),
        }
    )
    assert [r.volume for r in source.fetch_prices("A.US")] == [100]


def test_a_failed_split_request_fails_the_fetch() -> None:
    """Wrong volume is never stored quietly: the ticker is tried again."""
    source, _session = _source(
        {"/eod/A.US": [_bar("2026-12-21", 10, 5, 100)], "/splits/A.US": _Response("oops", 500)}
    )
    with pytest.raises(requests.HTTPError):
        list(source.fetch_prices("A.US"))


# ---- which splits the answer already holds ------------------------------------------------


def _row(day: str, close: float, adj: float | None, volume: int | None = 1_000) -> RawPriceBar:
    return RawPriceBar(
        ticker="A.US",
        date=date.fromisoformat(day),
        open=close,
        high=close,
        low=close,
        close=close,
        adj_close=adj,
        volume=volume,
        volume_basis="split_adjusted",
    )


def _split(day: str, ratio: float) -> Split:
    return Split("A.US", date.fromisoformat(day), ratio)


def test_a_split_the_vendor_has_not_applied_yet_is_left_alone() -> None:
    """On the split day the list can be ahead of the prices: the adjusted
    close of the day before still equals its close, so its volume is still
    the one that traded."""
    rows = [_row("2026-12-21", 100, 100), _row("2026-12-22", 10, 10)]
    splits = [_split("2026-12-22", 10)]
    assert applied_splits(rows, splits) == []
    assert [r.volume for r in volume_as_traded(rows, splits)] == [1_000, 1_000]


def test_a_split_after_the_last_bar_is_seen_in_its_adjusted_close() -> None:
    rows = [_row("2026-12-21", 100, 10)]
    splits = [_split("2026-12-23", 10)]
    assert applied_splits(rows, splits) == splits
    assert [r.volume for r in volume_as_traded(rows, splits)] == [100]


def test_years_of_dividends_do_not_hide_an_old_split_after_the_last_bar() -> None:
    """A window that ends in 2010, asked for today: one new share for two old
    ones in 2015 doubled the adjusted close, and dividends since took 45% off
    it again. What is left looks like no split at all."""
    rows = [_row("2010-06-01", 10, 11, 500)]
    old = _split("2015-03-02", 0.5)
    today = date(2026, 12, 24)
    assert applied_splits(rows, [old], today=today) == [old]
    assert [r.volume for r in volume_as_traded(rows, [old], today=today)] == [1_000]


def test_a_split_of_today_is_still_measured_behind_an_old_one() -> None:
    """The old split is taken from the list, the one of today only when the
    adjusted close shows it."""
    today = date(2026, 12, 24)
    old, new = _split("2015-03-02", 2), _split("2026-12-24", 10)
    not_yet, applied = [_row("2010-06-01", 100, 50)], [_row("2010-06-01", 100, 5)]
    assert applied_splits(not_yet, [old, new], today=today) == [old]
    assert applied_splits(applied, [old, new], today=today) == [old, new]


def test_a_dividend_on_the_split_day_does_not_hide_the_split() -> None:
    rows = [_row("2026-12-21", 100, 47.5), _row("2026-12-22", 49, 49)]
    assert [r.volume for r in volume_as_traded(rows, [_split("2026-12-22", 2)])] == [500, 1_000]


def test_a_reverse_split_multiplies_the_volume_back() -> None:
    rows = [_row("2026-12-21", 1, 10, 500), _row("2026-12-22", 10, 10, 480)]
    assert [r.volume for r in volume_as_traded(rows, [_split("2026-12-22", 0.1)])] == [5_000, 480]


def test_without_an_adjusted_close_the_split_list_is_believed() -> None:
    rows = [_row("2026-12-21", 100, None), _row("2026-12-22", 10, None)]
    assert [r.volume for r in volume_as_traded(rows, [_split("2026-12-22", 10)])] == [100, 1_000]


def test_a_missing_volume_stays_missing() -> None:
    rows = [_row("2026-12-21", 100, 10, None), _row("2026-12-22", 10, 10)]
    assert [r.volume for r in volume_as_traded(rows, [_split("2026-12-22", 10)])] == [None, 1_000]


def test_volume_as_traded_twice_changes_nothing() -> None:
    rows = [_row("2026-12-21", 100, 10), _row("2026-12-22", 10, 10)]
    splits = [_split("2026-12-22", 10)]
    once = volume_as_traded(rows, splits)
    assert volume_as_traded(once, splits) == once


def test_later_split_ratio_counts_only_splits_after_the_day() -> None:
    days = [date(2020, 1, 1), date(2021, 1, 4), date(2021, 1, 5), date(2023, 1, 1)]
    splits = [_split("2022-06-01", 3), _split("2021-01-05", 5)]
    assert later_split_ratio(days, splits).tolist() == [15, 15, 3, 1]
    assert later_split_ratio(days, []).tolist() == [1, 1, 1, 1]


# ---- the bulk day ---------------------------------------------------------------------------


def _bulk(code: str, close: float, adj: float, volume: int) -> dict[str, Any]:
    row = {"code": code, "date": "2026-12-21", "open": close, "high": close, "low": close}
    return {**row, "close": close, "adjusted_close": adj, "volume": volume}


BULK = "/eod-bulk-last-day/US"
CALENDAR = "/calendar/splits"


def test_a_bulk_day_is_converted_with_one_calendar_request() -> None:
    source, session = _source(
        {
            BULK: [_bulk("A", 100, 10, 1_000), _bulk("B", 50, 49.5, 70), _bulk("C", 5, 5, 60)],
            CALENDAR: {
                "splits": [
                    {"code": "A.US", "split_date": "2026-12-22", "old_shares": 1, "new_shares": 10}
                ]
            },
        }
    )
    rows = {r.ticker: r for r in source.fetch_bulk_eod("US", date(2026, 12, 21))}
    assert {t: r.volume for t, r in rows.items()} == {"A.US": 100, "B.US": 70, "C.US": 60}
    assert {r.volume_basis for r in rows.values()} == {"as_traded"}
    assert session.paths == [BULK, CALENDAR]
    assert session.asked[1][1]["from"] == "2026-12-22"


def test_a_bulk_day_nothing_moved_since_costs_no_extra_request() -> None:
    source, session = _source({BULK: [_bulk("A", 100, 100, 1_000)]})
    (row,) = source.fetch_bulk_eod("US", date(2026, 12, 21))
    assert row.volume == 1_000 and row.volume_basis == "as_traded"
    assert session.paths == [BULK]


def test_a_move_the_calendar_does_not_explain_asks_for_that_ticker() -> None:
    source, session = _source(
        {
            BULK: [_bulk("A", 100, 10, 1_000), _bulk("B", 50, 49.5, 70)],
            CALENDAR: {"splits": []},
            "/splits/A.US": [{"date": "2026-12-22", "split": "10.000000/1.000000"}],
        }
    )
    rows = {r.ticker: r.volume for r in source.fetch_bulk_eod("US", date(2026, 12, 21))}
    assert rows == {"A.US": 100, "B.US": 70}
    assert session.paths == [BULK, CALENDAR, "/splits/A.US"]


def test_a_plan_without_the_calendar_asks_per_ticker() -> None:
    source, session = _source(
        {
            BULK: [_bulk("A", 1, 10, 100), _bulk("B", 50, 49.5, 70)],
            CALENDAR: _Response("Forbidden. Please contact support", 403),
            "/splits/A.US": [{"date": "2026-12-22", "split": "1.000000/10.000000"}],
        }
    )
    rows = {r.ticker: r.volume for r in source.fetch_bulk_eod("US", date(2026, 12, 21))}
    assert rows == {"A.US": 1_000, "B.US": 70}
    assert "/splits/B.US" not in session.paths


def test_the_free_plan_still_refuses_the_bulk_day() -> None:
    source, _session = _source({BULK: _Response("Forbidden", 403)})
    with pytest.raises(EodhdFreeTierError):
        source.fetch_bulk_eod("US", date(2026, 12, 21))


def test_bulk_rows_are_labelled_until_converted() -> None:
    (row,) = parse_bulk_eod_response("US", [_bulk("A", 100, 10, 1_000)])
    assert row.volume_basis == "split_adjusted"


# ---- intraday bars -----------------------------------------------------------------------------


def test_intraday_bars_are_already_as_traded() -> None:
    """The hours of the day before the TSLA split add up to the shares that
    traded, a third of the daily figure the vendor sends."""
    held = RECORDED["TSLA.US"]
    hours = [
        b
        for b in parse_intraday_response("TSLA.US", held["intraday_1h"])
        if b.timestamp.date() == date(2022, 8, 24)
    ]
    assert {b.volume_basis for b in hours} == {"as_traded"}
    _day, traded, _ = LAST_DAY_BEFORE["TSLA.US"]
    assert sum(b.volume or 0 for b in hours) == pytest.approx(traded, rel=0.06)


def test_a_bar_is_as_traded_unless_its_source_says_otherwise() -> None:
    assert RawPriceBar.model_fields["volume_basis"].default == "as_traded"
    assert IntradayBar.model_fields["volume_basis"].default == "as_traded"
