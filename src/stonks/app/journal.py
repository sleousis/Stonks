"""JournalService: the round-trip journal for the CLI, the API and MCP
(roadmap 23.3). The trade math lives in :mod:`stonks.journal`; this module
scopes it to the caller and converts money to the portfolio's base currency.

Reads take a portfolio the caller already resolved (``PortfolioService.resolve``
in the API, which makes another user's portfolio a 404). A trade id is the
id of the fill that opened it, or ``ACTIVITY_ID_BASE`` plus the id of the
synced or imported activity that opened it (REQ-BOOKS-JRN-23), or from
``HOLDING_ID_BASE`` on for shares only a holdings export explains. A trade of
another portfolio reads as missing. A review whose trade is gone (an import
undo) is orphaned: kept, listed by :meth:`JournalService.orphaned_reviews`
and never shown on another trade (REQ-BOOKS-JRN-24). Playbooks belong to
one person, and a trade can only use a playbook of the portfolio's owner.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

import pandas as pd
import pandas.util as pd_util
from pydantic import BaseModel, ConfigDict, Field, model_validator

from stonks.accounts import DEFAULT_OWNER_ID, Role, Scope
from stonks.accounts.audit import AuditLog, text_length
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.option_marks import option_marks
from stonks.app.pagination import Page
from stonks.app.serialize import UtcDatetime, UtcText
from stonks.app.strategy_names import strategy_title
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.connections.outside_trades import HOLDING_ID_BASE
from stonks.core.give_way import give_way
from stonks.core.options import is_option_id
from stonks.fx import day_range, stale_rate_day
from stonks.fx.units import money_units
from stonks.journal.analytics import (
    MISTAKE_DAYS,
    CalendarBucket,
    GroupStats,
    costly_mistakes,
    group_stats,
    pnl_calendar,
)
from stonks.journal.ledger_cache import LEDGERS, TRADES
from stonks.journal.store import (
    MAX_IMAGE_BYTES,
    MAX_IMAGES,
    Annotation,
    DayNote,
    JournalStoreError,
    NoteSubject,
    Playbook,
    ReviewImage,
    SubjectNote,
    TradeSnapshot,
    add_review_image,
    add_subject_note,
    create_playbook,
    delete_review_image,
    delete_subject_note,
    get_playbook,
    list_playbooks,
    list_review_images,
    list_subject_notes,
    load_annotations,
    load_day_notes,
    normalize_ticker,
    review_history,
    review_image_data,
    save_annotation,
    save_day_note,
    update_playbook,
    used_labels,
)
from stonks.journal.trips import (
    ExcursionsMissing,
    JournalTrade,
    Ledger,
    Source,
    build_trades,
    openings_in_trade_currency,
)

if TYPE_CHECKING:
    from stonks.fx import FxRates
    from stonks.store.state import SqliteState

Who = Scope | Principal
TradeStatus = Literal["all", "open", "closed"]
PlanFilter = Literal["followed", "broke", "not_said"]
#: A closed leg that made money (win) or did not (loss); open legs match neither.
OutcomeFilter = Literal["win", "loss"]
SideFilter = Literal["long", "short"]
#: Columns the trades list sorts on, across every page.
TradeSort = Literal["pnl", "held", "entered", "r"]
SortDirection = Literal["asc", "desc"]
Origin = Literal["strategy", "manual"]
BreakdownBy = Literal[
    "all",
    "sleeve",
    "origin",
    "ticker",
    "side",
    "exit_trigger",
    "tag",
    "mistake",
    "playbook",
    "plan",
]
BREAKDOWN_BYS: tuple[str, ...] = BreakdownBy.__args__  # type: ignore[attr-defined]


def _scope(who: Who) -> Scope:
    return who.scope if isinstance(who, Principal) else who


def _check_write(who: Who) -> None:
    """``portfolio.manage`` for a signed-in person; the shell acting as a
    person (``--user``) gets that person's rights."""
    if isinstance(who, Principal):
        require(who, Permission.PORTFOLIO_MANAGE)
    elif not (who.is_service or Role(who.role).can_trade):
        raise PermissionDenied("writing the journal needs a role that can trade")


def _owner(scope: Scope) -> str:
    """Whose playbooks: the person, or the install owner for the operator."""
    return DEFAULT_OWNER_ID if scope.is_service else scope.user_id


# ---- requests and views ----------------------------------------------------------


class AnnotationRequest(BaseModel):
    """A trade's review. Replaces what was there."""

    model_config = ConfigDict(extra="forbid")

    tags: list[str] = Field(default_factory=list, max_length=20)
    mistakes: list[str] = Field(default_factory=list, max_length=20)
    playbook_id: str | None = Field(default=None, max_length=64)
    #: Did you follow your plan? ``null`` when you have not said.
    followed_plan: bool | None = None
    review: str | None = Field(default=None, max_length=4000)


class DayNoteRequest(BaseModel):
    """A trading day's note: the plan before, the review after. Replaces
    what was there; both empty removes the note."""

    model_config = ConfigDict(extra="forbid")

    plan: str | None = Field(default=None, max_length=4000)
    review: str | None = Field(default=None, max_length=4000)


class DayNoteView(BaseModel):
    day: date
    plan: str | None
    review: str | None
    updated_by: str
    updated_at: UtcText

    @classmethod
    def of(cls, n: DayNote) -> DayNoteView:
        return cls(
            day=date.fromisoformat(n.day),
            plan=n.plan,
            review=n.review,
            updated_by=n.updated_by,
            updated_at=n.updated_at,
        )


#: Base64 of a 5 MB image, with room for padding.
_MAX_B64 = (MAX_IMAGE_BYTES + 2) // 3 * 4 + 8


class ImageUpload(BaseModel):
    """A chart screenshot for a trade review: a PNG or JPEG image of
    at most 5 MB, base64 encoded."""

    model_config = ConfigDict(extra="forbid")

    data: str = Field(min_length=4, max_length=_MAX_B64 + 1024)


class ReviewImageView(BaseModel):
    id: str
    trade_id: int
    content_type: str
    size_bytes: int
    created_at: UtcText

    @classmethod
    def of(cls, i: ReviewImage) -> ReviewImageView:
        return cls(
            id=i.id,
            trade_id=i.trade_id,
            content_type=i.content_type,
            size_bytes=i.size_bytes,
            created_at=i.created_at,
        )


class PlaybookCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=2000)


class PlaybookUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=2000)
    archived: bool | None = None


class PlaybookView(BaseModel):
    id: str
    name: str
    description: str | None
    archived: bool
    created_at: UtcText
    updated_at: UtcText

    @classmethod
    def of(cls, p: Playbook) -> PlaybookView:
        return cls(
            id=p.id,
            name=p.name,
            description=p.description,
            archived=p.archived,
            created_at=p.created_at,
            updated_at=p.updated_at,
        )


class SubjectNoteSourceView(BaseModel):
    """Stonks data a figure in the saved answer was checked against."""

    tool: str
    key: str
    as_of: str | None = Field(description="ISO UTC time of that data, when known")


class SubjectNoteView(BaseModel):
    """A note on a ticker or a playbook, such as an assistant answer saved
    with Save to journal (CHAT-MSG-10)."""

    id: str
    subject_kind: NoteSubject
    subject: str = Field(description="the ticker, or the playbook id")
    subject_name: str = Field(description="the ticker, or the playbook's name")
    body: str = Field(description="markdown, as the assistant wrote it")
    sources: list[SubjectNoteSourceView]
    as_of: str | None = Field(description="ISO UTC time of the newest data the note rests on")
    conversation_id: str | None = None
    message_id: int | None = None
    created_at: UtcText

    @classmethod
    def of(cls, n: SubjectNote, subject_name: str) -> SubjectNoteView:
        return cls(
            id=n.id,
            subject_kind=n.subject_kind,
            subject=n.subject,
            subject_name=subject_name,
            body=n.body,
            sources=[
                SubjectNoteSourceView(
                    tool=str(s.get("tool") or ""),
                    key=str(s.get("key") or ""),
                    as_of=None if s.get("as_of") is None else str(s.get("as_of")),
                )
                for s in n.sources
            ],
            as_of=n.as_of,
            conversation_id=n.conversation_id,
            message_id=n.message_id,
            created_at=n.created_at,
        )


class _SleeveNamed(BaseModel):
    """A view with a ``sleeve`` (a strategy id, ``manual`` or
    ``unattributed``): adds ``sleeve_name``, the strategy's plain title."""

    sleeve_name: str | None = Field(
        default=None, description="The sleeve strategy's plain title (a starter's), or null."
    )

    @model_validator(mode="after")
    def _derive_sleeve_name(self) -> _SleeveNamed:
        self.sleeve_name = strategy_title(getattr(self, "sleeve", None))
        return self


class JournalTradeView(_SleeveNamed):
    """One leg of a trade. Money is in the instrument's currency, and
    ``pnl_base`` in the portfolio's base currency (null with no FX rate)."""

    leg_id: str
    #: The id of the fill that opened the trade, or 1e12 plus the id of the
    #: synced or imported activity that opened it. All its legs share it.
    trade_id: int
    ticker: str
    side: Literal["long", "short"]
    #: The strategy that opened the trade, or ``manual``.
    sleeve: str
    origin: Origin
    source: Source = Field(
        default="stonks",
        description="Where the opening trade came from: stonks (an order placed here), broker "
        "(a broker sync) or import (a CSV statement) (REQ-BOOKS-JRN-14).",
    )
    entry_client_id: str
    exit_client_id: str | None
    entry_at: UtcDatetime
    exit_at: UtcDatetime | None
    quantity: float
    entry_price: float
    #: The exit fill's price, or the latest close while open.
    exit_price: float
    is_open: bool
    mark_date: date | None = Field(
        default=None,
        description="An open leg: the day of the close its P&L is marked at. Null when closed, "
        "or when no close is stored and the leg is marked at its last fill (REQ-BOOKS-JRN-26).",
    )
    multiplier: float = Field(
        default=1.0,
        description="Units per contract: 1 for a stock, 100 for a standard option. Prices are "
        "per unit, pnl counts it.",
    )
    premium_to_shares: float | None = Field(
        default=None,
        description="An option that was assigned or exercised: the premium that moved into the "
        "price of the shares (positive received, negative paid). Its own pnl is then 0 and it "
        "counts as neither a win nor a loss (REQ-ADV-OPTLIVE-19).",
    )
    holding_days: float
    pnl: float
    return_pct: float
    fees: float
    dividends: float
    currency: str
    pnl_base: float | None
    fx_date: date | None = Field(
        default=None,
        description="The day of the exchange rate behind pnl_base; null in the base currency or "
        "with no rate (REQ-BOOKS-X-12).",
    )
    #: Worst and best move from the entry while held, as fractions (<= 0, >= 0).
    mae_pct: float | None
    mfe_pct: float | None
    #: Where the exit sits in the range the trade saw: 0 worst, 1 best.
    exit_efficiency: float | None
    excursions_missing: ExcursionsMissing | None = Field(
        default=None,
        description="Why worst move, best move and exit efficiency are empty: no_bars (no daily "
        "bar falls inside the trade, the ticker may have others), partial_bars (a hole in them "
        "while held) or other_currency (the trade's price is in another currency than the bars) "
        "(REQ-BOOKS-JRN-25).",
    )
    #: stop, signal, exit_no_pick, risk_rule, halt, manual, or how an option
    #: ended: assignment, exercise or expiry.
    exit_trigger: str | None
    stop_price: float | None
    #: order_plan or protective_stop.
    stop_source: str | None
    target_price: float | None
    #: Money at risk at the initial stop.
    risk_amount: float | None
    r_multiple: float | None
    mae_r: float | None
    tags: list[str]
    mistakes: list[str]
    playbook_id: str | None
    playbook_name: str | None
    followed_plan: bool | None
    review: str | None
    series: Literal["paper", "live"] = Field(
        default="paper",
        description="The return series the trade's entry day belongs to: paper, or live once "
        "the portfolio moved to real money (REQ-BOOKS-INT-1).",
    )


class JournalTradeDetailView(_SleeveNamed):
    """A whole trade: every leg and its review."""

    trade_id: int
    portfolio_id: str
    ticker: str
    side: Literal["long", "short"]
    sleeve: str
    origin: Origin
    source: Source = "stonks"
    legs: list[JournalTradeView]
    currency: str | None = Field(default=None, description="The currency of pnl: the instrument's.")
    pnl: float
    pnl_base: float | None = Field(
        description="pnl in the portfolio's base currency, null with no FX rate."
    )
    tags: list[str]
    mistakes: list[str]
    playbook_id: str | None
    playbook_name: str | None
    followed_plan: bool | None
    review: str | None
    updated_by: str | None
    updated_at: UtcText | None
    images: list[ReviewImageView] = Field(
        default_factory=list, description="Screenshots kept with the review, oldest first."
    )


class AnnotationView(BaseModel):
    trade_id: int
    tags: list[str]
    mistakes: list[str]
    playbook_id: str | None
    followed_plan: bool | None
    review: str | None
    updated_by: str
    updated_at: UtcText


class ReviewVersionView(BaseModel):
    """One saved version of a trade's review, as it was saved
    (REQ-BOOKS-JRN-22)."""

    version: int = Field(description="1 for the first save, then one more per save.")
    tags: list[str]
    mistakes: list[str]
    playbook_id: str | None
    playbook_name: str | None
    followed_plan: bool | None
    review: str | None
    saved_by: str = Field(description='Who saved it: "user:<id>" or "service:<name>".')
    saved_at: UtcText


class OrphanedReviewView(BaseModel):
    """A review whose trade is gone: its opening fill or imported activity
    was removed (an import undo), or a new trade changed the pairing. Kept
    as it was, never shown on another trade (REQ-BOOKS-JRN-24)."""

    trade_id: int
    ticker: str | None = Field(description="The trade's ticker when last reviewed.")
    entry_at: UtcDatetime | None = Field(description="When the trade was entered.")
    exit_at: UtcDatetime | None = Field(description="The last exit when reviewed, null while open.")
    tags: list[str]
    mistakes: list[str]
    playbook_id: str | None
    playbook_name: str | None
    followed_plan: bool | None
    review: str | None
    updated_by: str
    updated_at: UtcText


class GroupStatsView(BaseModel):
    """Results of one group of closed legs, money in the base currency."""

    key: str
    trades: int
    wins: int
    losses: int
    open: int
    win_rate: float | None
    pnl: float = Field(description="In the `base_currency` of the answer.")
    avg_pnl: float | None = Field(description="In the `base_currency` of the answer.")
    avg_win: float | None
    avg_loss: float | None
    profit_factor: float | None
    expectancy: float | None = Field(
        default=None,
        description="Mean P&L per closed trade in the base currency (REQ-BOOKS-JRN-18).",
    )
    largest_win: float | None = Field(default=None, description="The best closed trade.")
    largest_loss: float | None = Field(default=None, description="The worst closed trade.")
    avg_r: float | None
    r_trades: int
    avg_holding_days: float | None
    avg_exit_efficiency: float | None

    @classmethod
    def of(cls, g: GroupStats) -> GroupStatsView:
        return cls(**g.__dict__)


class BreakdownView(BaseModel):
    portfolio_id: str
    by: BreakdownBy
    base_currency: str
    since: date | None
    until: date | None
    groups: list[GroupStatsView]
    #: Legs left out because their currency has no FX rate.
    unconverted: int
    fx_missing: list[str]
    fx_first_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts in the base currency; "
        "null when no rate was needed (REQ-BOOKS-X-12).",
    )
    fx_last_day: date | None = Field(default=None, description="The newest one.")
    fx_stale_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts that is more than 5 business "
        "days older than the day it converts; null when every rate is fresh (REQ-BOOKS-ST-3).",
    )


class CalendarBucketView(BaseModel):
    key: str
    start: date
    end: date
    pnl: float = Field(description="In the `base_currency` of the answer.")
    trades: int
    wins: int

    @classmethod
    def of(cls, b: CalendarBucket) -> CalendarBucketView:
        return cls(**b.__dict__)


class PnlCalendarView(BaseModel):
    """Realised P&L of closed legs by exit day, ISO week and month."""

    portfolio_id: str
    base_currency: str
    since: date | None
    until: date | None
    days: list[CalendarBucketView]
    weeks: list[CalendarBucketView]
    months: list[CalendarBucketView]
    total: float
    trades: int
    best_day: str | None
    worst_day: str | None
    unconverted: int
    fx_missing: list[str]
    day_notes: list[DayNoteView] = Field(
        default_factory=list, description="Your notes on the days in range, oldest first."
    )
    fx_first_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts in the base currency; "
        "null when no rate was needed (REQ-BOOKS-X-12).",
    )
    fx_last_day: date | None = Field(default=None, description="The newest one.")
    fx_stale_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts that is more than 5 business "
        "days older than the day it converts; null when every rate is fresh (REQ-BOOKS-ST-3).",
    )


class MistakeFlagView(BaseModel):
    mistake: str
    losing_trades: int
    trades: int = Field(description="Every trade with the tag that closed in the window.")
    lost: float = Field(description="What the losing trades lost together (below 0).")
    statement: str = Field(description="The fact in one sentence. Never a suggestion to trade.")


class MistakeFlagsView(BaseModel):
    portfolio_id: str
    base_currency: str
    since: date
    until: date
    flags: list[MistakeFlagView] = Field(description="The costliest mistake first.")
    unconverted: int = Field(
        description="Tagged trades left out because no exchange rate converts them."
    )


class JournalLabelsView(BaseModel):
    """Tags and mistakes already used in the portfolio, for suggestions."""

    tags: list[str]
    mistakes: list[str]


@dataclass(frozen=True)
class TradeFilter:
    status: TradeStatus = "all"
    sleeve: str | None = None
    origin: Origin | None = None
    ticker: str | None = None
    #: Closed legs by exit day, open legs by entry day.
    since: date | None = None
    until: date | None = None
    tag: str | None = None
    mistake: str | None = None
    playbook_id: str | None = None
    plan: PlanFilter | None = None
    #: paper or live: trades whose entry day falls in that series.
    series: Literal["paper", "live"] | None = None
    side: SideFilter | None = None
    outcome: OutcomeFilter | None = None


# ---- the book as the service sees it ---------------------------------------------


@dataclass(frozen=True)
class _Book:
    portfolio_id: str
    owner_id: str
    base_currency: str
    trades: list[JournalTrade]
    #: leg id -> (currency, P&L in the base currency or None).
    money: dict[str, tuple[str, float | None]]
    annotations: dict[int, Annotation]
    playbooks: dict[str, str]
    fx_missing: list[str]
    #: leg id -> the day of the rate behind its base P&L.
    fx_days: dict[str, date | None] = field(default_factory=dict)
    #: Trade id -> paper or live, by the entry day.
    series: dict[int, Literal["paper", "live"]] = field(default_factory=dict)


def _stale_rate_day(book: _Book, trades: Iterable[JournalTrade]) -> date | None:
    """The oldest rate behind ``trades`` that is past its limit."""
    return stale_rate_day((book.fx_days.get(t.leg_id), _day_of(t)) for t in trades)


def _plan_key(annotation: Annotation | None) -> str:
    if annotation is None or annotation.followed_plan is None:
        return "not_said"
    return "followed" if annotation.followed_plan else "broke"


def _day_of(trade: JournalTrade) -> date:
    return (trade.exit_at or trade.entry_at).date()


def _audit(
    state: SqliteState,
    scope: Scope,
    action: str,
    target: tuple[str, str],
    *,
    portfolio_id: str | None = None,
    old: dict[str, Any] | None,
    new: dict[str, Any] | None,
) -> None:
    """One ``audit_log`` row for a journal write (REQ-BOOKS-X-8), in the
    caller's transaction. Free text goes in as its length only: the audit
    log is never erased, and a person's own words are when they delete
    their account (the review's text itself is in its history)."""
    AuditLog(state).record(
        scope.actor, action, *target, portfolio_id=portfolio_id, details={"old": old, "new": new}
    )


def _review_values(a: Annotation | None) -> dict[str, Any] | None:
    if a is None:
        return None
    return {
        "tags": sorted(a.tags),
        "mistakes": sorted(a.mistakes),
        "playbook_id": a.playbook_id,
        "followed_plan": a.followed_plan,
        "review_chars": text_length(a.review),
    }


def _playbook_values(p: Playbook) -> dict[str, Any]:
    return {
        "name": p.name,
        "description_chars": text_length(p.description),
        "archived": p.archived,
    }


def _day_values(n: DayNote | None) -> dict[str, Any] | None:
    if n is None:
        return None
    return {"plan_chars": text_length(n.plan), "review_chars": text_length(n.review)}


class JournalService:
    def __init__(self, context: AppContext, *, now: datetime | None = None) -> None:
        self._context = context
        self._now = now

    # ---- reads -------------------------------------------------------------------

    def trades(
        self,
        portfolio_id: str,
        filters: TradeFilter | None = None,
        *,
        limit: int = 50,
        offset: int = 0,
        sort: TradeSort | None = None,
        direction: SortDirection = "desc",
    ) -> Page[JournalTradeView]:
        """One portfolio's legs, open first then newest exit first; or by
        ``sort`` (missing values last either way)."""
        book = self._book(portfolio_id)
        chosen = self._filter(book, filters or TradeFilter())
        if sort is not None:
            chosen = _sorted_by(chosen, sort, direction)
        else:
            chosen = sorted((t for t in chosen if t.is_open), key=_sort_ts, reverse=True) + sorted(
                (t for t in chosen if not t.is_open), key=_sort_ts, reverse=True
            )
        window = chosen[offset : offset + limit]
        return Page[JournalTradeView](
            items=[self._view(book, t) for t in window],
            total=len(chosen),
            limit=limit,
            offset=offset,
        )

    def trade(self, portfolio_id: str, trade_id: int) -> JournalTradeDetailView:
        """One trade with every leg and its review."""
        book = self._book(portfolio_id, bars_of=trade_id)
        legs = [t for t in book.trades if t.trade_id == trade_id]
        if not legs:
            raise NotFoundError(f"trade {trade_id} not found")
        views = [self._view(book, t) for t in legs]
        ann = book.annotations.get(trade_id)
        bases = [v.pnl_base for v in views]
        first = legs[0]
        with self._context.state() as state:
            images = list_review_images(state, portfolio_id, trade_id)
        return JournalTradeDetailView(
            trade_id=trade_id,
            portfolio_id=portfolio_id,
            ticker=first.ticker,
            side=first.side,
            sleeve=first.sleeve,
            origin=first.origin,
            source=first.source,
            legs=views,
            currency=views[0].currency,
            pnl=sum(t.pnl for t in legs),
            pnl_base=None if any(b is None for b in bases) else sum(b or 0.0 for b in bases),
            tags=list(ann.tags) if ann else [],
            mistakes=list(ann.mistakes) if ann else [],
            playbook_id=ann.playbook_id if ann else None,
            playbook_name=book.playbooks.get(ann.playbook_id or "") if ann else None,
            followed_plan=ann.followed_plan if ann else None,
            review=ann.review if ann else None,
            updated_by=ann.updated_by if ann else None,
            updated_at=ann.updated_at if ann else None,
            images=[ReviewImageView.of(i) for i in images],
        )

    def calendar(
        self,
        portfolio_id: str,
        *,
        since: date | None = None,
        until: date | None = None,
        sleeve: str | None = None,
        origin: Origin | None = None,
        filters: TradeFilter | None = None,
    ) -> PnlCalendarView:
        """Realised P&L by exit day, ISO week and month, in the base currency.
        ``filters`` narrows the legs like the trades list (REQ-BOOKS-JRN-21);
        the calendar always counts closed legs only."""
        f = replace(
            filters or TradeFilter(),
            status="closed",
            **_given(since=since, until=until, sleeve=sleeve, origin=origin),
        )
        since, until = f.since, f.until
        book = self._book(portfolio_id, bars_of=None)
        chosen = self._filter(book, f)
        cal = pnl_calendar(chosen, lambda t: book.money[t.leg_id][1])
        notes = self.day_notes(portfolio_id, since=since, until=until)
        first_rate, last_rate = day_range(book.fx_days.get(t.leg_id) for t in chosen)
        return PnlCalendarView(
            portfolio_id=portfolio_id,
            base_currency=book.base_currency,
            since=since,
            until=until,
            days=[CalendarBucketView.of(b) for b in cal.days],
            weeks=[CalendarBucketView.of(b) for b in cal.weeks],
            months=[CalendarBucketView.of(b) for b in cal.months],
            total=cal.total,
            trades=cal.trades,
            best_day=cal.best_day,
            worst_day=cal.worst_day,
            unconverted=cal.unconverted,
            fx_missing=book.fx_missing,
            day_notes=notes,
            fx_first_day=first_rate,
            fx_last_day=last_rate,
            fx_stale_day=_stale_rate_day(book, chosen),
        )

    def day_notes(
        self, portfolio_id: str, *, since: date | None = None, until: date | None = None
    ) -> list[DayNoteView]:
        """Your daily notes, oldest first."""
        with self._context.state() as state:
            found = load_day_notes(
                state,
                portfolio_id,
                since.isoformat() if since else None,
                until.isoformat() if until else None,
            )
        return [DayNoteView.of(n) for n in found]

    def save_day_note(
        self, who: Who, portfolio_id: str, day: date, request: DayNoteRequest
    ) -> DayNoteView | None:
        """Replace the day's plan and review; both empty remove the note."""
        scope = _scope(who)
        _check_write(who)
        with self._context.state() as state:
            try:
                with state.transaction():
                    key = day.isoformat()
                    before = next(iter(load_day_notes(state, portfolio_id, key, key)), None)
                    saved = save_day_note(
                        state,
                        portfolio_id,
                        key,
                        plan=request.plan,
                        review=request.review,
                        actor=scope.actor,
                    )
                    _audit(
                        state,
                        scope,
                        "journal.day_note",
                        ("journal_day", key),
                        portfolio_id=portfolio_id,
                        old=_day_values(before),
                        new=_day_values(saved),
                    )
            except JournalStoreError as exc:
                raise ValidationError(str(exc)) from None
        return DayNoteView.of(saved) if saved else None

    def images(self, portfolio_id: str, trade_id: int) -> list[ReviewImageView]:
        with self._context.state() as state:
            return [
                ReviewImageView.of(i) for i in list_review_images(state, portfolio_id, trade_id)
            ]

    def add_image(
        self, who: Who, portfolio_id: str, trade_id: int, upload: ImageUpload
    ) -> ReviewImageView:
        """Keep a screenshot with the trade's review (at most 3, 5 MB each)."""
        import base64
        import binascii

        scope = _scope(who)
        _check_write(who)
        try:
            data = base64.b64decode(upload.data, validate=True)
        except (binascii.Error, ValueError):
            raise ValidationError("the image is not valid base64") from None
        with self._context.state() as state:
            ledger = self._ledger(state, portfolio_id)
            entries = {t.trade_id for t in build_trades(ledger, bars=None, now=self._clock())}
            if trade_id not in entries:
                raise NotFoundError(f"trade {trade_id} not found")
            _refuse_export_opening(trade_id)
            if len(list_review_images(state, portfolio_id, trade_id)) >= MAX_IMAGES:
                raise ConflictError(f"a trade review holds at most {MAX_IMAGES} images")
            try:
                with state.transaction():
                    saved = add_review_image(state, portfolio_id, trade_id, data, actor=scope.actor)
                    _audit(
                        state,
                        scope,
                        "journal.image.add",
                        ("journal_image", saved.id),
                        portfolio_id=portfolio_id,
                        old=None,
                        new={"trade_id": trade_id, "size_bytes": saved.size_bytes},
                    )
            except JournalStoreError as exc:
                raise ValidationError(str(exc)) from None
        return ReviewImageView.of(saved)

    def image(self, portfolio_id: str, image_id: str) -> tuple[ReviewImageView, bytes]:
        with self._context.state() as state:
            found = review_image_data(state, portfolio_id, image_id)
        if found is None:
            raise NotFoundError(f"image {image_id!r} not found")
        return ReviewImageView.of(found[0]), found[1]

    def delete_image(self, who: Who, portfolio_id: str, image_id: str) -> None:
        scope = _scope(who)
        _check_write(who)
        with self._context.state() as state, state.transaction():
            image = next(
                (i for i in list_review_images(state, portfolio_id) if i.id == image_id), None
            )
            if image is None or not delete_review_image(state, portfolio_id, image_id):
                raise NotFoundError(f"image {image_id!r} not found")
            _audit(
                state,
                scope,
                "journal.image.delete",
                ("journal_image", image_id),
                portfolio_id=portfolio_id,
                old={"trade_id": image.trade_id, "size_bytes": image.size_bytes},
                new=None,
            )

    def breakdown(
        self,
        portfolio_id: str,
        *,
        by: BreakdownBy = "all",
        since: date | None = None,
        until: date | None = None,
        sleeve: str | None = None,
        origin: Origin | None = None,
        filters: TradeFilter | None = None,
    ) -> BreakdownView:
        """Results grouped ``by`` sleeve, origin, ticker, side, exit trigger,
        tag, mistake, playbook or plan (followed, broke, not said)."""
        if by not in BREAKDOWN_BYS:
            raise ValidationError(f"by must be one of {', '.join(BREAKDOWN_BYS)}")
        f = replace(
            filters or TradeFilter(),
            **_given(since=since, until=until, sleeve=sleeve, origin=origin),
        )
        since, until = f.since, f.until
        book = self._book(portfolio_id)
        chosen = self._filter(book, f)
        converted: list[JournalTrade] = []
        unconverted = 0
        for t in chosen:
            base = book.money[t.leg_id][1]
            if base is None:
                unconverted += 1
                continue
            converted.append(_in_base(t, base))
        groups = group_stats(converted, lambda t: self._keys(book, t, by))
        first_rate, last_rate = day_range(book.fx_days.get(t.leg_id) for t in chosen)
        return BreakdownView(
            portfolio_id=portfolio_id,
            by=by,
            base_currency=book.base_currency,
            since=since,
            until=until,
            groups=[GroupStatsView.of(g) for g in groups],
            unconverted=unconverted,
            fx_missing=book.fx_missing,
            fx_first_day=first_rate,
            fx_last_day=last_rate,
            fx_stale_day=_stale_rate_day(book, chosen),
        )

    def mistake_flags(self, portfolio_id: str) -> MistakeFlagsView:
        """The mistake tags that cost money in 3 or more trades of the last
        30 days (REQ-BOOKS-JRN-20): what happened, never advice."""
        book = self._book(portfolio_id, bars_of=None)
        today = self._clock().date()

        def mistakes_of(trade_id: int) -> Sequence[str]:
            found = book.annotations.get(trade_id)
            return found.mistakes if found else ()

        flags, unknown = costly_mistakes(
            book.trades, mistakes_of, lambda t: book.money[t.leg_id][1], today=today
        )
        return MistakeFlagsView(
            portfolio_id=portfolio_id,
            base_currency=book.base_currency,
            since=today - timedelta(days=MISTAKE_DAYS - 1),
            until=today,
            flags=[
                MistakeFlagView(
                    mistake=f.mistake,
                    losing_trades=f.losing_trades,
                    trades=f.trades,
                    lost=f.lost,
                    statement=(
                        f'"{f.mistake}" was on {f.losing_trades} losing trades in the last'
                        f" {MISTAKE_DAYS} days. They lost {-f.lost:,.2f} {book.base_currency}"
                        " together."
                    ),
                )
                for f in flags
            ],
            unconverted=unknown,
        )

    def labels(self, portfolio_id: str) -> JournalLabelsView:
        with self._context.state() as state:
            used = used_labels(state, portfolio_id)
        return JournalLabelsView(tags=used["tag"], mistakes=used["mistake"])

    def orphaned_reviews(self, portfolio_id: str) -> list[OrphanedReviewView]:
        """Reviews whose trade is no longer in the book, newest save first."""
        with self._context.state() as state:
            ledger = self._ledger(state, portfolio_id)
            annotations = load_annotations(state, portfolio_id)
            owner = self._portfolio_owner(state, portfolio_id)
            playbooks = {p.id: p.name for p in list_playbooks(state, owner, include_archived=True)}
        live = {t.trade_id for t in build_trades(ledger, bars=None, now=self._clock())}
        gone = [a for a in annotations.values() if a.trade_id not in live]
        gone.sort(key=lambda a: (a.updated_at, a.trade_id), reverse=True)
        return [
            OrphanedReviewView(
                trade_id=a.trade_id,
                ticker=a.ticker,
                entry_at=_when(a.entry_at),
                exit_at=_when(a.exit_at),
                tags=list(a.tags),
                mistakes=list(a.mistakes),
                playbook_id=a.playbook_id,
                playbook_name=playbooks.get(a.playbook_id) if a.playbook_id else None,
                followed_plan=a.followed_plan,
                review=a.review,
                updated_by=a.updated_by,
                updated_at=a.updated_at,
            )
            for a in gone
        ]

    def review_history(self, portfolio_id: str, trade_id: int) -> list[ReviewVersionView]:
        """Every saved version of a trade's review, newest first. A trade
        with no review has an empty history; an unknown trade is a 404."""
        with self._context.state() as state:
            versions = review_history(state, portfolio_id, trade_id)
            if not versions:
                ledger = self._ledger(state, portfolio_id)
                live = {t.trade_id for t in build_trades(ledger, bars=None, now=self._clock())}
                if trade_id not in live:
                    raise NotFoundError(f"trade {trade_id} not found")
                return []
            owner = self._portfolio_owner(state, portfolio_id)
            playbooks = {p.id: p.name for p in list_playbooks(state, owner, include_archived=True)}
        return [
            ReviewVersionView(
                version=v.version,
                tags=list(v.tags),
                mistakes=list(v.mistakes),
                playbook_id=v.playbook_id,
                playbook_name=playbooks.get(v.playbook_id) if v.playbook_id else None,
                followed_plan=v.followed_plan,
                review=v.review,
                saved_by=v.saved_by,
                saved_at=v.saved_at,
            )
            for v in versions
        ]

    def playbooks(self, who: Who, *, include_archived: bool = False) -> list[PlaybookView]:
        """The caller's playbooks, by name."""
        owner = _owner(_scope(who))
        with self._context.state() as state:
            found = list_playbooks(state, owner, include_archived=include_archived)
        return [PlaybookView.of(p) for p in found]

    # ---- writes ------------------------------------------------------------------

    def annotate(
        self, who: Who, portfolio_id: str, trade_id: int, request: AnnotationRequest
    ) -> AnnotationView:
        """Replace one trade's tags, mistakes, playbook, plan flag and review."""
        scope = _scope(who)
        _check_write(who)
        with self._context.state() as state:
            ledger = self._ledger(state, portfolio_id)
            legs = [
                t
                for t in build_trades(ledger, bars=None, now=self._clock())
                if t.trade_id == trade_id
            ]
            if not legs:
                raise NotFoundError(f"trade {trade_id} not found")
            _refuse_export_opening(trade_id)
            if request.playbook_id is not None:
                owner = self._portfolio_owner(state, portfolio_id)
                playbook = get_playbook(state, request.playbook_id)
                if playbook is None or playbook.owner_id != owner:
                    raise NotFoundError(f"playbook {request.playbook_id!r} not found")
            try:
                with state.transaction():
                    before = load_annotations(state, portfolio_id).get(trade_id)
                    saved = save_annotation(
                        state,
                        portfolio_id,
                        trade_id,
                        playbook_id=request.playbook_id,
                        followed_plan=request.followed_plan,
                        review=request.review,
                        tags=request.tags,
                        mistakes=request.mistakes,
                        actor=scope.actor,
                        snapshot=_snapshot(legs),
                    )
                    _audit(
                        state,
                        scope,
                        "journal.review",
                        ("trade", str(trade_id)),
                        portfolio_id=portfolio_id,
                        old=_review_values(before),
                        new=_review_values(saved),
                    )
            except JournalStoreError as exc:
                raise ValidationError(str(exc)) from None
        return AnnotationView(
            trade_id=saved.trade_id,
            tags=list(saved.tags),
            mistakes=list(saved.mistakes),
            playbook_id=saved.playbook_id,
            followed_plan=saved.followed_plan,
            review=saved.review,
            updated_by=saved.updated_by,
            updated_at=saved.updated_at,
        )

    def create_playbook(self, who: Who, request: PlaybookCreate) -> PlaybookView:
        scope = _scope(who)
        _check_write(who)
        with self._context.state() as state:
            try:
                with state.transaction():
                    made = create_playbook(
                        state, _owner(scope), name=request.name, description=request.description
                    )
                    _audit(
                        state,
                        scope,
                        "journal.playbook.create",
                        ("playbook", made.id),
                        old=None,
                        new=_playbook_values(made),
                    )
            except JournalStoreError as exc:
                raise ValidationError(str(exc)) from None
        return PlaybookView.of(made)

    def playbook(self, who: Who, playbook_id: str) -> PlaybookView:
        """One of your playbooks (404 for another person's)."""
        scope = _scope(who)
        with self._context.state() as state:
            playbook = get_playbook(state, playbook_id)
        if playbook is None or playbook.owner_id != _owner(scope):
            raise NotFoundError(f"playbook {playbook_id!r} not found")
        return PlaybookView.of(playbook)

    def update_playbook(self, who: Who, playbook_id: str, request: PlaybookUpdate) -> PlaybookView:
        scope = _scope(who)
        _check_write(who)
        with self._context.state() as state:
            playbook = get_playbook(state, playbook_id)
            if playbook is None or playbook.owner_id != _owner(scope):
                raise NotFoundError(f"playbook {playbook_id!r} not found")
            try:
                with state.transaction():
                    updated = update_playbook(
                        state,
                        playbook,
                        name=request.name,
                        description=request.description,
                        archived=request.archived,
                    )
                    _audit(
                        state,
                        scope,
                        "journal.playbook.update",
                        ("playbook", playbook.id),
                        old=_playbook_values(playbook),
                        new=_playbook_values(updated),
                    )
            except JournalStoreError as exc:
                raise ValidationError(str(exc)) from None
        return PlaybookView.of(updated)

    # ---- notes on a ticker or a playbook (CHAT-MSG-10) --------------------------

    def notes(
        self, who: Who, *, ticker: str | None = None, playbook_id: str | None = None
    ) -> list[SubjectNoteView]:
        """Your notes, newest first; on one ticker or one playbook when given."""
        owner = _owner(_scope(who))
        kind: NoteSubject | None = None
        subject: str | None = None
        if ticker is not None:
            kind, subject = "ticker", ticker.strip().upper()
        elif playbook_id is not None:
            kind, subject = "playbook", playbook_id
        with self._context.state() as state:
            found = list_subject_notes(state, owner, kind, subject)
            names = {p.id: p.name for p in list_playbooks(state, owner, include_archived=True)}
        return [SubjectNoteView.of(n, self._subject_name(n, names)) for n in found]

    def add_note(
        self,
        who: Who,
        *,
        ticker: str | None,
        playbook_id: str | None,
        body: str,
        sources: Sequence[dict[str, Any]] = (),
        as_of: str | None = None,
        conversation_id: str | None = None,
        message_id: int | None = None,
    ) -> SubjectNoteView:
        """Add a note on one ticker or one of your playbooks."""
        if (ticker is None) == (playbook_id is None):
            raise ValidationError("a note is on one ticker or one playbook")
        scope = _scope(who)
        _check_write(who)
        owner = _owner(scope)
        with self._context.state() as state:
            name: str
            if playbook_id is not None:
                playbook = get_playbook(state, playbook_id)
                if playbook is None or playbook.owner_id != owner:
                    raise NotFoundError(f"playbook {playbook_id!r} not found")
                kind: NoteSubject = "playbook"
                subject, name = playbook.id, playbook.name
            else:
                assert ticker is not None
                try:
                    subject = normalize_ticker(ticker)
                except JournalStoreError as exc:
                    raise ValidationError(str(exc)) from None
                kind, name = "ticker", subject
            try:
                with state.transaction():
                    made = add_subject_note(
                        state,
                        owner,
                        kind,
                        subject,
                        body=body,
                        sources=sources,
                        as_of=as_of,
                        conversation_id=conversation_id,
                        message_id=message_id,
                        actor=scope.actor,
                    )
                    _audit(
                        state,
                        scope,
                        "journal.subject_note.add",
                        ("journal_subject_note", made.id),
                        old=None,
                        new={"subject_kind": kind, "body_chars": text_length(made.body)},
                    )
            except JournalStoreError as exc:
                raise ValidationError(str(exc)) from None
        return SubjectNoteView.of(made, name)

    def delete_note(self, who: Who, note_id: str) -> None:
        scope = _scope(who)
        _check_write(who)
        with self._context.state() as state, state.transaction():
            if not delete_subject_note(state, _owner(scope), note_id):
                raise NotFoundError(f"note {note_id!r} not found")
            _audit(
                state,
                scope,
                "journal.subject_note.delete",
                ("journal_subject_note", note_id),
                old=None,
                new=None,
            )

    @staticmethod
    def _subject_name(n: SubjectNote, playbooks: dict[str, str]) -> str:
        if n.subject_kind == "playbook":
            return playbooks.get(n.subject, n.subject)
        return n.subject

    # ---- helpers -----------------------------------------------------------------

    def _ledger(self, state: SqliteState, portfolio_id: str) -> Ledger:
        """The book's ledger, from the process cache while no fill, order,
        sync, import or corporate action changed it (REQ-BOOKS-PERF-3)."""
        return LEDGERS.ledger(state, str(self._context.settings.state.path), portfolio_id)

    def _clock(self) -> datetime:
        return self._now or datetime.now(UTC)

    @staticmethod
    def _portfolio_owner(state: SqliteState, portfolio_id: str) -> str:
        rows = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [portfolio_id])
        if not rows:
            raise NotFoundError(f"portfolio {portfolio_id!r} not found")
        return str(rows[0]["owner_id"])

    def _book(self, portfolio_id: str, *, bars_of: int | Literal["all"] | None = "all") -> _Book:
        """The portfolio's trades with their money and notes. ``bars_of`` is
        the one trade whose best and worst price and last close are wanted,
        ``all`` of them, or ``None`` for a reader of closed results only."""
        now = self._clock()
        with self._context.state() as state:
            ledger = kept = self._ledger(state, portfolio_id)
            annotations = load_annotations(state, portfolio_id)
            found = state.sql(
                "SELECT owner_id, base_currency FROM portfolios WHERE id = ?", [portfolio_id]
            )
            if not found:
                raise NotFoundError(f"portfolio {portfolio_id!r} not found")
            owner = str(found[0]["owner_id"])
            base = str(found[0]["base_currency"] or "USD").upper()
            playbooks = {p.id: p.name for p in list_playbooks(state, owner, include_archived=True)}
            from stonks.app.insights import return_segments
            from stonks.insights.series import series_of

            segments = return_segments(state, portfolio_id)
        tickers = sorted({f.ticker for f in ledger.fills})
        start = min((f.filled_at for f in ledger.fills), default=now)
        reported = {f.currency for f in ledger.fills if f.currency}
        priced = {f.ticker for f in ledger.fills if bars_of in ("all", f.fill_id)}
        bars, currencies, fx, marks = self._market(tickers, priced, start, now, base, reported)
        ledger = openings_in_trade_currency(ledger, fx)
        foreign = _foreign_priced(ledger, currencies)
        if bars is not None and foreign:
            bars = pd.DataFrame(bars[~bars["ticker"].isin(sorted(foreign))])

        def build() -> list[JournalTrade]:
            return [
                replace(t, excursions_missing="other_currency") if t.ticker in foreign else t
                for t in build_trades(
                    ledger,
                    bars=bars,
                    now=now,
                    marks={cid: price for cid, (price, _) in marks.items()},
                    mark_days={cid: day for cid, (_, day) in marks.items()},
                )
            ]

        if isinstance(bars_of, int):
            # one trade's view: a copy of the whole book per trade opened
            # would push the lists out and fill the memory
            trades = build()
        else:
            trades = TRADES.trades(
                (str(self._context.settings.state.path), portfolio_id, bars_of),
                kept,
                (ledger.fills, _content_of(bars), foreign, marks),
                now,
                build,
            )
        series: dict[int, Literal["paper", "live"]] = {
            t.trade_id: series_of(segments, t.entry_at.date()).kind for t in trades
        }
        money: dict[str, tuple[str, float | None]] = {}
        fx_days: dict[str, date | None] = {}
        missing: set[str] = set()
        for t in trades:
            give_way()
            ccy = t.currency or currencies.get(t.ticker, base)
            rate = 1.0 if ccy == base else (fx.rate(ccy, base, _day_of(t)) if fx else None)
            if rate is None:
                missing.add(ccy)
            money[t.leg_id] = (ccy, t.pnl * rate if rate is not None else None)
            fx_days[t.leg_id] = fx.rate_day(ccy, base, _day_of(t)) if fx and rate else None
        return _Book(
            portfolio_id=portfolio_id,
            owner_id=owner,
            base_currency=base,
            trades=trades,
            money=money,
            annotations=annotations,
            playbooks=playbooks,
            fx_missing=sorted(missing),
            fx_days=fx_days,
            series=series,
        )

    def _market(
        self,
        tickers: Sequence[str],
        priced: Collection[str],
        start: datetime,
        now: datetime,
        base: str,
        reported: Iterable[str] = (),
    ) -> tuple[pd.DataFrame | None, dict[str, str], FxRates | None, dict[str, tuple[float, date]]]:
        """Daily bars of ``priced`` from the first entry day, instrument currencies, FX
        (also for the ``reported`` currencies of outside trades) and the
        latest quote mark (per share, with its day) of each option."""
        from stonks.fx import load_fx_rates

        if not tickers:
            return None, {}, None, {}
        bars: pd.DataFrame | None = None
        fx: FxRates | None = None
        options = {t for t in tickers if is_option_id(t)}
        with self._context.lake() as lake:
            # fills are in the major unit (pounds), so are the bars they meet
            units = money_units(lake, tickers)
            if wanted := sorted(set(priced) - options):
                found = lake.daily_ranges(wanted, start.date(), now.date())
                bars = None if found.empty else units.bars_in_major(found)
            currencies = dict(units.currencies)
            marks = option_marks(lake, sorted(options)) if options else {}
            needed = {*currencies.values(), *reported, base}
            if needed != {base}:
                fx = load_fx_rates(lake, needed)
        return bars, currencies, fx, marks

    def _filter(self, book: _Book, f: TradeFilter) -> list[JournalTrade]:
        out: list[JournalTrade] = []
        for t in book.trades:
            ann = book.annotations.get(t.trade_id)
            if f.status == "open" and not t.is_open:
                continue
            if f.status == "closed" and t.is_open:
                continue
            if f.sleeve is not None and t.sleeve != f.sleeve:
                continue
            if f.origin is not None and t.origin != f.origin:
                continue
            if f.ticker is not None and t.ticker != f.ticker:
                continue
            day = _day_of(t)
            if f.since is not None and day < f.since:
                continue
            if f.until is not None and day > f.until:
                continue
            if f.tag is not None and (ann is None or f.tag.strip().lower() not in ann.tags):
                continue
            if f.mistake is not None and (
                ann is None or f.mistake.strip().lower() not in ann.mistakes
            ):
                continue
            if f.playbook_id is not None and (ann is None or ann.playbook_id != f.playbook_id):
                continue
            if f.plan is not None and _plan_key(ann) != f.plan:
                continue
            if f.series is not None and book.series.get(t.trade_id, "paper") != f.series:
                continue
            if f.side is not None and t.side != f.side:
                continue
            if f.outcome is not None and (not t.is_result or (t.pnl > 0) != (f.outcome == "win")):
                continue
            out.append(t)
        return out

    @staticmethod
    def _keys(book: _Book, t: JournalTrade, by: str) -> Iterable[str]:
        ann = book.annotations.get(t.trade_id)
        match by:
            case "all":
                return ["all"]
            case "sleeve":
                return [t.sleeve]
            case "origin":
                return [t.origin]
            case "ticker":
                return [t.ticker]
            case "side":
                return [t.side]
            case "exit_trigger":
                return [t.exit_trigger or ("open" if t.is_open else "unknown")]
            case "tag":
                return list(ann.tags) if ann and ann.tags else ["untagged"]
            case "mistake":
                return list(ann.mistakes) if ann and ann.mistakes else ["none"]
            case "playbook":
                name = book.playbooks.get(ann.playbook_id) if ann and ann.playbook_id else None
                return [name or "none"]
            case _:
                return [_plan_key(ann)]

    @staticmethod
    def _view(book: _Book, t: JournalTrade) -> JournalTradeView:
        ann = book.annotations.get(t.trade_id)
        currency, base = book.money[t.leg_id]
        return JournalTradeView(
            leg_id=t.leg_id,
            trade_id=t.trade_id,
            ticker=t.ticker,
            side=t.side,
            sleeve=t.sleeve,
            origin=t.origin,
            source=t.source,
            entry_client_id=t.entry_client_id,
            exit_client_id=t.exit_client_id,
            entry_at=t.entry_at,
            exit_at=t.exit_at,
            quantity=t.quantity,
            entry_price=t.entry_price,
            exit_price=t.exit_price,
            is_open=t.is_open,
            mark_date=t.mark_date,
            multiplier=t.multiplier,
            premium_to_shares=t.premium_to_shares,
            holding_days=t.holding_days,
            pnl=t.pnl,
            return_pct=t.return_pct,
            fees=t.fees,
            dividends=t.dividends,
            currency=currency,
            pnl_base=base,
            fx_date=book.fx_days.get(t.leg_id),
            mae_pct=t.mae_pct,
            mfe_pct=t.mfe_pct,
            exit_efficiency=t.exit_efficiency,
            excursions_missing=t.excursions_missing,
            exit_trigger=t.exit_trigger,
            stop_price=t.stop_price,
            stop_source=t.stop_source,
            target_price=t.target_price,
            risk_amount=t.risk_amount,
            r_multiple=t.r_multiple,
            mae_r=t.mae_r,
            tags=list(ann.tags) if ann else [],
            mistakes=list(ann.mistakes) if ann else [],
            playbook_id=ann.playbook_id if ann else None,
            playbook_name=book.playbooks.get(ann.playbook_id) if ann and ann.playbook_id else None,
            followed_plan=ann.followed_plan if ann else None,
            review=ann.review if ann else None,
            series=book.series.get(t.trade_id, "paper"),
        )


def _given(**values: Any) -> dict[str, Any]:
    """The keyword filters a caller set (not ``None``)."""
    return {k: v for k, v in values.items() if v is not None}


def _sort_ts(t: JournalTrade) -> datetime:
    return t.exit_at or t.entry_at


_SORT_KEYS: dict[str, Callable[[JournalTrade], Any]] = {
    "pnl": lambda t: t.pnl,
    "held": lambda t: t.holding_days,
    "entered": lambda t: t.entry_at,
    "r": lambda t: t.r_multiple,
}


def _sorted_by(trades: Sequence[JournalTrade], sort: str, direction: str) -> list[JournalTrade]:
    """``trades`` by one column; legs without a value go last either way."""
    key = _SORT_KEYS[sort]
    known = [t for t in trades if key(t) is not None]
    missing = [t for t in trades if key(t) is None]
    return sorted(known, key=key, reverse=direction == "desc") + missing


def _in_base(t: JournalTrade, pnl_base: float) -> JournalTrade:
    """``t`` with its P&L in the base currency, for group results."""
    return replace(t, pnl=pnl_base)


def _refuse_export_opening(trade_id: int) -> None:
    """A review belongs to the row that opened its trade. Shares only a
    holdings export explains have none until their buys are imported."""
    if trade_id >= HOLDING_ID_BASE:
        raise ConflictError(
            "a review needs the trade that bought these shares: they came from a holdings"
            " export, so import that trade first"
        )


def _content_of(bars: pd.DataFrame | None) -> bytes | None:
    """A digest of every bar, so a corrected price is never missed."""
    if bars is None:
        return None
    row_hashes: Any = pd_util.hash_pandas_object
    return hashlib.sha256(row_hashes(bars, index=False).to_numpy()).digest()


def _foreign_priced(ledger: Ledger, currencies: dict[str, str]) -> set[str]:
    """Tickers with an outside fill priced in another currency than the
    instrument's bars: their excursions would mix currencies."""
    return {
        f.ticker
        for f in ledger.fills
        if f.currency and f.ticker in currencies and f.currency != currencies[f.ticker]
    }


def _snapshot(legs: Sequence[JournalTrade]) -> TradeSnapshot:
    """What a review keeps of its trade, in case the trade goes away."""
    exits = [t.exit_at for t in legs if t.exit_at is not None]
    still_open = any(t.is_open for t in legs)
    return TradeSnapshot(
        ticker=legs[0].ticker,
        entry_at=min(t.entry_at for t in legs).isoformat(),
        exit_at=None if still_open or not exits else max(exits).isoformat(),
    )


def _when(value: str | None) -> datetime | None:
    if not value:
        return None
    ts = datetime.fromisoformat(value)
    return ts if ts.tzinfo is not None else ts.replace(tzinfo=UTC)
