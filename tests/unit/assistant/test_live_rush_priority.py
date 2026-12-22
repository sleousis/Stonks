"""CHAT-MKT-7: during the pre-open rush, turns that touch a live portfolio
go ahead of other chat turns, and every waiter still hears its position."""

from __future__ import annotations

from datetime import UTC, datetime

import anyio

from stonks.assistant.runtime.scheduler import ModelScheduler
from stonks.production.trading_moments import in_pre_open_rush
from stonks.scheduling.calendar import get_calendar

from .chat_support import run


def test_a_live_rush_turn_goes_ahead_of_other_chat_turns_and_hears_its_place():
    sched = ModelScheduler()
    order: list[str] = []
    places: dict[str, list[int]] = {"chat": [], "live": []}

    async def worker(name: str, priority: str, hold: float) -> None:
        on = places[name].append if name in places else None
        async with sched.slot(priority, on_position=on, owner=name):  # type: ignore[arg-type]
            order.append(name)
            await anyio.sleep(hold)

    async def go():
        async with anyio.create_task_group() as tg:
            tg.start_soon(worker, "first", "interactive", 0.2)
            await anyio.sleep(0.02)
            tg.start_soon(worker, "chat", "interactive", 0)
            await anyio.sleep(0.02)
            tg.start_soon(worker, "live", "live_rush", 0)

    run(go)
    assert order == ["first", "live", "chat"]
    assert places["live"][0] == 1 and places["chat"][:2] == [1, 2]


def test_the_pre_open_rush_runs_from_the_submit_window_to_the_end_of_the_auction():
    nyse = get_calendar("XNYS")
    # the window opens 20 minutes before the 09:30 open (14:30 UTC in December)
    assert not in_pre_open_rush(nyse, datetime(2026, 12, 16, 14, 5, tzinfo=UTC), 20)
    assert in_pre_open_rush(nyse, datetime(2026, 12, 16, 14, 15, tzinfo=UTC), 20)
    assert in_pre_open_rush(nyse, datetime(2026, 12, 16, 14, 40, tzinfo=UTC), 20)
    assert not in_pre_open_rush(nyse, datetime(2026, 12, 16, 14, 50, tzinfo=UTC), 20)
    assert not in_pre_open_rush(nyse, datetime(2026, 12, 25, 14, 20, tzinfo=UTC), 20)
