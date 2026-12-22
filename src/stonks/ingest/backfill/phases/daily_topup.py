"""Phase 3: top up recent days with one bulk call per exchange and day.

The daily phase runs for days, so a ticker fetched early misses the days
after its fetch. Each weekday since the first ticker of an exchange was
done is one unit: one bulk call for the whole exchange, stored for the
tickers fetched on or before that day. There is no look-back limit: a
day never listed would stay a hole for good, because a series whose
first and last bars are stored counts as covered. Listing is cheap and
idempotent, so days already done cost nothing.

Each bulk day is fetched with the weekday before it (the overlap), unless
this run already fetched that day for the exchange today. The vendor
sends ``adj_close`` on the basis of the day of the fetch, so the
pipeline's drift check compares the overlap with the stored bar and,
after a split or dividend since the last fetch, scales the older bars
onto the new basis (BE-09). A series never mixes two bases."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from typing import Any

import pandas as pd

from stonks.ingest.backfill.base import BackfillContext, BackfillPhase, Outcome, exchange_of
from stonks.ingest.backfill.replay import ReplaySource
from stonks.ingest.backfill.state import Unit, UnitSpec
from stonks.ingest.quality import previous_closes, stale_bulk_day
from stonks.logging import get_logger

_log = get_logger("stonks.ingest.backfill.daily_topup")


def _split(key: str) -> tuple[str, date]:
    exchange, _, day = key.rpartition(":")
    return exchange, date.fromisoformat(day)


def _weekday_before(day: date) -> date:
    before = day - timedelta(days=1)
    while before.weekday() >= 5:
        before -= timedelta(days=1)
    return before


def _row_day(row: Any, default: date) -> date:
    value = getattr(row, "date", None)
    return value if isinstance(value, date) else default


class DailyTopupPhase(BackfillPhase):
    phase_id = "daily_topup"
    order = 21
    title = "Recent days by bulk call"
    batch_size = 1

    def __init__(self) -> None:
        #: ticker -> the day its daily history was fetched, read when the
        #: phase lists its units (each run, after the daily phase)
        self._done: dict[str, date] | None = None
        #: (exchange, bulk day) -> the UTC day this run fetched it. Its
        #: rows are on today's basis, so the next day needs no overlap.
        self._fetched: dict[tuple[str, date], date] = {}

    def list_units(self, ctx: BackfillContext) -> Iterable[UnitSpec]:
        self._done = ctx.state.done_since("daily")
        # the phase object outlives a run (and may meet another lake), so
        # what an earlier run fetched never spares an overlap
        self._fetched = {}
        first_done: dict[str, date] = {}
        for ticker, day in self._done.items():
            exchange = exchange_of(ticker)
            if exchange is not None and (exchange not in first_done or day < first_done[exchange]):
                first_done[exchange] = day
        yesterday = ctx.today - timedelta(days=1)
        for exchange, start in sorted(first_done.items()):
            day = start
            while day <= yesterday:
                if day.weekday() < 5:
                    yield UnitSpec(f"{exchange}:{day.isoformat()}", exchange, priority=0)
                day += timedelta(days=1)

    def estimate(self, unit: Unit) -> int:
        return 200  # the day and, at most, its overlap

    def fetch(self, ctx: BackfillContext, unit: Unit) -> list[Any]:
        """The bulk day, plus the weekday before it when this run has not
        fetched that one today (the overlap the drift check needs)."""
        exchange, day = _split(unit.key)
        before = _weekday_before(day)
        overlap = self._fetched.get((exchange, before)) != ctx.today
        # marked before the call: the next day's fetch may start while this
        # one runs, and is stored after it. A failed day is fetched again
        # later with its own overlap, which brings both onto one basis.
        self._fetched[(exchange, day)] = ctx.today
        try:
            rows = list(ctx.source.fetch_bulk_eod(exchange, day))
            if overlap:
                more = ctx.source.fetch_bulk_eod(exchange, before)
                rows.extend(r for r in more if _row_day(r, before) < day)
        except BaseException:
            self._fetched.pop((exchange, day), None)
            raise
        return rows

    def write(
        self, ctx: BackfillContext, fetched: Sequence[tuple[Unit, Any]]
    ) -> dict[str, Outcome]:
        done = self._done if self._done is not None else ctx.state.done_since("daily")
        out: dict[str, Outcome] = {}
        for unit, rows in fetched:
            day = _split(unit.key)[1]
            by_ticker: dict[str, list[Any]] = defaultdict(list)
            for row in rows:
                finished = done.get(row.ticker)
                # a ticker fetched after this day already holds its bar
                if finished is not None and finished <= day:
                    by_ticker[row.ticker].append(row)
            if not by_ticker:
                out[unit.key] = Outcome(note="no ticker needed this day")
                continue
            stale = self._stale(ctx, unit, day, by_ticker) if unit.cursor is None else None
            if stale is not None:
                out[unit.key] = Outcome(error=stale)
                continue
            out[unit.key] = self._write_day(ctx, unit, day, by_ticker)
        return out

    def _stale(
        self, ctx: BackfillContext, unit: Unit, day: date, by_ticker: dict[str, list[Any]]
    ) -> str | None:
        """Why the bulk day must not be stored: most tickers repeat their
        stored close of the day before, so the vendor most likely resent
        yesterday's file (REQ-DATA-QUAL-14). The unit fails and is fetched
        again later. ``None``: the day looks live."""
        config = ctx.make_pipeline(ReplaySource(ctx.source.source_id, {})).quality_config
        if config.stale_bulk_share is None:
            return None
        rows = [r for rs in by_ticker.values() for r in rs if _row_day(r, day) == day]
        frame = pd.DataFrame({"ticker": [r.ticker for r in rows], "close": [r.close for r in rows]})
        previous = previous_closes(ctx.lake, sorted(by_ticker), day)
        flag = stale_bulk_day(_split(unit.key)[0], day, frame, previous, config)
        if flag is None:
            return None
        _log.warning("backfill.stale_bulk_day", unit=unit.key, detail=flag.detail)
        return f"stale bulk day: {flag.detail}"

    def _write_day(
        self, ctx: BackfillContext, unit: Unit, day: date, by_ticker: dict[str, list[Any]]
    ) -> Outcome:
        """Store one bulk day in chunks of ``write_chunk_tickers``, in ticker
        order and after the unit's cursor (where a stopped write got to).
        Each chunk beats the heartbeat; a stop request ends the unit after
        the chunk in hand as a step, so a pause never waits for the hours a
        big exchange takes. A lake writer waiting for the lane ends the
        write the same way, marked ``gave_way``, after at least one chunk:
        the runner lets the writer in and goes on from the cursor with the
        rows already fetched."""
        tickers = sorted(t for t in by_ticker if unit.cursor is None or t > unit.cursor)
        size = ctx.settings.write_chunk_tickers
        total = len(by_ticker)
        stored = total - len(tickers)
        rows = failed = 0
        for start in range(0, len(tickers), size):
            if ctx.should_stop():
                # nothing of this chunk is stored: resume after the last one
                last = tickers[start - 1] if start else (unit.cursor or "")
                return Outcome(rows=rows, finished=False, cursor=last)
            if start and ctx.should_give_way():
                # one chunk per turn at least, so the backfill always moves
                return Outcome(rows=rows, finished=False, cursor=tickers[start - 1], gave_way=True)
            chunk = tickers[start : start + size]
            replay = ReplaySource(ctx.source.source_id, {t: by_ticker[t] for t in chunk})
            # the overlap day comes first, so the drift check sees it
            since = min((_row_day(r, day) for t in chunk for r in by_ticker[t]), default=day)
            result = ctx.make_pipeline(replay).run_prices(chunk, since=since, until=day)
            rows += result.tickers_ok
            failed += result.tickers_failed
            stored += len(chunk)
            ctx.heartbeat(f"storing {unit.key}: {stored:,} of {total:,} tickers")
        note = f"{failed} tickers not stored" if failed else None
        return Outcome(rows=rows, note=note)
