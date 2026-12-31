"""OptionStrategyService: options strategies that run each day
(REQ-LEAD-OPT-1 to -4).

- **On paper.** Any trader starts one. Without a portfolio it makes a
  simulated one of its own. It runs after each close through the live path:
  the same gate, risk rules and tickets, filled on the next day's stored
  chain.
- **With real money.** Only from a run on paper that has its evidence: a
  passed backtest on real quotes, 20 trading days on paper and one full
  expiry. The portfolio's own trader starts it with a fresh second factor
  (``live.manage``), a reason, and an options level already set.
- **Stop.** One click with a reason. Open positions keep their expiry
  closes and nothing new opens.
- **Documents.** What the trader found out about key information documents
  for option buys (``options/live/documents.py``).

Every call is scoped to the caller: another person's run reads as missing.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts import NotFound, owned_portfolio
from stonks.accounts.models import AccountsError, Portfolio
from stonks.accounts.portfolios import PortfolioRepository
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.options.live.approval import get_approval
from stonks.options.live.documents import (
    DocumentAnswer,
    DocumentStatus,
    document_answers,
    document_needed,
    documents_enabled,
    record_document,
)
from stonks.options.live.evidence import Evidence, StepCode, StepId, evidence_of
from stonks.options.live.strategy_runs import (
    DayStatus,
    OptionStrategyRun,
    RunCombo,
    RunDay,
    RunStatus,
    StrategyRunError,
    get_run,
    is_paper_book,
    list_runs,
    portfolio_combos,
    run_days,
    runs_enabled,
    start_run,
    stop_run,
)
from stonks.store.state import SqliteState

#: The cash of a paper portfolio made for a run, when none is given.
PAPER_CASH = 100_000.0
#: Newest days and orders a run's view carries.
RECENT = 30


class EvidenceStepView(BaseModel):
    """One thing a strategy must have shown before real money."""

    id: StepId
    done: bool
    code: StepCode = Field(description="What is there or missing, for a caller to word itself")
    text: str
    have: int | None = None
    need: int | None = None
    #: The day of the next expiry, or the last day of the newest backtest.
    on: date | None = None


class OptionRunDayView(BaseModel):
    as_of: date
    status: DayStatus = Field(description="Only an ok day counts as evidence")
    orders: int
    filled: int
    equity: float | None
    currency: str
    reason: str | None = None
    #: Why an order the strategy wanted was not made, each reason once.
    dropped: list[str] = []


class OptionRunOrderView(BaseModel):
    """An order the strategy asked for. The worst loss is what the ticket
    showed before entry."""

    combo_id: str
    structure: str
    underlying: str
    effect: Literal["open", "close"]
    decided_on: date
    first_expiry: date | None
    max_loss: float | None
    max_loss_currency: str | None
    max_loss_eur: float | None
    covered_by: Literal["cash", "shares"] | None
    status: str | None = Field(description="The state of its tickets")


class OptionRunView(BaseModel):
    id: str
    portfolio_id: str
    portfolio_name: str
    paper: bool
    currency: str
    strategy: str
    params: dict[str, Any]
    underlyings: list[str]
    status: RunStatus
    started_at: UtcDatetime
    reason: str | None = None
    stopped_at: UtcDatetime | None = None
    stop_reason: str | None = None
    starting_cash: float | None = None
    #: Newest first.
    days: list[OptionRunDayView] = []
    orders: list[OptionRunOrderView] = []
    evidence: list[EvidenceStepView] = []
    ready_for_real_money: bool = False


class StartPaperRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy: str = Field(min_length=1, max_length=64)
    underlyings: list[str] = Field(min_length=1, max_length=10)
    params: dict[str, Any] | None = Field(
        default=None, description="Strategy settings, the defaults otherwise"
    )
    portfolio_id: str | None = Field(
        default=None, max_length=64, description="A simulated portfolio, a new one without it"
    )
    name: str | None = Field(default=None, max_length=80, description="Name of the new portfolio")
    cash: float = Field(
        default=PAPER_CASH, gt=0, le=1e9, description="US dollars in the new portfolio"
    )
    currency: Literal["USD"] = Field(default="USD", description="Options trade in US dollars")


class StartRealRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paper_run_id: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=1, max_length=500)


class StopRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500)


class OptionDocumentView(BaseModel):
    """What is known about the key information document of the options on
    one underlying. ``refused``: the broker turned an order down for want
    of one."""

    underlying: str
    status: DocumentStatus
    note: str | None = None
    at: UtcDatetime | None = None
    #: True when the answer is the broker's refusal, not the trader's.
    by_broker: bool = False


class OptionDocumentsView(BaseModel):
    #: Whether this account needs a document to buy options. Null without
    #: an account profile.
    needed: bool | None
    documents: list[OptionDocumentView]


class RecordOptionDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    underlying: str = Field(min_length=1, max_length=32)
    known: bool = Field(description="True when you found the document at your broker")
    note: str = Field(min_length=1, max_length=500, description="Where it is, or why there is none")


class OptionStrategiesDayRequest(BaseModel):
    as_of: date | None = None


class OptionStrategiesDayView(BaseModel):
    """One pass of the ``options_strategies`` job."""

    as_of: date
    runs: int
    skipped: bool = False
    failed: int = 0
    detail: dict[str, Any] = {}


class OptionStrategyService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    # ---- reads --------------------------------------------------------------------

    def runs(self, principal: Principal, *, portfolio_id: str | None = None) -> list[OptionRunView]:
        """The caller's runs, running ones first, then the newest."""
        require(principal, Permission.READ)
        with self._ctx.state() as state, _errors():
            if portfolio_id is not None:
                books = [owned_portfolio(state, principal.scope, portfolio_id)]
            else:
                books = PortfolioRepository(state).list(principal.scope)
            by_id = {b.id: b for b in books}
            found = list_runs(state, list(by_id))
            found.sort(key=lambda r: not r.running)
            return [self._view(state, r, by_id[r.portfolio_id]) for r in found]

    def run(self, principal: Principal, run_id: str) -> OptionRunView:
        require(principal, Permission.READ)
        with self._ctx.state() as state, _errors():
            run, book = self._owned_run(state, principal, run_id)
            return self._view(state, run, book)

    # ---- writes -------------------------------------------------------------------

    def start_paper(self, principal: Principal, body: StartPaperRun) -> OptionRunView:
        require(principal, Permission.PAPER_MANAGE)
        if body.portfolio_id is None:
            from stonks.quotas.service import quotas_for

            quotas_for(self._ctx).check(principal.user_id, "portfolios_active")
        with self._ctx.state() as state, _errors(), state.transaction():
            self._need_tables(state)
            books = PortfolioRepository(state)
            if body.portfolio_id is None:
                book = books.create(
                    principal.scope,
                    name=(body.name or "").strip() or f"{_words(body.strategy)} on paper",
                    base_currency="USD",
                    initial_cash=body.cash,
                )
            else:
                book = books.get(principal.scope, body.portfolio_id)
                _refuse_paper_book(state, book)
            run = start_run(
                state,
                book.id,
                body.strategy,
                body.params,
                body.underlyings,
                actor=principal.actor,
            )
            return self._view(state, run, book)

    def start_real(
        self, principal: Principal, portfolio_id: str, body: StartRealRun
    ) -> OptionRunView:
        """The strategy of a paper run on the caller's own broker portfolio,
        with the same settings and underlyings."""
        require(principal, Permission.LIVE_MANAGE)
        with self._ctx.state() as state, _errors(), state.transaction():
            self._need_tables(state)
            book = PortfolioRepository(state).get(principal.scope, portfolio_id)
            tested, home = self._owned_run(state, principal, body.paper_run_id)
            if not is_paper_book(state, home.id):
                raise ValidationError("start from a run on paper")
            if book.owner_id != principal.user_id:
                raise ConflictError("only the portfolio's own trader starts a strategy in it")
            if book.kind != "broker" or book.status != "active":
                raise ConflictError("choose an active portfolio at a broker")
            if home.owner_id != book.owner_id:
                raise ConflictError("the run on paper belongs to another trader")
            if get_approval(state, portfolio_id).level == "none":
                raise ConflictError("set an options level for this portfolio first")
            refusal = evidence_of(state, book.owner_id, tested.fingerprint).refusal
            if refusal is not None:
                raise ConflictError(refusal)
            run = start_run(
                state,
                book.id,
                tested.strategy,
                tested.params,
                tested.underlyings,
                actor=principal.actor,
                reason=body.reason,
            )
            return self._view(state, run, book)

    def stop(self, principal: Principal, run_id: str, body: StopRun) -> OptionRunView:
        require(principal, Permission.PAPER_MANAGE)
        with self._ctx.state() as state, _errors():
            run, book = self._owned_run(state, principal, run_id)
            stopped = stop_run(state, run.id, actor=principal.actor, reason=body.reason)
            return self._view(state, stopped, book)

    # ---- documents ----------------------------------------------------------------

    def documents(self, principal: Principal, portfolio_id: str) -> OptionDocumentsView:
        require(principal, Permission.READ)
        with self._ctx.state() as state, _errors():
            owned_portfolio(state, principal.scope, portfolio_id)
            return _documents(state, portfolio_id)

    def record_document(
        self, principal: Principal, portfolio_id: str, body: RecordOptionDocument
    ) -> OptionDocumentsView:
        require(principal, Permission.LIVE_MANAGE)
        with self._ctx.state() as state, _errors():
            owned_portfolio(state, principal.scope, portfolio_id)
            if not documents_enabled(state):
                raise ConflictError("run `stonks db init` first: the state DB is older than this")
            record_document(
                state,
                portfolio_id,
                body.underlying,
                known=body.known,
                note=body.note,
                actor=principal.actor,
            )
            return _documents(state, portfolio_id)

    # ---- the daily job ------------------------------------------------------------

    def run_day(self, principal: Principal, as_of: date | None = None) -> OptionStrategiesDayView:
        """One day of every running strategy, by hand or for the
        scheduler's API backend. Without a day, the last closed session."""
        from stonks.options.live.strategies import last_session

        require(principal, Permission.OPERATIONS_RUN)
        live = self._ctx.settings.production.live
        return self.evaluate(as_of or last_session(live, SYSTEM_CLOCK))

    def evaluate(self, as_of: date) -> OptionStrategiesDayView:
        from stonks.options.live.strategies import day_runs, run_option_strategies
        from stonks.production.settings_builder import submit_broker_opener

        settings = self._ctx.settings
        with self._ctx.state() as state:
            if not day_runs(state):
                return OptionStrategiesDayView(as_of=as_of, runs=0, skipped=True)
            with self._ctx.lake() as lake:
                out = run_option_strategies(
                    state,
                    lake,
                    submit_broker_opener(settings, state),
                    settings=settings.production.options,
                    live=settings.production.live,
                    risk=settings.production.risk,
                    as_of=as_of,
                    default_cash=settings.production.initial_cash,
                )
        return OptionStrategiesDayView(
            as_of=as_of,
            runs=len(out),
            skipped=not out,
            failed=sum(o.status == "error" for o in out),
            detail={o.run_id: o.detail() for o in out},
        )

    # ---- helpers ------------------------------------------------------------------

    @staticmethod
    def _need_tables(state: SqliteState) -> None:
        if not runs_enabled(state):
            raise ConflictError("run `stonks db init` first: the state DB is older than this")

    @staticmethod
    def _owned_run(
        state: SqliteState, principal: Principal, run_id: str
    ) -> tuple[OptionStrategyRun, Portfolio]:
        run = get_run(state, run_id)
        if run is None:
            raise NotFoundError(f"no options strategy run {run_id}")
        try:
            return run, owned_portfolio(state, principal.scope, run.portfolio_id)
        except NotFound:
            raise NotFoundError(f"no options strategy run {run_id}") from None

    def _view(self, state: SqliteState, run: OptionStrategyRun, book: Portfolio) -> OptionRunView:
        paper = is_paper_book(state, book.id)
        evidence = evidence_of(state, book.owner_id, run.fingerprint)
        orders = [c for c in portfolio_combos(state, book.id).values() if c.run_id == run.id]
        orders = orders[-RECENT:][::-1]
        tickets = _ticket_states(state, book.id, [c.combo_id for c in orders])
        return OptionRunView(
            id=run.id,
            portfolio_id=book.id,
            portfolio_name=book.name,
            paper=paper,
            currency=book.base_currency,
            strategy=run.strategy,
            params=dict(run.params),
            underlyings=list(run.underlyings),
            status=run.status,
            started_at=datetime.fromisoformat(run.started_at),
            reason=run.reason,
            stopped_at=datetime.fromisoformat(run.stopped_at) if run.stopped_at else None,
            stop_reason=run.stop_reason,
            starting_cash=book.initial_cash,
            days=[_day(d, book.base_currency) for d in run_days(state, run.id)[-RECENT:][::-1]],
            orders=[_order(c, tickets.get(c.combo_id)) for c in orders],
            evidence=_steps(evidence),
            ready_for_real_money=paper and evidence.complete,
        )


def _words(strategy: str) -> str:
    """``vertical_spread`` as people read it: Vertical spread."""
    return strategy.replace("_", " ").strip().capitalize()


def refuse_strategy_book(state: SqliteState, portfolio_id: str) -> None:
    """A paper portfolio an options strategy runs on trades nothing else:
    the evidence would mix two things."""
    if not runs_enabled(state) or not is_paper_book(state, portfolio_id):
        return
    if list_runs(state, [portfolio_id], running_only=True):
        raise ConflictError(
            "an options strategy runs on this paper portfolio: stop it first, or use another one"
        )


def _refuse_paper_book(state: SqliteState, book: Portfolio) -> None:
    if book.status != "active":
        raise ConflictError("this portfolio is archived")
    if book.base_currency != "USD":
        raise ConflictError(
            "options trade in US dollars, so their paper portfolio must too: leave the portfolio"
            " out and a new one is made"
        )
    if not is_paper_book(state, book.id):
        raise ConflictError(
            "a strategy starts on paper in a simulated portfolio of its own, not in the default one"
        )
    follows = state.sql(
        "SELECT 1 FROM subscriptions WHERE portfolio_id = ? AND enabled = 1 LIMIT 1", [book.id]
    )
    other = state.sql(
        "SELECT 1 FROM fills f WHERE f.portfolio_id = ? AND NOT EXISTS ("
        " SELECT 1 FROM option_strategy_combos c WHERE c.portfolio_id = f.portfolio_id"
        "   AND f.order_client_id LIKE c.combo_id || ':%')"
        " AND f.order_client_id NOT LIKE 'eae-%' LIMIT 1",
        [book.id],
    )
    if follows or other:
        raise ConflictError(
            "this portfolio already trades something else: leave the portfolio out and a new one"
            " is made"
        )


def _steps(evidence: Evidence) -> list[EvidenceStepView]:
    return [
        EvidenceStepView(
            id=s.id, done=s.done, code=s.code, text=s.text, have=s.have, need=s.need, on=s.on
        )
        for s in evidence.steps
    ]


def _day(d: RunDay, currency: str) -> OptionRunDayView:
    return OptionRunDayView(
        as_of=d.as_of,
        status=d.status,
        orders=d.orders,
        filled=d.filled,
        equity=d.equity,
        currency=currency,
        reason=d.detail.get("reason"),
        dropped=[str(x) for x in d.detail.get("dropped") or []],
    )


def _order(c: RunCombo, status: str | None) -> OptionRunOrderView:
    return OptionRunOrderView(
        combo_id=c.combo_id,
        structure=c.structure,
        underlying=c.underlying,
        effect=c.effect,
        decided_on=c.decided_on,
        first_expiry=c.first_expiry,
        max_loss=c.max_loss,
        max_loss_currency=c.max_loss_currency,
        max_loss_eur=c.max_loss_eur,
        covered_by=c.covered_by,
        status=status,
    )


def _ticket_states(state: SqliteState, portfolio_id: str, combo_ids: list[str]) -> dict[str, str]:
    """The state of each combo's first leg (its legs move together)."""
    from stonks.production.tickets import tickets_recorded

    if not combo_ids or not tickets_recorded(state):
        return {}
    ids = [f"{c}:0" for c in combo_ids]
    rows = state.sql(
        "SELECT client_id, status FROM order_tickets WHERE portfolio_id = ? AND client_id IN"
        f" ({', '.join('?' for _ in ids)})",
        [portfolio_id, *ids],
    )
    return {r["client_id"].rpartition(":")[0]: r["status"] for r in rows}


def _documents(state: SqliteState, portfolio_id: str) -> OptionDocumentsView:
    return OptionDocumentsView(
        needed=document_needed(state, portfolio_id),
        documents=[_document(a) for a in document_answers(state, portfolio_id)],
    )


def _document(a: DocumentAnswer) -> OptionDocumentView:
    return OptionDocumentView(
        underlying=a.underlying,
        status=a.status,
        note=a.note,
        at=datetime.fromisoformat(a.at) if a.at else None,
        by_broker=a.status == "refused",
    )


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except NotFound as exc:
        raise NotFoundError(str(exc)) from None
    except AccountsError as exc:
        raise ConflictError(str(exc)) from None
    except StrategyRunError as exc:
        raise ValidationError(str(exc)) from None
    except ValueError as exc:
        raise ValidationError(str(exc)) from None
