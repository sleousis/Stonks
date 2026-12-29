"""The live engine status (roadmap 21.3.4): engine, stream health, latency
and the dead-man, read from the engine's status row. Read only
(``data.read``). The Prometheus families sit on ``GET /metrics``."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, Request

from stonks.api.deps import PrincipalDep, ServicesDep, client_ip, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.engine_books import (
    EngineBooksService,
    EngineBooksView,
    EngineBookView,
    StopEngineBookRequest,
)
from stonks.app.engine_control import (
    EngineControlRequest,
    EngineControlService,
    EngineControlView,
    EngineHistoryView,
)
from stonks.app.stream import StreamService, StreamStatusView
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/stream",
    tags=["stream"],
    responses=PROBLEM_RESPONSES,
)


@router.get(
    "/status",
    response_model=StreamStatusView,
    operation_id="getStreamStatus",
    dependencies=needs(Permission.READ),
)
def get_stream_status(services: ServicesDep, principal: PrincipalDep) -> StreamStatusView:
    """Each live engine: live or not, its market, the dead-man, the stream
    (connected, last event age, bars built, late ticks), dispatch lag and
    event to order latency. ``engines`` is empty until an engine runs.
    ``intraday_pnl`` says whether per-book intraday P&L is available.
    ``app_stream`` is the stream running inside the app, if any. Everyone
    sees states and counts. Only an admin sees the subscribed ``tickers``,
    which can reveal other people's holdings."""
    host = services.stream_host
    return StreamService(
        services.context,
        hosted=lambda: (host.health(), host.running()),
        live_prices=lambda: host.state,
    ).status(principal)


BookId = Annotated[str, Path(max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")]


@router.get(
    "/engine-books",
    response_model=EngineBooksView,
    operation_id="listEngineBooks",
    dependencies=needs(Permission.READ),
)
def list_engine_books(
    services: ServicesDep,
    principal: PrincipalDep,
    portfolio_id: Annotated[str | None, Query(max_length=64)] = None,
) -> EngineBooksView:
    """The intraday engine books on your portfolios (an admin sees every
    book): whether the engine runs, delayed data, today's intraday P&L,
    open orders and the halts in force. ``portfolio_id``: only that one."""
    return EngineBooksService(services.context).list(principal, portfolio_id)


@router.post(
    "/engine-books/{book_id}/stop",
    response_model=EngineBookView,
    operation_id="stopEngineBook",
    dependencies=needs(Permission.KILLSWITCH_USER),
)
def stop_engine_book(
    book_id: BookId, body: StopEngineBookRequest, services: ServicesDep, principal: PrincipalDep
) -> EngineBookView:
    """Stop one engine book: Stop trading on its portfolio, so the engine
    cancels its working orders and sends nothing new. Your own book, or any
    book for an admin. Resume it from Halts."""
    return EngineBooksService(services.context).stop(principal, book_id, body)


@router.get(
    "/engine",
    response_model=EngineControlView,
    operation_id="getEngineControl",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def get_engine_control(services: ServicesDep, principal: PrincipalDep) -> EngineControlView:
    """The intraday engine for an admin: on or off, running or not, its
    latest run and how close it is to the crash limit."""
    return EngineControlService(services.context).status(principal)


@router.post(
    "/engine/start",
    response_model=EngineControlView,
    operation_id="startEngine",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def start_engine(
    body: EngineControlRequest, request: Request, services: ServicesDep, principal: PrincipalDep
) -> EngineControlView:
    """Start the intraday engine for today's session, with a reason. The
    reason and you are written to the engine history and the audit log.
    409 while it is off, runs already, on a closed day or after the crash
    limit."""
    return EngineControlService(services.context).start(principal, body, ip=client_ip(request))


@router.post(
    "/engine/stop",
    response_model=EngineControlView,
    operation_id="stopEngine",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def stop_engine(
    body: EngineControlRequest, request: Request, services: ServicesDep, principal: PrincipalDep
) -> EngineControlView:
    """Ask the running engine to stop, with a reason. As it ends, the
    simulated books' working day orders expire and every book is
    reconciled once more. 409 when it is not running."""
    return EngineControlService(services.context).stop(principal, body, ip=client_ip(request))


@router.get(
    "/engine/history",
    response_model=EngineHistoryView,
    operation_id="listEngineHistory",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def list_engine_history(
    services: ServicesDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before_id: Annotated[int | None, Query(ge=1)] = None,
) -> EngineHistoryView:
    """Every engine start, stop, crash, flatten and halt, newest first,
    with the time, who and why. ``before_id``: older rows."""
    return EngineControlService(services.context).history(
        principal, limit=limit, before_id=before_id
    )


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
