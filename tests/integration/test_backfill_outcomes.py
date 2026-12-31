"""Every phase puts the real error of a write that failed into its unit
(REQ-DATA-ING-7), not only the number of the run."""

from __future__ import annotations

import importlib
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from stonks.ingest.backfill.base import BackfillContext
from stonks.ingest.backfill.registry import all_phases
from stonks.ingest.backfill.settings import BackfillSettings
from stonks.ingest.backfill.state import BackfillState, Unit
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.reference_schemas import IdentifierPage, InstrumentIdentifiersRow
from stonks.ingest.sources.base import DataSource

NOW = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
_STEP = (date(2026, 10, 1), date(2026, 10, 31), [])
_EDGAR = "filings", "insiders", "facts"

CASES: list[tuple[str, str, Any]] = [
    ("intraday_1h", "AAA.US", _STEP),
    ("calendars", "earnings", _STEP),
    ("calendars", "economic", _STEP),
    ("calendar_extra", "ipos", _STEP),
    ("calendar_extra", "splits", _STEP),
    ("edgar", "AAA.US", {f"{kind}:AAA.US": [] for kind in _EDGAR}),
    ("edgar", "13F:1067983", {"holdings:1067983": []}),
    ("tvl", "ethereum", []),
    ("borrow", "usa", []),
    ("macro", "USA:real_gdp_total", []),
    ("id_mapping", "US", (1000, IdentifierPage(size=1000, total=5000))),
    ("fx", "EURUSD", []),
]


class _Buggy(DataSource):
    """Fails like a bug in our own code, not like a vendor."""

    def __init__(self, source_id: str, results: Any) -> None:
        self.source_id = source_id

    def __getattribute__(self, name: str) -> Any:
        if name.startswith("fetch_"):
            raise RuntimeError("a column is missing")
        return super().__getattribute__(name)

    def list_tickers(self, exchange):  # pragma: no cover
        return []

    def fetch_prices(self, ticker, since=None, until=None):  # pragma: no cover
        return []

    def fetch_fundamentals(self, ticker):  # pragma: no cover
        raise NotImplementedError


def _write(lake, state, phase_id: str, key: str, payload: Any):
    phase = next(p for p in all_phases() if p.phase_id == phase_id)
    ctx = BackfillContext(
        source=SimpleNamespace(source_id="fake"),  # type: ignore[arg-type]
        lake=lake,
        state=BackfillState(state, clock=lambda: NOW),
        settings=BackfillSettings(),
        make_pipeline=lambda source: IngestPipeline(source=source, lake=lake),
        clock=lambda: NOW,
    )
    unit = Unit(phase=phase_id, key=key, exchange=None, priority=0, cursor=None, attempts=0)
    return phase.write(ctx, [(unit, payload)])[key]


@pytest.mark.parametrize(("phase_id", "key", "payload"), CASES, ids=lambda v: str(v)[:24])
def test_a_failed_write_names_its_error(lake, state, monkeypatch, phase_id, key, payload):
    phase = next(p for p in all_phases() if p.phase_id == phase_id)
    for name in {c.__module__ for c in type(phase).__mro__ if "phases" in c.__module__}:
        module = importlib.import_module(name)
        if hasattr(module, "ReplaySource"):
            monkeypatch.setattr(module, "ReplaySource", _Buggy)
    outcome = _write(lake, state, phase_id, key, payload)
    assert outcome.error is not None and "a column is missing" in outcome.error
    assert "ingest run" in outcome.error


@pytest.mark.parametrize(
    ("size", "total", "cursor"),
    [(1000, None, "1000"), (999, None, None), (1000, 1000, None), (1000, 2500, "1000")],
)
def test_identifiers_go_on_until_the_total_or_a_short_page(lake, state, size, total, cursor):
    page = IdentifierPage(
        rows=(InstrumentIdentifiersRow(ticker="AAA.US", cik="0000000001"),), size=size, total=total
    )
    outcome = _write(lake, state, "id_mapping", "US", (0, page))
    assert outcome.error is None
    assert (outcome.finished, outcome.cursor) == (cursor is None, cursor)
