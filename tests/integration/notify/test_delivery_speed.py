"""How fast a running worker delivers (REQ-NOTIF-DELIV-12): a due delivery
is tried within 10 s, and a burst of 500 deliveries reaches the channel
within 15 s of publish at p95. Real time, real worker loop, a fake channel
that records when each message reached it."""

from __future__ import annotations

import threading
import time
from typing import Any

from stonks.accounts import Role, UserRepository
from stonks.notify.channels import DeliveryResult
from stonks.notify.events import Audience, Event, Message
from stonks.notify.router import NotificationRouter
from stonks.notify.settings import OutboxSettings
from stonks.notify.worker import DeliveryWorker
from stonks.store.state import SqliteState

from .fakes import FakeChannel

SETTINGS = OutboxSettings()


class TimedChannel(FakeChannel):
    def __init__(self) -> None:
        super().__init__("webhook", default_enabled=True)
        self.at: dict[str, float] = {}

    def send(self, message: Message, target: Any) -> DeliveryResult:
        self.at[message.title] = time.monotonic()
        return DeliveryResult.sent()


def _run(path, channel: TimedChannel, stop: threading.Event) -> threading.Thread:
    def loop() -> None:
        with SqliteState(path) as state:  # one connection per thread
            DeliveryWorker(state, {"webhook": channel}, SETTINGS).run_forever(stop, 5.0)

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    return thread


def _wait(channel: TimedChannel, count: int, seconds: float) -> None:
    end = time.monotonic() + seconds
    while len(channel.at) < count and time.monotonic() < end:
        time.sleep(0.05)


def test_an_idle_worker_tries_a_due_delivery_within_10_seconds(state):
    alice = UserRepository(state).create(display_name="A", role=Role.TRADER, actor="t").id
    channel = TimedChannel()
    stop = threading.Event()
    thread = _run(state.path, channel, stop)
    try:
        time.sleep(0.5)  # the worker found nothing and sleeps
        router = NotificationRouter(state, {"webhook": channel}, SETTINGS)
        published = time.monotonic()
        router.publish(
            Event(category="system", title="one", body="b", audience=Audience.users(alice))
        )
        _wait(channel, 1, 12)
        assert channel.at["one"] - published < 10
    finally:
        stop.set()
        thread.join(10)


def test_a_burst_of_500_reaches_the_channel_within_15_seconds_at_p95(state):
    repo = UserRepository(state)
    people = [repo.create(display_name=f"P{n}", role=Role.TRADER, actor="t").id for n in range(100)]
    channel = TimedChannel()
    router = NotificationRouter(state, {"webhook": channel}, SETTINGS)
    stop = threading.Event()
    thread = _run(state.path, channel, stop)
    published: dict[str, float] = {}
    try:
        for n in range(5):  # five each: under the burst limit
            for i, person in enumerate(people):
                title = f"n{n}-p{i}"
                published[title] = time.monotonic()
                router.publish(
                    Event(
                        category="price_alert",
                        title=title,
                        body="moved",
                        audience=Audience.users(person),
                    )
                )
        _wait(channel, 500, 60)
    finally:
        stop.set()
        thread.join(10)
    assert len(channel.at) == 500
    lags = sorted(channel.at[t] - published[t] for t in published)
    p95 = lags[int(len(lags) * 0.95) - 1]
    assert p95 < 15, f"p95 publish to hand-off {p95:.1f} s"


class PacedOnce(TimedChannel):
    """Says ``later`` to the first send, like Telegram over its limit."""

    def __init__(self) -> None:
        super().__init__()
        self.paced = False

    def send(self, message: Message, target: Any) -> DeliveryResult:
        if not self.paced:
            self.paced = True
            return DeliveryResult.later(0.5)
        return super().send(message, target)


def test_a_paced_row_goes_about_a_second_later_not_after_the_idle_wait(state):
    """REQ-NOTIF-DELIV-10: pacing never adds the 5 s idle wait."""
    alice = UserRepository(state).create(display_name="A", role=Role.TRADER, actor="t").id
    channel = PacedOnce()
    router = NotificationRouter(state, {"webhook": channel}, SETTINGS)
    router.publish(Event(category="system", title="one", body="b", audience=Audience.users(alice)))
    started = time.monotonic()
    stop = threading.Event()
    thread = _run(state.path, channel, stop)
    try:
        _wait(channel, 1, 10)
    finally:
        stop.set()
        thread.join(10)
    assert channel.paced and channel.at["one"] - started < 4
