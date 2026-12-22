"""Follow-up chips after an answer (CHAT-CONV-17): at most three, one of
them a checking prompt, none a trade nudge, and a chip shown once is never
offered again in that conversation."""

from __future__ import annotations

import json
import re
from pathlib import Path

from stonks.assistant import follow_ups
from stonks.assistant.follow_ups import CHECKS, build_follow_ups

TRADE = re.compile(r"\b(buy|buying|sell|selling|short|draft|drafting|order|orders)\b", re.I)


def test_three_chips_with_one_check_first() -> None:
    chips = build_follow_ups(tools=["get_portfolio"], shown=())
    assert len(chips) == 3
    assert chips[0].kind == "check" and chips[0].text in CHECKS
    assert [c.kind for c in chips[1:]] == ["topic", "topic"]


def test_topics_follow_the_tools_the_answer_used() -> None:
    portfolio = build_follow_ups(tools=["get_portfolio"], shown=())
    lab = build_follow_ups(tools=["get_lab_run"], shown=())
    assert portfolio[1].text in follow_ups.TOPICS["portfolio"]
    assert lab[1].text in follow_ups.TOPICS["lab"]


def test_an_order_tool_sets_no_topic() -> None:
    """A suggested order is never a subject a chip leads into."""
    assert follow_ups.topic_of("draft_order") is None
    chips = build_follow_ups(tools=["draft_order"], shown=())
    assert all(c.text in (*CHECKS, *follow_ups.GENERAL) for c in chips)


def test_an_answer_with_no_tools_gets_general_topics() -> None:
    chips = build_follow_ups(tools=[], shown=())
    assert len(chips) == 3
    assert all(c.text in follow_ups.GENERAL for c in chips[1:])


def test_a_chip_shown_before_is_not_offered_again() -> None:
    first = build_follow_ups(tools=["get_portfolio"], shown=())
    second = build_follow_ups(tools=["get_portfolio"], shown=[c.text for c in first])
    assert not {c.text for c in first} & {c.text for c in second}
    assert second[0].kind == "check"


def test_no_chips_once_every_check_was_shown() -> None:
    """Every chip set holds a checking prompt: with none left, none is offered."""
    assert build_follow_ups(tools=["get_portfolio"], shown=list(CHECKS)) == []


def test_fewer_topics_left_gives_fewer_chips() -> None:
    shown = [*follow_ups.GENERAL]
    chips = build_follow_ups(tools=[], shown=shown)
    assert [c.kind for c in chips] == ["check"]


def test_no_chip_ever_proposes_a_trade() -> None:
    every = [*CHECKS, *follow_ups.GENERAL, *(t for ts in follow_ups.TOPICS.values() for t in ts)]
    for text in every:
        assert not TRADE.search(text), text
    assert len(set(every)) == len(every)


def test_a_trade_worded_template_is_dropped() -> None:
    """A topic edited later to read like a trade never reaches the person."""
    original = follow_ups.TOPICS["portfolio"]
    follow_ups.TOPICS["portfolio"] = ("Should I sell this?", *original)
    try:
        chips = build_follow_ups(tools=["get_portfolio"], shown=())
    finally:
        follow_ups.TOPICS["portfolio"] = original
    assert all("sell" not in c.text for c in chips)


def test_chips_serialise_for_the_answer_meta() -> None:
    chips = build_follow_ups(tools=[], shown=())
    assert chips[0].as_dict() == {"kind": "check", "text": chips[0].text}


def test_every_chip_text_has_greek_and_is_marked_in_the_console() -> None:
    """The console shows each chip in the desk's language (REQ-QUAL-I18N-9)."""
    root = Path(__file__).resolve().parents[3] / "web" / "src" / "app"
    greek = json.loads((root / "core" / "i18n" / "el.json").read_text(encoding="utf-8"))
    marked = (root / "pages" / "assistant" / "chat" / "follow-up-chips.ts").read_text(
        encoding="utf-8"
    )
    every = [*CHECKS, *follow_ups.GENERAL, *(t for ts in follow_ups.TOPICS.values() for t in ts)]
    for text in every:
        assert greek.get(text), text
        assert f"msg('{text}')" in marked, text
