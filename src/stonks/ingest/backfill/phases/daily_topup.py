"""Phase 3: top up recent days with one bulk call per exchange and day.

The daily phase runs for days, so a ticker fetched early misses the days
after its fetch. Each day an exchange trades since its first ticker was done
is one unit: one bulk call for the whole exchange, stored for the tickers
fetched on or before that day. Weekdays always count, and a weekend day
counts where the exchange trades on it (crypto, Sunday markets). There is no
look-back limit: a day never listed would stay a hole for good, because a
series whose first and last bars are stored counts as covered. Listing is
cheap and idempotent, so days already done cost nothing.

Each bulk day is stored together with an earlier day that is already in the
lake (the overlap). The vendor sends ``adj_close`` on the basis of the moment
of the fetch, so the pipeline's drift check compares the overlap with the
stored bar and, after a split or dividend since the last fetch, brings every
other stored bar onto the new basis (BE-09). A day that fills a hole behind
days already stored comes with the next of those too, so the newer bars
follow their own basis. One fetched overlap serves the days fetched in the
next minutes, so a catch-up costs little more than one call a day. A holiday
has no rows to compare, so the overlap is the nearest stored day that has
any."""

from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from datetime import date, datetime, timedelta
from itertools import islice
from typing import Any, NamedTuple

import pandas as pd

from stonks.ingest.backfill.base import BackfillContext, BackfillPhase, Outcome, exchange_of
from stonks.ingest.backfill.replay import ReplaySource
from stonks.ingest.backfill.state import Unit, UnitSpec
from stonks.ingest.quality import previous_closes, stale_bulk_day
from stonks.logging import get_logger

_log = get_logger("stonks.ingest.backfill.daily_topup")

#: How far back the overlap looks for a stored day, in calendar days, and
#: how many bulk calls it may spend (the longest market holidays are about
#: seven weekdays).
_OVERLAP_DAYS = 30
_OVERLAP_CALLS = 8
#: How long a fetched overlap serves later days. Short, because the vendor
#: moves the basis at a time of its own, not at midnight.
_OVERLAP_MAX_AGE = timedelta(minutes=10)
_WEEKDAYS = frozenset(range(1, 6))
_EVERY_DAY = frozenset(range(1, 8))


class _Overlap(NamedTuple):
    exchange: str
    #: the nearest stored day, and the one that had rows (it may lie behind
    #: a holiday)
    nearest: date
    day: date
    fetched_at: datetime
    rows: list[Any]


def _split(key: str) -> tuple[str, date]:
    exchange, _, day = key.rpartition(":")
    return exchange, date.fromisoformat(day)


def _row_day(row: Any, default: date) -> date:
    value = getattr(row, "date", None)
    return value if isinstance(value, date) else default


def _session_weekdays(ctx: BackfillContext, samples: dict[str, str]) -> dict[str, frozenset[int]]:
    """The ISO weekdays each exchange's bulk day is fetched for: Monday to
    Friday always, a weekend day where the vendor lists it as a working day
    (Sunday markets), and every day for crypto. ``samples`` names one ticker
    of each exchange."""
    listed: dict[str, set[int]] = defaultdict(set)
    for exchange, days in ctx.lake.con.execute(
        "SELECT exchange, working_days FROM exchange_details WHERE working_days IS NOT NULL"
    ).fetchall():
        listed[str(exchange).upper()] |= {int(d) for d in str(days).split(",") if d.isdigit()}
    classes = ctx.lake.get_asset_classes(list(samples.values()))
    return {
        exchange: _EVERY_DAY
        if classes.get(ticker) == "crypto"
        else _WEEKDAYS | listed.get(exchange, set())
        for exchange, ticker in samples.items()
    }


class DailyTopupPhase(BackfillPhase):
    phase_id = "daily_topup"
    order = 21
    title = "Recent days by bulk call"
    batch_size = 1

    def __init__(self) -> None:
        #: ticker -> the day its daily history was fetched, read when the
        #: phase lists its units (each run, after the daily phase)
        self._done: dict[str, date] | None = None
        #: exchange -> the ISO weekdays it trades on
        self._weekdays: dict[str, frozenset[int]] = {}
        #: exchange -> its listed days that are not in the lake yet
        self._open: dict[str, set[date]] = {}
        #: exchange -> the days earlier runs stored
        self._stored: dict[str, set[date]] = {}
        #: The overlap fetched last on each side of a bulk day (-1 before,
        #: 1 after). Fetches take turns on it.
        self._overlap: dict[int, _Overlap] = {}
        self._turn = threading.Lock()

    def list_units(self, ctx: BackfillContext) -> Iterable[UnitSpec]:
        self._done = ctx.state.done_since("daily")
        # the phase object outlives a run (and may meet another lake)
        self._overlap = {}
        first_done: dict[str, date] = {}
        samples: dict[str, str] = {}
        for ticker, day in self._done.items():
            exchange = exchange_of(ticker)
            if exchange is not None and (exchange not in first_done or day < first_done[exchange]):
                first_done[exchange], samples[exchange] = day, ticker
        self._weekdays = _session_weekdays(ctx, samples)
        stored = ctx.state.done_since(self.phase_id)
        self._open = {exchange: set() for exchange in first_done}
        self._stored = {exchange: set() for exchange in first_done}
        yesterday = ctx.today - timedelta(days=1)
        for exchange, start in sorted(first_done.items()):
            day = start
            while day <= yesterday:
                if self._trades(exchange, day):
                    key = f"{exchange}:{day.isoformat()}"
                    side = self._stored if key in stored else self._open
                    side[exchange].add(day)
                    yield UnitSpec(key, exchange, priority=0)
                day += timedelta(days=1)

    def _trades(self, exchange: str, day: date) -> bool:
        return day.isoweekday() in self._weekdays.get(exchange, _WEEKDAYS)

    def estimate(self, unit: Unit) -> int:
        # the day and its overlap (more only next to a holiday or in a hole)
        return 200

    def fetch(self, ctx: BackfillContext, unit: Unit) -> list[Any]:
        """The bulk day and the overlap the drift check needs."""
        exchange, day = _split(unit.key)
        with self._turn:
            rows = list(ctx.source.fetch_bulk_eod(exchange, day))
            if rows:
                before = self._overlap_rows(ctx, exchange, day, -1)
                rows += before + self._overlap_rows(ctx, exchange, day, 1)
        return rows

    def _overlap_rows(self, ctx: BackfillContext, exchange: str, day: date, side: int) -> list[Any]:
        """The rows of the nearest day in the lake on one side of ``day``
        that has any, or the overlap fetched a moment ago."""
        now = ctx.clock()
        held = self._overlap.get(side)
        if (
            held is not None
            and held.exchange == exchange
            and now - held.fetched_at <= _OVERLAP_MAX_AGE
            and (held.day < day if side < 0 else held.nearest > day)
        ):
            return held.rows
        days = self._stored_before(exchange, day) if side < 0 else self._stored_after(exchange, day)
        nearest: date | None = None
        for other in islice(days, _OVERLAP_CALLS):
            nearest = nearest or other
            rows = [
                r
                for r in ctx.source.fetch_bulk_eod(exchange, other)
                if (_row_day(r, other) - day).days * side > 0
            ]
            if rows:
                self._overlap[side] = _Overlap(exchange, nearest, other, now, rows)
                return rows
        return []

    def _stored_before(self, exchange: str, day: date) -> Iterator[date]:
        """Trading days before ``day``, newest first. A day still in hand
        does not count: its write may fail."""
        still_open = self._open.get(exchange, set())
        for back in range(1, _OVERLAP_DAYS + 1):
            before = day - timedelta(days=back)
            if self._trades(exchange, before) and before not in still_open:
                yield before

    def _stored_after(self, exchange: str, day: date) -> Iterator[date]:
        """Days after ``day`` that earlier runs stored, oldest first (none
        unless ``day`` fills a hole)."""
        last = day + timedelta(days=_OVERLAP_DAYS)
        yield from sorted(d for d in self._stored.get(exchange, ()) if day < d <= last)

    def write(
        self, ctx: BackfillContext, fetched: Sequence[tuple[Unit, Any]]
    ) -> dict[str, Outcome]:
        done = self._done if self._done is not None else ctx.state.done_since("daily")
        out: dict[str, Outcome] = {}
        for unit, rows in fetched:
            exchange, day = _split(unit.key)
            by_ticker: dict[str, list[Any]] = defaultdict(list)
            for row in rows:
                finished = done.get(row.ticker)
                # a ticker fetched after this day already holds its bar
                if finished is not None and finished <= day:
                    by_ticker[row.ticker].append(row)
            if not by_ticker:
                out[unit.key] = Outcome(note="no ticker needed this day")
            else:
                stale = self._stale(ctx, unit, day, by_ticker) if unit.cursor is None else None
                if stale is not None:
                    out[unit.key] = Outcome(error=stale)
                else:
                    out[unit.key] = self._write_day(ctx, unit, day, by_ticker)
            if out[unit.key].error is None and out[unit.key].finished:
                self._open.get(exchange, set()).discard(day)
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
            result = ctx.make_pipeline(replay).run_prices(chunk, until=day)
            rows += result.tickers_ok
            failed += result.tickers_failed
            stored += len(chunk)
            ctx.heartbeat(f"storing {unit.key}: {stored:,} of {total:,} tickers")
        note = f"{failed} tickers not stored" if failed else None
        return Outcome(rows=rows, note=note)
