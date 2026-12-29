"""The model scheduler (one call at a time, priorities, positions) and the
stream splitter for think and tool-call markup (CHAT-STREAM-6, CHAT-STREAM-8)."""

from __future__ import annotations

from sqlite3 import OperationalError

import anyio

from stonks.assistant.markup import StreamSplitter, parse_tool_block, split_text
from stonks.assistant.runtime.scheduler import ModelScheduler

from .chat_support import run


def test_one_slot_runs_in_priority_then_arrival_order():
    sched = ModelScheduler()
    order: list[str] = []

    async def worker(name: str, priority: str, hold: float) -> None:
        async with sched.slot(priority, owner=name):  # type: ignore[arg-type]
            order.append(name)
            await anyio.sleep(hold)

    async def go():
        async with anyio.create_task_group() as tg:
            tg.start_soon(worker, "first", "interactive", 0.2)
            await anyio.sleep(0.02)
            tg.start_soon(worker, "title", "title", 0)
            await anyio.sleep(0.02)
            tg.start_soon(worker, "briefing", "briefing", 0)
            await anyio.sleep(0.02)
            tg.start_soon(worker, "chat", "interactive", 0)

    run(go)
    assert order == ["first", "chat", "briefing", "title"]


def test_waiters_hear_their_position():
    sched = ModelScheduler()
    seen: list[int] = []

    async def go():
        async with anyio.create_task_group() as tg:

            async def hold():
                async with sched.slot("interactive", owner="a"):
                    await anyio.sleep(0.2)

            async def wait():
                async with sched.slot("interactive", on_position=seen.append, owner="b"):
                    pass

            tg.start_soon(hold)
            await anyio.sleep(0.02)
            tg.start_soon(wait)

    run(go)
    assert seen and seen[0] == 1


def _raises_once(seen: list[int]):
    def on_position(ahead: int) -> None:
        seen.append(ahead)
        if len(seen) == 1:
            raise OperationalError("database is locked")

    return on_position


def test_a_failed_position_write_never_costs_the_slot():
    """CHAT-FAIL-10: news of a place in the line that cannot be written is
    skipped. The waiter still gets its turn and the slot is free after it."""
    sched = ModelScheduler()
    seen: list[int] = []
    ran: list[str] = []

    async def go():
        async with anyio.create_task_group() as tg:

            async def hold():
                async with sched.slot("interactive", owner="a"):
                    await anyio.sleep(0.1)

            async def wait():
                async with sched.slot("interactive", on_position=_raises_once(seen), owner="b"):
                    ran.append("b")

            tg.start_soon(hold)
            await anyio.sleep(0.02)
            tg.start_soon(wait)
        assert sched.depth == 0
        with anyio.fail_after(1):
            async with sched.slot("interactive", owner="c"):
                ran.append("c")

    run(go)
    assert seen and ran == ["b", "c"]


def test_a_failed_position_write_of_another_person_never_fails_a_finished_turn():
    sched = ModelScheduler()
    positions: list[int] = []
    finished: list[str] = []

    def second_write_fails(ahead: int) -> None:
        positions.append(ahead)
        if len(positions) == 2:  # the news of the first turn's end
            raise OperationalError("database is locked")

    async def go():
        async with anyio.create_task_group() as tg:

            async def turn(name: str, on_position=None):
                async with sched.slot("interactive", on_position=on_position, owner=name):
                    await anyio.sleep(0.1)
                finished.append(name)

            tg.start_soon(turn, "a")
            await anyio.sleep(0.02)
            tg.start_soon(turn, "b")
            await anyio.sleep(0.02)
            tg.start_soon(turn, "c", second_write_fails)

    run(go)
    assert len(positions) >= 2 and finished == ["a", "b", "c"]


def test_a_title_gives_way_to_a_turn_of_the_opening_rush_too():
    """CHAT-FAIL-29 with CHAT-MKT-7: both kinds of a person's turn count."""
    sched = ModelScheduler()
    gave_way: list[bool] = []

    async def go():
        async with anyio.create_task_group() as tg:

            async def title():
                async with sched.slot("title", owner="a"):
                    with anyio.move_on_after(1):
                        await sched.until_interactive_waits()
                        gave_way.append(sched.interactive_waiting())

            async def rush():
                async with sched.slot("live_rush", owner="b"):
                    pass

            tg.start_soon(title)
            await anyio.sleep(0.02)
            tg.start_soon(rush)

    run(go)
    assert gave_way == [True]


def test_a_cancelled_waiter_leaves_the_line():
    sched = ModelScheduler()

    async def go():
        async with anyio.create_task_group() as tg:

            async def hold():
                async with sched.slot("interactive", owner="a"):
                    await anyio.sleep(0.2)

            tg.start_soon(hold)
            await anyio.sleep(0.02)
            with anyio.move_on_after(0.05):
                async with sched.slot("interactive", owner="b"):
                    raise AssertionError("never")
            assert sched.depth == 0
        # the slot is free again afterwards
        with anyio.fail_after(1):
            async with sched.slot("interactive", owner="c"):
                pass

    run(go)


def _feed(chunks: list[str]) -> tuple[str, str, list[str]]:
    s = StreamSplitter()
    pieces = [p for c in chunks for p in s.feed(c)] + s.end()
    text = "".join(p.text for p in pieces if p.kind == "text")
    reasoning = "".join(p.text for p in pieces if p.kind == "reasoning")
    return text, reasoning, list(s.blocks)


def test_think_tags_split_even_across_chunks():
    text, reasoning, _ = _feed(["<thi", "nk>why", " not</th", "ink>The answer."])
    assert reasoning == "why not" and text == "The answer."


def test_tool_markup_never_shows_as_text():
    text, _, blocks = _feed(
        ["Sure. <tool_", 'call>{"name": "get_bars", "arguments": {"ticker": "A"}}', "</tool_call>"]
    )
    assert text == "Sure. " and len(blocks) == 1
    assert parse_tool_block(blocks[0]) == ("get_bars", {"ticker": "A"})


def test_plain_less_than_is_kept():
    text, _, _ = _feed(["a < b and <b>bold</b>"])
    assert text == "a < b and <b>bold</b>"


def test_an_unclosed_block_is_dropped_at_the_end():
    text, _, blocks = _feed(['Hi <tool_call>{"name": "x"'])
    assert text == "Hi " and blocks


def test_split_text_whole():
    visible, reasoning, blocks = split_text("<think>r</think>v")
    assert (visible, reasoning, blocks) == ("v", "r", [])
