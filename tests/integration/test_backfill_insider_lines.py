"""The on-request phase that reads insider reports again when their trades
were stored without a line number. It never runs with the rest of the
backfill, says first what it would do, keeps the old rows and carries on
where it stopped. No network."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from stonks import cli
from stonks.ingest.backfill.registry import select_phases
from stonks.ingest.backfill.service import backfill_status, phase_preview
from stonks.ingest.backfill.settings import BackfillSettings
from stonks.ingest.sources.base import DataSourceError
from stonks.store.lake import DuckDBLake
from tests.integration.test_backfill_reference_phases import FreeSource
from tests.integration.test_backfill_runner import _count, _run, clock, vendor
from tests.integration.test_cli_ingest_edgar import workdir
from tests.integration.test_insider_lines import FIRST, LATER, SALES, report, store_as_before

__all__ = ["clock", "vendor", "workdir"]

PHASE = "insider_lines"
A, B = "AAA.US", "BBB.US"
REPORTS = {
    A: [report(1, FIRST, SALES, ticker=A), report(2, LATER, SALES[:1], ticker=A, form="4/A")],
    B: [report(3, FIRST, SALES[:2], ticker=B)],
}


class Reports(FreeSource):
    """The regulator's reports; those numbered in ``unread`` do not load."""

    def __init__(self) -> None:
        super().__init__()
        self.unread: set[str] = set()

    def use_ciks(self, ciks) -> None:
        self.ciks = dict(ciks)

    def fetch_insider_filings(self, ticker, since=None, until=None):
        self.requests.append(ticker)
        rows = [row for rows in REPORTS[ticker] for row in rows]
        return [r for r in rows if r.accession_number not in self.unread]


@pytest.fixture
def old_lake(lake):
    store_as_before(lake, *REPORTS[A], *REPORTS[B])
    return lake


def _go(lake, state, vendor, clock, source, **kwargs):
    settings = BackfillSettings(requests_per_minute=1000, max_attempts=2, retry_backoff_minutes=1)
    kwargs = {"phases": [PHASE], "until_budget": True, **kwargs}
    return _run(lake, state, vendor, clock, settings, sources=lambda _id: source, **kwargs)


def test_it_runs_only_when_named(old_lake, state, vendor, clock):
    assert PHASE not in {p.phase_id for p in select_phases(None)}
    assert [p.phase_id for p in select_phases([PHASE])] == [PHASE]
    _, bstate, _ = _go(old_lake, state, vendor, clock, Reports(), phases=["symbols"])
    settings = BackfillSettings()
    assert PHASE not in {p.phase for p in backfill_status(bstate, settings).phases}
    assert _count(old_lake, "SELECT COUNT(*) FROM insider_transactions") == 3


def test_the_preview_says_how_much_and_changes_nothing(old_lake):
    found = phase_preview(old_lake, PHASE)
    # two reports of A and one of B, and one list of reports a ticker
    assert (found.units, found.rows, found.requests) == (2, 3, 5)
    assert _count(old_lake, "SELECT COUNT(*) FROM insider_transactions") == 3
    with pytest.raises(ValueError, match="part of the whole backfill"):
        phase_preview(old_lake, "edgar")
    with pytest.raises(ValueError, match="has no preview"):
        phase_preview(old_lake, "daily_volume")


def test_it_brings_the_lots_back_keeps_the_old_rows_and_shows_in_the_status(
    old_lake, state, vendor, clock
):
    source = Reports()
    before = vendor.calls
    run, bstate, _ = _go(old_lake, state, vendor, clock, source)
    assert run.stopped == "finished"
    assert vendor.calls == before  # not one metered call
    assert sorted(old_lake.get_insider_transactions(A)["price"]) == [10.00, 10.01, 10.02, 10.03]
    assert sorted(old_lake.get_insider_transactions(B)["price"]) == [10.00, 10.01]
    assert _count(old_lake, "SELECT COUNT(*) FROM insider_transactions WHERE line IS NULL") == 0
    assert _count(old_lake, "SELECT COUNT(*) FROM insider_transactions_replaced") == 3
    assert phase_preview(old_lake, PHASE).units == 0
    [shown] = [p for p in backfill_status(bstate, BackfillSettings()).phases if p.phase == PHASE]
    assert (shown.done, shown.remaining) == (2, 0)
    # a second run has nothing to do
    _go(old_lake, state, vendor, clock, source)
    assert sorted(source.requests) == [A, B]


def test_it_carries_on_after_a_stop(old_lake, state, vendor, clock, monkeypatch):
    from stonks.ingest.backfill.phases.insider_lines import InsiderLinesPhase

    monkeypatch.setattr(InsiderLinesPhase, "batch_size", 1)
    third = report(4, FIRST, SALES[:2], ticker="CCC.US")
    monkeypatch.setitem(REPORTS, "CCC.US", [third])
    store_as_before(old_lake, third)
    source = Reports()

    def left() -> int:
        return _count(old_lake, "SELECT COUNT(*) FROM insider_transactions WHERE line IS NULL")

    # asked to stop after the first ticker: the one already fetched is stored too
    run, bstate, _ = _go(old_lake, state, vendor, clock, source, should_stop=lambda: left() < 4)
    assert run.stopped == "stopped"
    assert left() == 1 and bstate.summary()[PHASE].done == 2
    _go(old_lake, state, vendor, clock, source)
    assert left() == 0
    assert sorted(source.requests) == [A, B, "CCC.US"]


def test_a_report_that_does_not_load_keeps_its_rows_and_fails_its_ticker(
    old_lake, state, vendor, clock
):
    source = Reports()
    source.unread = {"0000000001-26-000003"}
    run, bstate, _ = _go(old_lake, state, vendor, clock, source, until_budget=False)
    assert run.stopped == "finished"
    assert list(old_lake.get_insider_transactions(B)["price"]) == [10.01]
    summary = bstate.summary()[PHASE]
    assert (summary.done, summary.failed) == (1, 1)
    [unit], _ = bstate.failed_units([PHASE], limit=5)
    assert unit.key == B and "1 reports could not be read again" in str(unit.error)


def test_it_waits_until_the_regulators_site_is_set_up(old_lake, state, vendor, clock):
    def build(_id):
        raise DataSourceError("set [sources.edgar] user_agent")

    run, bstate, _ = _run(
        old_lake, state, vendor, clock, phases=[PHASE], until_budget=True, sources=build
    )
    assert run.stopped == "finished"
    assert PHASE not in bstate.summary()


# ---- the command ----------------------------------------------------------------------


def _preview(*args: str):
    return CliRunner().invoke(cli.app, ["ingest", "backfill", "preview", *args])


def test_the_command_reads_the_lake(workdir):
    refused = _preview()
    assert refused.exit_code == 2 and "stonks db init" in refused.output
    with DuckDBLake(workdir / "data" / "lake.duckdb") as lake:
        lake.migrate()
        store_as_before(lake, *REPORTS[A])
    said = _preview()
    assert said.exit_code == 0, said.output
    assert "2 stored rows of 1 tickers" in " ".join(said.output.split())
    assert json.loads(_preview("--json").output)["units"] == 1
    assert _preview("edgar").exit_code == 2
