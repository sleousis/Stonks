"""Run-level ingest checks: a cancel stops after the ticker in flight
(REQ-DATA-ING-8), a run that stores far fewer tickers than it asked for
raises ``volume_drop`` (REQ-DATA-ING-11), and a vendor answer missing an
expected field raises ``schema_drift`` (REQ-DATA-SRC-12). Hermetic."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

import pydantic
import pytest

from stonks.core.cancel import Cancelled, cancellation
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.quality import BarQualityChecker, run_quality
from stonks.ingest.quality_config import DataQualityConfig
from stonks.ingest.schemas import FinancialStatementsBundle, RawPriceBar
from stonks.ingest.sources.base import DataSource, SchemaDriftError
from stonks.notify.base import Notification, Notifier

DAY = date(2025, 3, 3)


def _bar(ticker: str, close: float = 100.0) -> RawPriceBar:
    return RawPriceBar(
        ticker=ticker,
        date=DAY,
        open=close,
        high=close + 1,
        low=close - 1,
        close=close,
        adj_close=close,
        volume=1_000,
    )


class _Source(DataSource):
    source_id = "fake"

    def __init__(self, prices: dict[str, list[RawPriceBar]], drift: dict[str, Exception]) -> None:
        self._prices = prices
        self._drift = drift
        self.calls: list[str] = []
        self.on_fetch = lambda ticker: None

    def list_tickers(self, exchange: str) -> list[str]:
        return sorted(self._prices)

    def fetch_prices(self, ticker, since=None, until=None) -> Iterable[RawPriceBar]:
        self.calls.append(ticker)
        self.on_fetch(ticker)
        if ticker in self._drift:
            raise self._drift[ticker]
        return list(self._prices.get(ticker, []))

    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        return FinancialStatementsBundle()


class _Recorder(Notifier):
    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def _send(self, notification: Notification) -> None:
        self.sent.append(notification)


def _pipeline(lake, source, notifier=None, **quality):
    checker = BarQualityChecker(DataQualityConfig(**quality))
    return IngestPipeline(source=source, lake=lake, quality=checker, notifier=notifier)


def _run_row(lake, run_id: int) -> dict:
    return lake.sql("SELECT * FROM ingest_runs WHERE id = ?", [run_id]).to_dict("records")[0]


# ---- REQ-DATA-ING-8: cancel after the ticker in flight ------------------------------


class _Stop(Cancelled):
    pass


def test_a_cancel_stops_after_the_ticker_in_flight_is_stored(lake):
    tickers = ["A.US", "B.US", "C.US"]
    source = _Source({t: [_bar(t)] for t in tickers}, {})
    asked = {"stop": False}

    def check() -> None:
        if asked["stop"]:
            raise _Stop("cancelled")

    # The cancel arrives while B is being fetched.
    source.on_fetch = lambda t: asked.__setitem__("stop", asked["stop"] or t == "B.US")
    with cancellation(check), pytest.raises(Cancelled):
        _pipeline(lake, source).run_prices(tickers)

    assert source.calls == ["A.US", "B.US"]
    stored = set(lake.sql("SELECT DISTINCT ticker FROM prices").ticker)
    assert stored == {"A.US", "B.US"}
    row = lake.sql("SELECT * FROM ingest_runs ORDER BY id DESC LIMIT 1").to_dict("records")[0]
    assert row["status"] == "cancelled"
    assert row["tickers_ok"] == 2


# ---- REQ-DATA-ING-11: volume_drop -----------------------------------------------------


def test_a_run_storing_under_half_its_tickers_warns_volume_drop_and_alerts(lake):
    tickers = [f"T{i}.US" for i in range(10)]
    # only 4 of 10 tickers answer with bars
    source = _Source({t: [_bar(t)] for t in tickers[:4]}, {})
    notifier = _Recorder()
    result = _pipeline(lake, source, notifier, volume_drop_min_tickers=5).run_prices(tickers)

    summary = run_quality(lake, result.run_id)
    assert summary is not None
    assert summary["warnings"].get("volume_drop") == 1
    drop = next(w for w in summary["warning_details"] if w["code"] == "volume_drop")
    assert "4 of 10" in drop["detail"]
    assert any("volume_drop" in n.message or "stored" in n.message for n in notifier.sent)


def test_a_full_run_has_no_volume_drop(lake):
    tickers = [f"T{i}.US" for i in range(10)]
    source = _Source({t: [_bar(t)] for t in tickers}, {})
    result = _pipeline(lake, source, volume_drop_min_tickers=5).run_prices(tickers)
    summary = run_quality(lake, result.run_id)
    assert summary is not None
    assert "volume_drop" not in summary["warnings"]


def test_a_small_run_is_not_judged_for_volume(lake):
    source = _Source({}, {})
    result = _pipeline(lake, source).run_prices(["A.US", "B.US"])
    summary = run_quality(lake, result.run_id)
    assert summary is not None
    assert "volume_drop" not in summary["warnings"]


# ---- REQ-DATA-SRC-12: schema_drift ----------------------------------------------------


def test_a_missing_vendor_field_records_schema_drift_and_stores_nothing(lake):
    source = _Source(
        {"A.US": [_bar("A.US")]},
        {"B.US": SchemaDriftError("eodhd prices for B.US have no 'close'", fields=("close",))},
    )
    notifier = _Recorder()
    result = _pipeline(lake, source, notifier).run_prices(["A.US", "B.US"])

    assert result.tickers_failed == 1
    stored = set(lake.sql("SELECT DISTINCT ticker FROM prices").ticker)
    assert stored == {"A.US"}
    summary = run_quality(lake, result.run_id)
    assert summary is not None
    drift = [w for w in summary["warning_details"] if w["code"] == "schema_drift"]
    assert drift == [
        {"ticker": "B.US", "code": "schema_drift", "count": 1, "detail": "missing field: close"}
    ]
    assert notifier.sent


def test_a_pydantic_missing_field_in_another_table_records_schema_drift(lake):
    class _Row(pydantic.BaseModel):
        ticker: str
        date: date

    try:
        _Row.model_validate({"ticker": "A.US"})
    except pydantic.ValidationError as exc:
        error = exc

    class _Fundamentals(_Source):
        def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
            raise error

    result = _pipeline(lake, _Fundamentals({}, {})).run_fundamentals(["A.US"])

    assert result.tickers_failed == 1
    summary = run_quality(lake, result.run_id)
    assert summary is not None
    assert [w["detail"] for w in summary["warning_details"] if w["code"] == "schema_drift"] == [
        "missing field: date"
    ]
    assert _run_row(lake, result.run_id)["status"] == "error"
