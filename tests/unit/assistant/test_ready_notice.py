"""Chat notices for a person who is away (CHAT-PHONE-10, CHAT-PHONE-14):
opt-in, only while no tab of theirs is in sight, and the lock screen shows
one fixed sentence with no ticker, amount, figure or answer text."""

from __future__ import annotations

import re

import pytest

from stonks.assistant.ready_notice import (
    ANSWER_READY,
    DRAFT_WAITS,
    ReadyNotices,
    notice_kind,
)
from stonks.notify.events import Event


def _notices() -> tuple[ReadyNotices, list[Event]]:
    sent: list[Event] = []
    return ReadyNotices(sent.append), sent


def _end(n: ReadyNotices, **over: object) -> Event | None:
    args: dict[str, object] = {
        "owner": "usr_a",
        "conversation_id": "conv_1",
        "message_id": 42,
        "turn_id": "turn_1",
        "ending": "answered",
        "drafts": 0,
        "opted_in": True,
        "open_streams": 0,
    }
    args.update(over)
    return n.after_turn(**args)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("ending", "drafts", "kind"),
    [
        ("answered", 0, "answer"),
        ("awaiting_input", 0, "answer"),
        ("awaiting_confirm", 0, "draft"),
        ("answered", 2, "draft"),
        ("stopped", 0, None),
        ("refused", 0, None),
        ("deadline", 0, "answer"),
    ],
)
def test_which_turn_endings_send_a_notice(ending: str, drafts: int, kind: str | None) -> None:
    assert notice_kind(ending, drafts) == kind


def test_chat_phone_14_the_notice_reads_one_fixed_sentence() -> None:
    n, sent = _notices()
    _end(n)
    _end(n, turn_id="turn_2", drafts=1)
    assert [e.title for e in sent] == [ANSWER_READY, DRAFT_WAITS]
    assert ANSWER_READY == "Your assistant answer is ready"
    assert DRAFT_WAITS == "A drafted order waits for review"
    for e in sent:
        assert e.body == ""
        assert not re.search(r"\d", e.title)
        assert e.audience.user_ids == ("usr_a",)


def test_chat_phone_10_the_notice_deep_links_to_the_message_once_per_turn() -> None:
    n, sent = _notices()
    event = _end(n, conversation_id="conv/1")
    assert event is not None and sent == [event]
    assert event.deep_link == "/assistant/conv%2F1?m=42"
    assert event.dedupe_key == "assistant-ready:turn_1"


def test_chat_phone_10_off_by_default_nothing_is_sent() -> None:
    n, sent = _notices()
    assert _end(n, opted_in=False) is None
    assert sent == []


def test_chat_phone_10_a_tab_in_sight_gets_no_notice() -> None:
    n, sent = _notices()
    n.report("usr_a", "tab-1", visible=True)
    assert _end(n, open_streams=1) is None
    n.report("usr_a", "tab-1", visible=False)
    assert _end(n, open_streams=1) is not None
    assert len(sent) == 1


def test_chat_phone_10_one_visible_tab_of_two_is_enough() -> None:
    n, _ = _notices()
    n.report("usr_a", "tab-1", visible=False)
    n.report("usr_a", "tab-2", visible=True)
    assert n.away("usr_a", open_streams=2) is False
    n.report("usr_a", "tab-2", visible=False)
    assert n.away("usr_a", open_streams=2) is True


def test_chat_phone_10_no_open_stream_means_away_whatever_was_reported() -> None:
    n, _ = _notices()
    n.report("usr_a", "tab-1", visible=True)
    assert n.away("usr_a", open_streams=0) is True


def test_chat_phone_10_an_open_stream_with_no_report_is_in_sight() -> None:
    """An older console that never reports: an open stream means watching."""
    n, _ = _notices()
    assert n.away("usr_a", open_streams=1) is False


def test_presence_is_per_person_and_bounded() -> None:
    n, _ = _notices()
    n.report("usr_b", "tab-1", visible=False)
    n.report("usr_a", "tab-1", visible=True)
    assert n.away("usr_b", open_streams=1) is True
    assert n.away("usr_a", open_streams=1) is False
    for i in range(50):
        n.report("usr_a", f"tab-{i}", visible=False)
    assert n.tabs("usr_a") <= 16


def test_a_failed_publish_never_breaks_the_turn() -> None:
    def boom(_: Event) -> None:
        raise RuntimeError("router down")

    assert _end(ReadyNotices(boom)) is None
