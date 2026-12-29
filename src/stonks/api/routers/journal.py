"""The round-trip journal (roadmap 23.3).

Reads are scoped to the caller: every route reads one of your portfolios
(``portfolio_id``, default your own book), and a trade of another user's
portfolio is a 404. Reviewing a trade and editing playbooks needs
``portfolio.manage``. Playbooks are yours alone."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Response

from stonks.api.deps import PageDep, PortfolioIdDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.etag import PreconditionsDep
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.journal import (
    AnnotationRequest,
    AnnotationView,
    BreakdownBy,
    BreakdownView,
    DayNoteRequest,
    DayNoteView,
    ImageUpload,
    JournalLabelsView,
    JournalService,
    JournalTradeDetailView,
    JournalTradeView,
    MistakeFlagsView,
    Origin,
    OrphanedReviewView,
    OutcomeFilter,
    PlanFilter,
    PlaybookCreate,
    PlaybookUpdate,
    PlaybookView,
    PnlCalendarView,
    ReviewImageView,
    ReviewVersionView,
    SideFilter,
    SortDirection,
    SubjectNoteView,
    TradeFilter,
    TradeSort,
    TradeStatus,
)
from stonks.app.pagination import Page, page_of
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/journal",
    tags=["journal"],
    responses=PROBLEM_RESPONSES,
)


def get_journal(services: ServicesDep) -> JournalService:
    return JournalService(services.context)


JournalDep = Annotated[JournalService, Depends(get_journal)]
TradeId = Annotated[
    int,
    Path(
        ge=1,
        description="the id of the fill that opened the trade, or 1000000000000 plus the id of "
        "the synced or imported trade that opened it",
    ),
]
PlaybookId = Annotated[str, Path(max_length=64)]
ImageId = Annotated[str, Path(pattern=r"^img_[0-9a-f]{16}$")]
NoteId = Annotated[str, Path(pattern=r"^jnote_[0-9a-f]{16}$")]
Since = Annotated[date | None, Query(description="closed on or after this day (open: entered)")]
Until = Annotated[date | None, Query(description="closed on or before this day (open: entered)")]
Sleeve = Annotated[str | None, Query(max_length=128, description="one strategy id, or manual")]
OriginQ = Annotated[Origin | None, Query(description="strategy or manual orders")]


def trade_filter(
    sleeve: Sleeve = None,
    origin: OriginQ = None,
    ticker: Annotated[str | None, Query(max_length=64)] = None,
    since: Since = None,
    until: Until = None,
    tag: Annotated[str | None, Query(max_length=40)] = None,
    mistake: Annotated[str | None, Query(max_length=40)] = None,
    playbook_id: Annotated[str | None, Query(max_length=64)] = None,
    plan: Annotated[PlanFilter | None, Query(description="followed, broke or not_said")] = None,
    series: Annotated[
        Literal["paper", "live"] | None,
        Query(description="paper or live: trades entered in that return series"),
    ] = None,
    side: Annotated[SideFilter | None, Query(description="long or short")] = None,
    outcome: Annotated[
        OutcomeFilter | None,
        Query(description="win or loss: closed trades that made money or did not"),
    ] = None,
) -> TradeFilter:
    """The journal filters the trades list, the calendar and the results
    share (REQ-BOOKS-JRN-21)."""
    return TradeFilter(
        sleeve=sleeve,
        origin=origin,
        ticker=ticker,
        since=since,
        until=until,
        tag=tag,
        mistake=mistake,
        playbook_id=playbook_id,
        plan=plan,
        series=series,
        side=side,
        outcome=outcome,
    )


FilterDep = Annotated[TradeFilter, Depends(trade_filter)]


@router.get("/trades", response_model=Page[JournalTradeView], operation_id="listJournalTrades")
def list_journal_trades(
    journal: JournalDep,
    page: PageDep,
    portfolio_id: PortfolioIdDep,
    filters: FilterDep,
    status: Annotated[TradeStatus, Query(description="all, open or closed")] = "all",
    sort: Annotated[
        TradeSort | None,
        Query(description="pnl, held, entered or r; default: open first, then newest exit"),
    ] = None,
    direction: Annotated[SortDirection, Query(alias="dir", description="asc or desc")] = "desc",
) -> Page[JournalTradeView]:
    """Your round trips built from fills, open first then newest exit
    first (or by ``sort``, across every page): P&L, holding time,
    excursions, R multiple and exit efficiency, with your tags, mistakes
    and playbook."""
    return journal.trades(
        portfolio_id,
        replace(filters, status=status),
        limit=page.limit,
        offset=page.offset,
        sort=sort,
        direction=direction,
    )


@router.get(
    "/trades/{trade_id}",
    response_model=JournalTradeDetailView,
    operation_id="getJournalTrade",
)
def get_journal_trade(
    trade_id: TradeId, journal: JournalDep, portfolio_id: PortfolioIdDep
) -> JournalTradeDetailView:
    """One trade with every leg and its review."""
    return journal.trade(portfolio_id, trade_id)


@router.put(
    "/trades/{trade_id}/review",
    response_model=AnnotationView,
    operation_id="reviewJournalTrade",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def review_journal_trade(
    trade_id: TradeId,
    body: AnnotationRequest,
    journal: JournalDep,
    portfolio_id: PortfolioIdDep,
    principal: PrincipalDep,
) -> AnnotationView:
    """Set a trade's tags, mistakes, playbook, whether you followed the
    plan, and a short review. Replaces what was there."""
    return journal.annotate(principal, portfolio_id, trade_id, body)


@router.get(
    "/trades/{trade_id}/review-history",
    response_model=Page[ReviewVersionView],
    operation_id="listJournalReviewHistory",
)
def list_journal_review_history(
    trade_id: TradeId, journal: JournalDep, page: PageDep, portfolio_id: PortfolioIdDep
) -> Page[ReviewVersionView]:
    """Every saved version of a trade's review, newest first, with who
    saved it and when. A save never overwrites an earlier version."""
    return page_of(journal.review_history(portfolio_id, trade_id), page)


@router.get("/calendar", response_model=PnlCalendarView, operation_id="getPnlCalendar")
def get_pnl_calendar(
    journal: JournalDep, portfolio_id: PortfolioIdDep, filters: FilterDep
) -> PnlCalendarView:
    """Realised P&L by exit day with weekly and monthly totals, in the
    portfolio's base currency. Takes the trades list's filters."""
    return journal.calendar(portfolio_id, filters=filters)


@router.get("/days", response_model=list[DayNoteView], operation_id="listJournalDayNotes")
def list_journal_day_notes(
    journal: JournalDep, portfolio_id: PortfolioIdDep, since: Since = None, until: Until = None
) -> list[DayNoteView]:
    """Your daily notes (plan before, review after), oldest first."""
    return journal.day_notes(portfolio_id, since=since, until=until)


@router.put(
    "/days/{day}",
    response_model=DayNoteView | None,
    operation_id="saveJournalDayNote",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def save_journal_day_note(
    day: date,
    body: DayNoteRequest,
    journal: JournalDep,
    portfolio_id: PortfolioIdDep,
    principal: PrincipalDep,
) -> DayNoteView | None:
    """Write one trading day's note: the plan before and the review after.
    Replaces what was there; both empty remove it (the answer is null)."""
    return journal.save_day_note(principal, portfolio_id, day, body)


@router.get(
    "/trades/{trade_id}/images",
    response_model=list[ReviewImageView],
    operation_id="listJournalTradeImages",
)
def list_journal_trade_images(
    trade_id: TradeId, journal: JournalDep, portfolio_id: PortfolioIdDep
) -> list[ReviewImageView]:
    """The screenshots kept with a trade's review, oldest first."""
    return journal.images(portfolio_id, trade_id)


@router.post(
    "/trades/{trade_id}/images",
    status_code=201,
    response_model=ReviewImageView,
    operation_id="addJournalTradeImage",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def add_journal_trade_image(
    trade_id: TradeId,
    body: ImageUpload,
    journal: JournalDep,
    portfolio_id: PortfolioIdDep,
    principal: PrincipalDep,
) -> ReviewImageView:
    """Keep a chart screenshot with the trade's review: PNG or JPEG,
    at most 5 MB, at most 3 per trade. Only you can see it."""
    return journal.add_image(principal, portfolio_id, trade_id, body)


@router.get(
    "/images/{image_id}",
    operation_id="getJournalImage",
    response_class=Response,
    responses={
        200: {
            "description": "The image bytes",
            "content": {
                kind: {"schema": {"type": "string", "format": "binary"}}
                for kind in ("image/png", "image/jpeg", "image/webp")
            },
        }
    },
)
def get_journal_image(
    image_id: ImageId, journal: JournalDep, portfolio_id: PortfolioIdDep
) -> Response:
    """One screenshot's bytes."""
    view, data = journal.image(portfolio_id, image_id)
    return Response(
        content=data,
        media_type=view.content_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )


@router.delete(
    "/images/{image_id}",
    status_code=204,
    response_class=Response,
    operation_id="deleteJournalImage",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def delete_journal_image(
    image_id: ImageId, journal: JournalDep, portfolio_id: PortfolioIdDep, principal: PrincipalDep
) -> Response:
    """Remove a screenshot from a trade review."""
    journal.delete_image(principal, portfolio_id, image_id)
    return Response(status_code=204)


@router.get("/breakdown", response_model=BreakdownView, operation_id="getJournalBreakdown")
def get_journal_breakdown(
    journal: JournalDep,
    portfolio_id: PortfolioIdDep,
    filters: FilterDep,
    by: Annotated[
        BreakdownBy,
        Query(
            description="sleeve, origin, ticker, side, exit_trigger, tag, mistake, playbook, plan"
        ),
    ] = "all",
) -> BreakdownView:
    """Win rate, expectancy, P&L, profit factor, the largest win and loss,
    average R and exit efficiency per group of trades. Takes the trades
    list's filters."""
    return journal.breakdown(portfolio_id, by=by, filters=filters)


@router.get(
    "/orphaned-reviews",
    response_model=Page[OrphanedReviewView],
    operation_id="listOrphanedJournalReviews",
)
def list_orphaned_journal_reviews(
    journal: JournalDep, page: PageDep, portfolio_id: PortfolioIdDep
) -> Page[OrphanedReviewView]:
    """Reviews whose trade is gone, newest first: an import undo removed the
    trade that opened it. Each keeps its ticker and dates and never shows on
    another trade."""
    return page_of(journal.orphaned_reviews(portfolio_id), page)


@router.get("/mistakes", response_model=MistakeFlagsView, operation_id="listCostlyMistakes")
def list_costly_mistakes(journal: JournalDep, portfolio_id: PortfolioIdDep) -> MistakeFlagsView:
    """The mistake tags that cost money in 3 or more trades of the last 30
    days, the costliest first. A statement of what happened, never a
    suggestion to trade."""
    return journal.mistake_flags(portfolio_id)


@router.get("/labels", response_model=JournalLabelsView, operation_id="listJournalLabels")
def list_journal_labels(journal: JournalDep, portfolio_id: PortfolioIdDep) -> JournalLabelsView:
    """The tags and mistakes you already used in this portfolio."""
    return journal.labels(portfolio_id)


@router.get("/playbooks", response_model=Page[PlaybookView], operation_id="listPlaybooks")
def list_playbooks(
    journal: JournalDep,
    principal: PrincipalDep,
    page: PageDep,
    include_archived: bool = False,
) -> Page[PlaybookView]:
    """Your playbooks: the setups you trade, with their rules."""
    return page_of(journal.playbooks(principal, include_archived=include_archived), page)


@router.post(
    "/playbooks",
    status_code=201,
    response_model=PlaybookView,
    operation_id="createPlaybook",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def create_playbook(
    body: PlaybookCreate, journal: JournalDep, principal: PrincipalDep
) -> PlaybookView:
    """Add a playbook."""
    return journal.create_playbook(principal, body)


@router.get("/playbooks/{playbook_id}", response_model=PlaybookView, operation_id="getPlaybook")
def get_playbook(
    playbook_id: PlaybookId, journal: JournalDep, principal: PrincipalDep, tags: PreconditionsDep
) -> PlaybookView:
    """One of your playbooks, with its ``ETag`` for ``If-Match`` on a
    change (REQ-API-WRITE-3)."""
    return tags.tag(journal.playbook(principal, playbook_id))


@router.patch(
    "/playbooks/{playbook_id}",
    response_model=PlaybookView,
    operation_id="updatePlaybook",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def update_playbook(
    playbook_id: PlaybookId,
    body: PlaybookUpdate,
    journal: JournalDep,
    principal: PrincipalDep,
    tags: PreconditionsDep,
) -> PlaybookView:
    """Rename a playbook, change its rules, or archive it. 412 when
    ``If-Match`` names an older version."""
    tags.check(lambda: journal.playbook(principal, playbook_id))
    return tags.tag(journal.update_playbook(principal, playbook_id, body))


@router.get("/notes", response_model=list[SubjectNoteView], operation_id="listJournalNotes")
def list_journal_notes(
    journal: JournalDep,
    principal: PrincipalDep,
    ticker: Annotated[str | None, Query(max_length=64)] = None,
    playbook_id: Annotated[str | None, Query(max_length=64)] = None,
) -> list[SubjectNoteView]:
    """Your notes on tickers and playbooks, newest first, such as answers
    saved from the assistant. Give a ticker or a playbook for its notes only."""
    return journal.notes(principal, ticker=ticker, playbook_id=playbook_id)


@router.delete(
    "/notes/{note_id}",
    status_code=204,
    operation_id="deleteJournalNote",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def delete_journal_note(note_id: NoteId, journal: JournalDep, principal: PrincipalDep) -> Response:
    """Delete one of your notes."""
    journal.delete_note(principal, note_id)
    return Response(status_code=204)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
