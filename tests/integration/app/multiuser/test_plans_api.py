"""The plan routes over HTTP: an API token only drafts a change to a
real-money plan (REQ-LEAD-EASE-3), a split is asked about with the numbers to
show (REQ-LEAD-PLAN-12), the shared buy check answers (REQ-LEAD-COST-5), and
another person's plan reads as missing."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.users import UserRepository
from stonks.plans.splits import SplitQuestion, _Side
from stonks.plans.store import create_plan
from stonks.plans.terms import PlanTerms
from stonks.production.live.stages import change_stage
from stonks.store.state import SqliteState

TERMS = {
    "name": "Two funds",
    "amount": 300.0,
    "currency": "USD",
    "cadence": "monthly",
    "first_date": "2026-01-02",
    "target": {"kind": "mix", "weights": {"AAA.US": 0.6, "BBB.US": 0.4}},
}


@pytest.fixture
def real_plan(settings, people) -> str:
    """Alice's plan that buys with real money at her broker."""
    owner = people["alice"]["id"]
    with SqliteState(settings.state.path) as state:
        scope = Scope.for_user(UserRepository(state).get(owner))
        pid = PortfolioRepository(state).create(scope, name="Broker").id
        state.execute("UPDATE portfolios SET kind = 'broker' WHERE id = ?", [pid])
        for stage in ("gateway_readonly", "broker_paper", "live_small"):
            change_stage(
                state,
                pid,
                stage,  # type: ignore[arg-type]
                actor="t",
                reason="r",
                gate_report={"target": stage, "passed": True},
            )
        terms = PlanTerms.model_validate(TERMS | {"acts": "auto", "book": "broker"})
        return create_plan(
            state,
            owner_id=owner,
            portfolio_id=pid,
            terms=terms,
            actor="t",
            today=date(2026, 1, 1),
        ).id


def test_a_token_only_drafts_a_change_to_a_real_money_plan(client, people, real_plan):
    alice = people["alice"]["headers"]
    url = f"/api/plans/{real_plan}"
    plan = client.get(url, headers=alice).json()
    assert (plan["next_book"], plan["money"]) == ("real", "real")

    lower = plan["terms"] | {"amount": 100.0}
    for refused in (
        client.put(url, json=lower, headers=alice),
        client.post(f"{url}/actions", json={"action": "pause"}, headers=alice),
    ):
        assert refused.status_code == 409, refused.text
        assert refused.json()["code"] == "plan_draft_only"

    draft = client.post(f"{url}/drafts", json={"action": "change", "terms": lower}, headers=alice)
    assert draft.status_code == 201, draft.text
    assert draft.json()["created_by"] == "an API token"
    applied = client.post(f"{url}/drafts/{draft.json()['id']}/apply", headers=alice)
    assert applied.json()["code"] == "plan_draft_only"  # only the person in the app

    now = client.get(url, headers=alice).json()
    assert now["terms"]["amount"] == 300.0 and now["status"] == "active"
    assert [d["terms"]["amount"] for d in now["drafts"]] == [100.0]


def test_another_persons_plan_is_missing_on_every_route(client, people, real_plan):
    url = f"/api/plans/{real_plan}"
    for who in ("bob", "ada"):
        headers = people[who]["headers"]
        answers = [
            client.get(url, headers=headers),
            client.get(f"{url}/dates", headers=headers),
            client.get(f"{url}/rebalance", headers=headers),
            client.get(f"{url}/replay", headers=headers),
            client.post(f"{url}/replay", headers=headers, json={}),
            client.post(f"{url}/actions", json={"action": "end"}, headers=headers),
            client.post(f"{url}/drafts", json={"action": "end"}, headers=headers),
            client.post(f"{url}/dates/2026-01-02/answer", json={"yes": True}, headers=headers),
        ]
        assert [a.status_code for a in answers] == [404] * len(answers), who


def test_a_split_question_carries_both_counts(client, people, real_plan, monkeypatch):
    def asks(*_args, **_kwargs):
        raise SplitQuestion("AAA.US", 4.0, _Side(2.0, 400.0), _Side(8.0, 100.0))

    monkeypatch.setattr("stonks.plans.runner.mark_line", asks)
    resp = client.post(
        f"/api/plans/{real_plan}/dates/2026-01-02/lines/AAA.US",
        json={"mark": "changed", "shares": 2.0, "price": 400.0},
        headers=people["alice"]["headers"],
    )
    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["code"] == "plan_split_question"
    assert body["split"] == {
        "ticker": "AAA.US",
        "factor": 4.0,
        "old_shares": 2.0,
        "old_price": 400.0,
        "new_shares": 8.0,
        "new_price": 100.0,
    }


def test_the_buy_check_says_when_nobody_told_it_where_the_account_is(client, people):
    resp = client.get(
        "/api/buyable", params={"tickers": ["AAA.US"]}, headers=people["alice"]["headers"]
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["checked"] is False and resp.json()["not_checked"]


def test_a_viewer_makes_no_plan(client, people):
    body = TERMS | {"portfolio_id": "pf_x"}
    assert client.post("/api/plans", json=body, headers=people["vic"]["headers"]).status_code == 403
