"""UniverseService: stored universes (roadmap 10.5) for every transport.

Definitions are created, listed, shown and deleted directly. A refresh
(materialise the definition into ``universe_membership``) and an ensure
(fetch the members' missing bars) write the lake and may reach a vendor,
so they run as background jobs on the ``lake_write`` lane: DuckDB takes
one writer, and ``stonks serve`` holds it.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, model_validator

from stonks.accounts import Role
from stonks.accounts.audit import AuditLog
from stonks.app.context import AppContext
from stonks.app.ensure_parts import ensure_in_parts
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.ingest import SourceId, all_failed
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.pagination import Page
from stonks.app.part_cursor import park_asked
from stonks.app.serialize import UtcDatetime
from stonks.app.universe_access import MIN_REASON, SYSTEM_ACTOR, UniverseAccess, actor_of
from stonks.auth.errors import PermissionDenied
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK, today
from stonks.core.interval import Interval
from stonks.core.progress import plan, step
from stonks.ingest.data_dependencies import (
    KINDS,
    DataKind,
    DataUpdate,
    describe,
    kinds_for_metrics,
)
from stonks.ingest.ensure import DataEnsurer, EnsureReport, EnsureSettings
from stonks.ingest.wiring import build_ingest_pipeline
from stonks.logging import get_logger
from stonks.scheduling.calendar import US_CALENDAR, MarketCalendar, get_calendar
from stonks.universes import (
    UniverseDefinition,
    UniverseKind,
    UniverseStore,
    refresh_universe,
)
from stonks.universes.base import EARLIEST, UNIVERSE_ID_PATTERN, IndexHistory
from stonks.universes.index_catalog import index_offers
from stonks.universes.index_import import parse_index_history
from stonks.universes.membership_audit import MemberDiff, membership_details
from stonks.universes.providers.static_list import parse_list_csv
from stonks.universes.staleness import universe_staleness
from stonks.universes.usage import UniverseUse, UseKind, describe_uses, universe_uses

UNIVERSE_REFRESH_JOB = "universe_refresh"
UNIVERSE_ENSURE_JOB = "universe_ensure"

_log = get_logger("stonks.app.universes")


class UniverseView(BaseModel):
    id: str
    kind: UniverseKind
    name: str | None = None
    description: str | None = None
    spec: dict[str, Any]
    created_at: UtcDatetime | None = None
    updated_at: UtcDatetime | None = None
    #: Last refresh; ``None`` until the first one (no members yet).
    refreshed_at: UtcDatetime | None = None
    #: Distinct tickers over the whole history at the last refresh.
    member_count: int | None = None
    #: Who made it; ``None`` for a universe stored before owners existed.
    owner_id: str | None = None
    owner_name: str | None = None
    #: Who last changed the definition or its sharing, and when. ``None``
    #: when nobody is on record (the shell, or an older universe).
    changed_by: str | None = None
    changed_at: UtcDatetime | None = None
    #: You may edit, refresh, fill, share and delete it: its owner or an admin.
    can_edit: bool = True
    #: Shared with everyone, read only (REQ-UNIV-SET-23). Older universes
    #: without an owner count as shared.
    shared: bool = True
    #: The universe the daily tick trades: a change needs a reason.
    trading: bool = False
    #: The daily trading run, an active strategy or a subscription names it,
    #: so everyone who signs in may read it whatever ``shared`` says.
    open_to_all: bool = False
    #: You made it, so you may change and share it.
    mine: bool = False
    #: The last refresh did not finish (REQ-UNIV-SET-25): when, and why in
    #: plain words. The members are still those of ``refreshed_at``.
    refresh_failed_at: UtcDatetime | None = None
    refresh_error: str | None = None
    #: REQ-DATA-LOSS-7: when the index list or the company figures it is
    #: built from last updated (filled on the detail read only).
    data_updates: list[DataUpdate] = Field(default_factory=list)
    #: The members are out of date (REQ-UNIV-SET-26): the last refresh is
    #: older than two NYSE session closes, or it did not finish. A universe
    #: never refreshed is not stale, it has no members yet.
    stale: bool = False
    #: Why it is stale, in plain words.
    stale_reason: str | None = None


class UniverseUser(BaseModel):
    """One thing that uses a universe, in a refused delete (409
    ``universe_in_use``)."""

    kind: UseKind
    #: ``None`` for another person's screen alert, which stays private.
    id: str | None = None
    name: str | None = None
    #: A strategy's status.
    status: str | None = None


class UniverseInUse(ConflictError):
    """409 ``universe_in_use``: the delete is refused and ``used_by`` lists
    everything that names the universe (REQ-UNIV-SET-24)."""

    title = "Universe in use"
    code = "universe_in_use"

    def __init__(self, universe_id: str, uses: list[UniverseUse], viewer_id: str | None) -> None:
        super().__init__(
            f"Universe {universe_id!r} is in use by {_and(describe_uses(uses, viewer_id))}. "
            "Point them at another universe first."
        )
        self.used_by = [
            UniverseUser(kind=u.kind)
            if u.owner_id is not None and u.owner_id != viewer_id
            else UniverseUser(kind=u.kind, id=u.id, name=u.name, status=u.status)
            for u in uses
        ]

    def problem_extensions(self) -> dict[str, object]:
        return {"used_by": [u.model_dump() for u in self.used_by]}


def _and(words: list[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


#: Size caps (REQ-UNIV-OPEN-2), the same as ``universes/imports.py``. There is no cap per person (Owner S6).
MAX_LIST_CSV_MB = 10
MAX_INDEX_IMPORT_MB = 20


class UniverseSharing(BaseModel):
    """The one "shared with everyone" switch (Owner UNIV1)."""

    shared: bool


class UniverseUpdate(BaseModel):
    """A universe's new definition. The members stay as they are until the
    next refresh."""

    kind: UniverseKind
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    #: Kind-specific settings (see docs/universes.md).
    spec: dict[str, Any] = Field(default_factory=dict)
    #: ``list`` only: CSV text with a ``ticker`` column and optional
    #: ``start_date`` / ``end_date`` columns; replaces ``spec``.
    #: At most 10 MB (409 over it).
    csv: str | None = None
    #: Why. Needed only for the universe the daily tick trades (Owner
    #: UNIV2); kept in the audit log either way.
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _csv_is_for_lists(self) -> Self:
        if self.csv is not None and self.kind != "list":
            raise ValueError("csv is only for list universes")
        return self


class UniverseCreate(UniverseUpdate):
    id: str = Field(pattern=UNIVERSE_ID_PATTERN)


class MembershipSpanView(BaseModel):
    """One stretch of membership: a member from ``start_date`` up to the
    day before ``end_date``."""

    ticker: str
    #: ``None``: a member from the start.
    start_date: date | None = None
    #: ``None``: still a member.
    end_date: date | None = None


class ExchangeView(BaseModel):
    """An exchange our instruments name, for the exchange picker."""

    exchange: str
    instruments: int
    #: Instruments not marked delisted.
    listed: int


class UniverseMembers(BaseModel):
    universe_id: str
    #: The calendar day the members are read for (membership spans are
    #: calendar dates, not sessions).
    as_of: date
    tickers: list[str]
    count: int
    #: No date was asked, so ``as_of`` is today's date in UTC
    #: (REQ-UNIV-SET-14). Before 01:00 in Berlin that is still yesterday, so
    #: a transport that shows the date says it is the UTC date.
    as_of_default: bool = False


class MembersInYear(BaseModel):
    """How many members the history names on one day of a year."""

    year: int
    #: The day counted: 30 June, or today in the current year.
    as_of: date
    members: int
    #: ``members`` over ``expected``; ``None`` without an expected count.
    share: float | None = None
    #: Fewer than :data:`THIN_SHARE` of the expected count.
    thin: bool = False


class UniverseCoverage(BaseModel):
    """Members per year against the expected count (REQ-UNIV-SET-20).

    A history that names fewer members going back (an index source that
    only knows today's names, or a short changes list) biases a backtest
    towards survivors (P14)."""

    universe_id: str
    #: The count a full history should name each year: today's members.
    expected: int | None = None
    #: Oldest year first.
    years: list[MembersInYear] = Field(default_factory=list)
    #: The latest year whose count is thin; every year before it is
    #: suspect too. ``None`` when no year is thin.
    thin_until: int | None = None
    #: A plain sentence when the history thins out going back.
    warning: str | None = None


class UniverseRefreshView(BaseModel):
    universe_id: str
    kind: str
    members: int
    current_members: int
    spans: int
    refreshed_at: UtcDatetime | None = None
    warnings: list[str] = Field(default_factory=list)


class EnsureDataRequest(BaseModel):
    """Fetch the missing bars of the universe's members over a window
    (every name that was a member on any day of it, delisted ones too)."""

    start: date
    end: date
    interval: str = "1d"
    #: Data source (default: the configured default source).
    source: SourceId | None = None

    @model_validator(mode="after")
    def _window(self) -> Self:
        if self.start > self.end:
            raise ValueError("start must be on or before end")
        return self


class IndexHistoryImport(BaseModel):
    """An index constituent history as CSV (``date,ticker,action`` with
    ``add``, ``remove`` or ``member``) or JSON (``as_of``,
    ``constituents``, ``changes``)."""

    index_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_]{0,63}$")
    format: Literal["csv", "json"] = "csv"
    #: At most 20 MB (409 over it).
    content: str = Field(min_length=1)
    #: Why; needed when the trading universe follows this index (UNIV2).
    reason: str | None = Field(default=None, max_length=500)


class IndexHistoryView(BaseModel):
    index_id: str
    as_of: date | None
    constituents: int
    changes: int


#: A year's count below this share of the expected count is thin (SET-20).
THIN_SHARE = 0.9
#: The most years a coverage report counts back.
MAX_COVERAGE_YEARS = 60


def _refresh_calendar() -> MarketCalendar | None:
    """The calendar the daily ``universes_refresh`` job follows (after the
    NYSE close). ``None`` when it cannot be built: weekdays stand in."""
    try:
        return get_calendar(US_CALENDAR)
    except Exception as exc:  # never fail a page over a calendar
        _log.warning("universes.calendar_unavailable", error=str(exc)[:200])
        return None


def _view(
    d: UniverseDefinition,
    access: dict[str, Any] | None = None,
    failure: tuple[datetime, str] | None = None,
) -> UniverseView:
    failed = {"refresh_failed_at": failure[0], "refresh_error": failure[1]} if failure else {}
    staleness = universe_staleness(
        d.refreshed_at, failure[0] if failure else None, SYSTEM_CLOCK.now(), _refresh_calendar
    )
    return UniverseView(
        **d.model_dump(),
        **(access or {}),
        **failed,
        stale=staleness.stale,
        stale_reason=staleness.reason,
    )


def coverage_days(first: date | None, today_: date) -> list[date]:
    """The day counted per year: 30 June of every past year from ``first``
    (the earliest dated change), then today, the count the others are
    compared with. A history that starts after 30 June of its first year
    has no count for that year."""
    start = today_.year
    if first is not None:
        start = first.year if first <= date(first.year, 6, 30) else first.year + 1
    start = max(start, today_.year - MAX_COVERAGE_YEARS + 1)
    return [*(date(y, 6, 30) for y in range(start, today_.year)), today_]


def coverage_of(universe_id: str, counts: dict[date, int]) -> UniverseCoverage:
    """Each year's count against today's count, the expected one."""
    days = sorted(counts)
    expected = counts[days[-1]] if days else None
    years: list[MembersInYear] = []
    for day in days:
        n = counts[day]
        share = n / expected if expected else None
        years.append(
            MembersInYear(
                year=day.year,
                as_of=day,
                members=n,
                share=None if share is None else round(share, 4),
                thin=share is not None and share < THIN_SHARE,
            )
        )
    thin = [y for y in years if y.thin]
    warning = None
    if thin and expected:
        worst = min(thin, key=lambda y: y.members)
        warning = (
            f"The history thins out going back: it names {worst.members:,} members in "
            f"{worst.year} against {expected:,} today. Backtests before {thin[-1].year + 1} "
            "may favour the names that survived."
        )
    return UniverseCoverage(
        universe_id=universe_id,
        expected=expected,
        years=years,
        thin_until=thin[-1].year if thin else None,
        warning=warning,
    )


def _rule_metrics(spec: dict[str, Any]) -> list[str]:
    """The screen metrics a rule spec filters, sorts or shows."""
    found = [f.get("metric") for f in spec.get("filters") or [] if isinstance(f, dict)]
    found += [spec.get("sort_by"), *(spec.get("columns") or [])]
    return [m for m in found if isinstance(m, str)]


def _spec_of(d: UniverseDefinition) -> dict[str, Any]:
    return {"kind": d.kind, "name": d.name, "spec": d.spec}


def _check_size(text: str, cap_mb: int, what: str) -> None:
    """A file over its cap is a plain 409 that names the cap
    (REQ-UNIV-OPEN-2)."""
    if len(text) > cap_mb * 1_000_000 or len(text.encode()) > cap_mb * 1_000_000:
        raise ConflictError(f"{what} can be at most {cap_mb} MB. Split it into smaller files")


def _definition_of(universe_id: str, request: UniverseUpdate) -> UniverseDefinition:
    """The validated definition a create or update asks for (422 when not)."""
    spec = request.spec
    if request.csv is not None:
        _check_size(request.csv, MAX_LIST_CSV_MB, "a ticker list")
    try:
        if request.csv is not None:
            spec = parse_list_csv(request.csv)
        definition = UniverseDefinition(
            id=universe_id,
            kind=request.kind,
            name=request.name,
            description=request.description,
            spec=spec,
        )
        definition.validated()
    except ValueError as exc:
        raise ValidationError(str(exc)) from None
    return definition


#: Lake writers share one lane so DuckDB never sees two writers on the same
#: rows (see :mod:`stonks.app.jobs`). Short request writes join it too.
LAKE_WRITE_LANE = "lake_write"


class UniverseService:
    def __init__(self, context: AppContext, runner: JobRunner) -> None:
        self._ctx = context
        self._runner = runner
        self.access = UniverseAccess(context)
        # Research work on the lake lane: whoever queued it may cancel it.
        # Under a restart an ensure parks between two tickers. A refresh is
        # one batch with one write, so its safe points are before and after.
        for kind, handler in (
            (UNIVERSE_REFRESH_JOB, self._handle_refresh),
            (UNIVERSE_ENSURE_JOB, self._handle_ensure),
        ):
            runner.register(
                kind,
                handler,
                lock=LAKE_WRITE_LANE,
                operation=False,
                restart="checkpoint",
                fair_share=True,
            )

    # ---- definitions -------------------------------------------------------------

    def list(self, principal: Principal | None = None) -> list[UniverseView]:
        """The universes ``principal`` may see (all of them without one)."""
        with self._ctx.lake() as lake:
            store = UniverseStore(lake)
            found, failures = store.list(), self._failures(store)
        views = self.access.describe_all(principal, [d.id for d in found])
        return [_view(d, views[d.id], failures.get(d.id)) for d in found if d.id in views]

    def _failures(self, store: UniverseStore) -> dict[str, tuple[datetime, str]]:
        """The refreshes that did not finish, less the ones that are waiting
        or running again now."""
        failures = store.refresh_failures()
        if failures:
            for job in self._runner.store.pending((UNIVERSE_REFRESH_JOB,)):
                failures.pop(str(job.params.get("universe_id")), None)
        return failures

    def get(self, universe_id: str, principal: Principal | None = None) -> UniverseView:
        self.access.check_read(principal, universe_id)
        with self._ctx.lake() as lake:
            store = UniverseStore(lake)
            definition = self._definition(store, universe_id)
            failure = self._failures(store).get(universe_id)
            updates = self._data_updates(lake, definition)
        view = _view(definition, self.access.describe(principal, universe_id), failure)
        return view.model_copy(update={"data_updates": updates}) if updates else view

    def _data_updates(self, lake: Any, d: UniverseDefinition) -> list[DataUpdate]:
        """REQ-DATA-LOSS-7: an index universe reads index membership, a rule
        universe on company figures reads fundamentals. A lake that cannot
        answer leaves them out."""
        kinds: set[DataKind] = set()
        if d.kind == "index":
            kinds.add("index_membership")
        elif d.kind == "rule":
            kinds.update(kinds_for_metrics(_rule_metrics(dict(d.spec))))
        try:
            return describe(
                lake, [k for k in KINDS if k in kinds], self._ctx.settings.production.data_age
            )
        except Exception as exc:
            _log.warning("universes.data_updates_unreadable", error=str(exc))
            return []

    def set_shared(
        self, principal: Principal, universe_id: str, body: UniverseSharing
    ) -> UniverseView:
        """Share with everyone (read only) or make private again. Only the
        owner or an admin flips it."""
        self.get(universe_id, principal)
        self.access.set_shared(principal, universe_id, body.shared)
        return self.get(universe_id, principal)

    def create(
        self,
        request: UniverseCreate,
        principal: Principal | None = None,
        *,
        shared: bool = False,
    ) -> UniverseView:
        """Store a new definition, private to ``principal`` unless ``shared``.
        The id of the trading universe is admin work and needs a reason."""
        self.access.check_trading(principal, request.id)
        definition = _definition_of(request.id, request)
        self._check_base(principal, definition.spec)
        reason = self.access.check_reason(request.id, request.reason)

        def write() -> UniverseDefinition:
            with self._ctx.lake() as lake:
                store = UniverseStore(lake)
                if store.exists(request.id):
                    raise ConflictError(f"the universe id {request.id!r} is taken; pick another")
                return store.save(definition)

        saved = self._runner.run_in_lane(LAKE_WRITE_LANE, write)
        self.access.claim(principal, saved.id, shared=shared)
        self.access.audit(
            principal, "universe.created", saved.id, new=_spec_of(saved), reason=reason
        )
        _log.info("universe.created", universe_id=saved.id, kind=saved.kind)
        return _view(saved, self.access.describe(principal, saved.id))

    def update(
        self, universe_id: str, request: UniverseUpdate, principal: Principal | None = None
    ) -> UniverseView:
        """Replace the definition. The refresh fields stay, so the members
        read as before until the next refresh. Only the owner or an admin;
        the trading universe is admin work and needs a reason."""
        self.access.check_trading(principal, universe_id)
        self.access.check_edit(principal, universe_id)
        reason = self.access.check_reason(universe_id, request.reason)
        definition = _definition_of(universe_id, request)
        self._check_base(principal, definition.spec)
        before: list[UniverseDefinition] = []

        def write() -> UniverseDefinition:
            with self._ctx.lake() as lake:
                store = UniverseStore(lake)
                before.append(self._definition(store, universe_id))
                return store.save(definition)

        saved = self._runner.run_in_lane(LAKE_WRITE_LANE, write)
        self.access.audit(
            principal,
            "universe.updated",
            universe_id,
            old=_spec_of(before[0]),
            new=_spec_of(saved),
            reason=reason,
        )
        _log.info("universe.updated", universe_id=saved.id, kind=saved.kind)
        return _view(saved, self.access.describe(principal, universe_id))

    def history(
        self,
        universe_id: str,
        *,
        ticker: str | None,
        limit: int,
        offset: int,
        principal: Principal | None = None,
    ) -> Page[MembershipSpanView]:
        """The universe's membership spans, latest change first."""
        self.access.check_read(principal, universe_id)
        with self._ctx.lake() as lake:
            store = UniverseStore(lake)
            self._definition(store, universe_id)
            spans, total = store.membership_history(
                universe_id, ticker=ticker, limit=limit, offset=offset
            )
        items = [
            MembershipSpanView(
                ticker=s.ticker,
                start_date=None if s.start_date <= EARLIEST else s.start_date,
                end_date=s.end_date,
            )
            for s in spans
        ]
        return Page[MembershipSpanView](items=items, total=total, limit=limit, offset=offset)

    def exchanges(self) -> list[ExchangeView]:
        """Every exchange the lake's instruments name, with counts."""
        with self._ctx.lake() as lake:
            rows = UniverseStore(lake).exchanges()
        return [ExchangeView(exchange=e, instruments=n, listed=listed) for e, n, listed in rows]

    def delete(
        self,
        universe_id: str,
        principal: Principal | None = None,
        *,
        reason: str | None = None,
    ) -> UniverseView:
        """Delete the definition and its members. 409 ``universe_in_use``
        while the daily trading run, a registered strategy, a rule universe
        or a screen alert names it, with each of them listed. 409 too while
        a refresh or ensure job for it is queued or running, so it can't
        write the members back afterwards."""
        self.access.check_edit(principal, universe_id)
        why = (reason or "").strip() or None
        busy = [
            job.id
            for job in self._runner.store.pending((UNIVERSE_REFRESH_JOB, UNIVERSE_ENSURE_JOB))
            if job.params.get("universe_id") == universe_id
        ]
        if busy:
            raise ConflictError(
                f"universe {universe_id!r} has pending jobs ({', '.join(busy)}); "
                "wait for them or cancel them first"
            )

        def write() -> UniverseDefinition:
            with self._ctx.lake() as lake:
                store = UniverseStore(lake)
                definition = self._definition(store, universe_id)
                # In the write lane, so no rule universe lands in between.
                with self._ctx.state() as state:
                    uses = universe_uses(
                        universe_id, lake=lake, state=state, settings=self._ctx.settings
                    )
                if uses:
                    viewer = principal.user_id if principal is not None else None
                    raise UniverseInUse(universe_id, uses, viewer)
                store.delete(universe_id)
                return definition

        definition = self._runner.run_in_lane(LAKE_WRITE_LANE, write)
        access = self.access.describe(principal, universe_id)
        self.access.forget(universe_id)
        self.access.audit(
            principal, "universe.deleted", universe_id, old=_spec_of(definition), reason=why
        )
        _log.info("universe.deleted", universe_id=universe_id)
        return _view(definition, access)

    def members(
        self,
        universe_id: str,
        as_of: date | None = None,
        principal: Principal | None = None,
    ) -> UniverseMembers:
        self.access.check_read(principal, universe_id)
        day = as_of or today(SYSTEM_CLOCK)  # the UTC date, like every stored timestamp
        with self._ctx.lake() as lake:
            self._definition(UniverseStore(lake), universe_id)
            tickers = lake.members_as_of(universe_id, day)
        return UniverseMembers(
            universe_id=universe_id,
            as_of=day,
            tickers=tickers,
            count=len(tickers),
            as_of_default=as_of is None,
        )

    def coverage(self, universe_id: str, principal: Principal | None = None) -> UniverseCoverage:
        """Members per year against today's count, so a history that thins
        out going back is seen (REQ-UNIV-SET-20)."""
        self.access.check_read(principal, universe_id)
        with self._ctx.lake() as lake:
            store = UniverseStore(lake)
            self._definition(store, universe_id)
            days = coverage_days(store.first_dated_change(universe_id), today(SYSTEM_CLOCK))
            counts = store.members_on_days(universe_id, days)
        return coverage_of(universe_id, counts)

    def import_index_history(
        self,
        request: IndexHistoryImport,
        principal: Principal | None = None,
    ) -> IndexHistoryView:
        """An index universe follows the constituents imported for its
        index. When the trading universe does, the import is admin work and
        needs a reason (Owner UNIV2)."""
        trading = self.access.trading_universe()
        if trading is not None and self._follows(trading, request.index_id):
            self.access.check_trading(principal, trading)
            reason = self.access.check_reason(trading, request.reason)
        else:
            reason = (request.reason or "").strip() or None
        _check_size(request.content, MAX_INDEX_IMPORT_MB, "an index history file")
        try:
            history = parse_index_history(
                request.content,
                request.format,
                index_id=request.index_id,
                today=today(SYSTEM_CLOCK),
            )
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        self._check_index_owner(principal, request.index_id)

        def write() -> MemberDiff:
            with self._ctx.lake() as lake:
                return UniverseStore(lake).save_index_history(history)

        diff = self._runner.run_in_lane(LAKE_WRITE_LANE, write)
        self.access.record(
            principal,
            "universe.index_imported",
            request.index_id,
            membership_details(
                diff,
                reason=reason,
                extra={
                    "constituents": len(history.constituents),
                    "changes": len(history.changes),
                },
            ),
        )
        return IndexHistoryView(
            index_id=history.index_id,
            as_of=history.as_of,
            constituents=len(history.constituents),
            changes=len(history.changes),
        )

    def _follows(self, universe_id: str, index_id: str) -> bool:
        """Whether ``universe_id`` is an index universe over ``index_id``."""
        with self._ctx.lake() as lake:
            store = UniverseStore(lake)
            if not store.exists(universe_id):
                return False
            definition = store.get(universe_id)
        return definition.kind == "index" and definition.spec.get("index_id") == index_id

    def _check_index_owner(self, principal: Principal | None, index_id: str) -> None:
        """A trader may import only an index that is theirs alone: no index
        source offers it, nobody else imported it first, and every universe
        that follows it is theirs. Any other index is shared, so changing it
        is admin work (``universe.admin``)."""
        if principal is None or principal.role == Role.ADMIN:
            return
        offered = {offer.index_id for offer in index_offers()}
        with self._ctx.lake() as lake:
            store = UniverseStore(lake)
            stored = store.index_history(index_id) is not None
            followers = [
                d.id
                for d in store.list()
                if d.kind == "index" and d.spec.get("index_id") == index_id
            ]
        owners = self.access.rows()
        foreign = any(owners.get(u, ("", True))[0] != principal.user_id for u in followers)
        first = self._first_importer(index_id) if stored else principal.actor
        if index_id in offered or foreign or first != principal.actor:
            raise PermissionDenied(
                f"the index {index_id!r} is shared with other people; only an admin may "
                "import it. Import your own list under a new index id."
            )

    def _first_importer(self, index_id: str) -> str | None:
        """Who imported ``index_id`` first, from the audit log (``None``
        when a source stored it)."""
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT actor FROM audit_log WHERE action = 'universe.index_imported'"
                " AND target_kind = 'universe' AND target_id = ? ORDER BY id LIMIT 1",
                [index_id],
            )
        return str(rows[0]["actor"]) if rows else None

    def delete_index_day(
        self,
        index_id: str,
        day: date,
        principal: Principal | None = None,
        *,
        reason: str | None = None,
    ) -> IndexHistoryView:
        """Remove what an import stored for ``index_id`` on ``day`` (the
        snapshot and the changes of that day) and return what is left. 404
        when nothing is stored for that day. Needs a reason."""
        why = (reason or "").strip()
        if len(why) < MIN_REASON:
            raise ValidationError("say why you delete this day of the index history")

        def write() -> tuple[int, MemberDiff, IndexHistory | None]:
            with self._ctx.lake() as lake:
                store = UniverseStore(lake)
                before = store.index_history(index_id)
                gone = store.delete_index_day(index_id, day)
                after = store.index_history(index_id)
            diff = MemberDiff.between(
                before.constituents if before else (), after.constituents if after else ()
            )
            return gone, diff, after

        gone, diff, after = self._runner.run_in_lane(LAKE_WRITE_LANE, write)
        if not gone:
            raise NotFoundError(f"no history of the index {index_id!r} on {day.isoformat()}")
        self.access.record(
            principal,
            "universe.index_day_deleted",
            index_id,
            membership_details(diff, reason=why, extra={"day": day.isoformat(), "rows": gone}),
        )
        return IndexHistoryView(
            index_id=index_id,
            as_of=after.as_of if after else None,
            constituents=len(after.constituents) if after else 0,
            changes=len(after.changes) if after else 0,
        )

    # ---- refresh -------------------------------------------------------------------

    def submit_refresh(
        self,
        universe_id: str,
        *,
        owner_id: str | None = None,
        principal: Principal | None = None,
    ) -> Job:
        self.access.check_edit(principal, universe_id)
        stored = self.get(universe_id, principal)  # NotFoundError before queueing
        self._check_base(principal, stored.spec)
        params = {"universe_id": universe_id, "actor": actor_of(principal)}
        job = self._runner.submit(UNIVERSE_REFRESH_JOB, params, owner_id=owner_id)
        if principal is not None:
            self.access.audit(principal, "universe.refresh_started", universe_id)
        return job

    def refresh(self, universe_id: str, *, actor: str = SYSTEM_ACTOR) -> UniverseRefreshView:
        """Rebuild the members, then write one audit row under ``actor``
        with the members added and removed (REQ-DATA-UNI-10)."""
        with self._ctx.lake() as lake:
            self._definition(UniverseStore(lake), universe_id)
            try:
                with step("refresh", "Refreshing the members", detail=universe_id):
                    result = refresh_universe(
                        lake,
                        universe_id,
                        source_factory=lambda sid: self._ctx.build_source(sid),
                        allowed=self.access.check_base,
                    )
            except ValueError as exc:
                raise ValidationError(str(exc)) from None
        with self._ctx.state() as state:
            AuditLog(state).record(
                actor,
                "universe.refreshed",
                "universe",
                universe_id,
                details=membership_details(
                    result.diff,
                    extra={"members": result.members, "current_members": result.current_members},
                ),
            )
        fields = UniverseRefreshView.model_fields
        return UniverseRefreshView(
            **{k: v for k, v in dataclasses.asdict(result).items() if k in fields}
        )

    # ---- ensure data ---------------------------------------------------------------

    def submit_ensure(
        self,
        universe_id: str,
        request: EnsureDataRequest,
        *,
        owner_id: str | None = None,
        principal: Principal | None = None,
    ) -> Job:
        self.access.check_edit(principal, universe_id)
        self.get(universe_id, principal)
        _interval(request.interval)
        self._ctx.build_source(request.source)  # fail fast when it isn't configured
        self._runner.check_submit(UNIVERSE_ENSURE_JOB, owner_id)  # before the quota is charged
        if owner_id is not None:
            from stonks.quotas.service import estimate_credits, quotas_for

            with self._ctx.lake() as lake:
                members = lake.members_between(universe_id, request.start, request.end)
            quotas_for(self._ctx).charge(
                owner_id, "vendor_credits_per_day", estimate_credits(request.interval, len(members))
            )
        body = {"universe_id": universe_id, **request.model_dump(mode="json")}
        return self._runner.submit(UNIVERSE_ENSURE_JOB, body, owner_id=owner_id)

    def ensure(
        self, universe_id: str, request: EnsureDataRequest, progress: JobContext | None = None
    ) -> EnsureReport:
        interval = _interval(request.interval)
        source = self._ctx.build_source(request.source)
        plan(_ENSURE_STEPS)
        with self._ctx.lake() as lake:
            self._definition(UniverseStore(lake), universe_id)
            with step("members", "Finding members", weight=1) as members:
                tickers = lake.members_between(universe_id, request.start, request.end)
                members.detail(f"{len(tickers)} members between {request.start} and {request.end}")
            settings = self._ctx.settings
            from stonks.app.lab import vendor_budget_errors
            from stonks.ingest.vendor_budget import VendorBudget

            ensurer = DataEnsurer(
                lake,
                source,
                ensure_settings(settings),
                pipeline_factory=lambda src, lk: build_ingest_pipeline(
                    settings, src, lk, stop=park_asked(progress)
                ),
                # REQ-UNIV-OPEN-4: the one global budget, never the reserve.
                budget=VendorBudget(source.fetch_usage, ensure_settings(settings).vendor_budget),
                quality=settings.ingest.quality,
            )
            with vendor_budget_errors():
                return ensure_in_parts(
                    progress,
                    ensurer,
                    lambda: ensurer.ensure(tickers, request.start, request.end, interval),
                )

    # ---- helpers ----------------------------------------------------------------------

    def check_known(self, principal: Principal | None, universe_id: str) -> None:
        """404 for a universe that does not exist or that the person may not
        see, in the same words, so an answer never tells the two apart."""
        self.access.check_read(principal, universe_id)
        with self._ctx.lake() as lake:
            if not (UniverseStore(lake).exists(universe_id) or universe_id in lake.universe_ids()):
                raise NotFoundError(f"no universe {universe_id!r}")

    def _check_base(self, principal: Principal | None, spec: Mapping[str, Any]) -> None:
        """A rule may only start from a universe its author can read, or its
        members would show someone else's private list (REQ-QUAL-OPEN-18)."""
        base = spec.get("universe_id")
        if isinstance(base, str):
            self.check_known(principal, base)

    @staticmethod
    def _definition(store: UniverseStore, universe_id: str) -> UniverseDefinition:
        try:
            return store.get(universe_id)
        except KeyError:
            raise NotFoundError(f"no universe {universe_id!r}") from None

    def _handle_refresh(self, params: dict[str, Any], ctx: JobContext) -> UniverseRefreshView:
        ctx.check_park(lambda: None)  # nothing read yet: run it after the restart
        return self.refresh(params["universe_id"], actor=str(params.get("actor") or SYSTEM_ACTOR))

    def _handle_ensure(self, params: dict[str, Any], ctx: JobContext) -> EnsureReport:
        params = dict(params)
        universe_id = params.pop("universe_id")
        report = self.ensure(universe_id, EnsureDataRequest.model_validate(params), progress=ctx)
        if report.all_failed:
            raise all_failed(self._ctx, report)
        return report


#: A universe ensure's progress stages: fetching is nearly all of it.
_ENSURE_STEPS = [
    ("members", "Finding members", 1),
    ("coverage", "Checking coverage", 1),
    ("fetch", "Fetching", 8),
]


def ensure_settings(settings: Any) -> EnsureSettings:
    """The ``[ensure]`` settings section when the app settings have one,
    else the defaults (the section lands with the config integration)."""
    section = getattr(settings, "ensure", None)
    if isinstance(section, EnsureSettings):
        return section
    if section is not None:
        return EnsureSettings.model_validate(
            section.model_dump() if hasattr(section, "model_dump") else section
        )
    return EnsureSettings()


def _interval(code: str) -> Interval:
    try:
        return Interval.parse(code)
    except (ValueError, TypeError) as exc:
        raise ValidationError(f"invalid interval {code!r}: {exc}") from None
