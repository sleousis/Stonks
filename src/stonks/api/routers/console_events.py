"""The console event stream (REQ-UX-SHELL-15, REQ-UX-SHELL-13,
REQ-UX-XAREA-3, REQ-QUAL-LIFT-5): halts, resumes, approvals and changed
follows reach every open console within seconds. See
:mod:`stonks.app.console_events`."""

from __future__ import annotations

import time
from collections.abc import AsyncIterable
from datetime import UTC, datetime

import anyio
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.sse import EventSourceResponse, ServerSentEvent

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.console_events import (
    ConsoleEvent,
    ConsoleTopic,
    SharedVersions,
    changed_topics,
    follows_version,
    read_versions,
)
from stonks.app.live_prices import Cursor, LivePriceView
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/console",
    tags=["console"],
    responses=PROBLEM_RESPONSES,
)

#: A ``beat`` this often keeps proxies from closing a quiet stream, and lets
#: a console notice within a few seconds that its connection died without a
#: word, so a halt still shows within 10 seconds (REQ-PORT-HALT-26).
BEAT_SECONDS = 3.0


def _now() -> datetime:
    return datetime.now(UTC)


@router.get(
    "/events",
    response_class=EventSourceResponse,
    operation_id="streamConsoleEvents",
    dependencies=needs(Permission.READ),
)
async def stream_console_events(
    request: Request, services: ServicesDep, principal: PrincipalDep
) -> AsyncIterable[ServerSentEvent]:
    """Server-sent events that tell an open console what to read again.

    Events: ``ready`` first (every topic's version), then ``change`` with a
    ``topic`` (``halts``, ``tickets``, ``drafts``, ``follows``, your own
    follows and the status of the strategies in them, or ``update``, the
    "Stonks is updating" banner) each time that topic
    moves, whoever moved it (this API, another tab, Telegram, the CLI, a
    breaker). ``prices``: the live prices that moved on your open pages, for
    the tickers you asked ``GET /api/live-prices`` for. ``beat`` every 3 s
    while nothing moves, so silence means the connection died. ``end`` (reason ``timeout``) after
    ``api.console_stream_seconds`` (a minute): open a new stream and compare
    its ``ready`` versions with the last ones seen.
    No other event carries a row: read the topic again with your own
    credential. One console shares one stream across its tabs; while the
    stream is down it polls instead: halts every 8 s, the rest every 20 to
    30 s."""
    poll = float(request.app.state.sse_poll_seconds)
    api = services.context.settings.api
    deadline = time.monotonic() + min(api.console_stream_seconds, api.sse_max_stream_seconds)

    shared: SharedVersions = request.app.state.console_versions
    cursor = Cursor()

    def read_shared() -> dict[ConsoleTopic, str]:
        with services.context.state() as state:
            return read_versions(state, update=services.deploys.banner_version())

    def versions(max_age: float) -> dict[ConsoleTopic, str]:
        common = shared.get(read_shared, max_age=max_age)
        with services.context.state() as state:
            return {**common, "follows": follows_version(state, principal.user_id)}

    def look() -> tuple[dict[ConsoleTopic, str], list[LivePriceView]]:
        return versions(poll / 2), services.live_prices.changes(principal, cursor)

    last = await run_in_threadpool(versions, 0)
    seq = 1
    yield ServerSentEvent(
        data=ConsoleEvent(
            versions={str(k): v for k, v in last.items()}, server_time=_now(), poll_seconds=poll
        ),
        event="ready",
        id=str(seq),
    )
    quiet_since = time.monotonic()
    while True:
        await anyio.sleep(poll)
        if await request.is_disconnected():
            return
        current, prices = await run_in_threadpool(look)
        for topic in changed_topics(last, current):
            seq += 1
            yield ServerSentEvent(
                data=ConsoleEvent(topic=topic, version=current[topic], server_time=_now()),
                event="change",
                id=str(seq),
            )
            quiet_since = time.monotonic()
        if prices:
            seq += 1
            yield ServerSentEvent(
                data=ConsoleEvent(prices=prices, server_time=_now()), event="prices", id=str(seq)
            )
            quiet_since = time.monotonic()
        last = current
        if time.monotonic() >= deadline:
            seq += 1
            yield ServerSentEvent(
                data=ConsoleEvent(server_time=_now(), reason="timeout"), event="end", id=str(seq)
            )
            return
        if time.monotonic() - quiet_since >= BEAT_SECONDS:
            seq += 1
            yield ServerSentEvent(data=ConsoleEvent(server_time=_now()), event="beat", id=str(seq))
            quiet_since = time.monotonic()


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
