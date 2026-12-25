"""Each turn records its share of unverified numbers and its flagged action
claims (CHAT-OBS-16), so a metric review can pair usage with them
(CHAT-OBS-17)."""

from __future__ import annotations

from stonks.assistant.model import ModelTurn, ToolCall

from .chat_support import StreamModel, harness, run


def _answer(text: str) -> list[object]:
    return [text, ModelTurn(text=text, finish_reason="stop")]


def _read_portfolio() -> list[object]:
    call = ToolCall("c1", "get_portfolio", {})
    return [ModelTurn(text="", tool_calls=(call,), finish_reason="tool_calls")]


def _turn(h, cid, text="go"):
    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, text)
            await h.runtime.wait(tid)
        return tid

    tid = run(go)
    turn = h.store.turn(tid)
    assert turn is not None
    return turn


def test_a_flagged_claim_is_counted_on_the_turn(tmp_path):
    model = StreamModel(
        calls=[
            _answer("I am now starting a research session on the draft."),
            _answer("The research session is now running."),
        ]
    )
    h = harness(tmp_path, model)
    turn = _turn(h, h.conversation())
    # the first answer and the retry both claimed it
    assert turn.extra["claims_flagged"] == 2


def test_a_clean_answer_flags_nothing(tmp_path):
    h = harness(tmp_path, StreamModel(calls=[_answer("Your cash is in the portfolio page.")]))
    turn = _turn(h, h.conversation())
    assert turn.extra["claims_flagged"] == 0
    # an answer with no figure has nothing to check, so it adds no share
    # to the average (CHAT-OBS-2)
    assert turn.extra["grounding_outcome"] == "no_figures"
    assert turn.extra["unverified_share"] is None


def test_the_share_of_unverified_numbers_is_stored(tmp_path):
    model = StreamModel(
        calls=[_read_portfolio(), _answer("Your cash is 1000 and your value is 4321.")]
    )
    h = harness(tmp_path, model)
    turn = _turn(h, h.conversation())
    # 1000 came from the tool, 4321 from nowhere
    assert turn.extra["grounding_outcome"] == "flagged"
    assert turn.extra["unverified_share"] == 0.5


def test_figures_from_tools_are_grounded(tmp_path):
    model = StreamModel(calls=[_read_portfolio(), _answer("Your cash is 1000.")])
    h = harness(tmp_path, model)
    turn = _turn(h, h.conversation())
    assert turn.extra["grounding_outcome"] == "ok"
    assert turn.extra["unverified_share"] == 0.0
