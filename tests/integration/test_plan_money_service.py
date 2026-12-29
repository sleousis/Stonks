"""The money of a plan through the real plan service: one broad fund as the
whole mix (REQ-PORT-RULE-5), the standing order (REQ-LEAD-CASH-1), the totals
(REQ-LEAD-BUY-4), the cost with its conversion (REQ-LEAD-COST-1, -3), what
the broker offers (REQ-LEAD-BUY-8) and its own recurring plan
(REQ-LEAD-BUY-9). Nothing here talks to a broker."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pandas as pd
import pytest

from stonks.app import plan_costs
from stonks.app.errors import ConflictError
from stonks.app.plan_actions import AppPlanActions
from stonks.app.plan_views import PlanPreviewAsk
from stonks.app.plans import DraftOnlyError
from stonks.auth.errors import StepUpRequired
from stonks.config import Settings
from stonks.execution.brokers.base import PlanInstrument
from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.schemas import TickerProfile
from stonks.plans.runner import load_plan
from stonks.plans.terms import PlanTerms
from tests.fixtures.plan_world import PlanWorld
from tests.fixtures.synced_book import link, listed
from tests.integration.test_plan_service import _at_broker, _paper_days

START, END = date(2025, 1, 2), date(2025, 7, 31)
CLOSES = {
    "VT.US": lambda i: 100.0,
    "AAA.US": lambda i: 40.0,
    "SAP.XETRA": lambda i: 50.0,
}


@pytest.fixture
def world(tmp_path):
    w = PlanWorld(tmp_path, CLOSES, START, END)
    w.settings.production.risk.max_weight_per_ticker = 0.25
    with w.lake() as lake:
        lake.upsert_instrument_profile(
            _rows_to_df(
                [TickerProfile(id="SAP.XETRA", name="SAP", asset_class="equity", currency="EUR")]
            )
        )
        lake.upsert_fx_rates(
            pd.DataFrame(
                [
                    {
                        "base_currency": "EUR",
                        "quote_currency": "USD",
                        "observation_date": START,
                        "rate": 1.1,
                        "source": "test",
                    }
                ]
            )
        )
    return w


def _holdings(world: PlanWorld, fund: str, weights: list[float]) -> None:
    rows = [
        {"fund": fund, "as_of": date(2024, 12, 31), "holding": f"H{i}.US", "name": f"H{i}",
         "weight": w, "sector": None, "country": None, "source": "test"}
        for i, w in enumerate(weights)
    ]  # fmt: skip
    with world.lake() as lake:
        lake.upsert_fund_holdings(pd.DataFrame(rows), known_at=datetime(2025, 1, 1, tzinfo=UTC))


def _bought(world: PlanWorld, plan_id: str) -> float:
    return sum(world.plans.get(world.me(), plan_id).holdings.values())


# ---- one broad fund ----------------------------------------------------------------------


def test_one_broad_fund_is_the_whole_plan_only_after_the_yes(world):
    _holdings(world, "VT.US", [0.0125] * 80)
    pid = world.portfolio("Fund")
    world.at(START)
    plan = world.plan(pid, {"VT.US": 1.0}, amount=4_000.0, cadence="weekly")
    seen = world.plans.get(world.me(), plan.id).whole_fund
    assert (seen.names, seen.cap, seen.problem, seen.confirmed_at) == (80, 0.25, None, None)
    world.run(START)
    first = _bought(world, plan.id)
    # 10,000 to start with and 4,000 from the plan: the cap leaves a quarter
    assert 0 < first <= 35

    after = world.plans.set_whole_fund(world.me(), plan.id, "vt.us", yes=True)
    assert after.whole_fund.confirmed_at is not None
    world.run(date(2025, 1, 10))  # the 9th was a market holiday
    assert _bought(world, plan.id) > 45  # a quarter of the 18,000 now in it

    world.plans.set_whole_fund(world.me(), plan.id, "VT.US", yes=False)
    held = _bought(world, plan.id)
    world.run(date(2025, 1, 16))
    assert _bought(world, plan.id) == held  # above the cap again: nothing more


def test_a_fund_stonks_cannot_see_into_is_refused(world):
    pid = world.portfolio("Fund")
    world.at(START)
    plan = world.plan(pid, {"VT.US": 1.0})
    assert "cannot see" in world.plans.get(world.me(), plan.id).whole_fund.problem
    with pytest.raises(ConflictError, match="cannot be the whole plan"):
        world.plans.set_whole_fund(world.me(), plan.id, "VT.US", yes=True)
    with pytest.raises(ConflictError, match="not the only ticker"):
        world.plans.set_whole_fund(world.me(), plan.id, "AAA.US", yes=True)


@pytest.mark.parametrize("via", ["token", "assistant", "telegram"])
def test_a_machine_cannot_lift_the_cap_on_paper_either(world, via):
    _holdings(world, "VT.US", [0.0125] * 80)
    pid = world.portfolio("Fund")
    world.at(START)
    plan = world.plan(pid, {"VT.US": 1.0})
    with pytest.raises(DraftOnlyError):
        world.plans.set_whole_fund(world.me(via), plan.id, "VT.US", yes=True)


def test_a_mix_and_an_own_list_have_no_whole_fund(world):
    world.at(START)
    mix = world.plan(world.portfolio("A"), {"VT.US": 0.5, "AAA.US": 0.5})
    own = world.plan(world.portfolio("B"), {"VT.US": 1.0}, acts="remind")
    for plan in (mix, own):
        assert world.plans.get(world.me(), plan.id).whole_fund is None


# ---- what the page says of the money -----------------------------------------------------


def test_only_a_plan_with_your_own_money_names_a_standing_order_day(world):
    world.at(START)
    due = date(2025, 2, 3)  # a Monday
    own = world.plan(world.portfolio("A"), {"AAA.US": 1.0}, acts="remind", first_date=due)
    paper = world.plan(world.portfolio("B"), {"AAA.US": 1.0}, first_date=due)
    # three business days before: Wednesday
    assert world.plans.get(world.me(), own.id).next.standing_order_by == date(2025, 1, 29)
    assert world.plans.get(world.me(), paper.id).next.standing_order_by is None


def test_the_totals_add_up_to_the_cent(world):
    pid = world.portfolio("A")
    world.at(START)
    plan = world.plan(pid, {"AAA.US": 0.2, "VT.US": 0.2, "SAP.XETRA": 0.6}, amount=500.0)
    world.run(START)
    t = world.plans.get(world.me(), plan.id).totals
    assert t.deposited == 500.0 and t.invested > 0
    assert round(t.invested + t.fees + t.waiting + t.carried, 2) == t.deposited


def test_the_form_shows_the_conversion_and_its_least_fee_and_warns(world):
    pid = world.portfolio("A")
    world.at(START)
    body = {"portfolio_id": pid, "amount": 150.0, "currency": "USD", "cadence": "monthly",
            "first_date": START, "target": {"kind": "mix", "weights": {"SAP.XETRA": 1.0}}}  # fmt: skip
    nxt = world.plans.preview(world.me(), PlanPreviewAsk.model_validate(body)).next
    assert nxt.conversions == 1 and nxt.minimum_conversion_fee == 2.0
    assert nxt.conversion_fee >= 2.0 and nxt.fee_share > 0.01 and nxt.fee_warning
    home = body | {"target": {"kind": "mix", "weights": {"AAA.US": 1.0}}}
    nxt = world.plans.preview(world.me(), PlanPreviewAsk.model_validate(home)).next
    assert (nxt.conversions, nxt.conversion_fee) == (0, 0.0)


def test_the_cost_of_a_date_holds_the_share_tax(world):
    """A plan's planned cost and its ticket charge what the fill pays."""
    world.settings.backtest = Settings.model_validate(
        {"backtest": {"costs": {"market_taxes": {"enabled": True}}}}
    ).backtest

    def fees() -> float:
        ctx = world.plans._ctx
        with ctx.lake() as lake:
            buys = {"AAA.US": (10.0, 40.0)}
            return plan_costs.estimate(ctx, lake, "USD", buys, END, amount=400.0).commission

    before = fees()
    with world.lake() as lake:
        lake.upsert_instrument_profile(
            _rows_to_df(
                [
                    TickerProfile(
                        id="AAA.US",
                        name="AAA",
                        asset_class="equity",
                        currency="USD",
                        isin="FR0000121014",
                        security_type="common_stock",
                    )
                ]
            )
        )
    assert fees() - before == pytest.approx(400.0 * 0.004, rel=0.02)


# ---- at a broker -------------------------------------------------------------------------


@pytest.fixture
def real(world, monkeypatch):
    monkeypatch.setattr("stonks.accounts.subscriptions.connection_blockers", lambda s, p: [])
    monkeypatch.setattr("stonks.accounts.real_money.real_money_blockers", lambda s, u, *a: [])
    pid = world.portfolio("Broker")
    world.at(START)
    plan = world.plan(pid, {"VT.US": 1.0}, amount=300.0)
    _paper_days(world, plan.id, 20)
    _at_broker(world, pid, "gateway_readonly", "broker_paper", "live_small")
    return world, plan


def _to_broker(plan) -> PlanTerms:
    return PlanTerms.model_validate(plan.terms.model_dump() | {"book": "broker"})


def _offers(world, monkeypatch, answer) -> list[list[str]]:
    asked: list[list[str]] = []

    def instruments(_pid, tickers):
        asked.append(tickers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(world.execution, "plan_instruments", instruments)
    return asked


def test_a_derivative_is_refused_when_the_plan_moves_to_the_broker(real, monkeypatch):
    world, plan = real
    bad = PlanInstrument(False, False, "your broker sells it only as a derivative")
    _offers(world, monkeypatch, {"VT.US": bad})
    with pytest.raises(ConflictError, match="only as a derivative"):
        world.plans.change(world.me(fresh=True), plan.id, _to_broker(plan))
    _offers(world, monkeypatch, TimeoutError("down"))
    with pytest.raises(ConflictError, match="did not say"):
        world.plans.change(world.me(fresh=True), plan.id, _to_broker(plan))


def test_only_new_tickers_are_asked_about_so_a_plan_can_always_be_lowered(real, monkeypatch):
    world, plan = real
    asked = _offers(world, monkeypatch, {"VT.US": PlanInstrument(True, True, None)})
    there = world.plans.change(world.me(fresh=True), plan.id, _to_broker(plan))
    assert asked == [["VT.US"]]
    lower = there.terms.model_copy(update={"amount": 100.0})
    world.plans.change(world.me(), plan.id, lower)
    assert asked == [["VT.US"]]


def test_the_yes_for_a_real_plan_needs_the_second_factor(real, monkeypatch):
    world, plan = real
    _holdings(world, "VT.US", [0.0125] * 80)
    _offers(world, monkeypatch, {})
    world.plans.change(world.me(fresh=True), plan.id, _to_broker(plan))
    with pytest.raises(StepUpRequired):
        world.plans.set_whole_fund(world.me(), plan.id, "VT.US", yes=True)
    assert world.plans.set_whole_fund(world.me(fresh=True), plan.id, "VT.US", yes=True).whole_fund
    world.plans.set_whole_fund(world.me(), plan.id, "VT.US", yes=False)  # never needs one


# ---- the broker's own recurring plan -----------------------------------------------------


def _ib(world, **over):
    pid = world.portfolio("IB")
    world.at(START)
    with world.state() as s, s.transaction():
        link(s, pid, provider="ibkr")
    body = {"amount": 150.0, "acts": "remind"} | over
    return pid, world.plan(pid, {"VT.US": 1.0}, **body)


def test_the_brokers_own_plan_is_named_first_when_whole_shares_waste_much(world):
    _pid, plan = _ib(world)
    own = world.plans.get(world.me(), plan.id).own_plan
    assert own.broker == "Interactive Brokers" and own.better and own.idle_share == 0.3333
    assert [(ln.ticker, ln.amount, ln.below_minimum) for ln in own.lines] == [
        ("VT.US", 150.0, False)
    ]
    # an amount that buys whole shares has no need of it
    fits = plan.terms.model_copy(update={"amount": 1_000.0})
    assert not world.plans.change(world.me(), plan.id, fits).own_plan.better
    small = plan.terms.model_copy(update={"amount": 8.0})
    changed = world.plans.change(world.me(), plan.id, small).own_plan
    assert changed.lines[0].below_minimum and not changed.better


def test_the_brokers_buys_fill_in_the_list_and_stonks_orders_nothing(world):
    pid, plan = _ib(world, broker_plan=True)
    world.run(START)
    with world.state() as s, s.transaction():
        listed(s, pid, "trade", date(2025, 1, 3), ticker="VT.US", quantity=1.49, price=100.0,
               amount=-149.35, fee=0.35)  # fmt: skip
    world.run(date(2025, 1, 6))
    [day] = world.plans.dates(world.me(), plan.id)
    [line] = day.lines
    assert line.from_broker_sync and not line.entered_by_you
    assert line.entered_shares == pytest.approx(1.49)
    assert (
        world.sql("SELECT * FROM orders") == [] and world.sql("SELECT * FROM order_tickets") == []
    )


def test_a_broker_without_its_own_plan_cannot_do_the_buying(world):
    world.at(START)
    with pytest.raises(ConflictError, match="recurring plan of its own"):
        world.plan(world.portfolio("A"), {"VT.US": 1.0}, acts="remind", broker_plan=True)


def test_a_plans_own_fill_is_never_taken_for_the_brokers_plan(world):
    pid, plan = _ib(world, broker_plan=True)
    with world.state() as s, s.transaction():
        n = listed(s, pid, "trade", START, ticker="VT.US", quantity=1.5, price=100.0)
        s.execute("UPDATE broker_activities SET provider_activity_id = 'exec:e1' WHERE id = ?", [n])
    with world.state() as s:
        actions = AppPlanActions(world.context, s, world.sent.append)
        row = load_plan(s, plan.id)
        assert len(actions.broker_trades(row, START, START)) == 1
        now = world.now.isoformat()
        s.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at,"
            " updated_at, portfolio_id, origin) VALUES ('c1', 'VT.US', 'buy', 1.5, 'market',"
            " 'filled', ?, ?, ?, 'manual')",
            [now, now, pid],
        )
        s.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id, broker_exec_id) VALUES ('c1', 'VT.US', 1.5, 100, 0, ?, ?, 'e1')",
            [now, pid],
        )
        assert actions.broker_trades(row, START, START) == []
