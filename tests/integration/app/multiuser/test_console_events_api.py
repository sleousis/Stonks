"""The console event stream (REQ-UX-SHELL-15, REQ-QUAL-LIFT-5): a halt, an
approval or a follow changed anywhere, even by another process writing the
state database (the CLI, Telegram, a breaker), reaches an open console as a
``change`` event within seconds. An event names a topic only, a change to
somebody's follows reaches that person alone, and the stream needs a
credential."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime

import pytest

from stonks.accounts import Mode, PortfolioRepository, Role, Scope, SubscriptionRepository
from stonks.api.routers import console_events as console_events_router
from stonks.app.console_events import TOPICS, changed_topics, follows_version, read_versions
from stonks.production import halts
from stonks.production.auto_pause import pause_auto
from stonks.production.halts import clear_halt, trip_halt
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState

#: One moment for two changes: every stored time has whole seconds.
SAME_SECOND = "2026-12-25T09:30:00+00:00"


def _events(client, headers, on_event=None) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    name = "message"
    with client.stream("GET", "/api/console/events", headers=headers) as resp:
        assert resp.status_code == 200, resp.read()
        assert resp.headers["content-type"].startswith("text/event-stream")
        for line in resp.iter_lines():
            if line.startswith("event:"):
                name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                events.append((name, json.loads(line[len("data:") :])))
                if on_event is not None:
                    on_event(*events[-1])
    return events


def _while_open(app, client, settings, headers, monkeypatch, change: Callable) -> tuple:
    """The stream's events for ``headers`` while another process, writing
    the state database directly, makes ``change(state)``. Also the time of
    that change."""
    app.state.sse_poll_seconds = 0.05
    settings.api.console_stream_seconds = 3.0
    done: dict[str, datetime] = {}
    reads = threading.Semaphore(0)

    def counted(state, **extra):
        reads.release()
        return read_versions(state, **extra)

    # The stream reads versions once for ready, then every poll.
    monkeypatch.setattr(console_events_router, "read_versions", counted)

    def act() -> None:
        # Wait until the stream has sent ready and polled once.
        for _ in range(2):
            assert reads.acquire(timeout=10)
        with SqliteState(settings.state.path) as state:
            change(state)
        done["at"] = datetime.now(UTC)

    timer = threading.Thread(target=act)
    timer.start()
    try:
        events = _events(client, headers)
    finally:
        timer.join()
    return events, done["at"]


def _follow(state: SqliteState, person: dict, strategy_id: str = "bah_active"):
    scope = Scope(user_id=person["id"], role=person["role"])
    book = PortfolioRepository(state).create(scope, name="Book", kind="simulated")
    return SubscriptionRepository(state).subscribe(
        scope, strategy_id=strategy_id, mode=Mode.PAPER, portfolio_id=book.id
    )


def test_a_halt_from_another_process_reaches_the_stream(app, client, people, settings, monkeypatch):
    def kill(state: SqliteState) -> None:
        trip_halt(state, "kill", reason="cli", actor="user:cli", scope="global")

    events, tripped = _while_open(
        app, client, settings, people["alice"]["headers"], monkeypatch, kill
    )
    names = [n for n, _ in events]
    assert names[0] == "ready" and names[-1] == "end"
    ready = events[0][1]
    assert set(ready["versions"]) == set(TOPICS) and ready["poll_seconds"] == 0.05
    changes = [d for n, d in events if n == "change"]
    assert [d["topic"] for d in changes] == ["halts"]
    # an event names a topic, never a row
    assert set(changes[0]) <= {
        "topic",
        "version",
        "versions",
        "server_time",
        "reason",
        "poll_seconds",
        "prices",
    }
    assert changes[0]["prices"] is None
    sent = datetime.fromisoformat(changes[0]["server_time"])
    assert (sent - tripped).total_seconds() < 2.0
    assert events[-1][1]["reason"] == "timeout"


def test_a_follow_changed_elsewhere_reaches_its_owner_within_seconds(
    app, client, people, settings, monkeypatch
):
    """REQ-QUAL-LIFT-5: the follow is made in another process (the CLI,
    another device), and the open console hears of it within 2 s."""
    alice = people["alice"]
    events, followed = _while_open(
        app, client, settings, alice["headers"], monkeypatch, lambda s: _follow(s, alice)
    )
    changes = [d for n, d in events if n == "change"]
    assert [d["topic"] for d in changes] == ["follows"]
    sent = datetime.fromisoformat(changes[0]["server_time"])
    assert (sent - followed).total_seconds() < 2.0


def test_another_persons_follow_never_reaches_the_stream(
    app, client, people, settings, monkeypatch
):
    """Follows are private: Bob's console learns nothing from Alice's."""
    events, _ = _while_open(
        app,
        client,
        settings,
        people["bob"]["headers"],
        monkeypatch,
        lambda s: _follow(s, people["alice"]),
    )
    assert [d["topic"] for n, d in events if n == "change"] == []


def test_two_open_consoles_each_watch_their_own_follows(app, client, people, settings, monkeypatch):
    """Every open console shares one read of the other topics. Whose follows
    it watches is never shared: a read made for Bob while Alice's console is
    open moves nothing for her, and hers holds her own version."""
    alice, bob = people["alice"], people["bob"]
    with SqliteState(settings.state.path) as state:
        _follow(state, alice)
        mine = follows_version(state, alice["id"])
        assert mine != follows_version(state, bob["id"])

    def bob_reads(state: SqliteState) -> None:
        shared = app.state.console_versions
        shared.get(lambda: read_versions(state, user_id=bob["id"]), max_age=0)

    events, _ = _while_open(app, client, settings, alice["headers"], monkeypatch, bob_reads)
    assert events[0][1]["versions"]["follows"] == mine
    assert [d["topic"] for n, d in events if n == "change"] == []


def test_the_stream_needs_a_credential(client):
    resp = client.get("/api/console/events")
    assert resp.status_code == 401


def test_versions_move_on_halts_resumes_and_drafts(settings, seeded):
    with SqliteState(settings.state.path) as state:
        state.migrate()
        before = read_versions(state)
        halt, _ = trip_halt(state, "kill", reason="x", actor="user:a", scope="global")
        after_trip = read_versions(state)
        assert changed_topics(before, after_trip) == ["halts"]
        clear_halt(state, halt.id, actor="user:a", reason="ok")
        assert changed_topics(after_trip, read_versions(state)) == ["halts"]


def test_two_resumes_in_one_second_are_two_changes(settings, seeded, monkeypatch):
    """Stored times have whole seconds, so a version made of the newest time
    alone misses the second change (REQ-QUAL-LIFT-5)."""
    monkeypatch.setattr(halts, "_now", lambda: SAME_SECOND)
    with SqliteState(settings.state.path) as state:
        state.migrate()
        mine, _ = trip_halt(state, "kill", reason="x", actor="user:a", scope="user", user_id="a")
        yours, _ = trip_halt(state, "kill", reason="x", actor="user:b", scope="user", user_id="b")
        clear_halt(state, mine.id, actor="user:a", reason="ok")
        one = read_versions(state)
        clear_halt(state, yours.id, actor="user:b", reason="ok")
        assert changed_topics(one, read_versions(state)) == ["halts"]


@pytest.mark.parametrize(
    ("topic", "table", "second"),
    [
        ("tickets", "order_tickets", "status = 'approved', updated_at = ?"),
        # a halt sends a suggested order back for a check without a decision time
        ("drafts", "order_drafts", "status = 'needs_recheck', created_at = ?"),
    ],
)
def test_a_second_approval_change_in_the_same_second_moves_the_topic(
    settings, seeded, people, topic, table, second
):
    alice = people["alice"]
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=alice["id"], role=alice["role"])
        book = PortfolioRepository(state).create(scope, name="Book", kind="simulated").id
        for i in range(2):
            _WAITING[table](state, alice["id"], book, i)
        first = "UPDATE {} SET {} WHERE id = 'w0'"
        state.execute(first.format(table, second), [SAME_SECOND])
        one = read_versions(state)
        state.execute(first.format(table, second).replace("w0", "w1"), [SAME_SECOND])
        assert changed_topics(one, read_versions(state)) == [topic]


def _waiting_ticket(state: SqliteState, owner: str, book: str, i: int) -> None:
    state.execute(
        "INSERT INTO order_tickets (id, portfolio_id, as_of, client_id, ticker, side, quantity,"
        " order_json, status, submit_after, expires_at, created_at, updated_at)"
        " VALUES (?, ?, '2026-12-24', ?, 'AAPL.US', 'buy', 1, '{}', 'awaiting_approval',"
        " ?, ?, ?, ?)",
        [f"w{i}", book, f"c{i}", *[SAME_SECOND] * 4],
    )


def _waiting_draft(state: SqliteState, owner: str, book: str, i: int) -> None:
    state.execute(
        "INSERT INTO order_drafts (id, owner_id, portfolio_id, source, retry_key, ticker, side,"
        " quantity, order_type, reason, reference_price, notional, created_at, expires_at)"
        " VALUES (?, ?, ?, 'console', ?, 'AAPL.US', 'buy', 1, 'market', 'x', 10, 10, ?, ?)",
        [f"w{i}", owner, book, f"r{i}", SAME_SECOND, SAME_SECOND],
    )


_WAITING = {"order_tickets": _waiting_ticket, "order_drafts": _waiting_draft}


def test_what_others_do_to_a_follow_moves_its_owners_topic(settings, seeded, people, tmp_path):
    """REQ-QUAL-LIFT-5: each way somebody else changes what a follower sees.
    A broker fault pauses an automatic follow, and a strategy leaves
    ``active`` for every follower, whoever retired it."""
    alice, bob = people["alice"], people["bob"]
    with SqliteState(settings.state.path) as state:
        sub = _follow(state, alice)

        def moved(before) -> list[str]:
            return changed_topics(before, read_versions(state, user_id=alice["id"]))

        before = read_versions(state, user_id=alice["id"])
        bobs = read_versions(state, user_id=bob["id"])
        state.execute("UPDATE subscriptions SET mode = 'auto' WHERE id = ?", [sub.id])
        assert moved(before) == ["follows"]

        before = read_versions(state, user_id=alice["id"])
        paused = pause_auto(
            state,
            sub.portfolio_id,
            [sub.id],
            "broker_error: refused",
            tick_id=None,
            as_of=datetime.now(UTC).date(),
            notify=False,
        )
        assert paused == [sub.id] and moved(before) == ["follows"]

        # On paper only the strategy's own status moves, not the follow's row.
        repo = SubscriptionRepository(state)
        repo.set_mode(Scope(user_id=alice["id"], role=Role.TRADER), sub.id, Mode.PAPER)
        before = read_versions(state, user_id=alice["id"])
        StrategyRegistry(state, artifacts_dir=tmp_path).set_status(
            "bah_active", "retired", actor="user:ada", reason="its edge is gone"
        )
        assert moved(before) == ["follows"]
        assert changed_topics(bobs, read_versions(state, user_id=bob["id"])) == []


def test_a_version_says_nothing_about_what_is_behind_it(settings, seeded, people):
    """The versions go to every signed-in person, so they show no counts,
    names or times of other people's orders."""
    with SqliteState(settings.state.path) as state:
        _follow(state, people["alice"])
        versions = read_versions(state, user_id=people["alice"]["id"])
    for topic in ("halts", "tickets", "drafts", "follows"):
        assert len(versions[topic]) == 16 and int(versions[topic], 16) >= 0, topic
