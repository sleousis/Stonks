"""IndexService: market indices for the ticker field's "Add from" picker.

- :meth:`IndexService.list` names every index whose history is stored in
  the lake (with its member count today) and every index an index source
  can fetch (``stored`` false, no count yet).
- :meth:`IndexService.members` reads the members on a day from the stored
  history. It never calls a vendor: an index that is not stored yet is
  refused with ``needs_job``.
- :meth:`IndexService.submit_fetch` queues the ``index_fetch`` job, which
  fetches the index through its source (the one with the lowest
  ``priority`` that is set up) and stores it the same way a universe
  refresh or an index import does.

Reading a stored index needs nothing beyond reading the data. A fetch
calls a data vendor, so it needs ``lab.run`` and draws from the one global
vendor budget (``ingest/vendor_budget.py``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel

from stonks.app.context import AppContext
from stonks.app.errors import ConfigurationError, NeedsJobError, NotFoundError, UpstreamError
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.universes import LAKE_WRITE_LANE, ensure_settings
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK, today
from stonks.core.progress import step
from stonks.logging import get_logger
from stonks.universes import UniverseStore
from stonks.universes.base import IndexHistory
from stonks.universes.index_catalog import IndexOffer, default_name, index_offers
from stonks.universes.index_sources.base import IndexSource, IndexSourceError
from stonks.universes.providers.index import spans_from_index_history
from stonks.universes.registry import index_source_classes

_log = get_logger("stonks.app.indices")

#: Shown right after the stored indices, in this order.
POPULAR = ("sp500", "nasdaq100", "dow_jones_industrial", "russell2000")

#: The background job that fetches and stores one index.
INDEX_FETCH_JOB = "index_fetch"
#: Vendor units one index fetch costs at most (a fundamentals request in
#: CLAUDE.md's measured costs).
INDEX_FETCH_CALLS = 10

IndexSourceBuilder = Callable[[str], IndexSource]


class IndexView(BaseModel):
    """One index the picker can offer."""

    id: str
    name: str
    #: Where the stored history came from, or the source a fetch would use.
    source: str | None
    #: Members on ``as_of``; ``None`` until the history is stored.
    members: int | None
    as_of: date | None
    #: True when the history is in the lake. False: reading the members
    #: needs the ``index_fetch`` job first, which uses vendor calls.
    stored: bool


class IndexMembersView(BaseModel):
    index_id: str
    name: str
    as_of: date
    tickers: list[str]
    source: str | None


class IndexService:
    def __init__(
        self,
        context: AppContext,
        runner: JobRunner,
        *,
        sources: Mapping[str, type[IndexSource]] | None = None,
        build: IndexSourceBuilder | None = None,
    ) -> None:
        self._ctx = context
        self._runner = runner
        self._sources = sources
        self._build = build or self._build_source
        # A read of one vendor file. Only its short write joins the lake lane.
        runner.register(
            INDEX_FETCH_JOB,
            self._handle_fetch,
            cancellable=True,
            operation=False,
            restart="rerun",
        )

    # ---- reads -------------------------------------------------------------------

    def list(self) -> list[IndexView]:
        """Stored indices first, then the popular ones, then by name."""
        day = today(SYSTEM_CLOCK)
        offers = self._offers()
        names = _names(offers)
        with self._ctx.lake() as lake:
            stored = _stored_counts(lake, day)
        rows = [
            IndexView(
                id=index_id,
                name=names.get(index_id) or default_name(index_id),
                source=source,
                members=count,
                as_of=day,
                stored=True,
            )
            for index_id, (count, source) in stored.items()
        ]
        best: dict[str, IndexOffer] = {}
        for offer in offers:  # sorted by priority within an index
            best.setdefault(offer.index_id, offer)
        rows += [
            IndexView(
                id=o.index_id,
                name=o.name,
                source=o.source_id,
                members=None,
                as_of=None,
                stored=False,
            )
            for index_id, o in best.items()
            if index_id not in stored
        ]
        return sorted(rows, key=_order)

    def members(self, index_id: str, *, as_of: date | None = None) -> IndexMembersView:
        """The members of ``index_id`` on ``as_of`` (default today).
        ``NotFoundError`` for an index nothing stores or serves,
        ``NeedsJobError`` for one a source can fetch."""
        day = as_of or today(SYSTEM_CLOCK)
        offers = self._offers_of(index_id)
        name = offers[0].name if offers else default_name(index_id)
        history = self._stored(index_id)
        if history is None:
            if not offers:
                raise NotFoundError(f"no index {index_id!r} is stored or offered by a source")
            raise NeedsJobError(
                f"{name} is not stored yet, and fetching it uses vendor calls. A trader or an "
                f"admin can fetch it once (POST /api/market/indices/{index_id}/fetch)."
            )
        return self._view(history, name, day)

    @staticmethod
    def _view(history: IndexHistory, name: str, day: date) -> IndexMembersView:
        return IndexMembersView(
            index_id=history.index_id,
            name=name,
            as_of=day,
            tickers=members_on(history, day),
            source=history.source,
        )

    # ---- fetch ---------------------------------------------------------------------

    def submit_fetch(self, index_id: str, principal: Principal) -> Job:
        """Queue the fetch of an index that is not stored. ``NotFoundError``
        when no source serves it, ``ConfigurationError`` when none is set
        up. An index that is stored by then is not fetched again."""
        require(principal, Permission.LAB_RUN)
        offers = self._offers_of(index_id)
        if not offers:
            raise NotFoundError(f"no source offers an index {index_id!r}")
        if self._stored(index_id) is None:
            self._first_available(index_id, offers)  # fail before queueing
        return self._runner.submit(
            INDEX_FETCH_JOB, {"index_id": index_id}, owner_id=principal.user_id
        )

    def _handle_fetch(self, params: dict[str, Any], ctx: JobContext) -> IndexMembersView:
        index_id = str(params["index_id"])
        offers = self._offers_of(index_id)
        if not offers:
            raise NotFoundError(f"no source offers an index {index_id!r}")
        history = self._stored(index_id)
        if history is None:
            history = self._fetch_and_store(index_id, offers, ctx)
        return self._view(history, offers[0].name, today(SYSTEM_CLOCK))

    def _stored(self, index_id: str) -> IndexHistory | None:
        with self._ctx.lake() as lake:
            return UniverseStore(lake).index_history(index_id)

    def _offers_of(self, index_id: str) -> list[IndexOffer]:
        return [o for o in self._offers() if o.index_id == index_id]

    def _check_budget(self, source_id: str) -> None:
        """REQ-UNIV-OPEN-4: never reach into the reserve the tick and the
        backfill keep. An index source without a data source is free."""
        classes: Mapping[str, Any] = self._sources or index_source_classes()
        data_source_id = getattr(classes[source_id], "data_source_id", None)
        if not data_source_id:
            return
        from stonks.app.lab import vendor_budget_errors
        from stonks.ingest.vendor_budget import VendorBudget

        source = self._ctx.build_source(data_source_id)
        with vendor_budget_errors():
            VendorBudget(
                source.fetch_usage, ensure_settings(self._ctx.settings).vendor_budget
            ).check(INDEX_FETCH_CALLS)

    def _fetch_and_store(
        self, index_id: str, offers: list[IndexOffer], ctx: JobContext
    ) -> IndexHistory:
        source, source_id = self._first_available(index_id, offers)
        self._check_budget(source_id)
        ctx.check_cancelled()
        try:
            with step("fetch", "Fetching the members", weight=8, detail=offers[0].name):
                history = source.fetch(index_id)
        except IndexSourceError as exc:
            _log.warning("index.fetch_failed", index_id=index_id, source=source_id, error=str(exc))
            # the adapter's own words can hold vendor text: they stay in the log
            raise UpstreamError(
                f"Could not fetch {index_id} from {source_id}. Try again later, or ask an admin."
            ) from None

        def write() -> None:
            with self._ctx.lake() as lake:
                UniverseStore(lake).save_index_history(history)

        ctx.check_cancelled()
        with step("store", "Storing the members", weight=2):
            self._runner.run_in_lane(LAKE_WRITE_LANE, write)
        _log.info(
            "index.fetched",
            index_id=index_id,
            source=source_id,
            members=len(history.constituents),
            changes=len(history.changes),
        )
        return history

    def _first_available(self, index_id: str, offers: list[IndexOffer]) -> tuple[IndexSource, str]:
        problems: list[str] = []
        for offer in offers:
            try:
                return self._build(offer.source_id), offer.source_id
            except ConfigurationError as exc:
                problems.append(str(exc))
        raise ConfigurationError(
            f"no index source is set up to fetch {index_id}: " + "; ".join(problems)
        )

    def _offers(self) -> list[IndexOffer]:
        return index_offers(self._sources)

    def _build_source(self, source_id: str) -> IndexSource:
        """The index source with its data source built from the app's
        settings (``ConfigurationError`` when that is not set up)."""
        classes: Mapping[str, Any] = self._sources or index_source_classes()
        cls = classes[source_id]
        data_source_id = getattr(cls, "data_source_id", None)
        if data_source_id:
            return cls(source=self._ctx.build_source(data_source_id))
        return cls()


def members_on(history: IndexHistory, day: date) -> list[str]:
    """The members of ``history`` on ``day``, by id. Empty before the
    earliest day the history vouches for."""
    days = [c.change_date for c in history.changes]
    if history.as_of is not None:
        days.append(history.as_of)
    start = min(days) if days else day
    spans, _ = spans_from_index_history(history, start)
    return sorted(
        {
            s.ticker
            for s in spans
            if s.start_date <= day and (s.end_date is None or s.end_date > day)
        }
    )


def _names(offers: list[IndexOffer]) -> dict[str, str]:
    names: dict[str, str] = {}
    for offer in offers:
        names.setdefault(offer.index_id, offer.name)
    return names


def _order(row: IndexView) -> tuple[bool, int, str, str]:
    popular = POPULAR.index(row.id) if row.id in POPULAR else len(POPULAR)
    return (not row.stored, popular, row.name.lower(), row.id)


def _stored_counts(lake: Any, day: date) -> dict[str, tuple[int, str | None]]:
    """``index_id -> (members on day, source)`` for every stored index. The
    latest snapshot plus the joins and exits after it, in one query; an
    index without a usable snapshot is walked through its history."""
    rows = lake.con.execute(
        """
        WITH ids AS (
            SELECT index_id FROM index_constituent_snapshots
            UNION SELECT index_id FROM index_constituent_changes
        ),
        latest AS (
            SELECT index_id, max(as_of) AS d FROM index_constituent_snapshots GROUP BY index_id
        ),
        snap AS (
            SELECT s.index_id, count(*) AS n, min(s.source) AS source
              FROM index_constituent_snapshots s
              JOIN latest l ON s.index_id = l.index_id AND s.as_of = l.d
             GROUP BY s.index_id
        ),
        moves AS (
            SELECT c.index_id,
                   count(*) FILTER (WHERE c.action = 'add')
                   - count(*) FILTER (WHERE c.action = 'remove') AS delta
              FROM index_constituent_changes c
              JOIN latest l ON c.index_id = l.index_id
             WHERE c.change_date > l.d AND c.change_date <= ?
             GROUP BY c.index_id
        )
        SELECT ids.index_id, latest.d, snap.n, coalesce(moves.delta, 0), snap.source
          FROM ids
          LEFT JOIN latest ON latest.index_id = ids.index_id
          LEFT JOIN snap ON snap.index_id = ids.index_id
          LEFT JOIN moves ON moves.index_id = ids.index_id
         ORDER BY ids.index_id
        """,
        [day],
    ).fetchall()
    out: dict[str, tuple[int, str | None]] = {}
    store = UniverseStore(lake)
    for index_id, snapshot_day, n, delta, source in rows:
        if snapshot_day is not None and _as_date(snapshot_day) <= day:
            out[index_id] = (max(int(n) + int(delta), 0), source)
            continue
        history = store.index_history(index_id)
        if history is not None:
            out[index_id] = (len(members_on(history, day)), history.source)
    return out


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    return value
