"""Integration tests for the IngestPipeline using a FakeDataSource.

No network; all vendor IO is mocked at the DataSource boundary."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

import pytest

from stonks.ingest.pipeline import IngestPipeline, IngestRunResult
from stonks.ingest.schemas import (
    BalanceSheetRow,
    CashFlowStatementRow,
    FinancialStatementsBundle,
    IncomeStatementRow,
    RawPriceBar,
)
from stonks.ingest.sources.base import DataSource, DataSourceError


class FakeDataSource(DataSource):
    source_id = "fake"

    def __init__(
        self,
        prices: dict[str, list[RawPriceBar]] | None = None,
        fundamentals: dict[str, FinancialStatementsBundle] | None = None,
        fail_on: set[str] | None = None,
    ):
        self._prices = prices or {}
        self._fundamentals = fundamentals or {}
        self._fail_on = fail_on or set()
        self.price_calls: list[str] = []
        self.fundamental_calls: list[str] = []

    def list_tickers(self, exchange: str) -> list[str]:
        return sorted(self._prices.keys())

    def fetch_prices(
        self, ticker: str, since: date | None = None, until: date | None = None
    ) -> Iterable[RawPriceBar]:
        self.price_calls.append(ticker)
        if ticker in self._fail_on:
            # DataSourceError is what the pipeline soft-fails on; bare
            # RuntimeError would propagate as a programmer-bug signal now.
            raise DataSourceError(f"boom on {ticker}")
        return list(self._prices.get(ticker, []))

    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        self.fundamental_calls.append(ticker)
        if ticker in self._fail_on:
            # DataSourceError is what the pipeline soft-fails on; bare
            # RuntimeError would propagate as a programmer-bug signal now.
            raise DataSourceError(f"boom on {ticker}")
        return self._fundamentals.get(ticker, FinancialStatementsBundle())


def _bar(ticker: str, d: date, close: float = 100.0) -> RawPriceBar:
    return RawPriceBar(
        ticker=ticker,
        date=d,
        open=close - 1.0,
        high=close + 1.0,
        low=close - 2.0,
        close=close,
        adj_close=close,
        volume=1_000_000,
    )


def _income(ticker: str, **values: float) -> IncomeStatementRow:
    return IncomeStatementRow(
        ticker=ticker,
        period_end=date(2025, 12, 31),
        frequency="Q",
        **values,
    )


def _balance(ticker: str, **values: float) -> BalanceSheetRow:
    return BalanceSheetRow(
        ticker=ticker,
        period_end=date(2025, 12, 31),
        frequency="Q",
        **values,
    )


def _cashflow(ticker: str, **values: float) -> CashFlowStatementRow:
    return CashFlowStatementRow(
        ticker=ticker,
        period_end=date(2025, 12, 31),
        frequency="Q",
        **values,
    )


def test_run_prices_happy_path(lake):
    src = FakeDataSource(
        prices={
            "AAPL.US": [_bar("AAPL.US", date(2026, 4, 1)), _bar("AAPL.US", date(2026, 4, 2))],
            "MSFT.US": [_bar("MSFT.US", date(2026, 4, 1))],
        }
    )
    pipe = IngestPipeline(source=src, lake=lake)

    result = pipe.run_prices(["AAPL.US", "MSFT.US"], since=date(2026, 4, 1))

    assert isinstance(result, IngestRunResult)
    assert result.status == "ok"
    assert result.tickers_ok == 2
    assert result.tickers_failed == 0
    assert lake.count_rows("prices") == 3

    runs = lake.sql("SELECT * FROM ingest_runs ORDER BY id DESC LIMIT 1")
    assert runs.iloc[0]["status"] == "ok"
    assert runs.iloc[0]["tickers_ok"] == 2
    assert runs.iloc[0]["kind"] == "prices"


def test_run_prices_soft_fails_on_bad_ticker(lake):
    src = FakeDataSource(
        prices={
            "AAPL.US": [_bar("AAPL.US", date(2026, 4, 1))],
            "BAD.US": [],
        },
        fail_on={"BAD.US"},
    )
    pipe = IngestPipeline(source=src, lake=lake)

    result = pipe.run_prices(["AAPL.US", "BAD.US"], since=date(2026, 4, 1))

    assert result.status == "partial"
    assert result.tickers_ok == 1
    assert result.tickers_failed == 1
    assert lake.count_rows("prices") == 1  # good ticker still wrote
    assert src.price_calls == ["AAPL.US", "BAD.US"]  # didn't bail out after error


def test_run_prices_all_fail_is_error(lake):
    src = FakeDataSource(
        prices={"A.US": [], "B.US": []},
        fail_on={"A.US", "B.US"},
    )
    pipe = IngestPipeline(source=src, lake=lake)

    result = pipe.run_prices(["A.US", "B.US"], since=date(2026, 4, 1))

    assert result.status == "error"
    assert result.tickers_ok == 0
    assert result.tickers_failed == 2


def test_run_prices_is_idempotent(lake):
    src = FakeDataSource(prices={"AAPL.US": [_bar("AAPL.US", date(2026, 4, 1))]})
    pipe = IngestPipeline(source=src, lake=lake)
    pipe.run_prices(["AAPL.US"], since=date(2026, 4, 1))
    pipe.run_prices(["AAPL.US"], since=date(2026, 4, 1))
    assert lake.count_rows("prices") == 1  # upsert, not duplicate


def test_run_prices_with_empty_ticker_list_records_ok_noop(lake):
    src = FakeDataSource()
    pipe = IngestPipeline(source=src, lake=lake)
    result = pipe.run_prices([], since=date(2026, 4, 1))
    assert result.status == "ok"
    assert result.tickers_ok == 0
    assert result.tickers_failed == 0


def test_run_fundamentals_happy_path(lake):
    src = FakeDataSource(
        fundamentals={
            "AAPL.US": FinancialStatementsBundle(
                income=(_income("AAPL.US", revenue=123.0, net_income=45.0),),
                balance=(_balance("AAPL.US", total_assets=500.0),),
                cashflow=(_cashflow("AAPL.US", operating_cash_flow=80.0),),
            ),
        }
    )
    pipe = IngestPipeline(source=src, lake=lake)

    result = pipe.run_fundamentals(["AAPL.US"])
    assert result.status == "ok"
    assert result.tickers_ok == 1
    assert lake.count_rows("income_statement") == 1
    assert lake.count_rows("balance_sheet") == 1
    assert lake.count_rows("cash_flow_statement") == 1


def test_run_fundamentals_partial_bundle_only_writes_present_statements(lake):
    src = FakeDataSource(
        fundamentals={
            "MSFT.US": FinancialStatementsBundle(
                income=(_income("MSFT.US", revenue=200.0),),
                # balance + cashflow intentionally empty
            ),
        }
    )
    pipe = IngestPipeline(source=src, lake=lake)
    result = pipe.run_fundamentals(["MSFT.US"])
    assert result.status == "ok"
    assert lake.count_rows("income_statement") == 1
    assert lake.count_rows("balance_sheet") == 0
    assert lake.count_rows("cash_flow_statement") == 0


def test_run_fundamentals_soft_fails_on_bad_ticker(lake):
    src = FakeDataSource(
        fundamentals={
            "GOOD.US": FinancialStatementsBundle(
                income=(_income("GOOD.US", revenue=10.0),),
            ),
        },
        fail_on={"BAD.US"},
    )
    pipe = IngestPipeline(source=src, lake=lake)
    result = pipe.run_fundamentals(["GOOD.US", "BAD.US"])
    assert result.status == "partial"
    assert result.tickers_ok == 1
    assert result.tickers_failed == 1
    assert lake.count_rows("income_statement") == 1


def test_run_fundamentals_is_idempotent(lake):
    bundle = FinancialStatementsBundle(
        income=(_income("AAPL.US", revenue=123.0),),
        balance=(_balance("AAPL.US", total_assets=500.0),),
    )
    src = FakeDataSource(fundamentals={"AAPL.US": bundle})
    pipe = IngestPipeline(source=src, lake=lake)
    pipe.run_fundamentals(["AAPL.US"])
    pipe.run_fundamentals(["AAPL.US"])
    assert lake.count_rows("income_statement") == 1
    assert lake.count_rows("balance_sheet") == 1


class _RecordingNotifier:
    def __init__(self) -> None:
        self.sent: list = []

    def notify(self, notification) -> None:
        self.sent.append(notification)


def test_an_unexpected_error_fails_only_its_ticker_and_alerts_the_admins(lake):
    """REQ-DATA-ING-7 (Owner DATA8): a code bug on one ticker fails that
    ticker, the run carries on and ends partial, and the admins get an
    alert naming the error."""
    bundle = FinancialStatementsBundle(income=(_income("MSFT.US", revenue=1.0),))

    class _ExplodingSource(FakeDataSource):
        def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
            if ticker == "AAPL.US":
                raise RuntimeError("synthetic programmer bug")
            return bundle

    notifier = _RecordingNotifier()
    pipe = IngestPipeline(source=_ExplodingSource(), lake=lake, notifier=notifier)
    result = pipe.run_fundamentals(["AAPL.US", "MSFT.US"])
    assert (result.status, result.tickers_ok, result.tickers_failed) == ("partial", 1, 1)
    assert result.unexpected == ("AAPL.US",)
    runs = lake.sql(
        "SELECT status, finished_at, error, error_detail FROM ingest_runs ORDER BY id DESC LIMIT 1"
    )
    assert runs.iloc[0]["status"] == "partial"
    assert runs.iloc[0]["finished_at"] is not None
    # REQ-DATA-ING-10: a plain sentence for everyone, the raw error for admins
    assert "problem on our side" in runs.iloc[0]["error"]
    assert "synthetic programmer bug" not in runs.iloc[0]["error"]
    assert "synthetic programmer bug" in runs.iloc[0]["error_detail"]
    assert lake.count_rows("income_statement") == 1
    [alert] = notifier.sent
    assert alert.level == "error"
    assert "AAPL.US" in alert.message and "synthetic programmer bug" in alert.message


def test_a_vendor_error_raises_no_admin_alert(lake):
    notifier = _RecordingNotifier()
    exc = DataSourceError("404 not found")
    pipe = IngestPipeline(source=_AlwaysRaisingSource(exc), lake=lake, notifier=notifier)
    assert pipe.run_fundamentals(["AAPL.US"]).unexpected == ()
    assert notifier.sent == []


class _AlwaysRaisingSource(FakeDataSource):
    """Every fetch raises ``self.exc`` — used to drive each run type into
    its unhandled-exception (or soft-fail) path."""

    def __init__(self, exc: BaseException):
        super().__init__()
        self.exc = exc

    def fetch_prices(self, ticker, since=None, until=None):
        raise self.exc

    def fetch_fundamentals(self, ticker):
        raise self.exc

    def fetch_metadata(self, ticker):
        raise self.exc

    def fetch_intraday_bars(self, ticker, interval, since=None, until=None):
        raise self.exc

    def fetch_macro_indicator(self, country_iso, indicator):
        raise self.exc


def _invoke(pipe: IngestPipeline, kind: str):
    from stonks.core.interval import Interval

    if kind == "prices":
        return pipe.run_prices(["AAPL.US"])
    if kind == "fundamentals":
        return pipe.run_fundamentals(["AAPL.US"])
    if kind == "metadata":
        return pipe.run_metadata(["AAPL.US"])
    if kind == "intraday":
        return pipe.run_intraday_bars(["AAPL.US"], interval=Interval.HOUR_1)
    if kind == "macro":
        return pipe.run_macro_indicators(["USA"], ["real_gdp_total"])
    raise AssertionError(kind)


_RUN_KINDS = ["prices", "fundamentals", "metadata", "intraday", "macro"]


@pytest.mark.parametrize("kind", _RUN_KINDS)
def test_every_run_type_closes_run_row_on_ctrl_c(lake, kind):
    pipe = IngestPipeline(source=_AlwaysRaisingSource(KeyboardInterrupt()), lake=lake)
    with pytest.raises(KeyboardInterrupt):
        _invoke(pipe, kind)
    runs = lake.sql(
        "SELECT status, finished_at, error, error_detail FROM ingest_runs ORDER BY id DESC LIMIT 1"
    )
    assert runs.iloc[0]["status"] == "error"
    assert runs.iloc[0]["finished_at"] is not None
    assert "problem on our side" in runs.iloc[0]["error"]
    assert "KeyboardInterrupt" in runs.iloc[0]["error_detail"]


@pytest.mark.parametrize("kind", _RUN_KINDS)
def test_every_run_type_records_an_unexpected_error_and_alerts(lake, kind):
    notifier = _RecordingNotifier()
    pipe = IngestPipeline(
        source=_AlwaysRaisingSource(KeyError("malformed row")), lake=lake, notifier=notifier
    )
    result = _invoke(pipe, kind)
    assert result.status == "error" and result.unexpected
    runs = lake.sql(
        "SELECT status, finished_at, error, error_detail FROM ingest_runs ORDER BY id DESC LIMIT 1"
    )
    assert runs.iloc[0]["status"] == "error"
    assert runs.iloc[0]["finished_at"] is not None
    assert "problem on our side" in runs.iloc[0]["error"]
    assert "KeyError" in runs.iloc[0]["error_detail"]
    assert len(notifier.sent) == 1


@pytest.mark.parametrize("kind", _RUN_KINDS)
def test_every_run_type_redacts_credentials_from_stored_and_logged_errors(lake, kind, capsys):
    secret = "LeakyToken987"
    exc = DataSourceError(f"404 for url: https://vendor/api/x?fmt=json&api_token={secret}")
    pipe = IngestPipeline(source=_AlwaysRaisingSource(exc), lake=lake)
    result = _invoke(pipe, kind)
    assert result.status == "error"
    runs = lake.sql("SELECT error, error_detail FROM ingest_runs ORDER BY id DESC LIMIT 1")
    assert "api_token=***" in runs.iloc[0]["error_detail"]
    assert secret not in runs.iloc[0]["error_detail"]
    assert secret not in runs.iloc[0]["error"]
    assert secret not in capsys.readouterr().out


def test_eodhd_http_error_never_reaches_ingest_runs_with_api_key(lake, monkeypatch):
    import requests

    from stonks.ingest.sources import eodhd

    secret = "RealEodhdKey555"

    class _Resp:
        status_code = 404
        text = "not found"

        def __init__(self, url):
            self.url = url

        def raise_for_status(self):
            raise requests.HTTPError(f"404 Client Error for url: {self.url}", response=self)

    class _Session:
        def get(self, url, params=None, timeout=None):
            query = "&".join(f"{k}={v}" for k, v in (params or {}).items())
            return _Resp(f"{url}?{query}")

    monkeypatch.setattr(eodhd.time, "sleep", lambda s: None)
    source = eodhd.EodhdDataSource(api_key=secret, session=_Session())  # type: ignore[arg-type]
    result = IngestPipeline(source=source, lake=lake).run_prices(["AAPL.US"])
    assert result.status == "error"
    row = lake.sql("SELECT error, error_detail FROM ingest_runs ORDER BY id DESC LIMIT 1").iloc[0]
    assert "HTTPError" in row["error_detail"]
    assert secret not in row["error_detail"]
    assert (
        row["error"]
        == "The data provider could not supply 1 of 1 item. An admin can see the details."
    )


# ---- a refused data key (REQ-DATA-SRC-13) ------------------------------------


class _RefusingSource(FakeDataSource):
    source_id = "eodhd"

    def __init__(self, fingerprint: str) -> None:
        super().__init__()
        self.fingerprint = fingerprint

    def fetch_prices(self, ticker, since=None, until=None):
        from stonks.ingest.sources.base import KeyRefusedError

        self.price_calls.append(ticker)
        raise KeyRefusedError(
            "HTTP 401: Unauthenticated", source_id="eodhd", key_fingerprint=self.fingerprint
        )


def test_a_refused_key_ends_the_run_error_with_the_plain_sentence(lake):
    from stonks.ingest.key_refusals import KEY_REFUSED_MESSAGE, clear_refusals, is_refused

    clear_refusals()
    source = _RefusingSource("fp-1")
    try:
        result = IngestPipeline(source=source, lake=lake).run_prices(
            ["AAPL.US", "MSFT.US", "IBM.US"]
        )
        # the first refusal stops the run: no other ticker is asked
        assert source.price_calls == ["AAPL.US"]
        assert (result.status, result.tickers_ok, result.tickers_failed) == ("error", 0, 3)
        assert result.failed == ("AAPL.US", "MSFT.US", "IBM.US")  # none reads as done
        row = lake.sql(
            "SELECT status, error, error_detail FROM ingest_runs WHERE id = ?", [result.run_id]
        ).iloc[0]
        assert row["status"] == "error"
        assert row["error"] == KEY_REFUSED_MESSAGE
        assert "401" in row["error_detail"]
        assert is_refused("eodhd", "fp-1")
        assert not is_refused("eodhd", "fp-2")  # a new key is not refused
    finally:
        clear_refusals()


def test_a_refused_key_is_not_handed_to_the_fallback(lake):
    from stonks.ingest.key_refusals import clear_refusals

    clear_refusals()
    fallback = FakeDataSource(prices={"AAPL.US": [_bar("AAPL.US", date(2026, 4, 1))]})
    try:
        result = IngestPipeline(
            source=_RefusingSource("fp-1"), lake=lake, fallback=fallback
        ).run_prices(["AAPL.US"])
        assert result.status == "error"
        assert fallback.price_calls == []
    finally:
        clear_refusals()


def test_a_run_that_stores_data_forgets_an_old_refusal(lake):
    from stonks.ingest.key_refusals import clear_refusals, is_refused, record_refusal

    clear_refusals()
    record_refusal("fake", None)
    source = FakeDataSource(prices={"AAPL.US": [_bar("AAPL.US", date(2026, 4, 1))]})
    try:
        assert IngestPipeline(source=source, lake=lake).run_prices(["AAPL.US"]).status == "ok"
        assert not is_refused("fake", None)
    finally:
        clear_refusals()


# ---- corporate actions survive a failed fetch (REQ-DATA-ADJ-6) ------------------


class _ActionsSource(FakeDataSource):
    """Answers dividends and splits from ``data``; raises when ``fail``."""

    def __init__(self, data, *, fail: bool = False) -> None:
        super().__init__()
        self.data = data
        self.fail = fail

    def fetch_company_data(self, ticker, parts):
        if self.fail:
            raise DataSourceError(f"HTTP 503 for {ticker}")
        return self.data[ticker]


def _actions(lake) -> tuple[list, list]:
    divs = lake.sql("SELECT ticker, ex_date, amount FROM dividends ORDER BY ex_date")
    splits = lake.sql("SELECT ticker, date, ratio FROM stock_splits ORDER BY date")
    return divs.values.tolist(), splits.values.tolist()


def test_a_failed_actions_fetch_leaves_stored_splits_and_dividends_untouched(lake):
    from stonks.ingest.metadata_bundle import CompanyData, MetadataBundle
    from stonks.ingest.schemas import DividendRow, StockSplitRow

    stored = CompanyData(
        metadata=MetadataBundle(
            dividends=(DividendRow(ticker="AAPL.US", ex_date=date(2026, 2, 9), amount=0.26),),
            splits=(StockSplitRow(ticker="AAPL.US", date=date(2020, 8, 31), ratio=4.0),),
        )
    )
    parts = ("dividends", "splits")
    ok = IngestPipeline(source=_ActionsSource({"AAPL.US": stored}), lake=lake)
    assert ok.run_company_data(["AAPL.US"], parts).status == "ok"
    before = _actions(lake)
    assert len(before[0]) == 1 and len(before[1]) == 1

    # the vendor fails: the ticker fails and nothing stored changes
    failing = IngestPipeline(source=_ActionsSource({}, fail=True), lake=lake)
    result = failing.run_company_data(["AAPL.US"], parts)
    assert (result.status, result.tickers_failed) == ("error", 1)
    assert _actions(lake) == before

    # the vendor answers with nothing: an upsert never erases
    empty = IngestPipeline(source=_ActionsSource({"AAPL.US": CompanyData()}), lake=lake)
    assert empty.run_company_data(["AAPL.US"], parts).status == "ok"
    assert _actions(lake) == before
