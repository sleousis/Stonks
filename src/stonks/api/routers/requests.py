"""Did a write reach Stonks? (REQ-UX-RESIL-9)

A POST that failed with a network error is never sent again on its own.
The console reads ``GET /api/requests/{key}`` with the request's
``Idempotency-Key`` instead, and tells the person what happened: the kept
answer when Stonks got it, ``running`` while it still runs, or ``unknown``
when Stonks never got it (or it failed and changed nothing). Read only:
nothing is replayed or run here.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from stonks.api.deps import PrincipalDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.idempotency import MAX_KEY_LENGTH, IdempotencyStore, Stored
from stonks.auth import Permission

router = APIRouter(
    prefix="/api/requests",
    tags=["requests"],
    responses=PROBLEM_RESPONSES,
    route_class=SafeJSONRoute,
)


class RequestOutcome(BaseModel):
    """What became of one POST, looked up by its ``Idempotency-Key``."""

    state: Literal["done", "running", "unknown"]
    #: The HTTP status Stonks answered with, when ``done``.
    status: int | None = None
    #: The answer's JSON body, when ``done`` and it was JSON.
    body: Any | None = None


def _json_body(stored: Stored) -> Any | None:
    kind = (stored.content_type or "").split(";")[0].strip().lower()
    if not stored.body or not (kind == "application/json" or kind.endswith("+json")):
        return None
    try:
        return json.loads(stored.body)
    except ValueError:
        return None


@router.get(
    "/{key}",
    response_model=RequestOutcome,
    operation_id="getRequestOutcome",
    summary="What became of a POST, by its Idempotency-Key",
    dependencies=needs(Permission.READ),
)
async def request_outcome(key: str, request: Request, principal: PrincipalDep) -> RequestOutcome:
    """The kept answer of your POST that carried this ``Idempotency-Key``
    (``done`` with its ``status`` and JSON ``body``), ``running`` while it
    still runs, or ``unknown`` when Stonks never got it or it changed
    nothing. Only your own requests are found. Answers are kept for
    ``[api] idempotency_hours``."""
    if not (0 < len(key) <= MAX_KEY_LENGTH and key.isascii() and key.isprintable()):
        raise HTTPException(
            status_code=400, detail=f"the key must be 1-{MAX_KEY_LENGTH} printable characters"
        )
    store: IdempotencyStore | None = getattr(request.app.state, "idempotency", None)
    if store is None:
        return RequestOutcome(state="unknown")
    found = await run_in_threadpool(store.outcome, principal.user_id, key)
    if found is None:
        return RequestOutcome(state="unknown")
    if found == "running":
        return RequestOutcome(state="running")
    return RequestOutcome(state="done", status=found.status, body=_json_body(found))


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router, "token"),)
