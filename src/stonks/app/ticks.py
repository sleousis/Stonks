"""TickService — the production tick ledger and running a tick (optionally
dry-run), mirroring ``stonks tick``."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.audit import AuditLog
from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.orders import OrdersService, OrderView
from stonks.app.pagination import Page
from stonks.app.price_currency import model_book_currencies
from stonks.app.serialize import UtcDatetime, UtcInput
from stonks.app.strategy_names import strategy_title
from stonks.app.universes import LAKE_WRITE_LANE
from stonks.auth.policy import Permission, allowed, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.progress import step
from stonks.core.types import AssetClass
from stonks.execution.brokers.base import BrokerMode
from stonks.production.own_lists import names_of, own_lists, own_universe_ids
from stonks.production.risk_limit_sets import LIMITS_HASH_KEY, LIMITS_KEY, with_limits
from stonks.production.settings_builder import build_tick_runtime
from stonks.production.tick import BackdatedTickError, TickResult, run_tick
from stonks.production.tick_failures import PreTickError, tick_row_added, tick_row_count
from stonks.production.tick_lock import TickRunningError
from stonks.production.universe import EmptyUniverseError, production_tickers
from stonks.scheduling.calendar import bars_due

TICK_JOB = "tick"

#: ``tick_runs.status`` (its CHECK constraint). A no-op tick is ``ok`` with
#: ``summary.reason`` set.
TickStatus = Literal["running", "ok", "partial", "error"]

#: The caller: a :class:`Principal` (API, MCP) or a bare :class:`Scope`
#: (the CLI and in-process services).
Who = Scope | Principal

#: Orders fetched per page when a tick detail lists every order of a book.
_ORDER_PAGE = 1000

_TICK_ID_DATE = re.compile(r"^tick_(\d{4}-\d{2}-\d{2})_")


class TickRequest(BaseModel):
    dry_run: bool = False
    #: Defaults to today (UTC).
    as_of: date | None = None
    #: Overrides ``[production].universe``.
    tickers: list[str] | None = None
    asset_class: AssetClass | None = None
    scoped: bool | None = Field(
        default=None,
        description=(
            "Trade only the tick's tickers and leave other holdings alone, not even"
            " selling them. Default: true when tickers or asset_class narrow the"
            " universe."
        ),
    )

    reason: str | None = Field(
        default=None,
        max_length=500,
        description="Why the run starts by hand, kept in the audit log. Needed unless dry_run.",
    )
    bars_due_at: UtcInput | None = Field(
        default=None,
        description=(
            "Buy only tickers whose latest session that closed by this time has its"
            " daily bar in the lake (scheduled ticks send their fire time). Tickers"
            " whose bar is missing are marked and sellable, not buyable."
        ),
    )

    @property
    def is_scoped(self) -> bool:
        if self.scoped is not None:
            return self.scoped
        return bool(self.tickers) or self.asset_class is not None


class TickRunView(BaseModel):
    id: str
    as_of: date | None = Field(
        default=None,
        description="The trading date the tick ran for (null for rows that predate it).",
    )
    started_at: UtcDatetime
    finished_at: UtcDatetime | None
    status: TickStatus
    summary: dict[str, Any] | None
    settings_hash: str | None = Field(
        default=None,
        description="SHA-256 of the effective settings the tick ran with (REQ-ACCT-SET-7). "
        "Null for rows that predate it.",
    )
    settings_overrides: dict[str, Any] | None = Field(
        default=None,
        description="The console setting overrides in force when the tick ran (never secrets). "
        "Admins only, null for everyone else.",
    )


class TickRunDetail(TickRunView):
    orders: list[OrderView]


class TickResultView(BaseModel):
    tick_id: str
    status: str
    winner_strategy_id: str | None
    #: The winner's plain title (a starter's), or null; derived from the id.
    winner_strategy_name: str | None = None
    orders_placed: int
    fills: int
    dry_run: bool
    broker_mode: BrokerMode = Field(
        default="simulated",
        description=(
            "Whose money the default book traded: simulated fills, a broker's"
            " paper account, or a live (real money) account."
        ),
    )

    @model_validator(mode="after")
    def _derive_winner_name(self) -> TickResultView:
        self.winner_strategy_name = strategy_title(self.winner_strategy_id)
        return self


class TickService:
    def __init__(self, context: AppContext, orders: OrdersService, runner: JobRunner) -> None:
        self._ctx = context
        self._orders = orders
        self._runner = runner
        # ticks mutate the book; never run two at once
        # A tick queued at a stop never runs late after it: the scheduler
        # catches its own fires up with their session dates.
        # It never stops half way either: the time limit leaves it alone.
        runner.register(
            TICK_JOB,
            self._handle,
            lock="tick",
            restart="wait",
            requeue=False,
            time_limited=False,
        )

    def list(
        self, who: Who, *, status: TickStatus | None = None, limit: int, offset: int
    ) -> Page[TickRunView]:
        """Every tick run, newest first, each summary cut to what ``who``
        may see (:func:`scope_summary`) and without :data:`DETAIL_KEYS`."""
        clause = " WHERE status = ?" if status else ""
        params: list[Any] = [status] if status else []
        visible = self._visible(who)
        overrides = _reads_settings(who)
        with self._ctx.state() as state:
            total = int(state.sql(f"SELECT COUNT(*) FROM tick_runs{clause}", params)[0][0])
            rows = state.sql(
                f"SELECT t.*, {_AS_OF_SQL} FROM tick_runs t{clause} "
                "ORDER BY started_at DESC, rowid DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
        return Page[TickRunView](
            items=[_row_to_view(r, visible, show_overrides=overrides, listed=True) for r in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    def get(self, who: Who, tick_id: str, *, portfolio_id: str | None = None) -> TickRunDetail:
        """One tick run with the orders it placed in ``who``'s portfolios
        (only ``portfolio_id`` when given; another user's is a 404)."""
        visible = self._visible(who)
        if portfolio_id is not None and visible is not None and portfolio_id not in visible:
            raise NotFoundError(f"portfolio {portfolio_id!r} not found")
        with self._ctx.state() as state:
            rows = state.sql(f"SELECT t.*, {_AS_OF_SQL} FROM tick_runs t WHERE id = ?", [tick_id])
            if not rows:
                raise NotFoundError(f"no tick with id {tick_id!r}")
            if portfolio_id is not None:
                books = [portfolio_id]
            elif visible is not None:
                books = sorted(visible)
            else:
                books = _order_books(state, tick_id)
        orders = [o for pid in books for o in self._all_orders(tick_id, pid)]
        orders.sort(key=lambda o: str(o.created_at), reverse=True)
        view = _row_to_view(rows[0], visible, show_overrides=_reads_settings(who))
        if view.summary:
            with self._ctx.state() as state:
                view.summary = with_limits(state, view.summary)
        self._name_model_currencies(view)
        return TickRunDetail(**view.model_dump(), orders=orders)

    def _name_model_currencies(self, view: TickRunView) -> None:
        """Each model book's value in the run's summary with its currency."""
        rows = (view.summary or {}).get("shadow")
        books = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
        if not books:
            return
        with self._ctx.state() as state:
            found = model_book_currencies(
                self._ctx, state, [str(b.get("strategy_id") or "") for b in books]
            )
        for book in books:
            book["currency"] = found.get(str(book.get("strategy_id") or ""))

    def _all_orders(self, tick_id: str, portfolio_id: str) -> list[OrderView]:
        """Every order of the tick in one book, page by page (no hard cap)."""
        out: list[OrderView] = []
        while True:
            page = self._orders.orders(
                tick_id=tick_id, portfolio_id=portfolio_id, limit=_ORDER_PAGE, offset=len(out)
            )
            out.extend(page.items)
            if not page.items or len(out) >= page.total:
                return out

    def _visible(self, who: Who) -> set[str] | None:
        """Ids of the portfolios ``who`` owns (``None``: a service, every
        portfolio). Admins see their own books like anyone else."""
        if isinstance(who, Principal):
            require(who, Permission.READ)
        scope = who.scope if isinstance(who, Principal) else who
        if scope.is_service:
            return None
        with self._ctx.state() as state:
            return {p.id for p in PortfolioRepository(state).list(scope)}

    def start(self, principal: Principal, request: TickRequest) -> Job:
        """Queue a tick a person or a token asked for, with an audit row. A
        run that may place orders needs a ``reason`` (REQ-API-WRITE-4)."""
        reason = (request.reason or "").strip()
        if not reason and not request.dry_run:
            raise ValidationError("a trading run places orders: give a reason")
        job = self.submit(request)
        with self._ctx.state() as state:
            AuditLog(state).record(
                principal.actor,
                "tick.start",
                "job",
                job.id,
                details={
                    "dry_run": request.dry_run,
                    "as_of": request.as_of,
                    "tickers": len(request.tickers or []),
                    **({"reason": reason} if reason else {}),
                },
            )
        return job

    def submit(self, request: TickRequest) -> Job:
        if not request.tickers and not self._ctx.settings.production.universe:
            with self._ctx.state() as state:
                own = own_universe_ids(state)
            if not own:
                self._universe(None, request)  # fail fast on an empty universe
        return self._runner.submit(TICK_JOB, request.model_dump(mode="json"))

    def run(self, request: TickRequest) -> TickResultView:
        with self._ctx.state() as state, self._ctx.lake() as lake:
            registry = self._ctx.registry_on(state)
            result = execute_tick(self._ctx.settings, state, lake, registry, request)
        return TickResultView(
            tick_id=result.tick_id,
            status=result.status,
            winner_strategy_id=result.winner_strategy_id,
            orders_placed=result.orders_placed,
            fills=result.fills,
            dry_run=result.dry_run,
            broker_mode=result.broker_mode,
        )

    def _universe(self, lake: Any, request: TickRequest) -> list[str]:
        return request_universe(self._ctx.settings, lake, request)

    def _handle(self, params: dict[str, Any], ctx: JobContext) -> TickResultView:
        request = TickRequest.model_validate(params)
        with step("tick", "Trading run", detail=str(request.as_of or "today")):
            if request.dry_run:
                return self.run(request)
            # REQ-PORT-TICK-22: every in-app lake writer runs on the
            # lake_write lane, so holding it gives the tick one lake view
            wait = self._ctx.settings.production.lake_wait_seconds
            with self._runner.hold_lane(LAKE_WRITE_LANE, timeout=wait):
                return self.run(request)


def request_universe(settings: Any, lake: Any, request: TickRequest) -> list[str]:
    """``request.tickers``, else ``[production].universe`` (a list, or a
    universe id resolved on the tick's date). ``ValidationError`` when empty."""
    as_of = request.as_of or datetime.now(UTC).date()
    try:
        return production_tickers(
            lake, settings.production.universe, as_of, tickers=request.tickers
        )
    except EmptyUniverseError as exc:
        raise ValidationError(str(exc)) from None


def execute_tick(
    settings: Any, state: Any, lake: Any, registry: Any, request: TickRequest
) -> TickResult:
    """One tick as every entrypoint runs it (the API job and ``stonks tick``,
    BE-66): the universe (with ``asset_class`` and the due bars), the
    runtime from settings, the per-portfolio plan, then :func:`run_tick`.
    ``ValidationError`` for an empty universe, ``ConflictError`` for a
    refused date (backdated or in the future). Any other failure before
    :func:`run_tick` recorded its row is a :class:`PreTickError`: the tick
    did not alert on it, so the scheduler does."""
    rows_before = tick_row_count(state)
    try:
        return _execute_tick(settings, state, lake, registry, request)
    except (ValidationError, ConflictError, NotFoundError):
        raise
    except Exception as exc:
        if tick_row_added(state, rows_before):
            raise  # run_tick closed its row as error and alerted
        raise PreTickError.wrap(exc) from exc


def _execute_tick(
    settings: Any, state: Any, lake: Any, registry: Any, request: TickRequest
) -> TickResult:
    # REQ-FLOW-BLOCK-20: a strategy that chooses from a stored universe is
    # scored over that one, so its names count as the run's too
    lists = own_lists(
        registry,
        lake,
        request.as_of or SYSTEM_CLOCK.now().date(),
        tickers=(request.tickers or None) if request.is_scoped else None,
        asset_class=request.asset_class,
    )
    own = names_of(lists)
    try:
        universe = request_universe(settings, lake, request)
    except ValidationError:
        if not own:
            raise
        universe = []  # every strategy that trades brings its own list
    if request.asset_class is not None:
        classes = lake.get_asset_classes(universe)
        universe = [t for t in universe if classes.get(t) == request.asset_class]
        if not universe and not own:
            raise ValidationError(
                f"no instruments in the universe match asset_class={request.asset_class!r}"
            )
    due = None
    if request.bars_due_at is not None:
        names = list(dict.fromkeys([*universe, *own]))
        due = bars_due(names, lake.get_asset_classes(names), _utc(request.bars_due_at))
    runtime = build_tick_runtime(
        settings, universe, scoped=request.is_scoped, bars_due=due, own_lists=lists
    )
    try:
        return run_tick(
            state=state,
            lake=lake,
            registry=registry,
            settings=runtime.settings,
            as_of=request.as_of,
            dry_run=request.dry_run,
            notifier=runtime.notifier,
            broker_factory=runtime.broker_factory,
            plan=runtime.plan_for(state, dry_run=request.dry_run),
        )
    except (BackdatedTickError, TickRunningError) as exc:
        raise ConflictError(str(exc)) from None


#: The tick's trading date as recorded on its portfolio snapshot (ticks that
#: traded); no-op and dry-run ticks fall back to the date in their id.
_AS_OF_SQL = (
    "(SELECT MAX(s.as_of) FROM portfolio_snapshots s WHERE s.tick_id = t.id) AS snapshot_as_of"
)


def _utc(when: datetime) -> datetime:
    """A naive time is read as UTC."""
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


def _as_of(row: Any) -> date | None:
    for raw in (row["snapshot_as_of"], _id_date(row["id"])):
        if raw:
            try:
                return date.fromisoformat(raw)
            except ValueError:
                continue
    return None


def _id_date(tick_id: str) -> str | None:
    m = _TICK_ID_DATE.match(tick_id)
    return m.group(1) if m else None


def _reads_settings(who: Who) -> bool:
    """True when ``who`` may read the console's system settings: a service,
    or a principal with ``settings.read`` (admins)."""
    if isinstance(who, Principal):
        return who.scope.is_service or allowed(who, Permission.SETTINGS_READ)
    return who.is_service


def _row_to_view(
    row: Any, visible: set[str] | None, *, show_overrides: bool = False, listed: bool = False
) -> TickRunView:
    raw = row["summary_json"]
    summary = json.loads(raw) if raw is not None else None
    if summary:
        summary.pop("owner", None)  # the running row's host and process (BE-44)
    if summary and listed:
        summary = _without_details(summary)
    return TickRunView(
        id=row["id"],
        as_of=_as_of(row),
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        status=row["status"],
        summary=scope_summary(summary, visible) if summary else None,
        settings_hash=_column(row, "settings_hash"),
        settings_overrides=(
            _overrides(_column(row, "settings_overrides_json")) if show_overrides else None
        ),
    )


#: What only one run's own page needs: every limit the book applied and the
#: price day of every holding. They are most of a summary's bytes, so a list
#: of runs leaves them out, for the run and for each of its portfolios.
DETAIL_KEYS = frozenset({LIMITS_KEY, LIMITS_HASH_KEY, "bar_sessions"})


def _without_details(summary: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in summary.items() if k not in DETAIL_KEYS}
    if isinstance(books := out.get("portfolios"), dict):
        out["portfolios"] = {
            pid: {k: v for k, v in book.items() if k not in DETAIL_KEYS}
            if isinstance(book, dict)
            else book
            for pid, book in books.items()
        }
    return out


def _column(row: Any, name: str) -> Any:
    """``row[name]``, or ``None`` on a row from before the column existed."""
    try:
        return row[name]
    except (IndexError, KeyError):
        return None


def _overrides(raw: str | None) -> dict[str, Any] | None:
    return json.loads(raw) if raw else None


def _order_books(state: Any, tick_id: str) -> list[str]:
    rows = state.sql(
        "SELECT DISTINCT portfolio_id FROM orders WHERE tick_id = ? ORDER BY portfolio_id",
        [tick_id],
    )
    return [r["portfolio_id"] or DEFAULT_PORTFOLIO_ID for r in rows]


#: Summary keys about the whole tick, which every reader sees (AS-02):
#: status, the winner, the shadow outcomes, the quit rule, and how the tick
#: ran (a dry run or not, and whose money it traded). Order and fill counts
#: are not global: a reader sees the counts of their own books only (M15),
#: and admins get cross-book totals from the totals services, never here.
GLOBAL_SUMMARY_KEYS = frozenset(
    {
        "reason",
        "error",
        "error_type",
        "winner_strategy_id",
        "exit_strategy_id",
        "winner_expected_return",
        "shadow",
        "shadow_error",
        "quit_rule",
        "dry_run",
        "broker_mode",
        "lake_restore",
        "decision",
        "prices_job",
    }
)


#: What a trader reads where an admin reads a strategy's raw error.
STRATEGY_FAILED_MESSAGE = "The strategy failed on this run. Ask an admin to look at the details."


def _plain_strategy_errors(summary: dict[str, Any]) -> dict[str, Any]:
    out = dict(summary)
    for key in ("shadow", "model_versions"):
        if isinstance(rows := out.get(key), list):
            out[key] = [
                {**row, "error": STRATEGY_FAILED_MESSAGE}
                if isinstance(row, dict) and row.get("error")
                else row
                for row in rows
            ]
    for key in ("shadow_error", "model_versions_error"):
        if out.get(key):
            out[key] = STRATEGY_FAILED_MESSAGE
    return out


def scope_summary(summary: dict[str, Any], visible: set[str] | None) -> dict[str, Any]:
    """``summary`` as a reader who owns the portfolios ``visible`` may see
    it (``None``: a service, everything). A multi-book tick keeps only the
    reader's books under ``portfolios``, and its ``orders_placed`` and
    ``fills`` are the sums over those books (absent when none took part).
    A single-book tick names its portfolio in ``portfolio_id`` (rows written
    before it: the default portfolio): its owner sees all of it, anyone
    else the global keys and no counts. The raw error of a strategy that
    failed in the tick goes to admins only (REQ-STRAT-SEC-8)."""
    if visible is None:
        return summary
    summary = _plain_strategy_errors(summary)
    shown = {k: v for k, v in summary.items() if k in GLOBAL_SUMMARY_KEYS}
    books = summary.get("portfolios")
    if isinstance(books, dict):
        mine = {pid: v for pid, v in books.items() if pid in visible}
        shown["portfolios"] = mine
        if mine:
            for key in ("orders_placed", "fills"):
                shown[key] = sum(int(b.get(key) or 0) for b in mine.values())
        return shown
    if summary.get("portfolio_id", DEFAULT_PORTFOLIO_ID) in visible:
        return summary
    return shown
