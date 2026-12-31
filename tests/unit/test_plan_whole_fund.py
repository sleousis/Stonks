"""One broad fund may be the whole of a fixed mix plan (REQ-PORT-RULE-5,
REQ-LEAD-BUY-3, decision LEAD4), and nothing else passes the cap per ticker."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.accounts import Role
from stonks.core.types import Order, Portfolio
from stonks.funds import Constituent, FundSnapshot
from stonks.plans import whole_fund
from stonks.production.risk import RiskPolicy, apply_risk
from stonks.production.rules import RiskContext
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import add_user
from tests.unit.plan_helpers import make_plan, plan_terms

DAY = date(2026, 3, 2)
ONE = {"kind": "mix", "weights": {"VT.US": 1.0}}


def _fund(weights: list[float], as_of: date = date(2026, 2, 1)) -> FundSnapshot:
    names = tuple(Constituent(holding=f"H{i}", weight=w) for i, w in enumerate(weights))
    return FundSnapshot(fund="VT.US", as_of=as_of, source="test", constituents=names)


BROAD = _fund([0.05] + [0.0095] * 100)


def _judge(snapshot: FundSnapshot | None, cap: float = 0.25) -> whole_fund.Broadness:
    return whole_fund.judge("VT.US", snapshot, cap=cap, day=DAY)


def test_a_fund_of_many_small_names_is_broad() -> None:
    seen = _judge(BROAD)
    assert seen.broad and (seen.names, seen.largest) == (101, 0.05)


@pytest.mark.parametrize(
    ("snapshot", "cap", "why"),
    [
        (None, 0.25, "cannot see"),
        (_fund([]), 0.25, "cannot see"),
        (_fund([0.0125] * 80, as_of=date(2025, 9, 1)), 0.25, "too old"),
        (_fund([0.1] * 10), 0.25, "fewer than 50"),
        (_fund([0.4] + [0.006] * 100), 0.25, "above your limit"),
        # a list that explains only half: the rest could be one name
        (_fund([0.005] * 100), 0.25, "above your limit"),
        (_fund([1.5] + [0.001] * 80), 0.25, "cannot be read"),
        (BROAD, 0.04, "above your limit"),
    ],
)
def test_a_fund_stonks_cannot_vouch_for_keeps_the_cap(snapshot, cap, why) -> None:
    seen = _judge(snapshot, cap)
    assert not seen.broad and why in (seen.problem or "")


@pytest.fixture
def state(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    owner = add_user(path, "pat@example.com", Role.TRADER)
    with SqliteState(path) as s:
        s.owner = owner  # type: ignore[attr-defined]
        yield s


def _yes(state, plan) -> None:
    whole_fund.confirm(
        state,
        plan_id=plan.id,
        owner_id=plan.owner_id,
        portfolio_id=plan.portfolio_id,
        seen=_judge(BROAD),
        actor="user:x",
    )


def test_it_counts_only_after_the_yes_and_only_while_the_fund_stays_broad(state) -> None:
    plan = make_plan(state, target=ONE)

    def now(terms=plan.terms, snapshot=BROAD):
        return whole_fund.whole_fund(state, plan.id, terms, lambda _t: _judge(snapshot))

    assert now() is None
    _yes(state, plan)
    _yes(state, plan)  # a second tap keeps the first
    assert now() == "VT.US"
    assert now(snapshot=None) is None
    # another fund, or a second one beside it, needs its own answer
    other = plan_terms(target={"kind": "mix", "weights": {"SPY.US": 1.0}})
    both = plan_terms(target={"kind": "mix", "weights": {"VT.US": 0.5, "SPY.US": 0.5}})
    assert now(terms=other) is None and now(terms=both) is None
    assert whole_fund.only_ticker(plan_terms(target={"kind": "strategy", "strategy_id": "s"})) is (
        None
    )
    whole_fund.take_back(
        state, plan_id=plan.id, portfolio_id="pf_x", ticker="VT.US", actor="user:x"
    )
    assert now() is None
    said = [r["action"] for r in state.sql("SELECT action FROM audit_log ORDER BY id")]
    assert "plan.whole_fund" in said and "plan.whole_fund_off" in said


def test_a_fund_that_is_not_broad_cannot_be_confirmed(state) -> None:
    plan = make_plan(state, target=ONE)
    with pytest.raises(ValueError, match="cannot see"):
        whole_fund.confirm(
            state,
            plan_id=plan.id,
            owner_id=plan.owner_id,
            portfolio_id="pf_x",
            seen=_judge(None),
            actor="user:x",
        )


# ---- the risk rule -----------------------------------------------------------------------


def _risk(ticker: str, whole: str | None, **policy) -> list[Order]:
    prices = {"VT.US": 100.0, "AAA.US": 100.0}
    rules = RiskPolicy(max_weight_per_ticker=0.25, **policy)
    book = Portfolio(cash=10_000.0)
    context = RiskContext(
        portfolio=book,
        prices=prices,
        asset_classes=dict.fromkeys(prices, "equity"),
        policy=rules,
        whole_fund=whole,
    )
    order = Order(client_id="c", ticker=ticker, side="buy", quantity=90.0)
    return apply_risk(
        [order], book, prices, dict.fromkeys(prices, "equity"), rules, context=context
    ).orders


def test_only_the_confirmed_fund_passes_the_cap_per_ticker() -> None:
    assert _risk("VT.US", "VT.US")[0].quantity == 90.0
    assert _risk("VT.US", None)[0].quantity == pytest.approx(25.0)
    assert _risk("AAA.US", "VT.US")[0].quantity == pytest.approx(25.0)


def test_every_other_limit_still_cuts_the_fund() -> None:
    [order] = _risk("VT.US", "VT.US", max_weight_per_asset_class={"equity": 0.5})
    assert order.quantity == pytest.approx(50.0)
    [kept] = _risk("VT.US", "VT.US", cash_buffer_fraction=0.2)
    assert 75.0 < kept.quantity <= 80.0  # the buffer, less what the buy itself costs
