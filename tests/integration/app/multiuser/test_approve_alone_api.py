"""A trader approves a strategy alone, and it changes nobody else's trading
(Owner S10: REQ-ACCT-ROLE-5, REQ-STRAT-REG-13, REQ-STRAT-REG-19,
REQ-STRAT-GATE-18, REQ-STRAT-SEC-2, REQ-STRAT-SEC-3)."""

from __future__ import annotations

import inspect

import pytest

from stonks.accounts import PortfolioRepository, Scope
from stonks.api.routers import universes as universes_router
from stonks.app.context import AppContext
from stonks.app.strategies import change_status
from stonks.app.strategy_access import author_ids, record_author
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from tests.integration.app.stepup import allow_step_up

OVERRIDE = {"override": True, "reason": "I read the report and accept the risk"}
STOP = {"reason": "it stopped working"}


def _follow(
    settings, person: dict, strategy_id: str, mode: str, *, sub_id: str, paused: str | None = None
) -> str:
    """A follow written straight to the store, at a broker portfolio."""
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=person["id"], role=person["role"])
        pf = PortfolioRepository(state).create(scope, name=f"Book {sub_id}", kind="broker").id
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, created_at,"
            " updated_at, paused_reason) VALUES (?, ?, ?, ?, ?, '2026-12-01', '2026-12-01', ?)",
            [sub_id, person["id"], strategy_id, pf, mode, paused],
        )
    return pf


def _trading(settings) -> dict[str, list[dict]]:
    """Every follow and every portfolio of the server, whole rows."""
    with SqliteState(settings.state.path) as state:
        return {
            table: [dict(r) for r in state.sql(f"SELECT * FROM {table} ORDER BY id")]
            for table in ("subscriptions", "portfolios")
        }


@pytest.fixture
def made_by_alice(settings, people, seeded) -> str:
    sid = seeded["shadow_id"]
    with SqliteState(settings.state.path) as state:
        registry = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        record_author(registry, sid, people["alice"]["id"])
        assert author_ids(state, [sid]) == {sid: people["alice"]["id"]}
    return sid


def test_a_trader_approves_with_an_override_and_nobody_else_is_touched(
    app, client, people, settings, seeded
):
    sid = seeded["shadow_id"]
    held = "strategy_not_active: shadow"  # what leaving active wrote (BE-01)
    _follow(settings, people["bob"], sid, "auto", sub_id="sub_bob", paused=held)
    _follow(settings, people["ada"], sid, "paper", sub_id="sub_ada")
    before = _trading(settings)
    alice = people["alice"]["headers"]
    url = f"/api/strategies/{sid}/promote"
    token = client.post(url, json=OVERRIDE, headers=alice)
    assert token.status_code == 403 and token.json()["code"] == "step_up_required"

    allow_step_up(app)
    assert client.post(url, json=OVERRIDE, headers=people["vic"]["headers"]).status_code == 403
    no_reason = client.post(url, json={}, headers=alice)
    assert no_reason.status_code == 422, no_reason.text
    failed = client.post(url, json={"reason": OVERRIDE["reason"]}, headers=alice)
    assert failed.status_code == 409, failed.text  # the check stays in force
    short = client.post(url, json={"override": True, "reason": "ok"}, headers=alice)
    assert short.status_code == 422
    done = client.post(url, json=OVERRIDE, headers=alice)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "active" and done.json()["can_manage"] is False
    with SqliteState(settings.state.path) as state:
        row = state.sql(
            "SELECT actor, override FROM status_changes WHERE strategy_id = ? ORDER BY id", [sid]
        )[-1]
    assert row["actor"] == f"user:{people['alice']['id']}" and row["override"] == 1

    # No follow, mode or portfolio changed, and pf_default follows nothing new.
    assert _trading(settings) == before


@pytest.mark.parametrize("mode", ["auto", "approve"])
def test_an_approval_never_starts_a_live_follow_that_was_not_paused(
    app, client, people, settings, seeded, mode
):
    """A live follow of a strategy on trial may not trade. One that nobody
    paused yet stays held, so the approval sends none of its orders."""
    sid = seeded["shadow_id"]
    _follow(settings, people["bob"], sid, mode, sub_id="sub_bob")
    allow_step_up(app)
    r = client.post(
        f"/api/strategies/{sid}/promote", json=OVERRIDE, headers=people["alice"]["headers"]
    )
    assert r.status_code == 200, r.text
    with SqliteState(settings.state.path) as state:
        [sub] = state.sql(
            "SELECT mode, enabled, paused_reason FROM subscriptions WHERE id='sub_bob'"
        )
    assert (sub["mode"], sub["enabled"]) == (mode, 1)
    assert sub["paused_reason"] == "strategy_not_active: shadow"


def test_the_default_book_follows_only_its_owners_approval(settings, seeded):
    ctx, sid = AppContext(settings), seeded["shadow_id"]
    reason = OVERRIDE["reason"]

    def followed() -> int:
        with SqliteState(settings.state.path) as state:
            rows = state.sql(
                "SELECT 1 FROM subscriptions WHERE portfolio_id = 'pf_default' AND strategy_id = ?",
                [sid],
            )
        return len(rows)

    change_status(ctx, sid, "active", actor="user:usr_else", reason=reason, override=True)
    assert followed() == 0
    change_status(ctx, sid, "shadow", actor="user:usr_else", reason="back on trial")
    change_status(ctx, sid, "active", actor="user:usr_owner", reason=reason, override=True)
    assert followed() == 1


def test_approving_a_stopped_strategy_never_restarts_others(app, client, people, settings, seeded):
    """A retired strategy somebody else still follows goes back on trial
    first: approving it would start their trading again."""
    sid = seeded["shadow_id"]
    _follow(settings, people["bob"], sid, "paper", sub_id="sub_bob")
    allow_step_up(app)
    ada, alice, bob = (people[p]["headers"] for p in ("ada", "alice", "bob"))
    base = f"/api/strategies/{sid}"
    assert client.post(f"{base}/retire", json=STOP, headers=ada).status_code == 200
    before = _trading(settings)
    refused = client.post(f"{base}/promote", json=OVERRIDE, headers=alice)
    assert refused.status_code == 409 and "start their trading again" in refused.text
    assert _trading(settings) == before
    # Bob's own follow is his: his approval may start it.
    assert client.post(f"{base}/promote", json=OVERRIDE, headers=bob).status_code == 200


def test_only_the_author_or_an_admin_demotes_retires_and_reviews(
    app, client, people, made_by_alice
):
    allow_step_up(app)
    alice, bob, ada = (people[p]["headers"] for p in ("alice", "bob", "ada"))
    base = f"/api/strategies/{made_by_alice}"
    assert client.get(base, headers=alice).json()["can_manage"] is True
    assert client.get(base, headers=bob).json()["can_manage"] is False
    assert client.get(base, headers=ada).json()["can_manage"] is True
    assert client.post(f"{base}/promote", json=OVERRIDE, headers=bob).status_code == 200
    calls = {
        "review": {"notes": "fine"},
        "shadow": STOP,
        "retire": STOP,
        "versions/2/swap": OVERRIDE,
        "versions/2/reject": STOP,
    }
    for path, body in calls.items():
        r = client.post(f"{base}/{path}", json=body, headers=bob)
        assert r.status_code == 403, (path, r.text)
    for path in ("review", "shadow", "retire"):
        r = client.post(f"{base}/{path}", json=calls[path], headers=alice)
        assert r.status_code == 200, (path, r.text)
    # No such version, but the author gets past the permission.
    for path in ("versions/2/swap", "versions/2/reject"):
        assert client.post(f"{base}/{path}", json=calls[path], headers=alice).status_code == 404
    assert client.post(f"{base}/shadow", json=STOP, headers=ada).status_code == 200


def test_universe_routes_did_not_open_with_approval(app):
    """Deleting a universe and changing the traded one reach everybody, so
    they keep their own admin-only permission."""
    paths = app.openapi()["paths"]
    assert paths["/api/universes/{universe_id}"]["delete"]["x-permission"] == "universe.admin"
    source = inspect.getsource(universes_router)
    assert "STRATEGY_PROMOTE" not in source and "STRATEGY_GO_LIVE" not in source
