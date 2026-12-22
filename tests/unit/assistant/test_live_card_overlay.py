"""CHAT-MKT-10: a stored suggested-order card says "waiting for today's
trading run" only while a run is writing, so the line goes once it ends."""

from __future__ import annotations

from stonks.app.assistant_chat_build import live_cards


def _meta(*cards: dict[str, object]) -> dict[str, object]:
    return {"suggestedOrders": list(cards), "other": 1}


def test_a_pending_card_waits_only_while_a_run_writes() -> None:
    meta = _meta({"draftId": "d1", "status": "pending", "waitingForTradingRun": True})
    assert live_cards(meta, running=False)["suggestedOrders"][0]["waitingForTradingRun"] is False
    meta = _meta({"draftId": "d1", "status": "pending", "waitingForTradingRun": False})
    assert live_cards(meta, running=True)["suggestedOrders"][0]["waitingForTradingRun"] is True


def test_a_decided_card_never_waits() -> None:
    meta = _meta({"draftId": "d1", "status": "placed", "waitingForTradingRun": True})
    assert live_cards(meta, running=True)["suggestedOrders"][0]["waitingForTradingRun"] is False


def test_other_meta_and_the_stored_dict_stay_as_they_were() -> None:
    card = {"draftId": "d1", "status": "pending", "waitingForTradingRun": True}
    meta = _meta(card)
    out = live_cards(meta, running=False)
    assert out["other"] == 1
    assert card["waitingForTradingRun"] is True
    assert live_cards({"x": 1}, running=True) == {"x": 1}
