"""TicketService: the order tickets live books decided after the close
(roadmap 19.8, see :mod:`stonks.production.tickets`).

- Reading needs ``read`` and shows your own portfolios' tickets only.
  Another person's ticket reads as missing (404). MCP and API tokens can
  read them.
- A portfolio somebody shared with you (:mod:`stonks.accounts.shares`) adds
  its tickets when you ask for them (``shared``), read only, each naming who
  shared it. Deciding them reads as missing (404), admins included
  (REQ-EXEC-TKT-18). The broker's account figures are left out.
- Approving needs ``orders.approve``: a signed-in browser with a fresh
  second factor. One code covers every ticket approved while it is fresh,
  so a batch takes one code. Nothing is approved through MCP or an API
  token (403 ``step_up_required``).
- Rejecting needs ``portfolio.trade`` and a reason.
- Sending the approved tickets now (what the ``live_submit`` job does)
  needs ``operations.run``. It still only sends tickets inside their
  window.
- The CLI passes a bare :class:`Scope` instead of a principal: shell access
  already implies the machine. The role still has to allow the action, and
  approving needs :data:`APPROVE_PHRASE` typed at a terminal, the shell's
  stand-in for a fresh second factor (like ``stonks halts resume``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts import Scope
from stonks.accounts.audit import AuditLog
from stonks.accounts.shares import SharedPortfolio, shared_with
from stonks.app.action_source import ActionSource, via_source
from stonks.app.book_stamp import BookStamped
from stonks.app.context import AppContext
from stonks.app.drain_gates import APPROVAL_HELD_MESSAGE, OrderGate
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.order_costs import order_costs
from stonks.app.price_currency import Priced, price_views
from stonks.app.reasons import Reason
from stonks.app.serialize import UtcDatetime
from stonks.app.strategy_names import StrategyNamed
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import POLICY, Permission, require, require_consent
from stonks.auth.principal import Principal
from stonks.execution.cost_estimate import OrderCostEstimate, OrderCostEstimator
from stonks.options.live.notices import option_ticket_notices
from stonks.production.asked_price import asked_price
from stonks.production.live.stamp import BookStamps, SendsTo
from stonks.production.tickets import (
    Ticket,
    TicketNotFound,
    TicketRefused,
    awaiting_counts,
    decide_tickets,
    get_ticket,
    list_tickets,
)
from stonks.scheduling.calendar import exchange_zone
from stonks.store.state import SqliteState

TicketStatusName = Literal[
    "awaiting_approval",
    "approved",
    "rejected",
    "expired",
    "submitted",
    "filled",
    "unfilled",
    "cancelled",
    "failed",
]
_ID = r"^tkt_[a-f0-9]{8,32}$"

DecidedWith = Literal["code", "typed"]
#: The credential of an approval's audit row, to how it was confirmed.
_CONFIRMED_WITH: dict[str, DecidedWith] = {"session": "code", "cli": "typed"}
_AUDIT_BATCH = 500

#: What the CLI asks you to type before it approves tickets.
APPROVE_PHRASE = "APPROVE TICKETS"

#: The caller: a :class:`Principal` (API, MCP) or a bare :class:`Scope` (the CLI).
Who = Principal | Scope


def _allow(who: Who, permission: Permission) -> None:
    """A principal goes through the policy, step-up included. A bare scope
    (the CLI) needs a role the policy allows for ``permission``."""
    if isinstance(who, Principal):
        require(who, permission)
    elif who.role not in POLICY[permission].roles:
        raise PermissionDenied(f"{permission.value} is not allowed for this user")


def _scope(who: Who) -> Scope:
    return who.scope if isinstance(who, Principal) else who


class WorstLoss(BaseModel):
    """The most the position an options strategy opens can lose, known
    before entry (REQ-LEAD-OPT-3). One figure for the whole order: every
    leg's ticket carries the same one."""

    amount: float
    currency: str
    eur: float
    covered_by: Literal["cash", "shares"] = Field(
        description="What pays for it: free cash, or the shares the account holds."
    )


def _worst_loss(t: Ticket) -> WorstLoss | None:
    p = t.preview
    if p.get("max_loss") is None or p.get("max_loss_eur") is None:
        return None
    return WorstLoss(
        amount=p["max_loss"],
        currency=p["max_loss_currency"],
        eur=p["max_loss_eur"],
        covered_by=p["covered_by"],
    )


class PlanTicketCost(BaseModel):
    """What a plan's buy should cost, in the plan's currency, worked out when
    the ticket was written."""

    currency: str
    commission: float
    conversion: float = Field(
        description="Its part of the date's one currency conversion, by its money."
    )
    share: float = Field(description="Both over the money of the buy, as a fraction.")
    warn: bool = Field(description="The cost is above 1% of the money.")


class TicketView(StrategyNamed, BookStamped, Priced):
    """One order ticket: the order a live book decided, why, and what
    became of it."""

    id: str
    portfolio_id: str
    portfolio_name: str
    tick_id: str | None
    as_of: date = Field(description="The day the book decided.")
    client_id: str = Field(description="The order the ticket becomes at the broker.")
    strategy_id: str | None
    ticker: str
    side: Literal["buy", "sell"]
    quantity: float
    order_type: str
    limit_price: float | None
    asked_order_type: str = Field(
        default="market",
        description="What the strategy asked for. A market order goes out as a limit at the "
        "worst price the price band allows (price_limit).",
    )
    asked_limit_price: float | None = None
    price_limit: float | None = Field(
        default=None,
        description="The worst price it may trade at, when the price band set it. Null when the "
        "order goes out as asked.",
    )
    position_effect: Literal["open", "close"] | None
    reference_price: float | None = Field(description="The price the book decided at.")
    notional: float | None = Field(description="quantity x (limit, else the reference price).")
    what_if: dict[str, Any] | None = Field(
        description="The broker's preview: commission and margin (when it has one)."
    )
    option_strategy: str | None = Field(
        default=None, description="The options strategy that asked for it (REQ-LEAD-OPT-1)."
    )
    worst_loss: WorstLoss | None = Field(
        default=None, description="Set on an order an options strategy opens."
    )
    reason: dict[str, Any] = Field(description="Signal score, rank, target weight, trigger.")
    rules: list[dict[str, Any]] = Field(description="The risk and account rules that touched it.")
    hold: Literal["approve_mode", "runaway", "hard_to_borrow", "options"] | None = Field(
        description=(
            "Why it waits for a person (approve mode, a runaway run, a hard to borrow"
            " short sale, or a live option order)."
        )
    )
    status: TicketStatusName
    sends_to: SendsTo = Field(
        description="Where it goes once approved: broker (real money), broker_paper (the "
        "broker's paper account) or none. None: the portfolio trades at no broker, so nothing "
        "is sent and the ticket expires."
    )
    submit_after: UtcDatetime
    expires_at: UtcDatetime = Field(description="The submit deadline: unsent, it expires.")
    decided_by: str | None
    decided_at: UtcDatetime | None
    decision_reason: str | None
    decided_with: DecidedWith | None = Field(
        default=None,
        description="How an approval was confirmed (REQ-UX-AUDIT-3): ``code`` with a fresh"
        " second factor in the browser, ``typed`` with the typed phrase on the server. Null"
        " for a rejection, an automatic decision and one made before this was recorded.",
    )
    decided_source: ActionSource | None = Field(
        default=None,
        description="Where a person approved or rejected it (REQ-UX-XAREA-3): ``console``,"
        " ``telegram``, ``cli`` (the server's shell), ``api`` (a token) or ``assistant``. Null"
        " for an automatic decision, a shared reader and one made before this was recorded.",
    )
    submitted_at: UtcDatetime | None
    status_reason: str | None
    created_at: UtcDatetime
    estimated_costs: OrderCostEstimate | None = Field(
        default=None,
        description="The cost model's estimate of spread, impact and fees (REQ-UX-MONEY-8).",
    )
    plan_cost: PlanTicketCost | None = Field(
        default=None, description="Only on a regular investing plan's buy (REQ-LEAD-COST-1)."
    )
    exchange_time_zone: str | None = Field(
        default=None,
        description="The IANA zone of the ticker's exchange, for the send-by tooltip.",
    )
    shared_by: str | None = Field(
        default=None,
        description="Who shared the portfolio with you. Null on your own. Set: you only read it.",
    )
    shared_currency: str | None = Field(
        default=None,
        description="The currency of a portfolio shared with you. Null on your own.",
    )


class TicketList(BaseModel):
    items: list[TicketView]


class TicketApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket_ids: list[Annotated[str, Field(pattern=_ID)]] = Field(min_length=1, max_length=200)
    #: One reason for the whole batch, kept on each ticket.
    reason: Reason


class TicketRejection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=500)


class TicketSubmitRequest(BaseModel):
    """Send the approved tickets now instead of at the next scheduled run."""

    model_config = ConfigDict(extra="forbid")

    reason: Reason


class TicketSummary(BaseModel):
    """Tickets waiting for you, for the badge in the menu."""

    awaiting_approval: int
    by_portfolio: dict[str, int]


class PortfolioSubmitView(BaseModel):
    portfolio_id: str
    status: Literal["ok", "partial", "skipped", "error"]
    sent: int
    failed: int
    held: int
    reason: str | None


class TicketSubmitResult(BaseModel):
    sent: int
    failed: int
    expired: int
    settled: int
    portfolios: list[PortfolioSubmitView]


def _view(
    t: Ticket,
    names: dict[str, str],
    costs: OrderCostEstimator | None = None,
    *,
    stamps: BookStamps,
    confirmed: dict[str, _Decision] | None = None,
    shared: SharedPortfolio | None = None,
) -> TicketView:
    reason = dict(t.reason)
    reference = t.preview.get("reference_price")
    rules = list(reason.pop("rules", []) or [])
    effect = reason.get("position_effect")
    decision = (confirmed or {}).get(t.id, _NO_DECISION)
    return TicketView(
        id=t.id,
        portfolio_id=t.portfolio_id,
        portfolio_name=shared.name if shared else names.get(t.portfolio_id, t.portfolio_id),
        tick_id=t.tick_id,
        as_of=t.as_of,
        client_id=t.client_id,
        strategy_id=t.strategy_id,
        ticker=t.ticker,
        side=t.side,  # type: ignore[arg-type]
        quantity=t.quantity,
        order_type=t.order.order_type,
        limit_price=t.limit_price,
        **asked_price(
            t.order.order_type,
            t.limit_price,
            ticker=t.ticker,
            tick_id=t.tick_id,
            context=t.order.decision_context,
        ).fields(),
        position_effect=effect if effect in ("open", "close") else None,
        reference_price=reference,
        notional=t.preview.get("notional"),
        what_if=None if shared else t.preview.get("what_if"),
        option_strategy=t.preview.get("option_strategy"),
        worst_loss=None if shared else _worst_loss(t),
        shared_by=shared.owner_name if shared else None,
        shared_currency=shared.base_currency if shared else None,
        reason=reason,
        rules=rules,
        hold=t.hold,
        status=t.status,
        sends_to=stamps.sends_to(t.portfolio_id),
        submit_after=t.submit_after,
        expires_at=t.expires_at,
        decided_by=t.decided_by,
        decided_at=t.decided_at,
        decision_reason=t.decision_reason,
        # From the owner's own audit trail, so a reader they share with gets none.
        decided_with=None if shared else decision.way,
        decided_source=None if shared else decision.source,
        submitted_at=t.submitted_at,
        status_reason=t.status_reason,
        created_at=t.created_at,
        estimated_costs=costs.estimate(
            side=t.side,  # type: ignore[arg-type]
            quantity=t.quantity,
            price=t.limit_price or reference,
            ticker=t.ticker,
        )
        if costs is not None
        else None,
        plan_cost=_plan_cost(reason),
        exchange_time_zone=exchange_zone(t.ticker),
        **stamps.get(t.portfolio_id, t.strategy_id).fields(),
    )


def _plan_cost(reason: Mapping[str, Any]) -> PlanTicketCost | None:
    found = reason.get("plan_cost")
    return PlanTicketCost.model_validate(found) if isinstance(found, dict) else None


class _Decision(NamedTuple):
    """How a person's decision was confirmed, and where it was made."""

    way: DecidedWith | None
    source: ActionSource | None


_NO_DECISION = _Decision(None, None)


def _confirmed(state: SqliteState, tickets: Sequence[Ticket]) -> dict[str, _Decision]:
    """How each decided ticket was confirmed and where, from the decision's
    ``audit_log`` row: it names the credential the decision came through. A
    browser session approves only with a fresh second factor (the policy
    refuses it otherwise), the shell only with the typed phrase. The
    credential also says where it was made ("Approved in Telegram",
    REQ-UX-XAREA-3). An automatic decision has no source."""
    decided = [
        t
        for t in tickets
        if t.decided_by and t.decided_at and not t.decided_by.startswith("service:")
    ]
    ids = [t.id for t in decided]
    books = sorted({t.portfolio_id for t in decided})
    marks = ",".join("?" * len(books))
    out: dict[str, _Decision] = {}
    for start in range(0, len(ids), _AUDIT_BATCH):
        batch = ids[start : start + _AUDIT_BATCH]
        for r in state.sql(
            "SELECT target_id, action, credential_kind FROM audit_log"
            " WHERE action IN ('ticket.approve', 'ticket.reject')"
            f" AND target_kind = 'order_ticket' AND portfolio_id IN ({marks})"
            f" AND target_id IN ({','.join('?' * len(batch))})",
            [*books, *batch],
        ):
            kind = r["credential_kind"] or ""
            way = _CONFIRMED_WITH.get(kind) if r["action"] == "ticket.approve" else None
            out[str(r["target_id"])] = _Decision(way, via_source(kind))
    return out


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except TicketNotFound as exc:
        raise NotFoundError(str(exc)) from None
    except TicketRefused as exc:
        raise ConflictError(str(exc)) from None


class TicketService:
    def __init__(self, context: AppContext, *, clock: Callable[[], datetime] | None = None) -> None:
        self._ctx = context
        self._clock = clock or (lambda: datetime.now(UTC))
        #: Closed while the app prepares to restart: no ticket is approved
        #: or sent then (REQ-OPS-CD-51). The services share one.
        self.order_gate = OrderGate()

    def _costs(self, tickets: Sequence[Ticket]) -> OrderCostEstimator:
        """The cost model the tickets' estimates come from (settings are re-read)."""
        return order_costs(self._ctx, {t.ticker for t in tickets}, self._clock().date())

    # ---- reads ---------------------------------------------------------------------

    def list(
        self,
        principal: Who,
        *,
        status: str | None = None,
        portfolio_id: str | None = None,
        tick_id: str | None = None,
        shared: bool = False,
    ) -> list[TicketView]:
        """Your tickets, newest first. ``shared`` adds the tickets of the
        portfolios other people share with you."""
        _allow(principal, Permission.READ)
        with self._ctx.state() as state:
            names = self._portfolios(state, principal)
            theirs = self._shared(state, principal) if shared else {}
            ids = [*names, *theirs] if portfolio_id is None else [portfolio_id]
            if (
                portfolio_id is not None
                and portfolio_id not in names
                and portfolio_id not in theirs
            ):
                raise NotFoundError(f"portfolio {portfolio_id!r} not found")
            tickets = list_tickets(state, portfolio_ids=ids, status=status, tick_id=tick_id)
            costs = self._costs(tickets)
            stamps = BookStamps(state, self._ctx.settings)
            sure = _confirmed(state, tickets)
            views = [
                _view(
                    t,
                    names,
                    costs,
                    stamps=stamps,
                    confirmed=sure,
                    shared=theirs.get(t.portfolio_id),
                )
                for t in tickets
            ]
        price_views(self._ctx, views)
        return views

    def get(self, principal: Who, ticket_id: str) -> TicketView:
        _allow(principal, Permission.READ)
        with self._ctx.state() as state, _errors():
            names = self._portfolios(state, principal)
            ticket = get_ticket(state, ticket_id)
            theirs = self._shared(state, principal).get(ticket.portfolio_id)
            if ticket.portfolio_id not in names and theirs is None:
                raise TicketNotFound(f"ticket {ticket_id!r} not found")
            stamps = BookStamps(state, self._ctx.settings)
            sure = _confirmed(state, [ticket])
            view = _view(
                ticket, names, self._costs([ticket]), stamps=stamps, confirmed=sure, shared=theirs
            )
        price_views(self._ctx, [view])
        return view

    def summary(self, principal: Principal) -> TicketSummary:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            owner = None if principal.scope.is_service else principal.user_id
            counts = awaiting_counts(state, owner_id=owner)
        return TicketSummary(awaiting_approval=sum(counts.values()), by_portfolio=counts)

    # ---- decisions -----------------------------------------------------------------

    def approve(
        self, principal: Who, body: TicketApproval, *, confirmation: str | None = None
    ) -> TicketList:
        """Approve tickets that wait for you, all or none (a fresh second
        factor). An approved ticket is sent in its submit window. The CLI
        (a bare scope) sends ``confirmation``, which must be
        :data:`APPROVE_PHRASE`."""
        _allow(principal, Permission.ORDER_APPROVE)
        # The app prepares to restart: the tickets keep waiting for you.
        self.order_gate.check_open(APPROVAL_HELD_MESSAGE)
        if isinstance(principal, Scope) and (confirmation or "").strip() != APPROVE_PHRASE:
            raise ValidationError(f"type {APPROVE_PHRASE!r} to approve tickets")
        # REQ-ACCT-REG-5, REQ-ACCT-REG-20: approving sends real orders. They
        # come from a follow that runs already, and tickets that only close
        # positions never wait on the account checks.
        from stonks.accounts.real_money import require_real_money

        self._count_splits(principal, body.ticket_ids)
        with self._ctx.state() as state, _errors():
            if not self._only_close(state, principal, body.ticket_ids):
                if isinstance(principal, Principal):
                    require_consent(principal)
                require_real_money(
                    state,
                    principal.user_id,
                    self._ctx.settings.accounts.signup.versions,
                    continuing=True,
                )
        return self._decide(principal, body.ticket_ids, approve=True, reason=body.reason)

    def _count_splits(self, principal: Who, ids: list[str]) -> None:
        """Work waiting tickets out again after a split, so the yes is to
        the shares that go out (REQ-LEAD-PLAN-12). A lake that cannot be
        read leaves them as they are: the submit counts again."""
        from stonks.production.ticket_splits import lake_split_reader, rescale_waiting_tickets

        with self._ctx.state() as state, _errors():
            mine = self._portfolios(state, principal)
            books = {get_ticket(state, i).portfolio_id for i in ids} & mine.keys()
            for portfolio_id in sorted(books):
                rescale_waiting_tickets(
                    state,
                    lake_split_reader(self._ctx.lake),
                    self._clock().date(),
                    portfolio_id=portfolio_id,
                )

    def _only_close(self, state: SqliteState, principal: Who, ids: list[str]) -> bool:
        from stonks.production.submit import _reduces

        mine = self._portfolios(state, principal)
        tickets = [get_ticket(state, i) for i in ids]
        return bool(tickets) and all(t.portfolio_id in mine and _reduces(t) for t in tickets)

    def reject(self, principal: Who, ticket_id: str, body: TicketRejection) -> TicketView:
        """Reject a ticket that waits for you, with a reason. Nothing is sent."""
        _allow(principal, Permission.PORTFOLIO_TRADE)
        [view] = self._decide(principal, [ticket_id], approve=False, reason=body.reason).items
        return view

    def _decide(
        self, principal: Who, ids: list[str], *, approve: bool, reason: str | None
    ) -> TicketList:
        with self._ctx.state() as state, _errors():
            names = self._portfolios(state, principal)
            with option_ticket_notices(state):
                tickets = decide_tickets(
                    state,
                    ids,
                    approve=approve,
                    actor=principal.actor,
                    reason=reason,
                    now=self._clock(),
                    portfolio_ids=list(names),
                )
            costs = self._costs(tickets)
            stamps = BookStamps(state, self._ctx.settings)
            sure = _confirmed(state, tickets)
            views = [_view(t, names, costs, stamps=stamps, confirmed=sure) for t in tickets]
        price_views(self._ctx, views)
        return TicketList(items=views)

    # ---- the submit job --------------------------------------------------------------

    def submit_due(self, principal: Principal, body: TicketSubmitRequest) -> TicketSubmitResult:
        """Send every approved ticket inside its window now (the
        ``live_submit`` job's work, for an operator). Audited first, so a
        send that fails half way still says who started it."""
        require(principal, Permission.OPERATIONS_RUN)
        from stonks.production.corporate_actions import actions_reader
        from stonks.production.live.gap import lake_quote_reader
        from stonks.production.not_trading import not_trading_reader
        from stonks.production.settings_builder import submit_broker_opener
        from stonks.production.submit import submit_tickets
        from stonks.production.ticket_splits import lake_split_reader, rescale_waiting_tickets

        with self.order_gate.send(), self._ctx.state() as state:
            settings = self._ctx.settings
            AuditLog(state).record(
                principal.actor,
                "ticket.submit_due",
                "order_ticket",
                details={"reason": body.reason},
            )
            rescale_waiting_tickets(state, lake_split_reader(self._ctx.lake), self._clock().date())
            result = submit_tickets(
                state,
                submit_broker_opener(settings, state),
                risk=settings.production.risk,
                live=settings.production.live,
                actions_for=actions_reader(self._ctx.lake),
                lake_quotes=lake_quote_reader(self._ctx.lake),
                not_trading=not_trading_reader(self._ctx.lake, settings.production.universe),
            )
        return TicketSubmitResult(
            sent=result.sent,
            failed=result.failed,
            expired=len(result.expired),
            settled=result.settled,
            portfolios=[
                PortfolioSubmitView(
                    portfolio_id=p.portfolio_id,
                    status=p.status,
                    sent=p.sent,
                    failed=p.failed,
                    held=p.held,
                    reason=p.reason,
                )
                for p in result.portfolios
            ],
        )

    # ---- helpers -------------------------------------------------------------------

    @staticmethod
    def _shared(state: SqliteState, principal: Who) -> dict[str, SharedPortfolio]:
        """The portfolios whose tickets the caller may only read."""
        return {p.id: p for p in shared_with(state, _scope(principal))}

    @staticmethod
    def _portfolios(state: SqliteState, principal: Who) -> dict[str, str]:
        """The caller's own portfolios, with names: the ones whose tickets
        they may decide."""
        scope = _scope(principal)
        if scope.is_service:
            rows = state.sql("SELECT id, name FROM portfolios")
        else:
            rows = state.sql("SELECT id, name FROM portfolios WHERE owner_id = ?", [scope.user_id])
        return {r["id"]: r["name"] for r in rows}
