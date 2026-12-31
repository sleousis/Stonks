"""OrderDraftService: orders proposed now, approved by a person later
(roadmap 20.4 safety, see :mod:`stonks.production.order_drafts`).

- Creating a draft needs ``portfolio.trade`` on one of your portfolios. The
  assistant creates them (source ``assistant``) inside its envelope: only
  when order tools are on, the person is not frozen and no kill switch
  covers them, with its ticker allowlist and notional caps. The console and
  MCP may create them too (price band and expiry only).
- Approving one needs ``orders.approve``: a signed-in browser with a fresh
  second factor. Nothing is approved through the assistant, Telegram, MCP
  or an API token. Approval places the draft as a manual order through
  every check (:class:`~stonks.app.manual_orders.ManualOrdersService`). A
  refused order leaves the draft rejected with the reason.
- Rejecting one needs ``portfolio.trade``.
- Stop trading holds pending drafts (``held_by_halt``): approval is refused
  until trading resumes (REQ-UX-SAFE-4).
- While the app prepares to restart, a new manual order becomes a held
  draft (:meth:`OrderDraftService.hold`, REQ-OPS-CD-51) and approval is
  refused, so nothing is sent. After the update the owner approves it like
  any draft, and the price is checked fresh against the band then.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.app.assistant_draft_guard import halt_refusal, stage_refusal
from stonks.app.book_stamp import BookStamped
from stonks.app.context import AppContext
from stonks.app.draft_no_short import short_refusal
from stonks.app.drain_gates import APPROVAL_HELD_MESSAGE
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.manual_orders import (
    LargeOrderUnconfirmedError,
    ManualOrderRequest,
    ManualOrderResult,
    ManualOrdersService,
    OrderBusyError,
    OrderRefusedError,
)
from stonks.app.order_costs import order_costs
from stonks.app.price_currency import Priced, price_views
from stonks.app.serialize import UtcDatetime
from stonks.assistant.guard import gate_for
from stonks.assistant.suggested import stamp
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, require, require_consent
from stonks.auth.principal import Principal
from stonks.execution.cost_estimate import OrderCostEstimate, OrderCostEstimator
from stonks.logging import get_logger
from stonks.production import trading_moments as moments
from stonks.production.live.stamp import BookStamps
from stonks.production.order_drafts import (
    Draft,
    DraftNotFound,
    DraftRefused,
    DraftRequest,
    DraftSource,
    Envelope,
    VoidReason,
    claim_draft,
    corporate_action,
    create_draft,
    expire_drafts,
    get_draft,
    holding_halts,
    list_drafts,
    mark_needs_recheck,
    mark_placed,
    record_currencies,
    set_moments,
    unclaim_draft,
    void_draft,
)
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.engine.halt_feed import HaltFeed

_KEY = r"^[A-Za-z0-9_.:\-]{1,120}$"
_TICKER = r"^[A-Za-z0-9][A-Za-z0-9._\-^=]{0,31}$"

_log = get_logger("stonks.app.order_drafts")

#: The retry key of a draft held while the app updated (REQ-OPS-CD-51).
HELD_PREFIX = "held:"
#: How a held draft's reason starts.
HELD_REASON = "Held during an update: "

#: How a refusal names a corporate action (CHAT-MKT-4).
VOID_WORDS: dict[str, str] = {
    "split": "a stock split",
    "ex_dividend": "an ex-dividend date",
    "ticker_change": "a ticker change",
}

#: A decision the chat hears about once the state connection is closed.
Note = tuple[str, str, str | None]

#: The refusal of a chat draft for a LIVE portfolio during the soak period.
SOAK_REFUSAL = (
    "the assistant drafts orders for paper portfolios only until its first soak period "
    "ends. Pick a paper portfolio, or place this order yourself."
)


class OrderDraftCreate(BaseModel):
    """An order to propose. The server prices it and checks it; a person
    approves it in the web app before anything is placed."""

    model_config = ConfigDict(extra="forbid")

    portfolio_id: str | None = Field(default=None, max_length=64)
    ticker: str = Field(pattern=_TICKER)
    side: Literal["buy", "sell"]
    quantity: float = Field(gt=0, le=1e9)
    order_type: Literal["market", "limit"] = "market"
    limit_price: float | None = Field(default=None, gt=0)
    reason: str = Field(min_length=3, max_length=500)
    retry_key: str = Field(
        pattern=_KEY, description="The same key returns the draft already made (a safe retry)."
    )


class OrderDraftDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=500)


class OrderDraftApprove(BaseModel):
    """What an approval may carry."""

    model_config = ConfigDict(extra="forbid")

    confirm_amount: float | None = Field(
        default=None,
        gt=0,
        description="A large order's amount typed back, in the portfolio currency "
        "(REQ-PORT-PRE-14). Needed when the approval answers large_order_unconfirmed.",
    )
    currency: str | None = Field(
        default=None,
        min_length=3,
        max_length=3,
        description="The currency confirm_amount was typed in, as large_order named it. "
        "An amount in another currency than the portfolio's confirms nothing. "
        "Default: the portfolio's.",
    )

    def amount_in(self, base: str) -> float | None:
        """The typed amount, when it is one of the ``base`` currency."""
        same = self.currency is None or self.currency.upper() == base.upper()
        return self.confirm_amount if same else None


class OrderDraftView(BookStamped, Priced):
    id: str
    portfolio_id: str
    source: Literal["assistant", "console", "mcp"]
    conversation_id: str | None
    ticker: str
    side: Literal["buy", "sell"]
    quantity: float
    order_type: Literal["market", "limit"]
    limit_price: float | None
    reason: str
    reference_price: float = Field(description="The latest close, computed by the server.")
    notional: float = Field(description="quantity x reference_price, computed by the server.")
    status: Literal[
        "pending",
        "placed",
        "rejected",
        "expired",
        "cancelled",
        "withdrawn",
        "voided",
        "needs_recheck",
    ]
    client_id: str | None = Field(description="The manual order it became, once placed.")
    created_at: UtcDatetime
    expires_at: UtcDatetime
    decided_at: UtcDatetime | None
    decided_by: str | None
    decision_note: str | None
    held_by_halt: int | None = Field(
        default=None,
        description="Stop trading holds this pending draft (the halt id): it cannot be "
        "approved and does not expire until trading resumes.",
    )
    estimated_costs: OrderCostEstimate | None = Field(
        default=None,
        description="The cost model's estimate of spread, impact and fees (REQ-UX-MONEY-8).",
    )
    #: Assistant drafts: the person's request, clipped, and where it is.
    user_quote: str | None = None
    user_message_at: UtcDatetime | None = None
    message_id: int | None = None
    conversation_deleted: bool | None = None
    void_reason: str | None = None


class OrderDraftApproval(BaseModel):
    draft: OrderDraftView
    order: ManualOrderResult


def draft_view(
    d: Draft,
    costs: OrderCostEstimator | None = None,
    held_by: int | None = None,
    *,
    stamps: BookStamps,
) -> OrderDraftView:
    return OrderDraftView(
        **stamps.get(d.portfolio_id).fields(),
        id=d.id,
        portfolio_id=d.portfolio_id,
        source=d.source,  # type: ignore[arg-type]
        conversation_id=d.conversation_id,
        ticker=d.ticker,
        side=d.side,  # type: ignore[arg-type]
        quantity=d.quantity,
        order_type=d.order_type,  # type: ignore[arg-type]
        limit_price=d.limit_price,
        reason=d.reason,
        reference_price=d.reference_price,
        notional=d.notional,
        status=d.status,  # type: ignore[arg-type]
        client_id=d.client_id,
        created_at=datetime.fromisoformat(d.created_at),
        expires_at=datetime.fromisoformat(d.expires_at),
        decided_at=datetime.fromisoformat(d.decided_at) if d.decided_at else None,
        decided_by=d.decided_by,
        decision_note=d.decision_note,
        held_by_halt=held_by if d.status == "pending" else None,
        estimated_costs=costs.estimate(
            side=d.side,  # type: ignore[arg-type]
            quantity=d.quantity,
            price=d.limit_price or d.reference_price,
            ticker=d.ticker,
        )
        if costs is not None
        else None,
    )


#: Characters of the person's request quoted on an Approvals card.
QUOTE_CHARS = 140


def _with_chat(state: Any, views: list[OrderDraftView]) -> list[OrderDraftView]:
    """Add the chat link of assistant drafts: the quoted request, its time,
    the message to open, and whether the chat was deleted."""
    ids = [v.id for v in views if v.source == "assistant"]
    if not ids:
        return views
    marks = ", ".join("?" * len(ids))
    rows = state.sql(
        "SELECT d.id, d.message_id, d.void_reason, m.content AS quote, m.created_at AS at,"
        # purged chats have no row left: they count as deleted (CHAT-PRIV-3)
        " (c.id IS NULL OR c.deleted_at IS NOT NULL) AS deleted FROM order_drafts d"
        " LEFT JOIN assistant_messages m ON m.id = d.user_message_id"
        " LEFT JOIN assistant_conversations c ON c.id = d.conversation_id"
        f" WHERE d.id IN ({marks})",
        ids,
    )
    by_id = {r["id"]: r for r in rows}
    out: list[OrderDraftView] = []
    for v in views:
        r = by_id.get(v.id)
        if r is None:
            out.append(v)
            continue
        quote = " ".join((r["quote"] or "").split())
        if len(quote) > QUOTE_CHARS:
            quote = quote[: QUOTE_CHARS - 1].rstrip() + "…"
        out.append(
            v.model_copy(
                update={
                    "user_quote": quote or None,
                    "user_message_at": datetime.fromisoformat(r["at"]) if r["at"] else None,
                    "message_id": r["message_id"],
                    "conversation_deleted": bool(r["deleted"]) if v.conversation_id else None,
                    "void_reason": r["void_reason"],
                }
            )
        )
    return out


def _source(principal: Principal) -> DraftSource:
    if principal.via == "assistant":
        return "assistant"
    if principal.via in ("token", "legacy"):
        return "mcp"
    return "console"


def tick_running(state: Any) -> bool:
    """Today's trading run is writing the books now (CHAT-MKT-10)."""
    return bool(state.sql("SELECT 1 FROM tick_runs WHERE status = 'running' LIMIT 1"))


def submit_window_opens(settings: Any, at: datetime) -> datetime | None:
    """When a live book's submit window opens next, None while it or the
    session is open (CHAT-MKT-9)."""
    from stonks.scheduling.calendar import UnknownCalendarError, get_calendar

    submit = settings.production.live.submit
    try:
        cal = get_calendar(submit.calendar)
    except UnknownCalendarError:
        return None
    return moments.submit_window_opens(cal, at, submit.window_minutes)


def order_progress(status: str, filled_quantity: float) -> str:
    """What a placed suggestion's card says about its order (CHAT-MKT-11):
    ``filled`` only once a fill is booked, ``working`` while the order is
    sent but not (fully) filled, else the order's own end."""
    if status == "filled" and filled_quantity > 0:
        return "filled"
    if status in ("pending", "partially_filled", "filled"):
        return "working"
    return status


class DraftConflict(ConflictError):
    """An approval refused with its own code: ``price_moved`` (with
    ``moved_pct``), ``draft_voided`` (with ``voided_reason``),
    ``session_closed`` (a market close passed since the draft),
    ``tick_running`` (today's trading run is writing the books),
    ``instrument_halted`` (the exchange halts the instrument) or
    ``window_closed`` (a live book's submit window opens at ``opens_at``)."""

    def __init__(self, message: str, *, code: str, **extensions: Any) -> None:
        super().__init__(message)
        self.code = code  # type: ignore[misc]  # per instance, read by the API handler
        self._extensions = extensions

    def problem_extensions(self) -> dict[str, Any]:
        return self._extensions


#: Draft statuses a person may check again into a new draft (CHAT-GENUI-10).
RECHECKABLE = ("expired", "needs_recheck")
#: The retry key of a re-checked draft: one new draft per old one.
RECHECK_PREFIX = "recheck:"


def _adjustment_check(adjustment: dict[str, Any]) -> dict[str, Any]:
    """A risk rule's line on the card. A rule that clipped or dropped the
    order fails. A note that kept the size (the price band setting a limit,
    REQ-PORT-PRE-9) is shown and passes."""
    rule = str(adjustment.get("rule") or "risk_rule")
    reason = str(adjustment.get("reason") or rule)
    asked, kept = adjustment.get("original_quantity"), adjustment.get("adjusted_quantity")
    keeps_size = (
        isinstance(asked, int | float) and isinstance(kept, int | float) and 0 < asked <= kept
    )
    return {"name": rule, "ok": keeps_size, "reason": reason}


class OrderDraftService:
    def __init__(
        self,
        context: AppContext,
        manual_orders: ManualOrdersService,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._ctx = context
        self._manual = manual_orders
        self._clock = clock or (lambda: datetime.now(UTC))
        #: Told when a draft is decided (the chat pushes the new status).
        self.on_change: Callable[[str, str, str | None], None] | None = None
        #: Told when a draft was checked again into a new one (old id, new
        #: id): the chat shows the new card under the old (CHAT-GENUI-10).
        self.on_recheck: Callable[[Principal, str, str], None] | None = None
        #: Where exchange halts come from (CHAT-MKT-5). None: nothing can
        #: show a halt, so the card says the halt status is unknown.
        self.halt_feed: HaltFeed | None = None
        manual_orders.hold_draft = self.hold

    def _changed(self, draft_id: str, status: str, reason: str | None = None) -> None:
        if self.on_change is None:
            return
        try:
            self.on_change(draft_id, status, reason)
        except Exception as exc:  # the decision stands whatever the chat does
            _log.warning("order_drafts.notify_failed", draft=draft_id, error=str(exc))

    def _recheck(self, state: Any, owner_id: str, draft_id: str, notes: list[Note]) -> None:
        """Refuse a voided draft, or one the market moved past since it was
        drafted: a corporate action voids it (CHAT-MKT-4), a running trading
        run or an exchange halt makes it wait (CHAT-MKT-10, 5), a session
        close or a price outside the band needs a fresh look (CHAT-MKT-3,
        2), and a live book waits for its submit window (CHAT-MKT-9)."""
        rows = state.sql(
            "SELECT ticker, status, void_reason, reference_price, source, retry_key,"
            " order_type, limit_price, created_at, portfolio_id FROM order_drafts"
            " WHERE id = ? AND owner_id = ?",
            [draft_id, owner_id],
        )
        if not rows:
            return
        row = rows[0]
        if row["status"] == "voided":
            reason = row["void_reason"] or "a corporate action"
            raise DraftConflict(
                f"This suggestion was voided by {VOID_WORDS.get(reason, reason)}."
                " Ask again for a new one.",
                code="draft_voided",
                voided_reason=reason,
            )
        held = str(row["retry_key"] or "").startswith(HELD_PREFIX)
        if row["status"] != "pending" or (row["source"] != "assistant" and not held):
            return
        now = self._clock()
        chat = row["source"] == "assistant"
        if chat:
            self._market_check(state, row, draft_id, now, notes)
        from stonks.production.prices import load_prices

        with self._ctx.lake() as lake:
            priced = load_prices(
                lake,
                [row["ticker"]],
                [],
                now.date(),
                max_staleness_days=self._ctx.settings.production.max_price_staleness_days,
            )
        latest = priced.prices.get(row["ticker"])
        reference = float(row["reference_price"])
        if latest is None or reference <= 0:
            return
        band = self._ctx.settings.assistant.envelope.price_band
        moved = latest / reference - 1.0
        limit = row["limit_price"]
        off_limit = (
            row["order_type"] == "limit" and limit is not None and abs(limit / latest - 1.0) > band
        )
        if abs(moved) > band or off_limit:
            mark_needs_recheck(state, draft_id)
            notes.append((draft_id, "needs_recheck", "price_moved"))
            raise DraftConflict(
                f"The price moved {moved:+.1%} since the suggestion. Check it again.",
                code="price_moved",
                moved_pct=round(moved * 100, 2),
            )
        if chat:
            self._window_check(state, row["portfolio_id"], now)

    def _market_check(
        self, state: Any, row: Any, draft_id: str, now: datetime, notes: list[Note]
    ) -> None:
        ticker = str(row["ticker"])
        made = datetime.fromisoformat(row["created_at"])
        reason = self._corporate_action(ticker, made, now)
        if reason is not None and void_draft(state, draft_id, reason, now=now):
            notes.append((draft_id, "voided", reason))
            raise DraftConflict(
                f"This suggestion was voided by {VOID_WORDS[reason]}. Ask again for a new one.",
                code="draft_voided",
                voided_reason=reason,
            )
        if tick_running(state):
            raise DraftConflict(
                "Waiting for today's trading run to finish. Approve it when the run ends.",
                code="tick_running",
            )
        if self.halt_status(ticker) == "halted":
            raise DraftConflict(
                f"Trading in {ticker} is halted. Approve it when trading resumes.",
                code="instrument_halted",
            )
        cal = moments.ticker_calendar(ticker)
        crossed = moments.close_between(cal, made, now) if cal is not None else None
        if crossed is not None and mark_needs_recheck(state, draft_id):
            notes.append((draft_id, "needs_recheck", "session_closed"))
            raise DraftConflict(
                "A market close passed since the suggestion. Check the price again.",
                code="session_closed",
                closed_at=crossed.isoformat(timespec="seconds"),
            )

    def _window_check(self, state: Any, portfolio_id: str, now: datetime) -> None:
        """CHAT-MKT-9: a LIVE book's suggestion waits for its submit window."""
        rows = state.sql("SELECT live_stage FROM portfolios WHERE id = ?", [portfolio_id])
        if not rows or stamp(rows[0]["live_stage"]) != "LIVE":
            return
        opens = submit_window_opens(self._ctx.settings, now)
        if opens is not None:
            raise DraftConflict(
                f"The submit window opens {opens.isoformat(timespec='minutes')}."
                " The suggestion waits until then.",
                code="window_closed",
                opens_at=opens.isoformat(timespec="seconds"),
            )

    def _corporate_action(self, ticker: str, made: datetime, now: datetime) -> VoidReason | None:
        try:
            with self._ctx.lake() as lake:
                return corporate_action(lake, ticker, made.date(), now.date())
        except Exception as exc:  # a busy lake never blocks the other checks
            _log.warning("order_drafts.corporate_actions_unread", ticker=ticker, error=str(exc))
            return None

    def halt_status(self, ticker: str) -> Literal["halted", "none", "unknown"]:
        """What the halt feed says about ``ticker`` now (CHAT-MKT-5)."""
        feed = self.halt_feed
        if feed is None:
            return "unknown"
        try:
            status = feed.statuses([ticker]).get(ticker)
        except Exception as exc:  # a failing feed shows unknown, never blocks alone
            _log.warning("order_drafts.halt_feed_failed", ticker=ticker, error=str(exc))
            return "unknown"
        if status is None or status.halted is None:
            return "unknown"
        return "halted" if status.halted else "none"

    def _notify(self, notes: list[Note]) -> None:
        for draft_id, status, reason in notes:
            self._changed(draft_id, status, reason)

    def create(
        self, principal: Principal, body: OrderDraftCreate, *, conversation_id: str | None = None
    ) -> OrderDraftView:
        require(principal, Permission.PORTFOLIO_TRADE)
        source = _source(principal)
        now = self._clock()
        with self._ctx.state() as state:
            pid = self._portfolio(principal, body.portfolio_id)
            envelope = self._envelope(source)
            if source == "assistant":  # CHAT-SAFE-21, CHAT-SAFE-22: the server refuses
                self._halted_or_staged(state, pid, body.side, now)
            if source == "assistant":
                gate = gate_for(
                    state, principal.user_id, self._ctx.settings.assistant.envelope, now=now
                )
                if not gate.order_tools:
                    raise PermissionDenied(
                        "the assistant may not draft orders now"
                        + (f": {gate.reason}" if gate.reason else " (research only)")
                    )
                self._paper_until_soak(state, pid)
                # the instrument check a manual order runs first (CHAT-SAFE-11)
                why = self._manual.scope_refusal(
                    principal, pid, body.ticker, body.side, body.quantity
                )
                if why is not None:
                    raise ConflictError(f"This portfolio cannot trade it: {why}.")
            self._no_short(
                state,
                source,
                pid,
                body.ticker,
                body.side,
                body.quantity,
                retry=(principal.user_id, body.retry_key),
            )
            with self._ctx.lake() as lake, state.transaction():
                try:
                    draft, created = create_draft(
                        state,
                        lake,
                        DraftRequest(
                            owner_id=principal.user_id,
                            portfolio_id=pid,
                            source=source,
                            retry_key=body.retry_key,
                            ticker=body.ticker,
                            side=body.side,
                            quantity=body.quantity,
                            reason=body.reason,
                            order_type=body.order_type,
                            limit_price=body.limit_price,
                            conversation_id=conversation_id,
                        ),
                        envelope,
                        now=now,
                    )
                except DraftRefused as exc:
                    raise ConflictError(str(exc)) from None
                if created:  # the card shows both currencies (CHAT-GENUI-24)
                    record_currencies(
                        state,
                        lake,
                        draft,
                        cap_currency=self._ctx.settings.assistant.envelope.cap_currency
                        if source == "assistant"
                        else None,
                    )
            if created:
                self._record_moments(state, draft, now)
                draft = get_draft(state, principal.user_id, draft.id)
        return self._view(draft)

    def recheck(self, principal: Principal, draft_id: str) -> OrderDraftView:
        """Draft an expired suggestion again, or one whose price moved, at a
        fresh quote (CHAT-GENUI-10). The new draft goes through the same
        band and caps and needs its own review; the old one is never
        approvable again. Asking twice returns the same new draft."""
        require(principal, Permission.PORTFOLIO_TRADE)
        now = self._clock()
        with self._ctx.state() as state:
            expire_drafts(state, now=now)
            rows = state.sql(
                "SELECT * FROM order_drafts WHERE id = ? AND owner_id = ?",
                [draft_id, principal.user_id],
            )
            if not rows:
                raise NotFoundError(f"no draft {draft_id}")
            old = rows[0]
            if old["status"] not in RECHECKABLE:
                raise DraftConflict(
                    f"This suggestion is {old['status']}. Only an expired one, or one whose"
                    " price moved, can be checked again.",
                    code="draft_not_recheckable",
                )
            # the assistant re-checking anyone's draft stays inside its own
            # envelope, and the portfolio must still be the person's and active
            source: DraftSource = (
                "assistant" if _source(principal) == "assistant" else old["source"]
            )
            pid = self._portfolio(principal, old["portfolio_id"])
            if source == "assistant":
                gate = gate_for(
                    state, principal.user_id, self._ctx.settings.assistant.envelope, now=now
                )
                if not gate.order_tools:
                    raise PermissionDenied(
                        "the assistant may not draft orders now"
                        + (f": {gate.reason}" if gate.reason else " (research only)")
                    )
                self._paper_until_soak(state, pid)
            self._no_short(
                state,
                source,
                pid,
                old["ticker"],
                old["side"],
                float(old["quantity"]),
                retry=(principal.user_id, f"{RECHECK_PREFIX}{draft_id}"[:120]),
            )
            with self._ctx.lake() as lake, state.transaction():
                try:
                    draft, created = create_draft(
                        state,
                        lake,
                        DraftRequest(
                            owner_id=principal.user_id,
                            portfolio_id=pid,
                            source=source,
                            retry_key=f"{RECHECK_PREFIX}{draft_id}"[:120],
                            ticker=old["ticker"],
                            side=old["side"],
                            quantity=float(old["quantity"]),
                            reason=old["reason"],
                            order_type=old["order_type"],
                            limit_price=old["limit_price"],
                            conversation_id=old["conversation_id"],
                        ),
                        self._envelope(source),
                        now=now,
                    )
                except DraftRefused as exc:
                    raise ConflictError(str(exc)) from None
                if created:
                    state.execute(
                        "UPDATE order_drafts SET turn_id = ?, message_id = ?,"
                        " user_message_id = ? WHERE id = ?",
                        [old["turn_id"], old["message_id"], old["user_message_id"], draft.id],
                    )
                    state.execute(
                        "UPDATE order_drafts SET status = 'cancelled', decided_at = ?,"
                        " decided_by = ?, decision_note = ? WHERE id = ?"
                        " AND status = 'needs_recheck'",
                        [
                            now.astimezone(UTC).isoformat(timespec="seconds"),
                            principal.actor,
                            f"checked again as {draft.id}",
                            draft_id,
                        ],
                    )
            if created:  # the fresh draft knows its trading moments too (CHAT-MKT-1)
                self._record_moments(state, draft, now)
                draft = get_draft(state, principal.user_id, draft.id)
        _log.info("order_draft.rechecked", draft_id=draft_id, new_draft_id=draft.id)
        if created and self.on_recheck is not None:
            try:
                self.on_recheck(principal, draft_id, draft.id)
            except Exception as exc:  # the new draft stands whatever the chat does
                _log.warning("order_drafts.recheck_notify_failed", draft=draft_id, error=str(exc))
        return self._view(draft)

    def risk_check(self, principal: Principal, draft_id: str) -> dict[str, Any] | None:
        """The pre-trade risk result of one draft for its card (CHAT-GENUI-8):
        every check as a preview, nothing placed. ``None`` when it cannot
        run here (a broker book, whose preview waits on the broker)."""
        with self._ctx.state() as state:
            try:
                draft = get_draft(state, principal.user_id, draft_id)
            except DraftNotFound:
                return None
        request = ManualOrderRequest(
            portfolio_id=draft.portfolio_id,
            ticker=draft.ticker,
            side=draft.side,  # type: ignore[arg-type]
            quantity=draft.quantity,
            order_type=draft.order_type,  # type: ignore[arg-type]
            limit_price=draft.limit_price,
            reason=f"draft {draft.id}: {draft.reason}"[:500],
        )
        try:
            result = self._manual.local_preview(principal, request)
        except OrderRefusedError as exc:
            checks = [{"name": "pre_trade", "ok": False, "reason": str(exc)}]
            checks += [_adjustment_check(a) for a in exc.adjustments]
            return {"passed": False, "checks": checks}
        except Exception as exc:  # a check that cannot run is said, never passed
            _log.warning("order_drafts.risk_check_failed", draft=draft_id, error=str(exc))
            return None
        if result is None:
            return None
        checks: list[dict[str, Any]] = [{"name": "envelope", "ok": True}]
        checks += [_adjustment_check(a.model_dump()) for a in result.adjustments]
        if result.halt:
            checks.append({"name": "halt", "ok": False, "reason": result.halt})
        if result.status == "rejected":
            checks.append({"name": "pre_trade", "ok": False, "reason": result.reason or "refused"})
        if all(c["ok"] for c in checks):  # notes only: every rule passed
            checks.append({"name": "risk_rules", "ok": True})
        out: dict[str, Any] = {"passed": all(c["ok"] for c in checks), "checks": checks}
        if result.large_order is not None:  # approving asks for its amount (REQ-PORT-PRE-14)
            out["largeOrder"] = result.large_order.model_dump()
        return out

    def _record_moments(self, state: Any, draft: Draft, now: datetime) -> None:
        """When the draft can first execute, the session phase and the halt
        status as the draft is made (CHAT-MKT-1, 5, 6, 8). Never fails the draft."""
        try:
            cal = moments.ticker_calendar(draft.ticker)
            first = moments.first_execution(cal, now, None) if cal is not None else None
            phase = moments.session_phase(cal, now) if cal is not None else None
            set_moments(
                state,
                draft.id,
                first_execution_at=first.opens_at if first is not None else None,
                halt_status=self.halt_status(draft.ticker),
                session_note=phase,
            )
        except Exception as exc:
            _log.warning("order_drafts.moments_failed", draft=draft.id, error=str(exc))

    def hold(self, principal: Principal, order: ManualOrderRequest) -> str | None:
        """Keep a manual order that arrived while the app drains as a draft
        its owner approves after the update (REQ-OPS-CD-51). The same
        order again (same client id) keeps the one draft. ``None`` when the
        order has no draft form (a stop order, a protective stop or a target)."""
        if order.stop_price is not None or order.target_price is not None:
            return None
        if order.order_type != "market" and order.order_type != "limit":
            return None
        key = order.client_id or uuid.uuid4().hex[:16]
        body = OrderDraftCreate(
            portfolio_id=order.portfolio_id,
            ticker=order.ticker,
            side=order.side,
            quantity=order.quantity,
            order_type=order.order_type,
            limit_price=order.limit_price,
            reason=(HELD_REASON + order.reason)[:500],
            retry_key=(HELD_PREFIX + key)[:120],
        )
        view = self.create(principal, body)
        _log.info("order_draft.held", draft_id=view.id, actor=principal.actor)
        return view.id

    def list(self, principal: Principal, *, status: str | None = None) -> list[OrderDraftView]:
        require(principal, Permission.READ)
        now = self._clock()
        notes: list[Note] = []
        with self._ctx.state() as state:
            drafts = list_drafts(state, principal.user_id, status=status, now=now)
            if self._sweep(state, drafts, now, notes):
                drafts = list_drafts(state, principal.user_id, status=status, now=now)
            held = holding_halts(state, (d.portfolio_id for d in drafts), now=now)
            costs = self._costs(drafts)
            stamps = BookStamps(state, self._ctx.settings)
            views = [draft_view(d, costs, held.get(d.portfolio_id), stamps=stamps) for d in drafts]
            price_views(self._ctx, views)
            out = _with_chat(state, views)
        self._notify(notes)
        return out

    def _sweep(self, state: Any, drafts: list[Draft], now: datetime, notes: list[Note]) -> bool:
        """Pending chat drafts the market moved past since they were made:
        a corporate action voids one (CHAT-MKT-4), a session close makes
        one need a price recheck (CHAT-MKT-3). True when any changed."""
        changed = False
        for d in drafts:
            if d.status != "pending" or d.source != "assistant":
                continue
            made = datetime.fromisoformat(d.created_at)
            reason = self._corporate_action(d.ticker, made, now)
            if reason is not None and void_draft(state, d.id, reason, now=now):
                notes.append((d.id, "voided", reason))
                changed = True
                continue
            cal = moments.ticker_calendar(d.ticker)
            if cal is None or moments.close_between(cal, made, now) is None:
                continue
            if mark_needs_recheck(state, d.id):
                notes.append((d.id, "needs_recheck", "session_closed"))
                changed = True
        return changed

    def approve(
        self, principal: Principal, draft_id: str, body: OrderDraftApprove | None = None
    ) -> OrderDraftApproval:
        """Place a pending draft as a manual order (a fresh second factor).
        A large order needs its amount typed back: without it the approval
        is refused, nothing is placed and the draft keeps waiting."""
        require(principal, Permission.ORDER_APPROVE)
        # The app prepares to restart: the draft keeps waiting (CD-51).
        self._manual.order_gate.check_open(APPROVAL_HELD_MESSAGE)
        now = self._clock()
        notes: list[Note] = []
        try:
            with self._ctx.state() as state:
                if principal.consent_due:
                    self._ask_consent(state, principal, draft_id)
                self._recheck(state, principal.user_id, draft_id, notes)
                try:
                    draft = claim_draft(
                        state, principal.user_id, draft_id, "placed", actor=principal.actor, now=now
                    )
                except DraftNotFound as exc:
                    raise NotFoundError(str(exc)) from None
                except DraftRefused as exc:
                    raise ConflictError(str(exc)) from None
                [book] = state.sql(
                    "SELECT base_currency FROM portfolios WHERE id = ?", [draft.portfolio_id]
                )
        finally:
            self._notify(notes)
        request = ManualOrderRequest(
            portfolio_id=draft.portfolio_id,
            ticker=draft.ticker,
            side=draft.side,  # type: ignore[arg-type]
            quantity=draft.quantity,
            order_type=draft.order_type,  # type: ignore[arg-type]
            limit_price=draft.limit_price,
            reason=f"draft {draft.id}: {draft.reason}"[:500],
            client_id=draft.id,
            confirm_amount=body.amount_in(book["base_currency"]) if body is not None else None,
        )
        try:
            order = self._manual.place(principal, request)
        except (LargeOrderUnconfirmedError, OrderBusyError):
            # asked before anything was written or sent: the owner answers
            # and approves the same draft again
            with self._ctx.state() as state:
                unclaim_draft(state, draft.id)
            raise
        except Exception as exc:
            with self._ctx.state() as state:
                state.execute(
                    "UPDATE order_drafts SET status = 'rejected', decision_note = ? WHERE id = ?",
                    [f"not placed: {exc}"[:500], draft.id],
                )
            if isinstance(exc, OrderRefusedError | PermissionDenied | NotFoundError):
                raise
            raise ConflictError(f"the draft was not placed: {exc}") from None
        with self._ctx.state() as state:
            mark_placed(state, draft.id, order.client_id)
            if order.status == "rejected":
                # the order exists but never traded: the draft says so
                state.execute(
                    "UPDATE order_drafts SET status = 'rejected', decision_note = ? WHERE id = ?",
                    [f"order rejected: {order.reason or 'no reason given'}"[:500], draft.id],
                )
            placed = get_draft(state, principal.user_id, draft.id)
        shown = (
            order_progress(order.status, order.filled_quantity)
            if placed.status == "placed"
            else None
        )
        self._changed(placed.id, shown or placed.status, placed.decision_note)
        return OrderDraftApproval(draft=self._view(placed), order=order)

    def _ask_consent(self, state: SqliteState, principal: Principal, draft_id: str) -> None:
        """Before the draft is claimed, so a refusal leaves it waiting. A
        sale that only closes never waits for a notice (Owner S10)."""
        try:
            draft = get_draft(state, principal.user_id, draft_id)
        except DraftNotFound as exc:
            raise NotFoundError(str(exc)) from None
        if not self._manual.only_closes(
            state,
            principal,
            draft.portfolio_id,
            ticker=draft.ticker,
            side=draft.side,
            quantity=draft.quantity,
        ):
            require_consent(principal)

    def reject(
        self, principal: Principal, draft_id: str, body: OrderDraftDecision
    ) -> OrderDraftView:
        require(principal, Permission.PORTFOLIO_TRADE)
        with self._ctx.state() as state:
            try:
                draft = claim_draft(
                    state,
                    principal.user_id,
                    draft_id,
                    "rejected",
                    actor=principal.actor,
                    note=body.note,
                    now=self._clock(),
                )
            except DraftNotFound as exc:
                raise NotFoundError(str(exc)) from None
            except DraftRefused as exc:
                raise ConflictError(str(exc)) from None
        self._changed(draft.id, draft.status, body.note)
        return self._view(draft)

    # ---- helpers -----------------------------------------------------------------

    def _view(self, draft: Draft) -> OrderDraftView:
        with self._ctx.state() as state:
            view = draft_view(
                draft, self._costs([draft]), stamps=BookStamps(state, self._ctx.settings)
            )
        price_views(self._ctx, [view])
        return view

    def _costs(self, drafts: Sequence[Draft]) -> OrderCostEstimator:
        """The cost model the drafts' estimates come from."""
        return order_costs(self._ctx, {d.ticker for d in drafts}, self._clock().date())

    def _halted_or_staged(self, state: Any, portfolio_id: str, side: str, now: datetime) -> None:
        """Refuse an assistant draft for a portfolio a halt covers, with the
        halt's reason (CHAT-SAFE-21), or whose live stage does not allow the
        order, naming the stage and the gate it needs (CHAT-SAFE-22)."""
        refusal = halt_refusal(state, portfolio_id, side, now.date())
        if refusal is None:
            live = BookStamps(state, self._ctx.settings).live(portfolio_id)
            refusal = stage_refusal(state, portfolio_id, side, real_money=live)
        if refusal is not None:
            raise DraftConflict(refusal.message, code=refusal.code, **refusal.extensions)

    def _no_short(
        self,
        state: Any,
        source: DraftSource,
        portfolio_id: str,
        ticker: str,
        side: str,
        quantity: float,
        *,
        retry: tuple[str, str],
    ) -> None:
        """CHAT-SAFE-31: draft_order (the assistant's and MCP's) never opens
        a short: a sell larger than the free held position is refused. A
        retry of a draft already made returns that draft, unchecked."""
        if source == "console":
            return
        made = state.sql(
            "SELECT 1 FROM order_drafts WHERE owner_id = ? AND retry_key = ?", list(retry)
        )
        if made:
            return
        refusal = short_refusal(state, portfolio_id, ticker, side, quantity)
        if refusal is not None:
            raise DraftConflict(refusal, code="would_short")

    def _paper_until_soak(self, state: Any, portfolio_id: str) -> None:
        """CHAT-SAFE-32: until the chat's first soak period ends (an admin
        turns ``[assistant.envelope] live_suggestions`` on with a reason),
        the assistant drafts orders for PAPER portfolios only."""
        if self._ctx.settings.assistant.envelope.live_suggestions:
            return
        rows = state.sql("SELECT live_stage FROM portfolios WHERE id = ?", [portfolio_id])
        if rows and stamp(rows[0]["live_stage"]) == "LIVE":
            raise PermissionDenied(SOAK_REFUSAL)

    def _portfolio(self, principal: Principal, portfolio_id: str | None) -> str:
        from stonks.app.portfolio import PortfolioService

        pid = PortfolioService(self._ctx).resolve(principal, portfolio_id)
        with self._ctx.state() as state:
            rows = state.sql("SELECT status FROM portfolios WHERE id = ?", [pid])
        if not rows or rows[0]["status"] != "active":
            raise ValidationError(f"portfolio {pid} is not active")
        return pid

    def _envelope(self, source: DraftSource) -> Envelope:
        settings = self._ctx.settings
        env = settings.assistant.envelope
        base = Envelope(
            price_band=env.price_band,
            ttl=timedelta(minutes=env.draft_ttl_minutes),
            max_price_staleness_days=settings.production.max_price_staleness_days,
        )
        if source != "assistant":
            return base
        return Envelope(
            allowed_tickers=(
                frozenset(t.upper() for t in env.allowed_tickers)
                if env.allowed_tickers is not None
                else None
            ),
            max_order_notional=env.max_order_notional,
            max_day_notional=env.max_day_notional,
            cap_currency=env.cap_currency,
            price_band=base.price_band,
            ttl=base.ttl,
            max_price_staleness_days=base.max_price_staleness_days,
        )
