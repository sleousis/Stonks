"""Steps, tables, orders and cards as lines (REQ-API-CLI-19, REQ-API-CLI-21)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from stonks.terminal import cards
from stonks.terminal.events import (
    Card,
    Choice,
    Ended,
    Figures,
    Found,
    Item,
    Note,
    Order,
    OrderChanged,
    Person,
    Queue,
    QueueItem,
    Said,
    SaidEnd,
    Step,
)
from stonks.terminal.layout import Line, cells, plain
from stonks.terminal.transcript import Transcript

BASE = "http://127.0.0.1:8000"
PAGE = f"{BASE}/assistant/cnv_1"

ORDER = Order(
    draft_id="odr_1",
    stamp="PAPER",
    side="buy",
    quantity="10",
    ticker="AAPL.US",
    name="Apple Inc",
    kind="limit",
    limit="190.50 USD",
    last_close="191.20 USD",
    value="1,905.00 USD",
    portfolio="Paper book",
    expires_at=1765086400000,
    status="pending",
    halt="none",
    passed=True,
    failed=(),
)
CONFIRM = Card("int_1", "trn_1", "confirm", "Price alert", (("When", "above 200.00 USD"),))
QUESTION = Card(
    "int_2",
    "trn_1",
    "question",
    "Which listing do you mean?",
    choices=(Choice("SAP.XETRA", "SAP SE", "XETRA, EUR"), Choice("SAP.US", "SAP SE ADR", "")),
)


def step(**values: object) -> Step:
    base = {
        "id": "1",
        "tool": "get_bars",
        "label": "Prices",
        "detail": "AAPL.US",
        "status": "done",
        "reason": "",
        "result": "250 rows",
        "seconds": 0.42,
        "changes": False,
    }
    return Step(**{**base, **values})  # type: ignore[arg-type]


def texts(lines: list[Line]) -> list[str]:
    return [plain(line) for line in lines]


def test_a_step_is_one_short_line() -> None:
    assert plain(cards.step_line(step(), 80)) == "- Prices: AAPL.US, 250 rows, 0.4 s"
    failed = cards.step_line(step(status="timed_out", result="", reason="no answer"), 80)
    assert plain(failed) == "- Prices: AAPL.US, 0.4 s, timed out: no answer"
    assert failed[-1][0] == "bad"


@pytest.mark.parametrize("width", [20, 40, 80])
def test_a_step_never_wraps(width: int) -> None:
    for status in ("done", "failed"):
        line = cards.step_line(step(detail="x" * 90, status=status, reason="y" * 90), width)
        assert cells(plain(line)) <= width


def test_an_order_is_a_ticket_that_says_it_is_not_placed() -> None:
    rows = texts(cards.order_lines(replace(ORDER, expires_at=None), 80, BASE))
    assert rows == [
        "┌──────────────────────────────────────────────────────┐",
        "│ Buy 10 AAPL.US                                 PAPER │",
        "├──────────────────────────────────────────────────────┤",
        "│ Name         Apple Inc                               │",
        "│ Order        Limit 190.50 USD                        │",
        "│ Last close   191.20 USD                              │",
        "│ Value        about 1,905.00 USD                      │",
        "│ Portfolio    Paper book                              │",
        "│ Risk checks  passed                                  │",
        "└──────────────────────────────────────────────────────┘",
        f"  Not placed. Decide in the console: {BASE}/orders/approvals",
    ]


def test_a_ticket_never_guesses() -> None:
    def ticket(**values: object) -> str:
        return " ".join(texts(cards.order_lines(replace(ORDER, **values), 80, BASE)))  # type: ignore[arg-type]

    assert "Market" in ticket(kind="market", limit="")
    assert "Trading" not in ticket()
    assert "Trading      halted" in ticket(halt="halted")
    assert "halt status unknown" in ticket(halt="unknown")
    assert "failed: over the daily limit" in ticket(passed=False, failed=("over the daily limit",))
    assert "Risk checks" not in ticket(passed=None)


@pytest.mark.parametrize("width", [20, 43, 80])
def test_a_ticket_keeps_its_edges_whatever_is_in_it(width: int) -> None:
    odd = replace(ORDER, ticker="Χ" * 60, portfolio="Κύριο χαρτοφυλάκιο " * 4, name="株式" * 20)
    rows = texts(cards.order_lines(odd, width, BASE, blocks=False))
    ticket = [r for r in rows if r[0] in "+|"]
    assert {cells(r) for r in ticket} == {min(56, width)}
    assert all(r[-1] in "+|" for r in ticket) and "│" not in "".join(rows)


def test_only_real_money_has_the_money_color() -> None:
    paper = cards.order_lines(ORDER, 80, BASE)
    live = cards.order_lines(replace(ORDER, stamp="LIVE"), 80, BASE)
    assert "live" not in {role for line in paper for role, _ in line}
    assert ("live", "LIVE") in live[1]


def test_a_change_is_confirmed_in_the_console_only() -> None:
    rows = texts(cards.card_lines(CONFIRM, 80, PAGE, chat=True))
    assert rows == [
        "Waits for your yes: Price alert",
        "  When  above 200.00 USD",
        f"  Say yes in the console: {PAGE}",
        "  Type /stop to say no.",
    ]
    assert "/stop" not in " ".join(texts(cards.card_lines(CONFIRM, 80, PAGE, chat=False)))


def test_a_question_lists_its_choices() -> None:
    rows = texts(cards.card_lines(QUESTION, 80, PAGE, chat=True))
    assert rows[1:3] == ["  1  SAP SE, XETRA, EUR", "  2  SAP SE ADR"]
    assert rows[-1] == "  Type a number, or /stop to leave the question."
    assert texts(cards.card_lines(QUESTION, 80, PAGE, chat=False))[-1].endswith(PAGE)


def test_a_link_is_never_broken() -> None:
    rows = texts(cards.card_lines(CONFIRM, 30, PAGE, chat=False))
    assert rows[-2:] == ["  Say yes in the console:", PAGE]


def test_a_table_is_cut_and_says_so() -> None:
    rows = "".join(f"\n| T{i} | {i} |" for i in range(30))
    found = Found("table", f"| Ticker | N |\n|---|---|{rows}", "/orders", "LIVE", 90, 30, "")
    out = texts(cards.found_lines(found, 80, BASE))
    assert out[0] == "LIVE"
    assert out[-3:] == ["18 more lines", "30 of 90 rows", f"  Open: {BASE}/orders"]


def test_prices_are_a_line() -> None:
    closes = tuple(float(i) for i in range(100, 200))
    found = Found("price_chart", "", "", "", None, None, "AAPL.US 1d", closes)
    [line] = texts(cards.found_lines(found, 100, BASE))
    assert line.startswith("AAPL.US 1d  ▁") and line.endswith("█  100.00 to 199.00, last 199.00")
    [bare] = texts(cards.found_lines(found, 100, BASE, blocks=False))
    assert bare == "AAPL.US 1d  100.00 to 199.00, last 199.00"
    assert cells(texts(cards.found_lines(found, 60, BASE))[0]) <= 60


def test_the_check_of_the_numbers_is_said() -> None:
    assert cards.figure_words(Figures(3)) == ["3 numbers checked against Stonks data."]
    words = cards.figure_words(
        Figures(1, ("12%", "5"), stale="Prices are old.", not_done=("I made an alert",))
    )
    assert words == [
        "Prices are old.",
        "No tool did this: I made an alert.",
        "Not checked against Stonks data: 12%, 5.",
    ]
    assert cards.figure_words(Figures(0, timed_out=True)) == [
        "The numbers were not checked in time."
    ]


def _queue(hold: str = "", other: str = "") -> Queue:
    return Queue((QueueItem("aq", "c", "and\nthe risk?", "queued", other),), hold)


@pytest.mark.parametrize(
    ("queue", "words"),
    [
        (Queue((), ""), ""),
        (_queue(), "1 message waits: and the risk?"),
        (_queue(other="Lab runs"), "1 message waits for your chat: Lab runs"),
        (_queue("card"), "1 message waits until you answer above"),
        (_queue("stopped"), "1 message waits. Enter sends, /stop takes back"),
    ],
)
def test_the_queue_says_what_it_waits_for(queue: Queue, words: str) -> None:
    assert plain(cards.queue_line(queue, 80)) == words


def _written(*items: Item, width: int = 60) -> list[str]:
    out: list[Line] = []
    transcript = Transcript(out.extend, lambda: width, base=BASE)
    for item in items:
        transcript.show(item)
    return texts(out)


def test_blocks_stand_apart_and_steps_together() -> None:
    assert _written(
        Person("How is my book?", "c"),
        step(),
        step(label="News"),
        Said("It is **fine**."),
        SaidEnd(),
        Said("Really."),
        SaidEnd(),
        Ended("answered", figures=Figures(2)),
    ) == [
        "> How is my book?",
        "",
        "- Prices: AAPL.US, 250 rows, 0.4 s",
        "- News: AAPL.US, 250 rows, 0.4 s",
        "",
        "It is fine.",
        "",
        "Really.",
        "",
        "2 numbers checked against Stonks data.",
    ]


def test_an_answer_cut_off_keeps_its_text() -> None:
    assert _written(Said("Half an ans"), Ended("stopped", note="Stopped. Nothing changed.")) == [
        "Half an ans",
        "",
        "Stopped. Nothing changed.",
    ]


def test_an_order_that_moves_names_its_ticker() -> None:
    rows = _written(ORDER, OrderChanged("odr_1", "needs_recheck"), Note("Careful."))
    assert rows[-2:] == ["The suggested order for AAPL.US is now: needs recheck.", "Careful."]


def test_a_message_from_another_device_says_so() -> None:
    out: list[Line] = []
    Transcript(out.extend, lambda: 60, base=BASE).show(Person("Γεια\nσου", "c", 2), here=False)
    assert texts(out) == ["> Γεια", "  σου", "  2 files, sent from another device"]
