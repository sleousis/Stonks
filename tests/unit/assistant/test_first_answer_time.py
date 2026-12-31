"""How long a chat turn takes to its first text (the model picker shows it
as the thinking wait of a model on this server)."""

from __future__ import annotations

import anyio

from stonks.assistant.model import ModelTurn, ReasoningDelta
from stonks.assistant.store import ConversationStore
from stonks.store.state import SqliteState

from .chat_support import StreamModel, harness, run, until


def test_a_turn_stores_the_time_to_its_first_text_not_to_its_first_thought(tmp_path):
    """The wait behind another answer is not the model's own time."""
    model = StreamModel(
        calls=[[ReasoningDelta("hm"), ("sleep", 0.4), "Hello.", ModelTurn("Hello.")]]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            async with h.runtime.scheduler.slot("interactive"):
                tid, _ = h.start(cid)
                await until(lambda: h.runtime.scheduler.depth)
                await anyio.sleep(3.0)
            await h.runtime.wait(tid)

    run(go)
    # what the picker reads
    stored = ConversationStore(lambda: SqliteState(tmp_path / "state.sqlite"))
    (seconds,) = stored.first_answer_seconds("fake", thinking=False)
    assert 0.35 <= seconds < 2.9
