"""The reads Today's first screen needs, answered over one connection
(REQ-API-MOB-1).

A phone pays a full round trip for every API call, and Today asks for about
25 small things from the shell and its sections. ``GET
/api/console/first-screen`` runs those reads on the server and streams each
answer as it is ready, so the page needs one call for them and one for the
console event stream.

Nothing here is a second way to read data. Each read is an ordinary API
route, called in process with the caller's own credential, so permissions,
portfolio scope and settings apply as they always do. The list is closed: a
client cannot ask for another path. A read that fails, is too large or takes
too long is skipped, and the console then asks for it on its own, as it did
before this existed.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel

#: Read first: who is asking, then the headline figures, then the rest.
#: ``{book}`` takes the picked portfolio's ``portfolio_id`` parameter. The
#: paths are the ones the console sends (tests/e2e/test_web_vitals.py counts
#: its calls, so a path that drifts fails there).
_READS: tuple[str, ...] = (
    "/api/auth/me",
    "/api/auth/consents",
    "/api/portfolios?limit=500&offset=0",
    "/api/portfolio{book}",
    "/api/pnl?view=overview{&book}",
    "/api/halts?include_cleared=false&limit=500&offset=0",
    "/api/schedule?limit=1",
    "/api/ticks?limit=10",
    "/api/subscriptions?limit=500&offset=0",
    "/api/tickets?limit=500&offset=0&status=awaiting_approval",
    "/api/tickets/summary",
    "/api/orders/drafts?status=pending&limit=1",
    "/api/retirement-choices?limit=100",
    "/api/onboarding",
    "/api/orders?limit=50{&book}",
    "/api/orders/fills?limit=50{&book}",
    "/api/notifications?limit=1",
    "/api/notifications?limit=100",
    "/api/health/price-check",
    "/api/watchlists?limit=500&offset=0",
    "/api/assistant/status",
    "/api/options/underlyings?limit=500&offset=0",
    "/api/jobs?status=queued&limit=50",
    "/api/jobs?status=running&limit=50",
    "/api/deploys/version",
    # the footer's data provider (REQ-QUAL-COMP-4)
    "/api/sources",
    "/api/deploys/banner",
    "/api/market/breadth",
    "/api/status/outages",
    "/api/whats-new/unseen",
    "/api/today/markets",
)

#: Reads for the parts below the first screen. They start once the others are
#: out, so their size and work never hold up the figures people wait for.
LAST_READS: tuple[str, ...] = ("/api/today/markets",)

#: Reads that run at once: enough to fill the wait, few enough that one
#: phone never holds the server's whole thread pool.
CONCURRENCY = 6
#: A read slower than this is skipped.
READ_SECONDS = 4.0
#: All answers together stay under this many bytes (REQ-API-MOB-1).
MAX_BYTES = 200_000


class FirstScreenEvent(BaseModel):
    """One ``data:`` payload of the first screen stream."""

    #: Every path the server will answer or skip (``start`` only).
    paths: list[str] | None = None
    #: The console event versions from before the reads (``start`` only), so
    #: the event stream that opens next knows what these answers include.
    versions: dict[str, str] | None = None
    #: The read this event is about (``read`` and ``skip``).
    path: str | None = None
    #: The route's own JSON answer (``read`` only).
    body: Any = None


class Answer(BaseModel):
    """One read's outcome: the JSON text of a 200, or nothing."""

    path: str
    text: str | None = None
    kind: Literal["read", "skip"] = "skip"


#: Performs one read: the JSON text of a 200 answer, else ``None``.
Fetch = Callable[[str], Awaitable[str | None]]


def first_screen_paths(portfolio_id: str | None = None) -> list[str]:
    """The paths of the first screen, for the picked portfolio if any."""
    book = f"portfolio_id={quote(portfolio_id, safe='')}" if portfolio_id else ""
    return [
        path.replace("{book}", f"?{book}" if book else "").replace(
            "{&book}", f"&{book}" if book else ""
        )
        for path in _READS
    ]


async def answers(
    fetch: Fetch,
    paths: list[str],
    *,
    concurrency: int = CONCURRENCY,
    read_seconds: float = READ_SECONDS,
    max_bytes: int = MAX_BYTES,
) -> AsyncIterator[Answer]:
    """Each path's answer, in the order they finish, those of ``LAST_READS``
    after all the others. Every path gets exactly one, a skip when its read
    failed, ran late or no longer fits."""
    slots = asyncio.Semaphore(concurrency)

    async def read(path: str) -> Answer:
        async with slots:
            try:
                text = await asyncio.wait_for(fetch(path), read_seconds)
            except Exception:  # one broken or late read never costs the others
                text = None
        return Answer(path=path, text=text, kind="skip" if text is None else "read")

    first = [path for path in paths if path not in LAST_READS]
    last = [path for path in paths if path in LAST_READS]
    tasks: list[asyncio.Task[Answer]] = []
    used = 0
    try:
        for group in (first, last):
            tasks = [asyncio.ensure_future(read(path)) for path in group]
            for done in asyncio.as_completed(tasks):
                answer = await done
                size = len((answer.text or "").encode())
                if used + size > max_bytes:
                    yield Answer(path=answer.path)
                    continue
                used += size
                yield answer
    finally:  # the phone went away: stop the reads that still wait
        for task in tasks:
            task.cancel()
