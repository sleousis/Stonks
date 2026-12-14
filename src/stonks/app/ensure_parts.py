"""An ensure job (``universe_ensure``, ``lab_ensure``) in parts: a restart
ends it after the ticker in hand, and the next start fetches the tickers
left (REQ-OPS-CD-48, :mod:`stonks.app.part_cursor`)."""

from __future__ import annotations

from collections.abc import Callable

from stonks.app.jobs import JobContext
from stonks.app.part_cursor import PartCursor
from stonks.core.interval import Interval
from stonks.ingest.ensure import DataEnsurer, EnsureReport

__all__ = ["ensure_in_parts"]


def ensure_in_parts(
    job: JobContext | None, ensurer: DataEnsurer, first: Callable[[], EnsureReport]
) -> EnsureReport:
    """Run ``first`` (it calls ``ensurer.ensure``), or go on with the tickers
    a restart left, over the window the first part settled on. Parks the job
    when the app asks for a restart again, else returns the report of every
    part together."""
    cursor = PartCursor.of(job)
    if cursor is not None and cursor.tickers_left and "report" in cursor.state:
        before = EnsureReport.model_validate(cursor.state["report"])
        rest = ensurer.ensure(
            cursor.tickers_left, before.start, before.end, Interval.parse(before.interval)
        )
        report = before.plus(rest)
    else:
        cursor = PartCursor()
        report = first()
    left = set(ensurer.left)
    run_ids = [*cursor.run_ids, *([report.run_id] if report.run_id is not None else [])]
    PartCursor(
        tickers_done=[*cursor.tickers_done, *(t for t in ensurer.asked if t not in left)],
        tickers_left=list(ensurer.left),
        tickers_ok=report.tickers_fetched,
        tickers_failed=report.tickers_failed,
        run_ids=list(dict.fromkeys(run_ids)),
        state={"report": report.model_dump(mode="json")},
    ).park_if_left()
    return report
