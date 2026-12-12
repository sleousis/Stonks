"""The live engine status (roadmap 21.3.4): engine, stream health, latency
and the dead-man, read from the engine's status row. Read only
(``data.read``). The Prometheus families sit on ``GET /metrics``."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.engine_books import (
    EngineBooksService,
    EngineBooksView,
    EngineBookView,
    StopEngineBookRequest,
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
    return StreamService(services.context, hosted=lambda: (host.health(), host.running())).status(
        principal
    )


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
