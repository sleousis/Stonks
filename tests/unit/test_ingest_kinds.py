"""The ingest kinds that are not a list of tickers from one source: what a
request needs, and which pipeline run each one is (REQ-API-CLI-10)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any, get_args

import pytest
from pydantic import ValidationError

from stonks.app import ingest_kinds
from stonks.app.ingest import IngestKind, IngestRequest
from stonks.core.interval import Interval
from stonks.ingest.derive import DERIVATIONS, NATIVE_INTRADAY, ingest_all_intervals
from stonks.ingest.pipeline import IngestRunResult


def _result(kind: str, ok: int = 1, failed: int = 0) -> IngestRunResult:
    return IngestRunResult(run_id=7, kind=kind, status="ok", tickers_ok=ok, tickers_failed=failed)


class FakePipeline:
    """Records each run."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __getattr__(self, name: str) -> Any:
        def run(*args: Any, **kwargs: Any) -> IngestRunResult:
            self.calls.append((name, args, kwargs))
            return _result(name)

        return run


class FakeLake:
    def __init__(self, broken: str | None = None) -> None:
        self.aggregated: list[tuple[str, str, str]] = []
        self.closed: list[tuple[Any, ...]] = []
        self._broken = broken

    def aggregate_bars(self, ticker: str, source: Interval, target: Interval) -> int:
        if target.code == self._broken:
            raise RuntimeError("no bars")
        self.aggregated.append((ticker, source.code, target.code))
        return 1

    def open_ingest_run(self, source: str, kind: str) -> int:
        self.closed.append((source, kind))
        return 9

    def close_ingest_run(self, run_id: int, ok: int, failed: int, status: str) -> None:
        self.closed.append((run_id, ok, failed, status))


@pytest.fixture
def pipeline(monkeypatch) -> FakePipeline:
    fake = FakePipeline()
    monkeypatch.setattr(ingest_kinds, "_source_pipeline", lambda *_a: fake)
    monkeypatch.setattr(ingest_kinds, "_edgar_pipeline", lambda *_a: fake)
    return fake


CTX: Any = SimpleNamespace(
    settings=SimpleNamespace(sources=SimpleNamespace(edgar=SimpleNamespace(forms=())))
)


def _run(lake: Any, **fields: Any) -> IngestRunResult:
    request = IngestRequest.model_validate(fields)
    return ingest_kinds.RUNS[request.kind](CTX, request, lake, ingest_kinds.IngestTold())


def test_every_kind_is_one_the_request_accepts():
    assert set(ingest_kinds.RUNS) <= set(get_args(IngestKind))
    # these pick their own names: estimates by REQ-LEAD-HIST-6, europe by the
    # LEIs the lake knows, stream_final by the bars the stream wrote
    # (REQ-LEAD-LIVE-11)
    own = {"statement_audit", "fx", "estimates", "europe", "stream_final"}
    assert set(ingest_kinds.NEEDS) | own == set(ingest_kinds.RUNS)
    assert set(ingest_kinds.RUNS) >= ingest_kinds.USES_SOURCE


@pytest.mark.parametrize("kind", sorted(ingest_kinds.NEEDS))
def test_a_request_without_its_list_is_refused(kind):
    with pytest.raises(ValidationError, match=ingest_kinds.NEEDS[kind]):
        IngestRequest(kind=kind)


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "macro", "countries": ["US"]},
        {"kind": "fx", "pairs": ["EUR"]},
        {"kind": "holdings", "filers": ["abc"]},
        {"kind": "aggregate", "tickers": ["A.US"], "interval": "1h"},
        {"kind": "aggregate", "tickers": ["A.US"], "interval": "4h", "target_interval": "1h"},
        {"kind": "aggregate", "tickers": ["A.US"], "interval": "x", "target_interval": "1h"},
        {"kind": "macro", "countries": ["USA"], "exchange": "US"},
        {"kind": "tvl", "chains": ["ethereum"], "markets": ["usa"]},
        {"kind": "filings", "tickers": ["A.US"], "since": "2026-02-01", "until": "2026-01-01"},
        {"kind": "fundamentals", "tickers": ["AAPL.US", "BTC-USD.CC"]},
        {"kind": "prices", "tickers": ["A.US"], "strike_band": 0.5},
        {"kind": "options", "tickers": ["A.US"], "max_expiry_days": 0},
    ],
    ids=lambda f: f"{f['kind']}-{len(f)}",
)
def test_a_wrong_request_is_refused_before_it_is_queued(fields):
    with pytest.raises(ValidationError):
        IngestRequest.model_validate(fields)


def test_the_tvl_source_defaults_to_the_one_that_has_it():
    assert IngestRequest(kind="tvl", chains=["ethereum"]).source == "defillama"
    assert IngestRequest(kind="tvl", chains=["ethereum"], source="eodhd").source == "eodhd"


def test_macro_defaults_to_one_series_and_all_means_the_catalog(pipeline):
    _run(None, kind="macro", countries=["usa"])
    _run(None, kind="macro", countries=["USA"], indicators=["all"])
    assert pipeline.calls[0][2] == {"countries": ["USA"], "indicators": ["gdp_current_usd"]}
    assert len(pipeline.calls[1][2]["indicators"]) > 10


def test_each_series_kind_runs_its_pipeline(pipeline):
    day = date(2026, 1, 2)
    _run(None, kind="tvl", chains=[" Ethereum "], since=day)
    _run(None, kind="fx", pairs=["EURUSD"], since=day)
    _run(None, kind="filings", tickers=["A.US"], since=day)
    _run(None, kind="insiders", tickers=["A.US"])
    _run(None, kind="holdings", filers=["1067983"])
    _run(None, kind="facts", tickers=["A.US"])
    assert [(name, args[0]) for name, args, _ in pipeline.calls] == [
        ("run_defi_tvl", ["ethereum"]),
        ("run_fx_rates", [("EUR", "USD")]),
        ("run_filings", ["A.US"]),
        ("run_insider_filings", ["A.US"]),
        ("run_institutional_holdings", ["1067983"]),
        ("run_filed_facts", ["A.US"]),
    ]
    assert all(kw["since"] == day for _, _, kw in pipeline.calls[:3])


def test_a_first_day_asked_for_wins_over_each_pairs_own(pipeline, monkeypatch):
    from contextlib import nullcontext

    own = {("EUR", "USD"): date(2024, 1, 1)}
    monkeypatch.setattr("stonks.fx.needs.needed_conversions", lambda *_a, **_k: [])
    monkeypatch.setattr("stonks.fx.needs.pairs_to_load", lambda *_a: own)
    ctx: Any = SimpleNamespace(state=lambda: nullcontext())
    told = ingest_kinds.IngestTold()
    for since in (None, date(2026, 1, 2)):
        ingest_kinds.RUNS["fx"](ctx, IngestRequest(kind="fx", since=since), None, told)  # type: ignore[arg-type]
    plain, asked = (kw for _, _, kw in pipeline.calls)
    assert (plain["since"], plain["starts"]) == (None, own)
    assert (asked["since"], asked["starts"]) == (date(2026, 1, 2), None)


def test_aggregate_derives_and_records_one_run():
    lake = FakeLake()
    result = _run(
        lake, kind="aggregate", tickers=["A.US", "B.US"], interval="1h", target_interval="4h"
    )
    assert lake.aggregated == [("A.US", "1h", "4h"), ("B.US", "1h", "4h")]
    assert (result.status, result.tickers_ok) == ("ok", 2)
    assert lake.closed == [("lake", "aggregate"), (9, 2, 0, "ok")]


def test_all_intervals_fetches_then_derives_and_goes_on_after_a_failure(pipeline):
    lake = FakeLake(broken="1w")
    result = _run(lake, kind="all_intervals", tickers=["A.US"], since=date(2026, 1, 2))
    assert [c[0] for c in pipeline.calls] == ["run_prices"] + ["run_intraday_bars"] * 3
    assert len(lake.aggregated) == len(DERIVATIONS) - 1
    assert (result.status, result.tickers_ok, result.tickers_failed) == ("partial", 4, 1)


def test_the_intraday_bars_may_start_later():
    fake: Any = FakePipeline()
    seen: list[str] = []
    ingest_all_intervals(
        fake,
        FakeLake(),  # type: ignore[arg-type]
        ["A.US"],
        since=date(2020, 1, 1),
        intraday_since=date(2026, 1, 1),
        on_step=seen.append,
    )
    assert fake.calls[0][2]["since"] == date(2020, 1, 1)
    assert {kw["since"] for _, _, kw in fake.calls[1:]} == {date(2026, 1, 1)}
    assert len(seen) == 1 + len(NATIVE_INTRADAY) + len(DERIVATIONS)
