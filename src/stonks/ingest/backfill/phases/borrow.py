"""Stock borrow rates from IBKR's public short stock files, a free source
(no EODHD budget). The files hold today only, so a market is one unit,
fetched again every day."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import timedelta
from typing import Any

from stonks.ingest.backfill.base import BackfillContext, BackfillPhase, Outcome, passed_day
from stonks.ingest.backfill.replay import ReplaySource
from stonks.ingest.backfill.state import Unit, UnitSpec
from stonks.ingest.sources.base import DataSourceError

SOURCE = "ibkr_borrow"


class BorrowPhase(BackfillPhase):
    phase_id = "borrow"
    order = 71
    title = "Stock borrow rates, daily (free)"
    batch_size = 4
    metered = False
    relist_after = timedelta(hours=6)
    #: under a day, so a run at the same hour every day finds it due
    refresh_after = timedelta(hours=18)

    def ready(self, ctx: BackfillContext) -> str | None:
        try:
            ctx.source_for(SOURCE)
        except DataSourceError as exc:
            return f"the short stock files are not set up: {exc}"
        return None

    def list_units(self, ctx: BackfillContext) -> Iterable[UnitSpec]:
        from stonks.ingest.sources.ibkr_borrow import SHORT_STOCK_MARKETS

        markets = ctx.settings.borrow_markets or list(SHORT_STOCK_MARKETS)
        for market in dict.fromkeys(m.strip().lower() for m in markets if m.strip()):
            yield UnitSpec(market, None, priority=0)

    def estimate(self, unit: Unit) -> int:
        return 0  # free

    def fetch(self, ctx: BackfillContext, unit: Unit) -> list[Any] | None:
        if passed_day(unit.key):
            return None
        return list(ctx.source_for(SOURCE).fetch_borrow_rates(unit.key))

    def write(
        self, ctx: BackfillContext, fetched: Sequence[tuple[Unit, Any]]
    ) -> dict[str, Outcome]:
        out: dict[str, Outcome] = {}
        for unit, rows in fetched:
            if rows is None:
                out[unit.key] = Outcome(note="the day passed before it was fetched")
                continue
            pipeline = ctx.make_pipeline(ReplaySource(SOURCE, {unit.key: rows}))
            result = pipeline.run_borrow_rates([unit.key])
            if result.tickers_failed:
                out[unit.key] = Outcome(error=f"ingest run {result.run_id} failed")
            else:
                out[unit.key] = Outcome(rows=len(rows))
        return out
