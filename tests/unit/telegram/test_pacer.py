"""Telegram pacing (REQ-NOTIF-DELIV-10): at most 25 messages a second across
chats and one a second per chat, the rest put back for later."""

from __future__ import annotations

from stonks.notify.events import Message
from stonks.telegram.channel import PER_CHAT_SECONDS, PER_SECOND, Pacer, TelegramChannel
from stonks.telegram.fake import FakeTelegramApi


class Ticks:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def _message() -> Message:
    return Message(
        notification_id=1,
        user_id="u",
        category="order",
        level="info",
        urgency="normal",
        title="Order filled",
        body="1 order",
        deep_link=None,
        dedupe_key=None,
        ttl_seconds=60,
    )


def test_the_limits_are_under_telegrams():
    assert PER_SECOND == 25 and PER_CHAT_SECONDS == 1.0


def test_one_message_a_second_per_chat():
    ticks = Ticks()
    pacer = Pacer(clock=ticks)
    assert pacer.reserve("a") == 0
    assert pacer.reserve("b") == 0
    ticks.now += 0.4
    assert abs(pacer.reserve("a") - 0.6) < 1e-9
    ticks.now += 0.6
    assert pacer.reserve("a") == 0


def test_twenty_five_a_second_across_chats():
    ticks = Ticks()
    pacer = Pacer(clock=ticks)
    for n in range(25):
        assert pacer.reserve(f"chat{n}") == 0
        ticks.now += 0.01
    wait = pacer.reserve("chat99")
    assert 0 < wait <= 1.0
    ticks.now += wait
    assert pacer.reserve("chat99") == 0


def test_a_paced_send_is_later_and_never_reaches_telegram():
    ticks = Ticks()
    api = FakeTelegramApi()
    channel = TelegramChannel(api, pacer=Pacer(clock=ticks))
    assert channel.send(_message(), "77").outcome == "sent"
    later = channel.send(_message(), "77")
    assert later.outcome == "later" and later.retry_after == 1.0 and later.error is None
    assert len(api.sent) == 1
    ticks.now += 1.0
    assert channel.send(_message(), "77").outcome == "sent"
    assert len(api.sent) == 2


def test_a_burst_of_sixty_to_many_chats_takes_at_least_two_seconds():
    ticks = Ticks()
    pacer = Pacer(clock=ticks)
    sent = 0
    start = ticks.now
    pending = [f"c{n}" for n in range(60)]
    while pending:
        wait = pacer.reserve(pending[0])
        if wait:
            ticks.now += wait
            continue
        pending.pop(0)
        sent += 1
    assert sent == 60 and ticks.now - start >= 2.0
