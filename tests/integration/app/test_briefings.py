"""Research-only briefings (roadmap 23.8): per person, off by default,
read tools only, delivered through the notification router."""

from __future__ import annotations

from datetime import UTC, date, datetime

import anyio
import pytest
from fastapi.testclient import TestClient

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.api import create_app
from stonks.app.briefings import BriefingPrefsUpdate
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.assistant import briefings
from stonks.assistant.briefings import BriefingBook, BriefingPrefs
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.model import ModelError
from stonks.production.live.stamp import BookStamps
from stonks.scheduling.jobs import briefing_outcome
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.store.state import SqliteState
from tests.integration.app.test_api import REMOTE
from tests.integration.auth.helpers import add_user, make_service, session_principal

BASE = "https://testserver"
DAY = date(2026, 3, 20)


@pytest.fixture
def auth(settings, seeded):
    box = SecretBox(KeyRing.parse(f"k1:{generate_key()}"))
    return make_service(
        settings.state.path, legacy="test-token-123", box=box, clock=lambda: datetime.now(UTC)
    )


@pytest.fixture
def world(settings, seeded, fake_source, auth):
    settings.api.allowed_hosts = ["testserver"]
    settings.assistant.base_url = "http://model.invalid/v1"
    settings.assistant.briefings.enabled = True
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    model = FakeChatModel(
        [
            Script(calls=(call("list_halts"), call("place_order", {"ticker": "X"}))),
            Script(text="No halts. Nothing to do today."),
        ]
    )
    svc.assistant.model_factory = lambda _cfg: model
    svc.assistant.slot = None  # no model server: no model slot either
    sent: list = []
    svc.briefings._publish = sent.append
    app = create_app(settings, services=svc)
    app.state.auth = auth
    alice = add_user(settings.state.path, "alice@example.com")
    bob = add_user(settings.state.path, "bob@example.com")
    return svc, app, model, sent, alice, bob


def test_prefs_are_off_until_a_person_turns_them_on(world, settings):
    svc, _, _, _, alice, _ = world
    me = session_principal(alice, Role.TRADER)
    assert svc.briefings.prefs(me).model_dump() == {
        "available": True,
        "pre_open": False,
        "post_close": False,
    }
    view = svc.briefings.set_prefs(me, BriefingPrefsUpdate(pre_open=True, post_close=False))
    assert view.pre_open and not view.post_close
    with SqliteState(settings.state.path) as state:
        assert briefings.subscribers(state, "pre_open") == [alice]
        assert briefings.subscribers(state, "post_close") == []


def test_a_run_briefs_only_who_asked_with_read_tools_only(world, settings):
    svc, app, model, sent, alice, bob = world
    with SqliteState(settings.state.path) as state:
        briefings.set_prefs(state, alice, BriefingPrefs(pre_open=True))
        briefings.set_prefs(state, bob, BriefingPrefs(post_close=True))
        orders_before = state.count_rows("orders")
    view = anyio.run(svc.briefings.run, app, "pre_open", DAY)
    assert (view.people, view.sent, view.failed, view.skipped) == (1, 1, 0, None)
    [event] = sent
    assert event.audience.user_ids == (alice,)
    # Its own category (REQ-NOTIF-ROUTE-14), so muting it leaves system alerts.
    assert event.category == "briefing" and event.dedupe_key == "briefing:pre_open:2026-03-20"
    # The push is a teaser: the text stays in the app (REQ-NOTIF-BRIEF-5).
    assert "No halts" not in event.body and "ready" in event.body
    assert not any(c.isdigit() for c in event.title + event.body)
    # the model saw read tools only; the write it asked for never ran
    _, tools, _ = model.requests[0]
    assert "list_halts" in tools and "place_order" not in tools
    assert not any(t.startswith(("run_", "create_", "place_")) for t in tools)
    with SqliteState(settings.state.path) as state:
        [conv] = state.sql("SELECT * FROM assistant_conversations WHERE owner_id = ?", [alice])
        assert conv["research_only"] == 1
        assert event.deep_link == f"/assistant/{conv['id']}"
        assert state.count_rows("orders") == orders_before


def test_off_by_default_skips_the_run(world, settings):
    svc, app, _, sent, _, _ = world
    settings.assistant.briefings.enabled = False
    view = anyio.run(svc.briefings.run, app, "post_close", DAY)
    assert view.skipped == "briefings are off" and sent == []
    assert briefing_outcome(view.model_dump(mode="json")).status == "skipped"


def test_prefs_routes(world):
    _, app, _, _, alice, _ = world
    auth = app.state.auth
    _, token = auth.create_token(
        session_principal(alice, Role.TRADER), name="t", scopes=["read", "trade"]
    )
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        assert c.get("/api/assistant/briefings/prefs", headers=headers).json()["pre_open"] is False
        put = c.put(
            "/api/assistant/briefings/prefs",
            json={"pre_open": True, "post_close": True},
            headers=headers,
        )
        assert put.status_code == 200 and put.json()["post_close"] is True
        run = c.post("/api/assistant/briefings/run", json={"kind": "pre_open"}, headers=headers)
        assert run.status_code == 403


def _answer(settings, owner: str) -> str:
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT m.content FROM assistant_messages m JOIN assistant_conversations c"
            " ON c.id = m.conversation_id WHERE c.owner_id = ? AND m.role = 'assistant'"
            " ORDER BY m.id",
            [owner],
        )
    return rows[-1]["content"]


def test_a_briefing_names_each_portfolio_with_its_stamp(world, settings, monkeypatch):
    svc, app, model, sent, alice, _ = world
    with SqliteState(settings.state.path) as state:
        repo = PortfolioRepository(state)
        scope = Scope.for_user(UserRepository(state).get(alice))
        repo.create(scope, name="Main book")
        live = repo.create(scope, name="Real one")
        briefings.set_prefs(state, alice, BriefingPrefs(pre_open=True))
    monkeypatch.setattr(BookStamps, "_read_live", lambda self, pid: pid == live.id)
    anyio.run(svc.briefings.run, app, "pre_open", DAY)
    prompt = next(m.content for m in model.requests[0][0] if m.role == "user")
    assert "Main book (PAPER)" in prompt and "Real one (LIVE)" in prompt
    # the model left them out, so the stored briefing says it first
    assert _answer(settings, alice).startswith("Portfolios: ")
    assert "Main book (PAPER)" in _answer(settings, alice)
    assert "Real one (LIVE)" in _answer(settings, alice)
    assert len(sent) == 1 and "Main book" not in sent[0].body


def test_stamps_in_the_answer_are_kept_and_wrong_ones_corrected():
    books = [BriefingBook("Main", "PAPER"), BriefingBook("IBKR", "LIVE")]
    good = "**Main** (PAPER) is flat.\nIBKR (LIVE) is up."
    assert briefings.with_stamps(good, books) == good
    wrong = "Main (LIVE) is flat. IBKR (LIVE) is up."
    assert briefings.with_stamps(wrong, books).startswith("Portfolios: Main (PAPER), IBKR (LIVE).")
    assert briefings.with_stamps("Nothing.", []) == "Nothing."
    assert briefings.prompt_for("pre_open", []) == briefings.PROMPTS["pre_open"]


def test_a_model_that_is_down_sends_nothing_and_tells_admins_once_a_day(world, settings):
    svc, app, model, _, alice, bob = world
    svc.briefings._publish = None  # the real router: it keeps the once-a-day rule
    ada = add_user(settings.state.path, "ada@example.com", Role.ADMIN)
    with SqliteState(settings.state.path) as state:
        for uid in (alice, bob):
            briefings.set_prefs(state, uid, BriefingPrefs(pre_open=True, post_close=True))
    model.offline = "refused"
    for kind in ("pre_open", "post_close"):
        view = anyio.run(svc.briefings.run, app, kind, DAY)
        assert (view.people, view.sent) == (2, 0)
        assert view.skipped == "the model is not reachable"
    assert briefing_outcome(view.model_dump(mode="json")).status == "skipped"
    assert model.requests == []
    with SqliteState(settings.state.path) as state:
        assert state.count_rows("assistant_conversations") == 0
        rows = state.sql("SELECT user_id, title FROM alerts WHERE user_id = ?", [ada])
        assert [r["title"] for r in rows] == ["Briefings were not sent"]
        assert not state.sql("SELECT 1 FROM alerts WHERE user_id IN (?, ?)", [alice, bob])
    anyio.run(svc.briefings.run, app, "pre_open", date(2026, 3, 23))
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT 1 FROM alerts WHERE user_id = ?", [ada])
    assert len(rows) == 2, "the next day says it again"


def test_a_model_lost_during_the_run_stops_it(world, settings):
    svc, app, model, sent, alice, bob = world
    with SqliteState(settings.state.path) as state:
        for uid in (alice, bob):
            briefings.set_prefs(state, uid, BriefingPrefs(pre_open=True))
    model.turns = [Script(error="gone")]
    pings = iter([None, "gone"])

    async def ping() -> None:
        if (problem := next(pings)) is not None:
            raise ModelError(problem)

    model.ping = ping
    view = anyio.run(svc.briefings.run, app, "pre_open", DAY)
    assert (view.sent, view.failed) == (0, 2)
    assert len(model.requests) == 1, "the second person was not tried"
    [event] = sent
    assert event.audience.kind == "admins"
