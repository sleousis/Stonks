"""Today's first reads over one connection (REQ-API-MOB-1). See
:mod:`stonks.app.first_screen`."""

from __future__ import annotations

import json
from collections.abc import AsyncIterable

import httpx2
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.sse import EventSourceResponse, ServerSentEvent

from stonks.api.deps import OptionalPrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.api.slow_reads import AGE_HEADER
from stonks.app.console_events import read_versions
from stonks.app.first_screen import READ_SECONDS, FirstScreenEvent, answers, first_screen_paths
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/console",
    tags=["console"],
    responses=PROBLEM_RESPONSES,
)

#: What a read keeps of the caller's request: the credential, and the host
#: the host check compares.
_FORWARDED = ("authorization", "cookie", "host")


@router.get(
    "/first-screen",
    response_class=EventSourceResponse,
    operation_id="streamFirstScreen",
    dependencies=needs(Permission.READ),
)
async def stream_first_screen(
    request: Request,
    services: ServicesDep,
    principal: OptionalPrincipalDep,
    portfolio_id: str | None = None,
) -> AsyncIterable[ServerSentEvent]:
    """Server-sent events with everything Today's first screen reads, over
    one connection.

    Events: ``start`` first (the paths that follow and the console event
    versions), then for each path either ``read`` (``path`` and the route's
    own JSON ``body``) or ``skip`` (ask for that path yourself), as each one
    finishes, then ``end``. ``portfolio_id`` picks the portfolio, the
    default one without it. Each path is the ordinary route, read with your
    own credential. All bodies together stay under 200 KB, and a read that
    takes longer than 4 s is skipped."""

    def versions() -> dict[str, str]:
        with services.context.state() as state:
            now = read_versions(
                state,
                update=services.deploys.banner_version(),
                user_id=principal.user_id if principal else None,
            )
            return {str(k): v for k, v in now.items()}

    paths = first_screen_paths(portfolio_id)
    before = await run_in_threadpool(versions)
    yield ServerSentEvent(data=FirstScreenEvent(paths=paths, versions=before), event="start")

    headers = {k: v for k in _FORWARDED if (v := request.headers.get(k)) is not None}
    peer = (request.client.host, request.client.port) if request.client else ("", 0)
    transport = httpx2.ASGITransport(app=request.app, client=peer, raise_app_exceptions=False)
    async with httpx2.AsyncClient(
        transport=transport,
        base_url=str(request.base_url),
        headers=headers,
        timeout=READ_SECONDS,
    ) as client:

        async def fetch(path: str) -> str | None:
            answer = await client.get(path)
            # An older answer of a slow read says so in a header the stream
            # cannot carry, so the console asks for that read itself.
            fresh = answer.status_code == 200 and AGE_HEADER not in answer.headers
            return answer.text if fresh else None

        async for answer in answers(fetch, paths):
            body = json.loads(answer.text) if answer.text is not None else None
            yield ServerSentEvent(
                data=FirstScreenEvent(path=answer.path, body=body), event=answer.kind
            )
    yield ServerSentEvent(data=FirstScreenEvent(), event="end")


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
