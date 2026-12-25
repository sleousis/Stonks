"""The app's events, read into what a person sees. The frames are the
golden ones the server and the console are tested with, so all three read
the same contract (REQ-API-CLI-19, REQ-API-CLI-21)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from stonks.terminal.events import (
    Card,
    Changed,
    Ended,
    Found,
    Item,
    Note,
    Order,
    OrderChanged,
    Person,
    Queue,
    Reset,
    Said,
    SaidEnd,
    Step,
    Titled,
    TurnReader,
    card_of,
)

GOLDEN = Path(__file__).parents[2] / "fixtures" / "assistant" / "agui"


def wire(name: str) -> list[dict[str, Any]]:
    """The frames of one file, without their numbers: each file starts at 1."""
    frames = json.loads((GOLDEN / f"{name}.json").read_text(encoding="utf-8"))["wire"]
    return [{k: v for k, v in frame.items() if k != "seq"} for frame in frames]


def read(*events: dict[str, Any], reader: TurnReader | None = None) -> list[Item]:
    reader = reader or TurnReader()
    return [item for event in events for item in reader.read(event)]


def custom(name: str, value: Any, **more: Any) -> dict[str, Any]:
    return {"type": "CUSTOM", "name": f"stonks.{name}", "value": value, **more}


def ended(items: list[Item]) -> Ended:
    [end] = [i for i in items if isinstance(i, Ended)]
    return end


def test_a_plain_turn_is_said_and_ends() -> None:
    items = read(*wire("sequence_plain_turn"))
    assert "".join(i.text for i in items if isinstance(i, Said)).startswith("Hello.")
    assert any(isinstance(i, SaidEnd) for i in items)
    end = ended(items)
    assert (end.state, end.note) == ("answered", "")


def test_a_tool_step_is_one_item_once_it_is_over() -> None:
    items = read(*wire("sequence_tool_read"))
    [step] = [i for i in items if isinstance(i, Step)]
    assert step.label and step.status == "done"
    assert step.seconds is not None


def test_a_failed_step_says_why() -> None:
    [step] = read(
        custom(
            "tool_meta",
            {
                "toolCallId": "c1",
                "tool": "get_news",
                "label": "News",
                "badge": "reads",
                "status": "failed",
                "reason": "the vendor did not answer",
                "argsSummary": "AAPL.US",
                "durationMs": 1500,
            },
        )
    )
    assert step == Step(
        "c1", "get_news", "News", "AAPL.US", "failed", "the vendor did not answer", "", 1.5, False
    )


def test_a_running_step_moves_the_status_only() -> None:
    reader = TurnReader()
    assert read(*wire("status_tool"), reader=reader) == []
    assert reader.status == "Read portfolio"


def test_an_event_sent_again_is_read_once() -> None:
    event = {"type": "TEXT_MESSAGE_CONTENT", "messageId": 1, "delta": "a", "seq": 7}
    reader = TurnReader()
    assert read(event, event, reader=reader) == [Said("a")]
    assert reader.seq == 7


def test_a_confirmation_is_a_card_that_waits_for_the_console() -> None:
    end = ended(read(*wire("sequence_confirm")))
    assert end.state == "waiting"
    [card] = end.cards
    assert isinstance(card, Card)
    assert (card.kind, card.title) == ("confirm", "Price alert")
    assert ("Instrument", "AAPL.US") in card.lines


def test_a_confirmation_never_has_choices_to_type() -> None:
    choices = [{"id": "yes", "label": "Yes"}]
    raw = {"id": "i", "reason": "confirm", "payload": {"label": "Buy", "choices": choices}}
    assert card_of(raw, "t").choices == ()
    assert card_of({**raw, "reason": "from_the_future"}, "t").choices == ()


def test_a_question_carries_its_choices() -> None:
    end = ended(read(*wire("interrupt_question")))
    [card] = end.cards
    assert card.kind == "question"
    assert card.title == "Which listing do you mean?"
    assert [(c.id, c.label, c.detail) for c in card.choices] == [
        ("SAP.XETRA", "SAP SE", "XETRA, EUR"),
        ("SAP.US", "SAP SE ADR", "NYSE, USD"),
    ]


def test_a_suggested_order_is_never_called_placed() -> None:
    items = read(*wire("sequence_suggest_order"))
    [order] = [i for i in items if isinstance(i, Order)]
    assert (order.stamp, order.side, order.quantity, order.ticker) == (
        "PAPER",
        "buy",
        "10",
        "AAPL.US",
    )
    assert (order.kind, order.limit) == ("limit", "190.50 USD")
    assert order.status == "pending"


def test_an_order_keeps_what_the_console_ticket_says() -> None:
    [order] = read(*wire("suggested_order"))
    assert isinstance(order, Order)
    assert order.last_close == "191.20 USD"
    assert order.value == "1,905.00 USD (1,752.60 EUR)"
    assert (order.passed, order.failed) == (True, ())
    assert order.halt == "none"
    risk = {"passed": False, "checks": [{"name": "a", "ok": True}, {"name": "b", "ok": False}]}
    raw = {"draftId": "d", "orderType": "market", "limit": None, "haltStatus": "unknown"}
    [order] = read(custom("suggested_order", {**raw, "risk": risk}))
    assert isinstance(order, Order)
    assert (order.kind, order.limit, order.halt) == ("market", "", "unknown")
    assert (order.passed, order.failed) == (False, ("b",))
    [order] = read(custom("suggested_order", {"draftId": "d"}))
    assert isinstance(order, Order)
    assert (order.kind, order.passed, order.halt) == ("", None, "unknown")


def test_a_setting_changed_elsewhere_is_said() -> None:
    assert read(custom("conversation", {"title": "Risk"})) == [Titled("Risk")]
    assert read(custom("conversation", {"thinking": True})) == []
    assert read(custom("conversation", {"model": None})) == [Changed()]
    switched = {"kind": "portfolio_changed", "data": {"portfolio": "Main", "stamp": "LIVE"}}
    assert read(custom("notice", switched)) == [
        Note("Portfolio changed to Main LIVE."),
        Changed(),
    ]


def test_an_order_status_that_moves() -> None:
    assert read(*wire("order_status")) == [OrderChanged("odr_5f2a", "approved")]


def test_stopping_says_what_stands() -> None:
    end = ended(read(*wire("sequence_stopped")))
    assert (end.state, end.note) == ("stopped", "Stopped. Nothing changed.")
    change = custom(
        "outcome", {"changes": [{"summary": "Created watchlist Tech"}], "suggestedOrders": 0}
    )
    finish = {"type": "RUN_FINISHED", "outcome": "success", "result": {"ending": "stopped"}}
    end = ended(read(change, finish))
    assert end.note == "Stopped. 1 change stands: Created watchlist Tech."
    assert end.changes == ("Created watchlist Tech",)


def test_an_answer_cut_short_is_not_a_full_answer() -> None:
    end = ended(read(*wire("done_length")))
    assert (end.state, end.note) == ("incomplete", "Cut off at the length limit.")


def test_an_error_keeps_its_plain_sentence() -> None:
    end = ended(read(*wire("error")))
    assert (end.state, end.code) == ("failed", "model_offline")
    assert end.note == "The model server is not running."


def test_a_pause_for_an_update_is_not_the_end_of_the_answer() -> None:
    assert ended(read(*wire("paused"))).state == "paused"


def test_figures_are_counted_and_the_unchecked_ones_named() -> None:
    end = ended(read(*wire("grounding"), *wire("done")))
    assert end.figures is not None
    assert end.figures.checked == 1
    assert end.figures.unchecked[0] == "12%"
    assert end.figures.not_done == ("I created an alert",)


def test_old_prices_are_said() -> None:
    stale = {"kind": "prices", "day": "2026-12-10", "sessions": 2}
    end = ended(read(custom("grounding", {"figures": [], "stale": stale}), *wire("done")))
    assert end.figures is not None
    assert end.figures.stale == "Prices as of 2026-12-10 close, 2 sessions old."
    end = ended(read(custom("grounding", {"figures": [], "stale": None}), *wire("done")))
    assert end.figures is None


def test_a_message_from_another_device_is_shown() -> None:
    [person] = read(*wire("user_message"))
    assert isinstance(person, Person)
    assert person.text == "How is my paper book doing?"


def test_the_queue_and_a_reset() -> None:
    [queue] = read(*wire("queue"))
    assert isinstance(queue, Queue)
    assert [i.text for i in queue.items] == ["and the risk?", "other chat waits"]
    assert queue.items[1].other == "Lab runs"
    assert read(*wire("reset")) == [Reset("buffer_expired")]


def test_a_widget_keeps_its_table_and_its_page() -> None:
    [found] = read(*wire("widget"))
    assert isinstance(found, Found)
    assert found.markdown.startswith("| Ticker |")
    assert found.link == "/portfolio?id=pf_default"
    assert found.stamp == "PAPER"


def test_notices_are_plain_sentences() -> None:
    assert read(*wire("notice")) == [
        Note("This is not financial advice. You approve every order yourself.")
    ]
    claim = custom("notice", {"kind": "order_claim", "data": {}})
    assert read(claim) == [
        Note("No order was placed. The assistant cannot place orders.", strong=True)
    ]
    assert read(*wire("notice_standing_changes")) == [
        Note("2 changes from the earlier version still stand.")
    ]
    saved = custom("notice", {"kind": "memory_saved", "data": {"id": 1}})
    assert read(saved) == [Note("Saved to memory.")]
    assert read(custom("notice", {"kind": "from_the_future", "data": {}})) == []


def test_the_status_line_says_what_runs() -> None:
    reader = TurnReader()
    for phase, extra, words in [
        ("queued", {"ahead": 2}, "Waiting for the model, 2 ahead"),
        ("loading_model", {"model": "Qwen3 14B"}, "Loading Qwen3 14B into memory"),
        ("thinking", {}, "Thinking"),
        ("tool", {"label": "Pulling prices for AAPL.US"}, "Pulling prices for AAPL.US"),
        ("writing", {}, "Writing"),
        ("a_new_phase", {}, "Thinking"),
    ]:
        reader.read(custom("status", {"phase": phase, "startedAt": 1, **extra}))
        assert reader.status == words


def test_every_text_is_cleaned() -> None:
    esc = "\x1b]0;owned\x07"
    events = [
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": 1, "delta": "a\x1b[2"},
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": 1, "delta": "Jb"},
        custom("tool_meta", {"toolCallId": "1", "label": f"N{esc}ews", "status": "done"}),
        custom("user_message", {"text": f"h{esc}i"}),
        custom("widget", {"kind": "table", "fallbackMarkdown": f"| a{esc} |"}),
        custom("suggested_order", {"draftId": "d", "ticker": f"A{esc}B", "stamp": "LIVE"}),
        {"type": "RUN_ERROR", "message": f"no{esc}pe", "code": "x"},
    ]
    assert "\x1b" not in repr(read(*events)).replace("\\x1b", "\x1b")


@pytest.mark.parametrize("path", sorted(GOLDEN.glob("*.json")), ids=lambda p: p.stem)
def test_every_golden_frame_can_be_read(path: Path) -> None:
    read(*wire(path.stem))


def test_a_broken_or_unknown_event_is_skipped() -> None:
    assert read({"type": "NEW"}, custom("tool_meta", None), custom("queue", "x"), {}) == []
    assert read({"type": "RUN_FINISHED"})[0] == Ended(state="answered")
