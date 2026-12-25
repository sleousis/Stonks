"""Read the insider reports again whose trades were stored without a line
number (DuckDB 042). Free: SEC EDGAR, at its own pace.

Lots of one size in one report used to be stored as one row, so the others
are missing and only the report itself can bring them back. Once a report is
read again its lines take the place of the old rows, which move to
``insider_transactions_replaced``.

The phase runs only when it is named (``on_request``):
``stonks ingest backfill preview`` says how much there is,
``stonks ingest backfill run --phases insider_lines`` does it, one ticker a
unit, and carries on where it stopped. A report that could not be read keeps
its old rows, and its ticker is tried again like any failed unit."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from stonks.frames import column
from stonks.ingest.backfill.base import (
    BackfillContext,
    BackfillPhase,
    Outcome,
    PhasePreview,
    exchange_of,
)
from stonks.ingest.backfill.replay import ReplaySource
from stonks.ingest.backfill.state import Unit, UnitSpec
from stonks.ingest.sources.base import DataSourceError
from stonks.ingest.sources.edgar import MIN_REQUEST_INTERVAL_SECONDS
from stonks.store.lake import DuckDBLake

SOURCE = "edgar"


class InsiderLinesPhase(BackfillPhase):
    phase_id = "insider_lines"
    order = 90
    title = "Older insider trades, read again line by line (free)"
    batch_size = 4
    metered = False
    on_request = True

    def ready(self, ctx: BackfillContext) -> str | None:
        try:
            ctx.source_for(SOURCE)
        except DataSourceError as exc:
            return f"SEC EDGAR is not set up: {exc}"
        return None

    def list_units(self, ctx: BackfillContext) -> Iterable[UnitSpec]:
        from stonks.ingest.sec_match import delisted_us_ciks

        # a name delisted since is found by its stored SEC number
        ctx.source_for(SOURCE).use_ciks(delisted_us_ciks(ctx.lake))  # type: ignore[attr-defined]
        for ticker in column(ctx.lake.insider_reports_without_lines(), "ticker"):
            yield UnitSpec(str(ticker), exchange_of(str(ticker)))

    def estimate(self, unit: Unit) -> int:
        return 0  # free

    def preview(self, lake: DuckDBLake) -> PhasePreview:
        found = lake.insider_reports_without_lines()
        # one request a report, and one for each ticker's list of them
        requests = sum(column(found, "to_read").tolist()) + len(found)
        return PhasePreview(
            units=len(found),
            rows=sum(column(found, "rows").tolist()),
            requests=requests,
            hours=round(requests * MIN_REQUEST_INTERVAL_SECONDS / 3600, 1),
        )

    def fetch(self, ctx: BackfillContext, unit: Unit) -> dict[str, list[Any]]:
        rows = ctx.source_for(SOURCE).fetch_insider_filings(unit.key)
        return {f"insiders:{unit.key}": list(rows)}

    def write(
        self, ctx: BackfillContext, fetched: Sequence[tuple[Unit, Any]]
    ) -> dict[str, Outcome]:
        out: dict[str, Outcome] = {}
        for unit, results in fetched:
            result = ctx.make_pipeline(ReplaySource(SOURCE, results)).run_insider_filings(
                [unit.key]
            )
            left = ctx.lake.insider_reports_without_lines([unit.key])
            if result.tickers_failed:
                error = f"ingest run {result.run_id} could not store it"
                out[unit.key] = Outcome(error=error)
            elif len(left):
                missing = sum(column(left, "reports").tolist())
                error = f"{missing} reports could not be read again"
                out[unit.key] = Outcome(error=error)
            else:
                out[unit.key] = Outcome(rows=sum(len(v) for v in results.values()))
        return out
