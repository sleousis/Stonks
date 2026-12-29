"""The loop of a chat turn: ask, run the tools, ask again.

It knows no product rule and imports nothing of Stonks. What a step may see,
what a tool may do and how a turn ends belong to the :class:`Steps` it runs.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class Reply(Protocol):
    """What the model said in one step."""

    @property
    def tool_calls(self) -> Sequence[object]: ...


class Steps[R: Reply](Protocol):
    async def ready(self, step: int) -> bool:
        """Get ready for a step. False when the turn has ended."""
        ...

    def opened(self, step: int) -> None: ...

    def closed(self, step: int) -> None: ...

    async def ask(self, step: int) -> R | None:
        """The model's reply, or None when the turn ended instead."""
        ...

    async def act(self, reply: R) -> bool:
        """Run the reply's tool calls. False when the turn has ended."""
        ...

    def ask_again(self, reply: R, *, last_step: bool) -> bool:
        """Whether an answer goes back to the model once more."""
        ...

    async def finish(self, reply: R) -> None:
        """End the turn with this answer."""
        ...

    async def out_of_steps(self) -> None: ...


async def run_steps[R: Reply](steps: Steps[R], max_steps: int) -> None:
    for step in range(1, max_steps + 1):
        if not await steps.ready(step):
            return
        steps.opened(step)
        goes_on = await _one(steps, step, last_step=step == max_steps)
        steps.closed(step)
        if not goes_on:
            return
    await steps.out_of_steps()


async def _one[R: Reply](steps: Steps[R], step: int, *, last_step: bool) -> bool:
    reply = await steps.ask(step)
    if reply is None:
        return False
    if reply.tool_calls:
        return await steps.act(reply)
    if steps.ask_again(reply, last_step=last_step):
        return True
    await steps.finish(reply)
    return False
