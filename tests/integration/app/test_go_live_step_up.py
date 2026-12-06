"""Approving a strategy and swapping in a model version need a fresh second
factor on the server, so an API token cannot do either (owner decision
STRAT3: REQ-STRAT-GATE-13, REQ-STRAT-MODEL-15, REQ-STRAT-SEC-3)."""

from __future__ import annotations

from stonks.auth import Permission, Principal
from stonks.auth.errors import StepUpRequired
from stonks.auth.policy import POLICY, require
from tests.integration.app.test_api import AUTH


def test_the_go_live_permission_needs_step_up():
    assert POLICY[Permission.STRATEGY_GO_LIVE].step_up is True
    token = Principal.create(
        user_id="usr_a", kind="human", role="admin", scopes=["admin"], mfa_fresh=False, via="token"
    )
    try:
        require(token, Permission.STRATEGY_GO_LIVE)
    except StepUpRequired:
        pass
    else:
        raise AssertionError("a token must not approve")


def test_a_token_cannot_promote_swap_or_enable(client):
    for url in (
        "/api/strategies/bah_shadow/promote",
        "/api/strategies/bah_shadow/versions/2/swap",
        "/api/studio/drafts/dft_x/enable",
    ):
        r = client.post(url, json={}, headers=AUTH)
        assert r.status_code == 403, (url, r.status_code, r.text)
        assert r.json()["code"] == "step_up_required", url


def test_a_fresh_session_promotes(app, client):
    from tests.integration.app.stepup import allow_step_up

    allow_step_up(app)
    r = client.post(
        "/api/strategies/bah_shadow/promote",
        json={"override": True, "reason": "a reason that is long enough to pass"},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active"
