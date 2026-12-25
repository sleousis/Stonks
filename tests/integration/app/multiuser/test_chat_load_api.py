"""CHAT-PERF-15: five people send at once and the one model slot serves them
first in, first out, every waiter hears its place in line, and no turn waits
past the turn deadline. A scripted model and a fake tool bridge: no network."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from threading import Barrier, Event
from typing import Any

from stonks.accounts import Role
from stonks.assistant.fake import Script
from stonks.assistant.runtime.scheduler import ModelScheduler, PositionCallback, Priority
from tests.integration.app.multiuser.conftest import accept_documents, bearer
from tests.integration.app.multiuser.test_assistant_chat_api import (
    _chat,
    _send,
    _wait,
    _wire,
    model,  # noqa: F401 (fixture)
)
from tests.integration.auth.helpers import add_user

PEOPLE = 5
#: Small enough that a starved turn fails the test, large enough for a slow runner.
DEADLINE_SECONDS = 20.0


class RecordingScheduler(ModelScheduler):
    """The real scheduler, noting when each person joins the line and gets the slot."""

    def __init__(self) -> None:
        super().__init__()
        self.joined: list[tuple[str, float]] = []
        self.granted: list[tuple[str, float]] = []

    @asynccontextmanager
    async def slot(
        self,
        priority: Priority = "interactive",
        *,
        on_position: PositionCallback | None = None,
        owner: str = "",
    ) -> AsyncIterator[None]:
        if priority == "interactive":
            self.joined.append((owner, time.monotonic()))
        async with super().slot(priority, on_position=on_position, owner=owner):
            if priority == "interactive":
                self.granted.append((owner, time.monotonic()))
            yield


def _traders(settings, auth) -> list[dict[str, Any]]:
    out = []
    for i in range(PEOPLE):
        uid = add_user(settings.state.path, f"load{i}@example.com", Role.TRADER)
        accept_documents(settings, uid)
        out.append({"id": uid, "headers": bearer(auth, uid, Role.TRADER, ["read", "trade"])})
    return out


def _queued_positions(app, cid: str) -> list[int]:
    return [
        w["value"]["ahead"]
        for w in _wire(app, cid)
        if w.get("name") == "stonks.status"
        and w["value"].get("phase") == "queued"
        and w["value"].get("ahead", 0) > 0
    ]


def test_chat_perf_15_five_people_at_once_fifo_positions_and_no_starved_turn(
    app,
    client,
    settings,
    auth,
    model,  # noqa: F811 (fixture)
):
    services = app.state.services
    services.context.settings.assistant.turn_deadline_seconds = DEADLINE_SECONDS
    scheduler = RecordingScheduler()
    services.assistant_chat.runtime.scheduler = scheduler
    hold = Event()
    model.turns = [Script(text="first answer", gate=hold)] + [
        Script(text=f"answer {i}", delay=0.05) for i in range(1, PEOPLE)
    ]
    people = _traders(settings, auth)
    chats = [_chat(client, p["headers"]) for p in people]
    barrier = Barrier(PEOPLE)

    def send(i: int) -> dict[str, Any]:
        barrier.wait()
        resp = _send(client, people[i]["headers"], chats[i], f"question {i}", f"c-load000{i}")
        assert resp.status_code == 202, resp.text
        return resp.json()

    with ThreadPoolExecutor(PEOPLE) as pool:
        sent = list(pool.map(send, range(PEOPLE)))
    # everyone is in: one call holds the slot and four wait in line
    end = time.monotonic() + 10
    while (len(scheduler.joined) < PEOPLE or scheduler.depth < PEOPLE - 1) and (
        time.monotonic() < end
    ):
        time.sleep(0.02)
    assert len(scheduler.joined) == PEOPLE and scheduler.depth == PEOPLE - 1
    hold.set()
    for body in sent:
        _wait(app, body["turn"]["id"], timeout=DEADLINE_SECONDS)

    # first in, first out: the slot went to people in the order they joined
    assert [o for o, _ in scheduler.granted] == [o for o, _ in scheduler.joined]
    # no turn waited past the deadline, and every one was answered
    joined = dict(scheduler.joined)
    for owner, at in scheduler.granted:
        assert at - joined[owner] < DEADLINE_SECONDS
    for body in sent:
        row = services.assistant_chat.store.turn(body["turn"]["id"])
        assert row is not None and row.outcome == "answered", row
    # each waiter heard its place, counting down by one to the front
    by_owner = {p["id"]: cid for p, cid in zip(people, chats, strict=True)}
    order = [o for o, _ in scheduler.joined]
    for place, owner in enumerate(order):
        heard = _queued_positions(app, by_owner[owner])
        assert heard == list(range(place, 0, -1)), (place, heard)
