"""People's own repeated tasks end to end (CHAT-TASK): a scripted model, a
clock the test moves, one pass at a time. No network."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from stonks.accounts import PortfolioRepository, Scope, UserRepository
from stonks.app import assistant_tasks
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.core.clock import FakeClock
from tests.unit.assistant.chat_support import FakeBridge

API = "/api/assistant/tasks"
START = datetime(2026, 12, 21, 7, 0, tzinfo=UTC)
DAILY = {"type": "daily", "at": "08:00", "timezone": "UTC"}
READ = Script(calls=(call("get_portfolio", id="h1"),))


class World:
    """The app with its task loop stopped: the test runs each pass."""

    def __init__(self, app, client, people) -> None:
        self.services = app.state.services
        self.client, self.people = client, people
        self.tasks = self.services.assistant_tasks
        self.chat = self.services.assistant_chat
        self.clock = FakeClock(START)
        self.sent: list[Any] = []
        self.tasks._clock = self.clock
        self.tasks._publish = self.sent.append

    def call(self, method: str, path: str = "", *, who: str = "alice", **kw: Any):
        return self.client.request(
            method, f"{API}{path}", headers=self.people[who]["headers"], **kw
        )

    def new(self, *, who: str = "alice", **body: Any) -> dict[str, Any]:
        resp = self.call(
            "POST", who=who, json={"question": "Any halts?", "schedule": DAILY, **body}
        )
        assert resp.status_code == 201, resp.text
        return resp.json()

    def step(self) -> None:
        self.client.portal.call(self.tasks.step)

    def run_at(self, at: datetime) -> dict[str, Any]:
        """Let the only task run at ``at``: its last run."""
        self.clock.set(at)
        self.step()
        self.wait()
        self.step()
        return self.last()

    def wait(self) -> None:
        end = time.monotonic() + 10
        while self.chat.runtime._running or self.chat.store.running_turns():
            assert time.monotonic() < end, "the turn did not end"
            time.sleep(0.02)

    def last(self, who: str = "alice") -> dict[str, Any]:
        return self.call("GET", who=who).json()["items"][0]["lastRun"]

    def titles(self) -> list[str]:
        return [e.title for e in self.sent]


@pytest.fixture
def bridge() -> FakeBridge:
    return FakeBridge()


@pytest.fixture
def model(app, bridge) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = "http://model.local/v1"
    services.context.settings.assistant.auto_titles = False
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: bridge
    services.assistant.slot = None
    services.assistant_chat.followers.remove(services.assistant_tasks.follow)
    return fake


@pytest.fixture
def world(app, model, client, people) -> World:
    return World(app, client, people)


def day(n: int) -> datetime:
    return START + timedelta(days=n, hours=1, minutes=1)


# ---- the person's list ---------------------------------------------------------------


def test_a_task_is_saved_with_its_next_run(world):
    task = world.new(question="Is there any halt on my names today?")
    assert task["title"] == "Is there any halt on my"
    assert task["nextRunAt"].startswith("2026-12-21T08:00:00")
    view = world.call("GET").json()
    assert view["available"] is True and view["paused"] is False and view["limit"] == 10
    assert "XNYS" in view["calendars"] and [t["id"] for t in view["items"]] == [task["id"]]


def test_the_eleventh_task_is_refused(world):
    for _ in range(10):
        world.new()
    resp = world.call("POST", json={"question": "One more", "schedule": DAILY})
    assert resp.status_code == 409 and resp.json()["code"] == "quota"
    world.new(who="bob")  # the limit is per person


def test_another_persons_task_is_not_found(world):
    task = world.new()
    body = {"question": "x", "schedule": DAILY}
    assert world.call("PUT", f"/{task['id']}", who="bob", json=body).status_code == 404
    assert world.call("DELETE", f"/{task['id']}", who="ada").status_code == 404
    assert world.call("GET", f"/{task['id']}/runs", who="bob").status_code == 404
    assert world.call("POST", f"/{task['id']}/run", who="bob").status_code == 404
    assert world.call("GET", who="bob").json()["items"] == []


@pytest.mark.parametrize(
    "body",
    [
        {"question": "  ", "schedule": DAILY},
        {"question": "x", "schedule": {**DAILY, "timezone": "Mars/Base"}},
        {"question": "x", "schedule": {"type": "session", "calendar": "NOPE"}},
        {"question": "x"},
    ],
)
def test_a_task_that_cannot_run_is_refused(world, body):
    assert world.call("POST", json=body).status_code == 422


def test_a_portfolio_of_another_person_is_not_found(world, app):
    with app.state.services.context.state() as state:
        bob = UserRepository(state).get(world.people["bob"]["id"])
        book = PortfolioRepository(state).create(Scope.for_user(bob), name="Bobs")
    resp = world.call("POST", json={"question": "x", "schedule": DAILY, "portfolioId": book.id})
    assert resp.status_code == 404


# ---- a run -----------------------------------------------------------------------------


def test_a_due_task_runs_as_a_read_only_chat_and_tells_the_person(world, model, bridge):
    model.turns = [
        Script(
            calls=(
                call("create_price_alert", {"ticker": "X"}, id="p1"),
                call("get_portfolio", id="h1"),
            )
        ),
        Script(text="No halts on your names."),
    ]
    world.new()
    world.step()  # not yet
    assert model.requests == []
    run = world.run_at(day(0))
    assert run["status"] == "told" and run["manual"] is False
    _, offered, _ = model.requests[0]
    assert "get_portfolio" in offered and "create_price_alert" not in offered
    assert [name for name, _ in bridge.calls] == ["get_portfolio"]
    conv = world.chat.store.conversation(run["conversationId"])
    assert conv.research_only and conv.title == "Any halts?" and conv.archived_at is None
    [event] = world.sent
    assert event.category == "briefing" and event.audience.user_ids == (
        world.people["alice"]["id"],
    )
    assert event.deep_link.startswith(f"/assistant/{conv.id}?m=")
    words = event.title + event.body
    assert "halts" not in words.lower() and not any(c.isdigit() for c in words)
    assert world.call("GET").json()["items"][0]["nextRunAt"].startswith("2026-12-22T08:00")


def test_the_same_data_twice_is_silent_and_new_data_tells_again(world, model, bridge):
    world.new()
    model.turns = [
        READ, Script(text="No halts."),
        READ, Script(text="Still none, in other words."),
        READ, Script(text="And none again."),
        READ, Script(text="One halt now."),
    ]  # fmt: skip
    first = world.run_at(day(0))
    second = world.run_at(day(1))
    assert (second["status"], second["reason"]) == ("quiet", "same")
    assert world.chat.store.conversation(second["conversationId"]).archived_at is not None
    third = world.run_at(day(2))
    assert third["reason"] == "same"
    # only the newest silent chat is kept, and the one that told stays
    assert world.chat.store.conversation(second["conversationId"]).deleted_at is not None
    assert world.chat.store.conversation(first["conversationId"]).deleted_at is None
    bridge.content["get_portfolio"] = {"cash": 900}
    assert world.run_at(day(3))["status"] == "told"
    assert world.titles() == [assistant_tasks.TOLD[0]] * 2


def test_a_condition_that_is_not_met_is_silent(world, model, bridge):
    world.new(condition="there is a halt")
    model.turns = [
        READ, Script(text="No halts.\n\nTELL: no"),
        READ, Script(text="There is one.\n\nTELL: yes"),
    ]  # fmt: skip
    quiet = world.run_at(day(0))
    assert (quiet["status"], quiet["reason"]) == ("quiet", "condition")
    assert world.sent == []
    told = world.run_at(day(1))
    assert told["status"] == "told" and len(world.sent) == 1
    answer = world.chat.store.all_messages(told["conversationId"])[-1].content
    assert "There is one." in answer and "TELL" not in answer


def test_an_answer_that_is_only_the_yes_line_is_never_shown_empty(world, model):
    world.new(condition="there is a halt")
    model.turns = [READ, Script(text="TELL: yes")]
    told = world.run_at(day(0))
    assert told["status"] == "told"
    assert world.chat.store.all_messages(told["conversationId"])[-1].content.strip()


def test_a_run_that_fails_says_so(world, model):
    world.new()
    model.turns = [Script(error="gone")]
    run = world.run_at(day(0))
    assert (run["status"], run["reason"]) == ("failed", "no_answer")
    [event] = world.sent
    assert event.title == assistant_tasks.FAILED[0] and event.deep_link == "/assistant/tasks"
    model.turns = [READ, Script(text="No halts.")]
    assert world.run_at(day(1))["status"] == "told", "the next one comes as usual"


def test_times_missed_while_the_app_was_off_are_said_once_and_not_caught_up(world, model):
    world.new()
    world.new(question="Any fills?")
    world.clock.set(day(3) + timedelta(hours=5))
    world.step()
    world.step()
    items = world.call("GET").json()["items"]
    assert [(i["lastRun"]["status"], i["lastRun"]["reason"]) for i in items] == [
        ("missed", "app_off")
    ] * 2
    assert all(i["nextRunAt"].startswith("2026-12-25T08:00") for i in items)
    assert model.requests == []
    # the router keeps one per person and day
    assert {e.dedupe_key for e in world.sent} == {"assistant-task-missed:2026-12-24"}


def test_a_silent_model_server_makes_the_run_wait_then_miss(world, model):
    world.new()
    model.offline = "refused"
    world.clock.set(day(0))
    world.step()
    assert world.last() is None and world.sent == []
    world.clock.set(day(0) + timedelta(minutes=61))
    world.step()
    assert (world.last()["status"], world.last()["reason"]) == ("missed", "model_down")


def test_a_task_waits_for_the_persons_own_answer(world, model):
    world.new()
    alice = world.people["alice"]["id"]
    cid = world.chat.store.create(alice).id
    tid = world.chat.store.start_turn(
        cid, alice, kind="message", user_message_id=None, model="f", prompt_version="t",
        thinking=False,
    )  # fmt: skip
    world.clock.set(day(0))
    world.step()
    assert world.last() is None
    world.chat.store.finish_turn(tid, status="done", outcome="answered")
    model.turns = [READ, Script(text="No halts.")]
    assert world.run_at(day(0) + timedelta(minutes=5))["status"] == "told"


def test_a_message_sent_as_a_task_starts_makes_it_wait_not_fail(world, model, monkeypatch):
    """The person's message can land between the check and the start: the
    day's run then goes back to waiting, and nobody hears of a failure."""
    world.new()
    alice = world.people["alice"]["id"]
    tid = world.chat.store.start_turn(
        world.chat.store.create(alice).id, alice, kind="message", user_message_id=None, model="f",
        prompt_version="t", thinking=False,
    )  # fmt: skip
    real, asked = world.chat.can_start_unattended, []

    def free_at_first(user_id: str) -> bool:
        asked.append(user_id)
        return len(asked) == 1 or real(user_id)

    monkeypatch.setattr(world.chat, "can_start_unattended", free_at_first)
    world.clock.set(day(0))
    world.step()
    assert len(asked) == 2, "the start looked again"
    assert world.last() is None and world.sent == []
    world.chat.store.finish_turn(tid, status="done", outcome="answered")
    model.turns = [READ, Script(text="No halts.")]
    assert world.run_at(day(0) + timedelta(minutes=5))["status"] == "told"


def test_a_run_cut_off_by_a_crash_is_a_failure_not_a_silence(world):
    world.new()
    [row] = world.tasks.store.tasks(world.people["alice"]["id"])
    world.tasks.store.claim(row, next_run_at=day(1), now=day(0))
    world.clock.set(day(0) + timedelta(minutes=3))
    world.step()
    assert (world.last()["status"], world.last()["reason"]) == ("failed", "interrupted")
    assert world.titles() == [assistant_tasks.FAILED[0]]


def test_a_run_an_update_paused_is_followed_to_its_second_half(world):
    world.new()
    alice = world.people["alice"]["id"]
    chats = world.chat.store
    cid = chats.create(alice, "Any halts?", research_only=True).id

    def turn(kind: str, parent: str | None = None) -> str:
        return chats.start_turn(
            cid, alice, kind=kind, user_message_id=None, model="f", prompt_version="t",
            thinking=False, parent_turn_id=parent,
        )  # fmt: skip

    first = turn("message")
    [row] = world.tasks.store.tasks(alice)
    run_id = world.tasks.store.claim(row, next_run_at=day(1), now=day(0))
    world.tasks.store.attach(run_id, cid, first)
    world.clock.set(day(0))
    chats.finish_turn(first, status="paused", outcome="paused_update")
    world.step()
    assert world.last()["status"] == "running", "the update is not the end"
    assert chats.settle_paused(first, status="paused", outcome="continued")
    world.step()
    assert world.last()["status"] == "running", "its second half is about to start"
    second = turn("resume", first)
    chats.add_message(cid, "assistant", "No halts.", parent_id=None, turn_id=second)
    chats.finish_turn(second, status="done", outcome="answered")
    world.step()
    assert world.last()["status"] == "told" and len(world.sent) == 1


def test_one_due_time_is_claimed_once(world):
    world.new()
    [row] = world.tasks.store.tasks(world.people["alice"]["id"])
    assert world.tasks.store.claim(row, next_run_at=day(1), now=day(0)) is not None
    assert world.tasks.store.claim(row, next_run_at=day(1), now=day(0)) is None


def test_a_run_that_takes_too_long_is_stopped_and_reported(world, model):
    world.new()
    model.turns = [Script(text="slow " * 50, delay=0.2)]
    world.clock.set(day(0))
    world.step()
    world.clock.advance(timedelta(minutes=11))
    world.step()
    world.wait()
    world.step()
    assert (world.last()["status"], world.last()["reason"]) == ("failed", "too_long")
    assert world.titles() == [assistant_tasks.FAILED[0]]


# ---- the switches ------------------------------------------------------------------------


def test_one_switch_pauses_all_and_going_on_skips_what_passed(world, model):
    world.new()
    assert world.call("PUT", "/pause", json={"paused": True}).json()["paused"] is True
    world.clock.set(day(2))
    world.step()
    assert world.last() is None and world.sent == []
    view = world.call("PUT", "/pause", json={"paused": False}).json()
    assert view["paused"] is False
    assert view["items"][0]["nextRunAt"].startswith("2026-12-24T08:00")
    world.step()
    assert world.last() is None and model.requests == []


def test_a_task_that_is_off_does_not_run(world, model):
    task = world.new()
    body = {"question": "Any halts?", "schedule": DAILY, "enabled": False}
    changed = world.call("PUT", f"/{task['id']}", json=body).json()
    assert changed["enabled"] is False and changed["nextRunAt"] is None
    world.clock.set(day(1))
    world.step()
    assert model.requests == []


def test_run_now_answers_in_a_chat_and_sends_no_notice(world, model):
    task = world.new()
    model.turns = [READ, Script(text="No halts.")]
    resp = world.call("POST", f"/{task['id']}/run")
    assert resp.status_code == 202, resp.text
    world.wait()
    world.step()
    run = world.last()
    assert run["status"] == "told" and run["manual"] is True
    assert run["conversationId"] == resp.json()["conversationId"]
    assert world.sent == []
    assert world.call("GET").json()["items"][0]["nextRunAt"].startswith("2026-12-21T08:00")


def _with_a_closed_portfolio(world, app) -> dict[str, Any]:
    """Alice's task on a portfolio she closed later."""
    with app.state.services.context.state() as state:
        alice = UserRepository(state).get(world.people["alice"]["id"])
        book = PortfolioRepository(state).create(Scope.for_user(alice), name="Old")
    task = world.new(portfolioId=book.id)
    with app.state.services.context.state() as state:
        state.execute("UPDATE portfolios SET status = 'archived' WHERE id = ?", [book.id])
    return task


def test_run_now_on_a_closed_portfolio_says_what_to_do(world, app):
    task = _with_a_closed_portfolio(world, app)
    resp = world.call("POST", f"/{task['id']}/run")
    assert resp.status_code == 409 and "portfolio is closed" in resp.json()["detail"]
    assert world.last() is None and world.sent == []


def test_a_task_on_a_closed_portfolio_fails_and_can_still_be_turned_off(world, app):
    task = _with_a_closed_portfolio(world, app)
    world.clock.set(day(0))
    world.step()
    assert (world.last()["status"], world.last()["reason"]) == ("failed", "portfolio_gone")
    assert world.titles() == [assistant_tasks.FAILED[0]]
    body = {k: task[k] for k in ("title", "question", "condition", "schedule", "portfolioId")}
    off = world.call("PUT", f"/{task['id']}", json={**body, "enabled": False})
    assert off.status_code == 200 and off.json()["enabled"] is False
    on = world.call("PUT", f"/{task['id']}", json={**body, "enabled": True})
    assert on.status_code == 404


def test_a_question_changed_during_a_run_is_not_silenced_by_it(world, model):
    """The old run's data was never told as the answer to the new question."""
    task = world.new()
    [row] = world.tasks.store.tasks(world.people["alice"]["id"])
    run_id = world.tasks.store.claim(row, next_run_at=day(1), now=day(0))
    world.clock.set(day(0) + timedelta(seconds=30))
    body = {"question": "Any fills?", "schedule": DAILY}
    assert world.call("PUT", f"/{task['id']}", json=body).status_code == 200
    world.tasks.store.finish(run_id, "told", now=world.clock.now(), evidence=(row.id, "old"))
    [row] = world.tasks.store.tasks(world.people["alice"]["id"])
    assert row.last_evidence is None


def test_a_run_keeps_the_rights_of_the_persons_own_messages(world, model):
    """The read-only principal of a run never replaces the person's own one,
    which their queued messages run with."""
    mine = object()
    alice = world.people["alice"]["id"]
    world.chat._principals[alice] = mine
    world.new()
    model.turns = [READ, Script(text="No halts.")]
    world.run_at(day(0))
    assert world.chat._principals[alice] is mine


def test_deleting_a_task_keeps_its_answers(world, model):
    task = world.new()
    model.turns = [READ, Script(text="No halts.")]
    run = world.run_at(day(0))
    assert len(world.call("GET", f"/{task['id']}/runs").json()["items"]) == 1
    assert world.call("DELETE", f"/{task['id']}").status_code == 204
    assert world.call("GET").json()["items"] == []
    assert world.chat.store.conversation(run["conversationId"]).deleted_at is None


def test_the_app_runs_due_tasks_by_itself(app, model, people, monkeypatch):
    """The loop the app starts, with nothing called by hand."""
    from fastapi.testclient import TestClient

    from tests.integration.app.multiuser.conftest import BASE
    from tests.integration.app.test_api import REMOTE

    monkeypatch.setattr(assistant_tasks, "FOLLOW_SECONDS", 0.05)
    services = app.state.services
    services.assistant_chat.followers.append(services.assistant_tasks.follow)
    model.turns = [READ, Script(text="No halts.")]
    with TestClient(app, client=REMOTE, base_url=BASE) as client:
        world = World(app, client, people)
        world.new()
        world.clock.set(day(0))
        end = time.monotonic() + 15
        while not world.sent:
            assert time.monotonic() < end, "no notice came"
            time.sleep(0.05)
    assert world.titles() == [assistant_tasks.TOLD[0]]
