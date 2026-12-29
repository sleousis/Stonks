"""An option ingest inside the vendor's daily allowance (REQ-ADV-OPTDATA-15)
and its run row (REQ-ADV-OPTDATA-17)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from stonks.ingest.backfill.budget import BudgetExhausted, CallBudget
from stonks.ingest.option_schemas import OptionQuoteRow
from stonks.ingest.sources.base import DataSource, DataSourceError, QuotaExceededError
from stonks.options.data.budget import estimate_calls, quote_days
from stonks.options.ingest import ingest_option_quotes

D = date(2026, 3, 2)
NOW = datetime(2026, 3, 2, 12, tzinfo=UTC)


class _Metered(DataSource):
    """Each underlying costs one request; ``quota_after`` requests then 402."""

    source_id = "eodhd"

    def __init__(self, quota_after: int | None = None) -> None:
        self.meter = None
        self.asked: list[str] = []
        self._quota_after = quota_after

    def list_tickers(self, exchange):  # pragma: no cover - unused
        return []

    def fetch_prices(self, ticker, since=None, until=None):  # pragma: no cover - unused
        return []

    def fetch_fundamentals(self, ticker):  # pragma: no cover - unused
        raise NotImplementedError

    def set_request_meter(self, meter):
        self.meter = meter

    def fetch_option_quotes(self, underlying, since=None, until=None):
        if self.meter is not None:
            self.meter.before_request("/mp/unicornbay/options/eod", 1)
        if self._quota_after is not None and len(self.asked) >= self._quota_after:
            raise QuotaExceededError("HTTP 402")
        self.asked.append(underlying)
        return [
            OptionQuoteRow(
                underlying=underlying,
                expiry=date(2026, 4, 17),
                strike=100.0,
                right="call",
                as_of=D,
                bid=2.0,
                ask=2.2,
                underlying_price=100.0,
            )
        ]


def _budget(daily: int, used: int = 0) -> CallBudget:
    return CallBudget(
        daily_budget=daily,
        spent_today=lambda _day: used,
        clock=lambda: NOW,
        sleep=lambda _s: None,
    )


def _row(lake, run_id: int) -> dict:
    cur = lake.con.execute("SELECT * FROM ingest_runs WHERE id = ?", [run_id])
    names = [d[0] for d in cur.description]
    return dict(zip(names, cur.fetchone(), strict=True))


def test_a_run_that_would_pass_the_limit_does_not_start(lake):
    src = _Metered()
    result = ingest_option_quotes(
        src, lake, ["A.US", "B.US"], since=D, until=D, budget=_budget(10, used=9), calls_needed=4
    )
    assert result.refused and result.status == "error"
    assert src.asked == []  # no request left
    assert set(result.failed) == {"A.US", "B.US"} and result.left == ()
    row = _row(lake, result.run_id)
    assert row["status"] == "error" and row["rows_written"] == 0
    assert row["error"].startswith("The options load did not start")
    assert "allowance" in row["error"]


def test_the_allowance_running_out_stops_softly(lake):
    src = _Metered()
    budget = _budget(2)
    result = ingest_option_quotes(
        src, lake, ["A.US", "B.US", "C.US"], since=D, until=D, budget=budget, calls_needed=2
    )
    # the estimate was short: the meter stops the third request
    assert result.ok == ("A.US", "B.US")
    assert set(result.failed) == {"C.US"} and result.left == ()
    assert result.status == "partial"
    row = _row(lake, result.run_id)
    assert row["error"].startswith("Today's data allowance ran out, so 1 underlying was")
    assert src.meter is None  # the meter is taken off the source after the run
    assert budget.run_spent == 2


def test_http_402_stops_softly_and_spends_the_day(lake):
    src = _Metered(quota_after=1)
    budget = _budget(100)
    result = ingest_option_quotes(
        src, lake, ["A.US", "B.US", "C.US"], since=D, until=D, budget=budget
    )
    assert src.asked == ["A.US"]  # nothing asked after the 402
    assert set(result.failed) == {"B.US", "C.US"}
    row = _row(lake, result.run_id)
    assert row["status"] == "partial"
    assert "allowance is used up" in row["error"]
    # the vendor said the day is spent: the budget refuses the next request
    with pytest.raises(BudgetExhausted, match="allowance"):
        budget.before_request("/x", 1)


def test_402_without_a_budget_also_stops(lake):
    src = _Metered(quota_after=0)
    result = ingest_option_quotes(src, lake, ["A.US", "B.US"], since=D, until=D)
    assert src.asked == []
    assert set(result.failed) == {"A.US", "B.US"} and result.status == "error"


def test_the_run_row_has_rows_source_counts_and_duration(lake):
    result = ingest_option_quotes(_Metered(), lake, ["A.US", "B.US"], since=D, until=D)
    row = _row(lake, result.run_id)
    assert row["source"] == "eodhd" and row["kind"] == "options"
    assert (row["tickers_ok"], row["tickers_failed"], row["rows_written"]) == (2, 0, 2)
    assert row["finished_at"] >= row["started_at"]
    assert row["error"] is None


def test_estimates():
    assert quote_days(None, None, D) == 1
    assert quote_days(date(2026, 3, 2), date(2026, 3, 8), D) == 5  # weekdays only
    assert estimate_calls(3, None, None, today=D) == 6
    assert estimate_calls(3, None, None, cost_per_request=0, today=D) == 0


def test_options_spend_counts_with_the_backfill(lake, state):
    from stonks.config import Settings
    from stonks.ingest.backfill.state import BackfillState
    from stonks.options.data.budget import options_budget, store_spent

    settings = Settings()
    BackfillState(state).add_calls(datetime.now(UTC).date(), 5)
    budget = options_budget(settings, _Metered(), state)
    assert budget is not None
    assert budget.used_today == 5  # the backfill's calls today count
    ingest_option_quotes(_Metered(), lake, ["A.US"], since=D, until=D, budget=budget)
    store_spent(budget, state)
    assert BackfillState(state).calls_on(datetime.now(UTC).date()).calls == 6


def test_an_unmetered_source_has_no_budget(state):
    from stonks.config import Settings
    from stonks.options.data.budget import options_budget
    from stonks.options.synthetic import SyntheticOptionSource

    assert options_budget(Settings(), SyntheticOptionSource({}), state) is None


def test_the_run_row_reaches_job_history(lake):
    """The row the ingest history lists carries the rows and quote checks."""
    from stonks.app.ingest import _clean, _run_view

    result = ingest_option_quotes(_Metered(), lake, ["A.US"], since=D, until=D)
    record = _clean(_row(lake, result.run_id))
    view = _run_view(record, admin=False)
    assert view.rows_written == 1 and view.kind == "options"
    assert view.quality is not None
    assert (view.quality.quotes_checked, view.quality.quotes_flagged) == (1, 0)


# ---- long ranges load in windows ------------------------------------------------------


class _Daily(_Metered):
    """One quote per weekday from ``first`` to ``last``, one request per
    call. ``fail_from`` breaks the call that reaches that day."""

    def __init__(self, first: date, last: date, lake, fail_from: date | None = None) -> None:
        super().__init__()
        self.first, self.last, self.fail_from, self._lake = first, last, fail_from, lake
        self.windows: list[tuple[date | None, date | None]] = []
        self.stored_before: list[int] = []

    def fetch_option_quotes(self, underlying, since=None, until=None):
        self.windows.append((since, until))
        self.stored_before.append(self._lake.count_rows("option_quotes"))
        [row] = super().fetch_option_quotes(underlying, since, until)
        lo, hi = max(since or self.first, self.first), min(until or self.last, self.last)
        if self.fail_from is not None and hi >= self.fail_from:
            raise DataSourceError("the vendor broke off")
        days = (lo + timedelta(days=i) for i in range((hi - lo).days + 1))
        return [row.model_copy(update={"as_of": d}) for d in days if d.weekday() < 5]


def _stored_days(lake) -> list[date]:
    rows = lake.con.execute("SELECT DISTINCT as_of FROM option_quotes ORDER BY 1").fetchall()
    return [pd.Timestamp(r[0]).date() for r in rows]


def test_a_long_range_is_stored_window_by_window(lake):
    first, last = date(2026, 1, 5), date(2026, 3, 1)  # eight weeks, Monday to Sunday
    src = _Daily(first, last, lake)
    result = ingest_option_quotes(src, lake, ["A.US"], since=first, until=last, iv_history=False)
    assert result.status == "ok" and result.rows == 40
    assert len(src.windows) == 8
    assert src.stored_before == [5 * i for i in range(8)]  # each window is stored first
    # the windows touch and never overlap
    assert src.windows[0][0] == first and src.windows[-1][1] == last
    for (_, end), (start, _) in zip(src.windows, src.windows[1:], strict=False):
        assert start == end + timedelta(days=1)
    assert len(_stored_days(lake)) == 40


def test_no_start_day_loads_the_vendors_whole_history_in_windows(lake):
    first = D - timedelta(days=700)
    src = _Daily(first, D, lake)
    result = ingest_option_quotes(src, lake, ["A.US"], iv_history=False, today=D)
    assert result.status == "ok"
    days = _stored_days(lake)
    assert days[-1] == D and result.rows == len(days) > 490
    # open at both ends, so nothing the vendor holds is left out
    assert src.windows[0][0] is None and src.windows[-1][1] is None
    assert all((b - a).days < 7 for a, b in src.windows[1:-1])


def test_a_failure_part_way_keeps_the_stored_windows_and_says_where_to_go_on(lake):
    first, last = date(2026, 1, 5), date(2026, 3, 1)
    src = _Daily(first, last, lake, fail_from=date(2026, 2, 3))
    result = ingest_option_quotes(src, lake, ["A.US"], since=first, until=last, iv_history=False)
    assert result.ok == () and list(result.failed) == ["A.US"]
    assert result.status == "partial" and result.rows == 20
    assert _stored_days(lake)[-1] == date(2026, 1, 30)
    row = _row(lake, result.run_id)
    assert row["status"] == "partial" and row["rows_written"] == 20
    assert "A.US from 2026-02-02" in row["error"]
    # going on from that day asks for nothing twice
    rest = _Daily(first, last, lake)
    done = ingest_option_quotes(
        rest, lake, ["A.US"], since=date(2026, 2, 2), until=last, iv_history=False
    )
    assert done.status == "ok" and len(_stored_days(lake)) == 40


def test_the_allowance_running_out_part_way_says_where_to_go_on(lake):
    first, last = date(2026, 1, 5), date(2026, 3, 1)
    src = _Daily(first, last, lake)
    # room for the run is asked per window, so the estimate cannot hide a long load
    refused = ingest_option_quotes(
        src, lake, ["A.US"], since=first, until=last, budget=_budget(3), calls_needed=1
    )
    assert refused.refused and src.windows == []
    src = _Daily(first, last, lake)
    src._quota_after = 3
    result = ingest_option_quotes(src, lake, ["A.US"], since=first, until=last, iv_history=False)
    assert result.status == "partial" and result.rows == 15
    row = _row(lake, result.run_id)
    assert "allowance is used up" in row["error"] and "A.US from 2026-01-26" in row["error"]
