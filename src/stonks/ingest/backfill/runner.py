"""Runs backfill phases in order until the work or the budget runs out.

For each phase the runner lists its units (when the listing is stale),
then takes batches of runnable units. A batch is fetched on at most
``network_threads`` threads while the previous batch is written on the
runner's thread, so at most two batches sit in memory.

Each unit ends its turn in one of four ways:

- done (or a step done, with a cursor to resume at);
- a soft failure: the attempt is counted and the unit waits, doubling the
  wait each time, until ``max_attempts`` marks it failed;
- not found (HTTP 404): done with nothing stored, asked again only when
  the phase refreshes its units;
- stopped by the budget or the vendor's quota: left as it was, so the next
  run picks it up. The run then sleeps until the budget refills, or
  returns when ``until_budget`` is set so a scheduler can rerun it;
- refused for going too fast (HTTP 429 after the source's own retries, or
  a source's ``RateLimitedError``):
  left as it was, no attempt counted, and the run pauses a minute (twice
  that after each refusal in a row, up to 15 minutes) before going on. A
  unit refused ``_UNIT_REFUSALS`` times in a row waits like a soft failure
  but is never given up on, so the units after it get their turn. A source
  that refuses ``_PHASE_REFUSALS`` batches in a row, with nothing stored
  between them, ends its phase for this pass, so the other phases run.

A phase with ``refresh_after`` puts its finished units back in the queue
once they are that old, when it lists its units. Units never fetched go
first, and a refresh spends the same budget.

Phases that read free sources (``metered = False``) spend no budget. When
the day's budget runs out they keep running until the reset, then give
way to the metered phases again.

A phase whose listing fails is skipped for this pass and listed again on
the next run. A write that raises is split per unit, so only the unit
that cannot be stored fails. The calls spent are stored however the run
ends, an interrupt included.

A native crash (the lake engine aborting the process) raises nothing, so
each write is guarded: its units are marked in flight in the state
database first and cleared after. The next run counts a crash for every
unit still marked, writes those units one at a time, and marks a unit
failed after its second crash, so one poison batch cannot stop every
later run.

A host process (the app's backfill job, ``stonks.app.backfill_job``) passes
two hooks. ``should_stop`` is asked between batches, before each phase and
while the run sleeps: once it answers true the run stores the batch in
flight and returns ``stopped``. ``write_gate`` wraps every write (outside
the in-flight marks), so the host can hold its lake-writer lane for one
batch at a time; a gate that raises :class:`StopRun` ends the run with no
unit marked and no attempt counted. ``heartbeat`` is told what the run
does now: before each listing and write, every few seconds while it waits
on a fetch, and while it sleeps. Phases get both hooks on the context
(``should_stop`` and ``heartbeat``), so a long write can stop between
chunks. The run never sits silent: no wait goes on without a beat and a
stop check, and a fetch that does not answer a stop request within
``_STOP_GRACE_SECONDS`` is left behind (its unit stays as it was).

``give_way`` says another writer waits for the host's lane. A long write
(a bulk day) then stops after the chunk in hand with a ``gave_way`` step.
The runner stores the step (cursor kept, in-flight mark cleared), leaves
the gate so the writer gets in, and takes the gate again to write the
same fetched rows on from the cursor. A stop asked meanwhile leaves the
unit at its cursor for the next run.

``low_disk`` says why the disk is too full to go on (``None``: it is not).
It is asked wherever a stop request is, so the batch in flight is stored
and the run returns ``disk`` with the reason (REQ-DATA-BF-15). ``pulse`` is
told when the work moves and when the run waits on purpose, which is how a
stall shows (REQ-DATA-BF-13, :mod:`stonks.ingest.backfill.pulse`).
"""

from __future__ import annotations

import contextlib
import dataclasses
import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

import requests

from stonks.ingest.backfill.base import BackfillContext, BackfillPhase, Outcome
from stonks.ingest.backfill.budget import BudgetExhausted, CallBudget
from stonks.ingest.backfill.state import Unit
from stonks.ingest.pipeline import _SOFT_FAIL_EXCEPTIONS
from stonks.ingest.redact import format_exception
from stonks.ingest.sources.base import QuotaExceededError, RateLimitedError, UnknownSymbolError
from stonks.logging import get_logger
from stonks.store.failures import lake_lost
from stonks.store.ingest_runs import recover_interrupted_ingest_runs

_log = get_logger("stonks.ingest.backfill.runner")

StopReason = Literal["finished", "budget", "cap", "waiting", "stopped", "disk"]


class RunPulse(Protocol):
    """Told when the work moves (``pulse.PulseWriter``)."""

    def moved(self) -> None: ...

    def waiting(self, until: datetime) -> None: ...


class _NoPulse:
    def moved(self) -> None:
        return None

    def waiting(self, until: datetime) -> None:
        return None


class StopRun(BaseException):  # a signal, not an error: never a unit's failure
    """Ends the run now (a stop request, or a write gate that cannot open).
    Units not yet written stay as they were, so the next run picks them up."""


#: Longest single sleep, so a stop request is noticed between naps.
_NAP_SECONDS = 300.0
#: First pause after the vendor refuses requests for going too fast, and the
#: longest one (the pause doubles with each refusal in a row).
_RATE_PAUSE_SECONDS = 60.0
_RATE_PAUSE_MAX_SECONDS = 900.0
#: Times in a row a unit may be refused for going too fast before it waits
#: and lets the units after it go first.
_UNIT_REFUSALS = 3
#: Batches in a row a source may refuse before its phase ends for this pass.
_PHASE_REFUSALS = 5
#: Wait before a phase left early that way is tried again.
_REFUSED_PHASE_SECONDS = 1800.0
#: Longest wait on a fetch thread between two heartbeats and stop checks.
_BEAT_SECONDS = 5.0
#: How long a stop request waits for the fetches in flight to answer
#: before the run ends without them (a vendor call has its own timeout,
#: so this only cuts a fetch that hangs).
_STOP_GRACE_SECONDS = 120.0


@dataclass
class RunReport:
    stopped: StopReason = "finished"
    detail: str = ""
    units_done: int = 0
    units_failed: int = 0
    units_retry: int = 0
    calls: int = 0
    phases: dict[str, int] = field(default_factory=dict)


@dataclass
class _Fetched:
    unit: Unit
    payload: Any = None
    error: BaseException | None = None
    calls: int = 0
    #: Counts the calls while the fetch runs (``None``: not started yet).
    tracker: Any = None


class BackfillRunner:
    def __init__(
        self,
        ctx: BackfillContext,
        phases: Sequence[BackfillPhase],
        budget: CallBudget,
        *,
        until_budget: bool = False,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] | None = None,
        should_stop: Callable[[], bool] | None = None,
        write_gate: Callable[[], AbstractContextManager[object]] | None = None,
        heartbeat: Callable[[str], None] | None = None,
        give_way: Callable[[], bool] | None = None,
        low_disk: Callable[[], str | None] | None = None,
        pulse: RunPulse | None = None,
    ) -> None:
        self._ctx = ctx
        self._host_stop = should_stop or (lambda: False)
        self._low_disk = low_disk or (lambda: None)
        #: Why the disk is too full, once it was. Kept for the rest of the
        #: run: space that comes back does not restart it.
        self._disk_problem: str | None = None
        self._pulse = pulse or _NoPulse()
        self._write_gate = write_gate or contextlib.nullcontext
        self._heartbeat = heartbeat or (lambda detail: None)
        # a long write stops between chunks and says how far it got
        ctx.should_stop = self._should_stop
        ctx.heartbeat = self._chunk_stored
        # a long write lets a waiting lake writer in between chunks
        ctx.should_give_way = give_way or (lambda: False)
        self._phases = list(phases)
        self._budget = budget
        self._until_budget = until_budget
        self._sleep = sleep
        self._clock = clock or (lambda: datetime.now(UTC))
        self._report = RunReport()
        self._rate_pauses = 0
        #: Refusals in a row per unit.
        self._refusals: dict[tuple[str, str], int] = {}
        #: Phases left early in the current pass because their source kept
        #: refusing requests, with what it said last.
        self._refused: dict[str, str] = {}
        self._refusal = ""
        #: Phases whose listing failed in the current pass.
        self._unlisted: list[str] = []
        #: Phases that cannot run now (a source that is not set up).
        self._skipped: set[str] = set()
        self._exchanges = sorted(ctx.exchanges) if ctx.exchanges is not None else None
        #: While the budget is used up, free phases run until this moment.
        self._deadline: datetime | None = None

    # ---- the loop -----------------------------------------------------------------

    def run(self) -> RunReport:
        self._recover_crashed()
        try:
            return self._loop()
        except StopRun as exc:
            if self._disk_problem is not None and not self._host_stop():
                return self._stop("disk", self._disk_problem)
            return self._stop("stopped", str(exc) or "stop requested")
        finally:
            # an interrupt or a crash still stores the calls already spent
            self._flush_calls()

    def _recover_crashed(self) -> None:
        """Units the last run died while writing (see the module notes),
        and the data update rows that died with them."""
        try:
            recover_interrupted_ingest_runs(self._ctx.lake)
        except Exception as exc:  # the backfill still runs
            _log.warning("backfill.recover_ingest_runs_failed", error=str(exc))
        for unit in self._ctx.state.recover_crashed():
            _log.error(
                "backfill.unit_crashed_process",
                phase=unit.phase,
                unit=unit.key,
                crashes=unit.crashes,
                status=unit.status,
            )
            if unit.status == "failed":
                self._report.units_failed += 1

    def _should_stop(self) -> bool:
        """The host asked for a stop, or the disk is too full to go on."""
        if self._host_stop():
            return True
        if self._disk_problem is None:
            try:
                self._disk_problem = self._low_disk()
            except Exception as exc:  # a disk that cannot be asked is not full
                _log.warning("backfill.disk_check_failed", error=str(exc))
        return self._disk_problem is not None

    def _chunk_stored(self, detail: str) -> None:
        """A long write stored a chunk: the run moved and is alive."""
        self._pulse.moved()
        self._beat(detail)

    def _check_stop(self) -> None:
        if self._should_stop():
            raise StopRun("stop requested")

    def _beat(self, detail: str) -> None:
        """Tell the host what the run does now. Never raises."""
        try:
            self._heartbeat(detail)
        except Exception as exc:  # a heartbeat never stops the backfill
            _log.warning("backfill.heartbeat_failed", error=str(exc))

    def _loop(self) -> RunReport:
        while True:
            self._unlisted, self._skipped, self._refused = [], set(), {}
            try:
                for phase in self._phases:
                    self._check_stop()
                    self._run_phase(phase)
            except BudgetExhausted as exc:
                self._flush_calls()
                if exc.resets_at is None:
                    return self._stop("cap", exc.reason)
                # free sources spend no budget: use the wait until the reset
                self._run_unmetered(exc.resets_at)
                if self._until_budget:
                    return self._stop("budget", exc.reason)
                _log.info("backfill.sleeping", reason=exc.reason, until=exc.resets_at.isoformat())
                self._sleep_until(exc.resets_at)
                self._budget.refresh()
                continue
            self._flush_calls()
            # a phase this pass could not run is not waited for: its retries
            # may be due already, and the run would spin on them
            idle = self._skipped | set(self._unlisted) | set(self._refused)
            retry_at = self._ctx.state.next_retry_at(
                [p.phase_id for p in self._phases if p.phase_id not in idle], self._exchanges
            )
            slowed = ""
            if self._refused:
                # work is left there, so the run is not finished
                again = self._clock() + timedelta(seconds=_REFUSED_PHASE_SECONDS)
                retry_at = again if retry_at is None else min(retry_at, again)
                slowed = f", the source of {', '.join(self._refused)} asked to slow down"
                slowed += f" ({next(iter(self._refused.values()))})"
            if retry_at is None:
                detail = "no work left"
                if self._unlisted:
                    detail += f", listing failed for {', '.join(self._unlisted)} (next run)"
                return self._stop("finished", detail)
            if self._until_budget:
                return self._stop("waiting", f"retries wait until {retry_at.isoformat()}{slowed}")
            _log.info("backfill.waiting_for_retries", until=retry_at.isoformat())
            self._sleep_until(retry_at, slowed)

    def _run_unmetered(self, until: datetime) -> None:
        """Run the phases that read free sources until ``until`` (the
        budget's reset) or until they run out of work."""
        free = [p for p in self._phases if not p.metered]
        if not free:
            return
        self._deadline = until
        try:
            for phase in free:
                self._check_stop()
                if self._past_deadline():
                    return
                try:
                    self._run_phase(phase)
                except BudgetExhausted:  # pragma: no cover - free phases spend nothing
                    return
        finally:
            self._deadline = None
            self._flush_calls()

    def _past_deadline(self) -> bool:
        return self._deadline is not None and self._clock() >= self._deadline

    def _stop(self, reason: StopReason, detail: str) -> RunReport:
        self._report.stopped = reason
        self._report.detail = detail
        self._report.calls = self._budget.run_spent
        _log.info(
            "backfill.stopped",
            reason=reason,
            detail=detail,
            calls=self._report.calls,
            done=self._report.units_done,
            failed=self._report.units_failed,
        )
        return self._report

    def _sleep_until(self, moment: datetime, why: str = "") -> None:
        while True:
            self._check_stop()
            left = (moment - self._clock()).total_seconds()
            if left <= 0:
                return
            self._pulse.waiting(moment)
            self._beat(f"waiting until {moment.isoformat(timespec='minutes')}{why}")
            self._sleep(min(left, _NAP_SECONDS))

    # ---- one phase ----------------------------------------------------------------

    def _run_phase(self, phase: BackfillPhase) -> None:
        ctx = self._ctx
        why_not = phase.ready(ctx)
        if why_not is not None:
            self._skipped.add(phase.phase_id)
            _log.info("backfill.phase_skipped", phase=phase.phase_id, reason=why_not)
            return
        listed = ctx.state.listed_at(phase.phase_id)
        ttl = phase.listing_ttl(ctx)
        stale = listed is None or ttl is None or self._clock() - listed >= ttl
        # listing the units is what queues the ones due for a refresh
        stale = stale or ctx.state.refresh_due(phase.phase_id, phase.refresh_interval(ctx.settings))
        if stale and not self._list(phase):
            return
        workers = ctx.settings.network_threads
        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="backfill")
        stopping = False
        try:
            self._run_batches(pool, phase)
        except StopRun:
            stopping = True
            raise
        finally:
            # a stop does not wait for a fetch left behind (one that hangs)
            pool.shutdown(wait=not stopping, cancel_futures=stopping)

    def _run_batches(self, pool: ThreadPoolExecutor, phase: BackfillPhase) -> None:
        current = self._submit(pool, phase, exclude=())
        while current:
            stop: BudgetExhausted | None = None
            try:
                following = self._submit(
                    pool, phase, exclude=[f.unit.key for f, _ in current], in_flight=current
                )
            except BudgetExhausted as exc:
                following, stop = [], exc
            try:
                self._finish(phase, self._gather(current))
            except BudgetExhausted:
                # the batch already in flight is still stored before stopping
                if following:
                    with contextlib.suppress(BudgetExhausted):
                        self._finish(phase, self._gather(following))
                raise
            if stop is not None:
                raise stop
            if self._should_stop():
                # store what is in flight, then end the run
                if following:
                    self._finish(phase, self._gather(following))
                raise StopRun("stop requested")
            if self._past_deadline():
                # the budget reset: store what is in flight and give way
                if following:
                    self._finish(phase, self._gather(following))
                return
            if self._rate_pauses >= _PHASE_REFUSALS:
                # the pauses did not help: let the other phases run
                if following:
                    self._finish(phase, self._gather(following))
                self._refused[phase.phase_id] = self._refusal
                self._rate_pauses = 0
                _log.warning("backfill.phase_refused", phase=phase.phase_id, error=self._refusal)
                return
            # units that ran a step are runnable again once stored
            current = following or self._submit(pool, phase, exclude=())

    def _list(self, phase: BackfillPhase) -> bool:
        """List the phase's units. A listing the vendor refuses for the day
        stops the run. One that fails otherwise skips the phase this pass."""
        ctx = self._ctx
        self._beat(f"listing {phase.phase_id}")
        try:
            added = ctx.state.add_units(
                phase.phase_id,
                phase.list_units(ctx),
                refresh_after=phase.refresh_interval(ctx.settings),
            )
        except QuotaExceededError as exc:
            self._budget.exhaust()
            self._flush_calls()
            raise BudgetExhausted(
                f"the vendor refused a request: {exc}", self._budget.resets_at
            ) from exc
        except _SOFT_FAIL_EXCEPTIONS as exc:
            self._flush_calls()
            _log.warning(
                "backfill.listing_failed", phase=phase.phase_id, error=format_exception(exc)
            )
            self._unlisted.append(phase.phase_id)
            return False
        self._flush_calls()
        self._pulse.moved()
        _log.info("backfill.phase_listed", phase=phase.phase_id, new_units=added)
        return True

    def _submit(
        self,
        pool: ThreadPoolExecutor,
        phase: BackfillPhase,
        exclude: Sequence[str],
        in_flight: Sequence[tuple[_Fetched, Future[_Fetched]]] = (),
    ) -> list[tuple[_Fetched, Future[_Fetched]]]:
        units = self._ctx.state.next_units(
            phase.phase_id, phase.batch_size, exchanges=self._exchanges, exclude=exclude
        )
        if not units:
            return []
        # what the batch in flight may still spend is not charged yet
        reserved = 0
        for item, future in in_flight:
            if not future.done():
                spent = item.tracker.calls if item.tracker is not None else 0
                reserved += max(0, phase.estimate(item.unit) - spent)
        # take as many units as fit the budget
        room = self._budget.remaining - reserved
        chosen: list[Unit] = []
        spend = 0
        for unit in units:
            cost = phase.estimate(unit)
            if spend + cost > room:
                break
            chosen.append(unit)
            spend += cost
        if not chosen:
            if reserved:
                return []  # decided again once the batch in flight is stored
            # no room stops the run, room found on a second look goes on
            self._budget.ensure_room(phase.estimate(units[0]))
            chosen = units[:1]
        return [(_Fetched(u), pool.submit(self._fetch_one, phase, u)) for u in chosen]

    def _fetch_one(self, phase: BackfillPhase, unit: Unit) -> _Fetched:
        out = _Fetched(unit)
        with self._budget.track() as tracker:
            out.tracker = tracker
            try:
                out.payload = phase.fetch(self._ctx, unit)
            except BaseException as exc:  # sorted out on the runner's thread
                out.error = exc
        out.calls = tracker.calls
        return out

    def _gather(self, batch: list[tuple[_Fetched, Future[_Fetched]]]) -> list[_Fetched]:
        """The batch's fetches, waited for in slices of ``_BEAT_SECONDS``
        with a heartbeat each time. Once a stop is requested the wait lasts
        at most ``_STOP_GRACE_SECONDS`` more; then the run ends, leaving the
        units as they were (the calls they spent are still stored)."""
        pending = [future for _, future in batch]
        units = [item.unit.key for item, _ in batch]
        what = units[0] if len(units) == 1 else f"{len(units)} units"
        phase = batch[0][0].unit.phase if batch else ""
        stop_seen: float | None = None
        while True:
            _done, waiting = wait(pending, timeout=_BEAT_SECONDS)
            if not waiting:
                return [future.result() for future in pending]
            self._beat(f"fetching {phase} {what}")
            if self._should_stop():
                now = time.monotonic()
                stop_seen = stop_seen if stop_seen is not None else now
                if now - stop_seen >= _STOP_GRACE_SECONDS:
                    _log.warning("backfill.fetch_abandoned", phase=phase, units=units)
                    raise StopRun(
                        f"stop requested; the fetch of {what} did not answer "
                        f"within {_STOP_GRACE_SECONDS:g} seconds and was left behind"
                    )

    def _finish(self, phase: BackfillPhase, fetched: list[_Fetched]) -> None:
        state = self._ctx.state
        stop: BaseException | None = None
        rate_limited = False
        answered = False
        ok: list[_Fetched] = []
        for item in fetched:
            exc = item.error
            if exc is None or not _rate_limited(exc):
                self._refusals.pop((item.unit.phase, item.unit.key), None)
            if exc is None:
                ok.append(item)
                continue
            if _rate_limited(exc):
                # going too fast is not the unit's fault: no attempt counted
                self._refuse(phase, item, exc)
                rate_limited = True
            elif isinstance(exc, BudgetExhausted | QuotaExceededError):
                if isinstance(exc, QuotaExceededError):
                    self._budget.exhaust()
                state.add_unit_calls(item.unit, item.calls)
                stop = stop or exc
            elif _not_found(exc):
                answered = True
                state.mark_done(item.unit, calls=item.calls, rows=0, note="not found")
                self._count(phase, "done")
            elif isinstance(exc, _SOFT_FAIL_EXCEPTIONS):
                self._fail(phase, item.unit, format_exception(exc), item.calls)
            elif isinstance(exc, Exception):
                _log.error(
                    "backfill.unit_crashed",
                    phase=phase.phase_id,
                    unit=item.unit.key,
                    error=format_exception(exc),
                )
                self._fail(phase, item.unit, format_exception(exc), item.calls)
            else:
                raise exc  # KeyboardInterrupt, SystemExit
        if ok:
            keys = [i.unit.key for i in ok]
            what = keys[0] if len(keys) == 1 else f"{len(keys)} units"
            self._beat(f"storing {phase.phase_id} {what}")
            self._store(phase, ok)
        self._flush_calls()
        if stop is None:
            self._pace(rate_limited, answered=answered or bool(ok))
        if stop is not None:
            if isinstance(stop, BudgetExhausted):
                raise stop
            raise BudgetExhausted(
                f"the vendor refused a request: {stop}", self._budget.resets_at
            ) from stop

    def _store(self, phase: BackfillPhase, ok: list[_Fetched]) -> None:
        """Write the fetched units and record each outcome. A unit whose
        write gave way to another lake writer is stored as a step at its
        cursor before the lane is let go, and written on from there on the
        next turn of the gate, with the rows already fetched. Its calls
        count once. A stop asked in between leaves it at the cursor (the
        next run fetches it again)."""
        pending = ok
        while pending:
            outcomes = self._write(phase, pending)
            again: list[_Fetched] = []
            for item in pending:
                outcome = outcomes.get(item.unit.key, Outcome())
                if not _gave_way(outcome):
                    self._record(phase, item, outcome)
                    continue
                # the step was stored inside the gate (_guarded_write)
                item.unit = dataclasses.replace(item.unit, cursor=outcome.cursor, attempts=0)
                item.calls = 0
                again.append(item)
            if again and self._should_stop():
                return
            pending = again

    def _write(self, phase: BackfillPhase, ok: list[_Fetched]) -> dict[str, Outcome]:
        """Store the fetched units. A write that raises is tried again one
        unit at a time, so only the unit that cannot be stored fails (and
        a poison unit cannot stop every later run). Units a run died while
        writing are written on their own from the start. A write that lost
        the lake ends the run: no later unit could be stored, and the run's
        connection would keep the app from opening the lake again."""
        suspects = [i for i in ok if i.unit.crashes > 0]
        batch = [i for i in ok if i.unit.crashes == 0]
        outcomes: dict[str, Outcome] = {}
        if batch:
            outcomes.update(self._write_batch(phase, batch))
        for item in suspects:
            outcomes.update(self._write_batch(phase, [item]))
        return outcomes

    def _write_batch(self, phase: BackfillPhase, ok: list[_Fetched]) -> dict[str, Outcome]:
        try:
            return self._guarded_write(phase, ok)
        except Exception as exc:
            if lake_lost(exc):
                raise
            if len(ok) == 1:
                return {ok[0].unit.key: self._write_failed(phase, ok[0], exc)}
        outcomes: dict[str, Outcome] = {}
        for item in ok:
            try:
                outcomes.update(self._guarded_write(phase, [item]))
            except Exception as exc:
                if lake_lost(exc):
                    raise
                outcomes[item.unit.key] = self._write_failed(phase, item, exc)
        return outcomes

    def _guarded_write(self, phase: BackfillPhase, ok: list[_Fetched]) -> dict[str, Outcome]:
        """One ``phase.write`` with its units marked in flight around it. A
        Python exception or an interrupt clears the mark. A process that dies
        inside the write leaves it for the next run, and so does a write that
        lost the lake."""
        state = self._ctx.state
        units = [i.unit for i in ok]
        # the gate opens before the units are marked: one that refuses
        # (StopRun) leaves nothing for the next run to count as a crash
        with self._write_gate():
            state.begin_write(units)
            try:
                outcomes = phase.write(self._ctx, [(i.unit, i.payload) for i in ok])
            except (Exception, KeyboardInterrupt, SystemExit) as exc:
                if not lake_lost(exc):
                    state.end_write(units)
                raise
            state.end_write(units)
            # a step that gives way is stored before the lane is let go, so
            # the writer let in sees the cursor and the mark cleared
            for item in ok:
                outcome = outcomes.get(item.unit.key)
                if outcome is not None and _gave_way(outcome):
                    self._record(phase, item, outcome)
        return outcomes

    def _write_failed(self, phase: BackfillPhase, item: _Fetched, exc: Exception) -> Outcome:
        error = format_exception(exc)
        _log.error("backfill.write_failed", phase=phase.phase_id, unit=item.unit.key, error=error)
        return Outcome(error=error)

    def _refuse(self, phase: BackfillPhase, item: _Fetched, exc: BaseException) -> None:
        """A unit refused for going too fast stays as it was. Refused again
        and again it steps back behind the others, with the reason stored,
        and is asked for later without ever being given up on."""
        state, unit = self._ctx.state, item.unit
        key = (unit.phase, unit.key)
        self._refusal = format_exception(exc)
        self._refusals[key] = self._refusals.get(key, 0) + 1
        if self._refusals[key] < _UNIT_REFUSALS:
            state.add_unit_calls(unit, item.calls)
            return
        self._refusals[key] = 0
        settings = self._ctx.settings
        state.put_off(
            unit,
            error=self._refusal,
            calls=item.calls,
            wait=timedelta(minutes=settings.retry_backoff_minutes),
        )
        _log.warning("backfill.unit_put_off", phase=phase.phase_id, unit=unit.key)
        self._count(phase, "retry")

    def _pace(self, rate_limited: bool, *, answered: bool) -> None:
        """Pause after the vendor refused requests for going too fast. An
        answer in the same batch starts the count again."""
        if answered or not rate_limited:
            self._rate_pauses = 0
        if not rate_limited:
            return
        self._rate_pauses += 1
        pause = min(_RATE_PAUSE_SECONDS * 2 ** (self._rate_pauses - 1), _RATE_PAUSE_MAX_SECONDS)
        _log.warning("backfill.rate_limited", pause_seconds=pause)
        self._beat(f"the vendor asked to slow down: pausing {pause:g} seconds")
        self._sleep(pause)

    def _record(self, phase: BackfillPhase, item: _Fetched, outcome: Outcome) -> None:
        state = self._ctx.state
        if outcome.error is not None:
            self._fail(phase, item.unit, outcome.error, item.calls)
        elif not outcome.finished and outcome.cursor is not None:
            state.mark_progress(
                item.unit, cursor=outcome.cursor, calls=item.calls, rows=outcome.rows
            )
            self._pulse.moved()
        else:
            state.mark_done(item.unit, calls=item.calls, rows=outcome.rows, note=outcome.note)
            self._count(phase, "done")

    def _fail(self, phase: BackfillPhase, unit: Unit, error: str, calls: int) -> None:
        settings = self._ctx.settings
        status = self._ctx.state.mark_failure(
            unit,
            error=error,
            calls=calls,
            max_attempts=settings.max_attempts,
            backoff=timedelta(minutes=settings.retry_backoff_minutes),
        )
        _log.warning(
            "backfill.unit_failed", phase=phase.phase_id, unit=unit.key, status=status, error=error
        )
        self._count(phase, "failed" if status == "failed" else "retry")

    def _count(self, phase: BackfillPhase, status: str) -> None:
        self._pulse.moved()
        report = self._report
        if status == "done":
            report.units_done += 1
            report.phases[phase.phase_id] = report.phases.get(phase.phase_id, 0) + 1
        elif status == "failed":
            report.units_failed += 1
        else:
            report.units_retry += 1

    def _flush_calls(self) -> None:
        state = self._ctx.state
        for item in self._budget.flush():
            state.add_calls(item.day, item.calls)
            for used, limit, read_at in item.readings:
                state.record_vendor_usage(item.day, used, limit, read_at)


def _gave_way(outcome: Outcome) -> bool:
    """A step that stopped early to let another lake writer in."""
    return (
        outcome.gave_way
        and outcome.error is None
        and not outcome.finished
        and outcome.cursor is not None
    )


def _rate_limited(exc: BaseException) -> bool:
    if isinstance(exc, RateLimitedError):
        return True
    return (
        isinstance(exc, requests.HTTPError)
        and exc.response is not None
        and exc.response.status_code == 429
    )


def _not_found(exc: BaseException) -> bool:
    if isinstance(exc, UnknownSymbolError):
        return True
    return (
        isinstance(exc, requests.HTTPError)
        and exc.response is not None
        and exc.response.status_code == 404
    )
