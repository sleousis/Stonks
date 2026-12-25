"""Event calendars and news (roadmap 20.7): earnings, ex-dividend dates and
economic releases for your holdings, a watchlist, some tickers or all,
the news and sentiment of those tickers, and the order ticket's
earnings check."""

from __future__ import annotations

from datetime import date
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Path, Query, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError

from stonks.api.deps import SHOWN_ONCE, OptionalPrincipalDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.calendar_feeds import FEED_PATH, CalendarFeedCreated, CalendarFeedView
from stonks.app.calendar_push import (
    CONSOLE_PATH,
    CalendarPushStatus,
    ChoosePushCalendar,
    ConsentStarted,
    PushCalendarView,
)
from stonks.app.calendars import (
    CALENDAR_REFRESH_JOB,
    CalendarFilter,
    CalendarRefreshRequest,
    CalendarRefreshView,
    CalendarScope,
    CalendarView,
    EarningsWarningsView,
    NewsView,
)
from stonks.app.errors import AppError, NotFoundError, ValidationError
from stonks.app.jobs import Job
from stonks.auth import Permission
from stonks.calendars.alerts import alert_kinds

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/calendars",
    tags=["calendars"],
    responses=PROBLEM_RESPONSES,
)
#: The iCalendar feed: open, because a calendar app cannot sign in; the
#: token in the path reads this one feed and nothing else (REQ-UNIV-CAL-17).
feed_router = APIRouter(route_class=SafeJSONRoute, tags=["calendars"], responses=PROBLEM_RESPONSES)

TickersQuery = Annotated[
    str | None, Query(max_length=8000, description="comma-separated instrument ids")
]
ScopeQuery = Annotated[
    CalendarScope,
    Query(description="holdings (default), watchlists, tickers or all"),
]
WatchlistQuery = Annotated[
    str | None, Query(max_length=64, description="one of your watchlists (scope watchlists)")
]
PortfolioQuery = Annotated[
    str | None, Query(max_length=64, description="one of your portfolios (scope holdings)")
]


def _split(value: str | None) -> list[str]:
    return [t for t in (value or "").replace(" ", ",").split(",") if t]


def _filter(
    scope: CalendarScope,
    watchlist_id: str | None,
    portfolio_id: str | None,
    tickers: str | None,
) -> CalendarFilter:
    try:
        return CalendarFilter(
            scope=scope,
            watchlist_id=watchlist_id,
            portfolio_id=portfolio_id,
            tickers=_split(tickers),
        )
    except PydanticValidationError as exc:
        raise ValidationError(exc.errors()[0]["msg"]) from None


@router.get("", response_model=CalendarView, operation_id="getCalendar")
def get_calendar(
    services: ServicesDep,
    principal: PrincipalDep,
    scope: ScopeQuery = "holdings",
    watchlist_id: WatchlistQuery = None,
    portfolio_id: PortfolioQuery = None,
    tickers: TickersQuery = None,
    start: date | None = None,
    end: date | None = None,
    countries: Annotated[
        str | None, Query(max_length=400, description="economic events of these ISO alpha-2 codes")
    ] = None,
) -> CalendarView:
    """Earnings, ex-dividend dates and economic releases from ``start``
    (default today) to ``end`` (default two weeks on, at most 120 days)."""
    return services.calendars.calendar(
        principal,
        _filter(scope, watchlist_id, portfolio_id, tickers),
        start=start,
        end=end,
        countries=[c.upper() for c in _split(countries)] or None,
    )


@router.get("/news", response_model=NewsView, operation_id="getNews")
def get_news(
    services: ServicesDep,
    principal: PrincipalDep,
    scope: ScopeQuery = "holdings",
    watchlist_id: WatchlistQuery = None,
    portfolio_id: PortfolioQuery = None,
    tickers: TickersQuery = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> NewsView:
    """The newest articles on the scope's tickers, and their daily
    sentiment over the last 30 days. Scope ``all`` is refused."""
    return services.calendars.news(
        principal, _filter(scope, watchlist_id, portfolio_id, tickers), limit=limit
    )


@router.get(
    "/earnings-warnings", response_model=EarningsWarningsView, operation_id="getEarningsWarnings"
)
def get_earnings_warnings(
    services: ServicesDep,
    principal: PrincipalDep,
    tickers: TickersQuery = None,
) -> EarningsWarningsView:
    """Which of ``tickers`` report earnings before the next open of their
    market. The order ticket shows these as a warning."""
    return services.calendars.earnings_warnings(principal, _split(tickers))


class EventAlertKindView(BaseModel):
    kind: str
    label: str
    default_days_ahead: int
    #: The switch in your notification settings that turns this kind on or
    #: off (earnings, dividends, economic).
    topic: str


@router.get(
    "/alert-kinds", response_model=list[EventAlertKindView], operation_id="listEventAlertKinds"
)
def list_event_alert_kinds() -> list[EventAlertKindView]:
    """The upcoming-event alert kinds (earnings, ex-dividend), how many
    days ahead each looks by default, and the notification switch it follows."""
    return [
        EventAlertKindView(
            kind=k.kind, label=k.label, default_days_ahead=k.default_days_ahead, topic=k.topic
        )
        for k in alert_kinds()
    ]


@router.post(
    "/refresh",
    **JOB_CREATED,
    operation_id="refreshCalendars",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def refresh_calendars(
    body: CalendarRefreshRequest, services: ServicesDep, principal: PrincipalDep, response: Response
) -> Job:
    """Queue a calendar refresh from the data source, then the
    upcoming-event notifications. Poll ``/api/jobs/{id}``."""
    return accepted(services.calendars.submit_refresh(body, owner_id=principal.user_id), response)


@router.get(
    "/refresh/{job_id}/result",
    response_model=CalendarRefreshView,
    operation_id="getCalendarRefreshResult",
)
def get_refresh_result(
    job_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> CalendarRefreshView:
    """The result of a succeeded refresh job (409 until it has succeeded)."""
    return services.jobs.typed_result(job_id, CALENDAR_REFRESH_JOB, CalendarRefreshView, principal)


# ---- iCalendar feed (REQ-UNIV-CAL-17, -23) ---------------------------------------


@router.get("/feed", response_model=CalendarFeedView, operation_id="getCalendarFeed")
def get_calendar_feed(services: ServicesDep, principal: PrincipalDep) -> CalendarFeedView:
    """Whether your calendar feed URL is live, and when an app last read it."""
    return services.calendar_feeds.status(principal)


@router.post(
    "/feed",
    response_model=CalendarFeedCreated,
    status_code=201,
    operation_id="createCalendarFeed",
    dependencies=[*needs(Permission.NOTIFICATIONS_MANAGE), SHOWN_ONCE],
)
def create_calendar_feed(services: ServicesDep, principal: PrincipalDep) -> CalendarFeedCreated:
    """A new read-only feed URL of your holdings' and watchlists' earnings
    and ex-dividend dates, shown once. Any older URL stops working."""
    return services.calendar_feeds.create(principal)


@router.delete(
    "/feed",
    status_code=204,
    response_class=Response,
    operation_id="revokeCalendarFeed",
    dependencies=needs(Permission.READ),
)
def revoke_calendar_feed(services: ServicesDep, principal: PrincipalDep) -> Response:
    """Stop your feed URL at once."""
    services.calendar_feeds.revoke(principal)
    return Response(status_code=204)


@feed_router.get(
    FEED_PATH + "{token}.ics",
    response_class=Response,
    responses={200: {"content": {"text/calendar": {"schema": {"type": "string"}}}}},
    operation_id="readCalendarFeed",
)
def read_calendar_feed(
    services: ServicesDep,
    token: Annotated[str, Path(min_length=16, max_length=200)],
) -> Response:
    """The iCalendar (RFC 5545) feed behind a feed token: tickers and dates
    only, never quantities. An unknown or revoked token is a 404."""
    text = services.calendar_feeds.feed(token)
    if text is None:
        raise NotFoundError("no such feed")
    return Response(
        content=text,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": 'inline; filename="stonks.ics"',
            "Cache-Control": "private, max-age=900",
        },
    )


# ---- Google Calendar push (REQ-UNIV-CAL-24) --------------------------------------


@router.get("/push", response_model=list[CalendarPushStatus], operation_id="listCalendarPush")
def list_calendar_push(services: ServicesDep, principal: PrincipalDep) -> list[CalendarPushStatus]:
    """The calendar providers you can push to, and your link to each."""
    return services.calendar_push.status(principal)


@router.post(
    "/push/{provider}/connect",
    response_model=ConsentStarted,
    operation_id="startCalendarPush",
    dependencies=[*needs(Permission.NOTIFICATIONS_MANAGE), SHOWN_ONCE],
)
def start_calendar_push(
    provider: Annotated[str, Path(max_length=32)], services: ServicesDep, principal: PrincipalDep
) -> ConsentStarted:
    """Start the provider's consent: open the returned URL in the browser."""
    return services.calendar_push.start(principal, provider)


@router.get("/push/{provider}/callback", include_in_schema=False)
def finish_calendar_push(
    provider: Annotated[str, Path(max_length=32)],
    services: ServicesDep,
    principal: PrincipalDep,
    state: Annotated[str, Query(max_length=200)] = "",
    code: Annotated[str | None, Query(max_length=2000)] = None,
    error: Annotated[str | None, Query(max_length=200)] = None,
) -> RedirectResponse:
    """Where the provider sends the browser back; then on to the calendar page."""
    if code is None:
        query = {"push": "declined", "reason": error or "no consent"}
    else:
        try:
            services.calendar_push.finish(principal, provider, code=code, state_value=state)
            query = {"push": "connected"}
        except AppError as exc:
            query = {"push": "failed", "reason": str(exc)[:200]}
    return RedirectResponse(f"{CONSOLE_PATH}?{urlencode(query)}", status_code=303)


@router.get(
    "/push/calendars", response_model=list[PushCalendarView], operation_id="listPushCalendars"
)
def list_push_calendars(services: ServicesDep, principal: PrincipalDep) -> list[PushCalendarView]:
    """The calendars you can write to at the connected provider."""
    return services.calendar_push.calendars(principal)


@router.put(
    "/push/calendar",
    response_model=CalendarPushStatus,
    operation_id="chooseCalendarPush",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def choose_calendar_push(
    body: ChoosePushCalendar, services: ServicesDep, principal: PrincipalDep
) -> CalendarPushStatus:
    """Pick the calendar the push writes to."""
    return services.calendar_push.choose(principal, body)


@router.post(
    "/push/run",
    **JOB_CREATED,
    operation_id="runCalendarPush",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def run_calendar_push(services: ServicesDep, principal: PrincipalDep, response: Response) -> Job:
    """Push your events now (it also runs after each calendar refresh)."""
    return accepted(services.calendar_push.submit_push(principal), response)


@router.delete(
    "/push",
    status_code=204,
    response_class=Response,
    operation_id="disconnectCalendarPush",
    dependencies=needs(Permission.READ),
)
def disconnect_calendar_push(services: ServicesDep, principal: PrincipalDep) -> Response:
    """Revoke the provider's grant and forget it."""
    services.calendar_push.disconnect(principal)
    return Response(status_code=204)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (
    Mount(router),
    # the iCalendar feed: its path token is the only credential (REQ-UNIV-CAL-17)
    Mount(feed_router, "public"),
)
