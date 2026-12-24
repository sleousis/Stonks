"""On request only: put the stored daily volume on the as-traded basis.

Bars stored before the rule carry the vendor's volume, restated for the
splits of before their fetch (``ingest/volume_repair.py``). Each unit is one
series with a split whose basis is not on record. Its history is fetched
again and the volume of the bars from before its last split replaced, after
the old values went to a backup file. Prices stay.

``uv run python -m stonks.ingest.volume_repair check`` shows what it would go
through. It changes stored history, so no run includes it unless a person
names the phase, and it stops, resumes and keeps to the call budget like
every other phase."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from stonks.ingest.backfill.base import (
    BackfillContext,
    BackfillPhase,
    Outcome,
    exchange_of,
    pipeline_outcomes,
)
from stonks.ingest.backfill.replay import ReplaySource
from stonks.ingest.backfill.state import Unit, UnitSpec
from stonks.ingest.volume_repair import CALLS_PER_TICKER, PHASE_ID, series_with_split


class DailyVolumePhase(BackfillPhase):
    phase_id = PHASE_ID
    order = 31
    title = "Volume before splits"
    batch_size = 8
    on_request = True

    def list_units(self, ctx: BackfillContext) -> Iterable[UnitSpec]:
        skip = {e.upper() for e in ctx.settings.skip_exchanges}
        _total, unknown = series_with_split(ctx.lake, today=ctx.today)
        for ticker in unknown:
            exchange = exchange_of(ticker)
            if exchange not in skip:
                yield UnitSpec(ticker, exchange, priority=0)

    def estimate(self, unit: Unit) -> int:
        return CALLS_PER_TICKER

    def fetch(self, ctx: BackfillContext, unit: Unit) -> list[Any]:
        return list(ctx.source.fetch_prices(unit.key))

    def write(
        self, ctx: BackfillContext, fetched: Sequence[tuple[Unit, Any]]
    ) -> dict[str, Outcome]:
        rows = {unit.key: bars for unit, bars in fetched}
        pipeline = ctx.make_pipeline(ReplaySource(ctx.source.source_id, rows))
        result, corrected = pipeline.run_volume_correction(list(rows))
        out = pipeline_outcomes(result, rows, {k: c.changed for k, c in corrected.items()})
        for key, correction in corrected.items():
            if correction.unmatched and out[key].error is None:
                note = f"{correction.unmatched} bars kept: the vendor sent no volume for them"
                out[key] = Outcome(rows=correction.changed, note=note)
        return out
