"""REQ-LEAD-PLAN-9: a portfolio is run by a fixed mix plan or by followed
strategies, never both. A plan on a followed strategy sits beside its
follow and only adds money for it to invest."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.accounts import (
    AccountsError,
    Mode,
    PortfolioRepository,
    Role,
    Scope,
    SubscriptionRepository,
    UserRepository,
)
from stonks.plans.guard import follows_trading, mix_plan_on
from stonks.plans.store import create_plan, set_status
from stonks.plans.terms import PlanTerms
from stonks.store.state import SqliteState

NOW = "2026-01-02T15:00:00+00:00"
TODAY = date(2026, 3, 1)


def _terms(target: dict) -> PlanTerms:
    return PlanTerms.model_validate(
        {
            "amount": 200.0,
            "currency": "USD",
            "cadence": "monthly",
            "first_date": "2026-03-02",
            "target": target,
            "runs_as": "simulated",
        }
    )


MIX = {"kind": "mix", "weights": {"AAA.US": 0.5, "BBB.US": 0.5}}


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
        for sid in ("s1", "s2"):
            s.execute(
                "INSERT INTO strategies (id, class_path, params_json, status, created_at,"
                " updated_at) VALUES (?, 'm:C', '{}', 'active', ?, ?)",
                [sid, NOW, NOW],
            )
        alice = Scope.for_user(
            UserRepository(s).create(display_name="Alice", role=Role.TRADER, actor="t")
        )
        pf = PortfolioRepository(s).create(alice, name="Mix")
    return path, alice, pf.id


def test_a_mix_plan_refuses_a_strategy_that_trades_in_its_portfolio(book):
    path, alice, pid = book
    with SqliteState(path) as s:
        plan = create_plan(
            s,
            owner_id=alice.user_id,
            portfolio_id=pid,
            terms=_terms(MIX),
            actor="t",
            today=TODAY,
        )
        assert mix_plan_on(s, pid) == plan.id
        subs = SubscriptionRepository(s)
        with pytest.raises(AccountsError, match="never both"):
            subs.subscribe(alice, strategy_id="s1", portfolio_id=pid, mode=Mode.PAPER)
        # alerts only never trade, so they may sit beside the plan
        alert = subs.subscribe(alice, strategy_id="s1", portfolio_id=pid, mode=Mode.NOTIFY)
        with pytest.raises(AccountsError, match="never both"):
            subs.set_mode(alice, alert.id, Mode.PAPER, reason="try")
        # an ended plan no longer runs the portfolio
        set_status(s, plan.id, "end", actor="t", today=TODAY)
        assert mix_plan_on(s, pid) is None
        subs.subscribe(alice, strategy_id="s2", portfolio_id=pid, mode=Mode.PAPER)
        assert follows_trading(s, pid) == ["s2"]


def test_a_follow_that_was_off_cannot_come_back_beside_a_mix_plan(book):
    path, alice, pid = book
    with SqliteState(path) as s:
        subs = SubscriptionRepository(s)
        follow = subs.subscribe(alice, strategy_id="s1", portfolio_id=pid, mode=Mode.PAPER)
        subs.disable(alice, follow.id)
        create_plan(
            s,
            owner_id=alice.user_id,
            portfolio_id=pid,
            terms=_terms(MIX),
            actor="t",
            today=TODAY,
        )
        with pytest.raises(AccountsError, match="never both"):
            subs.enable(alice, follow.id)
        assert follows_trading(s, pid) == []


def test_a_strategy_plan_sits_beside_its_follow(book):
    path, alice, pid = book
    with SqliteState(path) as s:
        SubscriptionRepository(s).subscribe(
            alice, strategy_id="s1", portfolio_id=pid, mode=Mode.PAPER
        )
        create_plan(
            s,
            owner_id=alice.user_id,
            portfolio_id=pid,
            terms=_terms({"kind": "strategy", "strategy_id": "s1"}),
            actor="t",
            today=TODAY,
        )
        assert mix_plan_on(s, pid) is None
        SubscriptionRepository(s).subscribe(
            alice, strategy_id="s2", portfolio_id=pid, mode=Mode.PAPER
        )
        assert sorted(follows_trading(s, pid)) == ["s1", "s2"]
