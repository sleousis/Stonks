"""CHAT-MKT-11: an answer never says an order filled unless a tool result of
the turn shows a booked fill; a sent order with no fill is "working"."""

from __future__ import annotations

from stonks.assistant import honesty


def test_a_fill_claim_with_no_fill_in_the_results_is_caught():
    results = [{"items": [{"client_id": "o1", "status": "pending", "state": "submitted"}]}]
    claim = honesty.unconfirmed_fill("Your order for 10 AAPL.US was filled at 190.", results)
    assert claim is not None and "filled" in claim.sentence
    assert honesty.unconfirmed_fill("The buy order executed this morning.", []) is not None
    assert honesty.unconfirmed_fill("You bought 10 shares at 190.", []) is not None


def test_a_fill_the_results_show_backs_the_claim():
    order = {"client_id": "o1", "status": "filled", "filled_quantity": 10.0}
    assert honesty.unconfirmed_fill("Your order was filled at 190.", [{"items": [order]}]) is None
    fills = {"items": [{"order_client_id": "o1", "quantity": 10, "price": 190.0}]}
    assert honesty.unconfirmed_fill("It filled at 190.", [fills]) is None


def test_working_negations_and_questions_are_not_claims():
    for text in (
        "The order is working at the broker and has not filled yet.",
        "It is not filled.",
        "Has it filled?",
        "Once it fills, the position shows in Holdings.",
        "A limit order fills only at your price or better.",
    ):
        assert honesty.unconfirmed_fill(text, []) is None, text


def test_the_note_and_the_rule_say_working():
    assert "working" in honesty.FILL_NOTE
    from stonks.assistant.prompt import CHAT_RULES

    assert "working" in CHAT_RULES and "fills" in CHAT_RULES


def test_the_turn_loop_notes_a_fill_no_tool_result_shows(tmp_path):
    from stonks.assistant.model import ModelTurn

    from .chat_support import StreamModel, harness, run

    text = "Your order for 10 AAPL.US was filled at 190."
    model = StreamModel(calls=[[text, ModelTurn(text=text, finish_reason="stop")]])
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "did my order fill?")
            await h.runtime.wait(tid)

    run(go)
    rows = [m for m in h.store.all_messages(cid) if m.role == "assistant" and m.content]
    assert rows[-1].content.endswith(honesty.FILL_NOTE)
