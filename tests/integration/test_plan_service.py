"""The plan service over real stores: previews, the way to a broker, who may
change a real-money plan, drift, splits and the gates into real money
(REQ-LEAD-PLAN-3, -11, -12, REQ-LEAD-BUY-5, -6, REQ-LEAD-COST-5,
REQ-LEAD-EASE-3). Nothing here talks to a broker."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from stonks.accounts.rules import AccountProfile
from stonks.accounts.rules.profiles import set_profile
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.plan_actions import AppPlanActions
from stonks.app.plan_views import PlanDraftCreate, PlanLineMark, PlanPreviewAsk
from stonks.app.plans import DraftOnlyError, SplitQuestionError
from stonks.app.tickets import APPROVE_PHRASE, TicketApproval, TicketService
from stonks.auth.errors import StepUpRequired
from stonks.backtest.costs import CostModelSettings, Trade
from stonks.core.types import Order
from stonks.plans.books import mix_plan_running
from stonks.plans.runner import load_plan
from stonks.plans.terms import PlanTerms
from stonks.production.live.gates import GateFacts, gate_report
from stonks.production.live.path import real_money_path
from stonks.production.live.settings import StageGateSettings, SubmitSettings
from stonks.production.live.stages import change_stage, real_money_books
from stonks.production.tickets import submit_window, write_tickets
from stonks.store.state import SqliteState
from tests.fixtures.plan_world import PlanWorld

START, END = date(2025, 1, 2), date(2025, 7, 31)
MIX = {"AAA.US": 0.5, "BBB.US": 0.5}

CLOSES = {
    "AAA.US": lambda i: 40.0 + 0.9 * i,  # runs away from the mix
    "BBB.US": lambda i: 50.0,
    "BIG.US": lambda i: 1_200.0,
}


@pytest.fixture
def world(tmp_path):
    return PlanWorld(tmp_path, CLOSES, START, END)


def _body(world: PlanWorld, pid: str, mix: dict[str, float], **over) -> PlanPreviewAsk:
    return PlanPreviewAsk.model_validate(
        {
            "portfolio_id": pid,
            "amount": 300.0,
            "currency": "USD",
            "cadence": "monthly",
            "first_date": START,
            "target": {"kind": "mix", "weights": mix},
        }
        | over
    )


def _restrict(world: PlanWorld, pid: str, ticker: str) -> None:
    """The account may not buy ``ticker``: it is on its restricted list."""
    with world.state() as state:
        set_profile(state, AccountProfile(portfolio_id=pid, jurisdiction="us"), actor="t")
        state.execute(
            "INSERT INTO account_restricted (portfolio_id, ticker, reason, source, created_at)"
            " VALUES (?, ?, 'you work there', 'owner', '2025-01-01T00:00:00+00:00')",
            [pid, ticker],
        )


def test_a_plan_counts_the_share_tax_before_it_buys(world):
    """REQ-LAB-DATA-21, REQ-LEAD-EASE-2: the form shows the French tax, and a
    paper date keeps room for it, so it never spends more than its money."""
    with world.lake() as lake:
        lake.con.execute(
            "UPDATE instruments SET isin = 'FR0000121014', security_type = 'common_stock'"
            " WHERE id = 'BBB.US'"
        )
    pid = world.portfolio("Taxed")
    world.at(START)

    def fees(enabled: bool) -> float:
        world.settings.backtest.costs = CostModelSettings.model_validate(
            {"market_taxes": {"enabled": enabled}}
        )
        found = world.plans.preview(world.me(), _body(world, pid, {"BBB.US": 1.0}))
        assert found.next is not None and found.next.estimated_fees is not None
        return found.next.estimated_fees

    free, taxed = fees(False), fees(True)
    assert taxed - free == pytest.approx(300.0 * 0.003, rel=0.2)  # the rate until April 2025
    world.plan(pid, {"BBB.US": 1.0}, amount=300.0)
    world.run(START)
    with world.state() as state:
        actions = AppPlanActions(world.context, state, world.sent.append, day=START)
        [row] = state.sql("SELECT id FROM invest_plans")
        rules = actions.rules(load_plan(state, row["id"]), "paper", ["BBB.US"])
    fee = rules.cost_model.cost(Trade(ticker="BBB.US", side="buy", quantity=6, price=50.0)).fee
    assert fee >= 300.0 * 0.003 - 0.01


# ---- before it is saved (BUY-5, BUY-3) -------------------------------------------------


def test_the_form_says_how_long_to_save_for_an_expensive_share(world):
    pid = world.portfolio("New")
    world.at(START)
    view = world.plans.preview(world.me(), _body(world, pid, {"BIG.US": 0.5, "BBB.US": 0.5}))
    [saving] = view.saving
    assert (saving.ticker, saving.price) == ("BIG.US", 1_200.0)
    # 150 a month toward 1,200
    assert saving.months == saving.dates == 8
    assert view.next is not None and view.problems == []
    by_ticker = {ln.ticker: ln for ln in view.next.lines}
    assert by_ticker["BIG.US"].shares == 0 and by_ticker["BIG.US"].reason
    assert by_ticker["BBB.US"].shares >= 1
    quarterly = _body(world, pid, {"BIG.US": 1.0}, cadence="quarterly")
    [slow] = world.plans.preview(world.me(), quarterly).saving
    assert (slow.dates, slow.months) == (4, 12)
    assert world.sql("SELECT id FROM invest_plans") == []  # nothing was saved


def test_a_share_the_amount_pays_for_needs_no_saving(world):
    pid = world.portfolio("New")
    world.at(START)
    assert world.plans.preview(world.me(), _body(world, pid, MIX)).saving == []


def test_the_form_names_each_limit_that_would_cut_a_buy(world):
    world.settings.production.risk.max_weight_per_ticker = 0.25
    pid = world.portfolio("New")
    world.at(START)
    body = _body(world, pid, {"BBB.US": 1.0}, acts="auto", amount=90_000.0)
    view = world.plans.preview(world.me(), body)
    assert [cut.ticker for cut in view.limits] == ["BBB.US"]
    assert view.limits[0].allowed < view.limits[0].asked and view.limits[0].reason


# ---- may you buy it? (COST-5) ----------------------------------------------------------


def test_a_real_money_plan_refuses_what_you_may_not_buy_and_paper_only_says_so(world):
    pid = world.portfolio("Mine")
    world.at(START)
    _restrict(world, pid, "AAA.US")
    reminder = _body(world, pid, MIX)  # you buy it yourself, with your own money
    preview = world.plans.preview(world.me(), reminder)
    assert preview.buyable is not None and preview.buyable.buyable is False
    [name] = preview.buyable.names
    assert name.ticker == "AAA.US" and name.reason
    assert any("AAA.US" in p for p in preview.problems)
    with pytest.raises(ConflictError, match=r"AAA\.US"):
        world.plans.create(world.me(), reminder)

    paper = _body(world, pid, MIX, acts="auto")
    said = world.plans.preview(world.me(), paper)
    assert said.problems == [] and said.buyable is not None and said.buyable.blocked == 1
    assert world.plans.create(world.me(), paper).money == "paper"


def test_a_ticker_the_plan_stopped_buying_does_not_block_its_other_changes(world):
    """What the account may not buy any more is not bought, so the person can
    still lower the amount. Another ticker they may not buy is refused."""
    pid = world.portfolio("Mine")
    world.at(START)
    plan = world.plan(pid, MIX, acts="remind")
    _restrict(world, pid, "AAA.US")
    world.run(START)
    assert [s.ticker for s in world.plans.get(world.me(), plan.id).stops] == ["AAA.US"]
    lower = plan.terms.model_copy(update={"amount": 100.0})
    assert world.plans.change(world.me(), plan.id, lower).terms.amount == 100.0
    _restrict(world, pid, "BIG.US")
    other = PlanTerms.model_validate(
        plan.terms.model_dump()
        | {"target": {"kind": "mix", "weights": {"BBB.US": 0.5, "BIG.US": 0.5}}}
    )
    with pytest.raises(ConflictError, match=r"BIG\.US"):
        world.plans.change(world.me(), plan.id, other)


def test_the_preview_of_a_change_keeps_what_the_plan_stopped_buying(world):
    pid = world.portfolio("Mine")
    world.at(START)
    plan = world.plan(pid, MIX, acts="remind")
    _restrict(world, pid, "AAA.US")
    world.run(START)
    view = world.plans.preview(world.me(), _body(world, pid, MIX, plan_id=plan.id))
    assert view.next is not None
    lines = {ln.ticker: ln for ln in view.next.lines}
    assert lines["AAA.US"].shares == 0 and "stopped buying" in (lines["AAA.US"].reason or "")
    assert lines["AAA.US"].held_back == 150.0


def test_an_account_nobody_described_is_not_checked(world):
    pid = world.portfolio("Mine")
    world.at(START)
    view = world.plans.preview(world.me(), _body(world, pid, MIX))
    assert view.buyable is not None
    assert view.buyable.checked is False and view.buyable.not_checked


def test_a_strategy_is_judged_by_every_instrument_it_can_choose(world):
    from stonks.app.buyable import BuyableService
    from stonks.registry.store import StrategyRegistry
    from stonks.strategies.examples.buy_and_hold import BuyAndHold

    pid = world.portfolio("Mine")
    _restrict(world, pid, "AAA.US")
    with world.state() as state:
        registry = StrategyRegistry(state, world.settings.registry.artifacts_dir)
        registry.register(
            BuyAndHold({"ticker": "AAA.US", "allocation": 0.5}), [], strategy_id="hold"
        )
    view = BuyableService(world.context).check(world.me(), strategy_id="hold", portfolio_id=pid)
    assert view.checked and view.buyable is False
    assert "AAA.US" in [n.ticker for n in view.names]
    with pytest.raises(NotFoundError):
        BuyableService(world.context).check(world.me(), strategy_id="nope", portfolio_id=pid)
    with pytest.raises(ValidationError):
        BuyableService(world.context).check(world.me())


# ---- drift (BUY-6) ---------------------------------------------------------------------


def test_a_plan_outside_its_band_suggests_a_rebalance_and_never_sells(world):
    pid = world.portfolio("Drifts")
    world.at(START)
    plan = world.plan(pid, MIX, amount=2_000.0, cadence="quarterly")
    world.run(START)
    close = world.plans.get(world.me(), plan.id).drift
    assert close is not None and close.band == 0.05 and not close.suggest
    later = world.sessions[70]
    world.run(later)
    held = world.plans.get(world.me(), plan.id)
    assert held.drift is not None and held.drift.suggest and held.drift.largest > 0.05
    view = world.plans.rebalance(world.me(), plan.id)
    sides = {ln.ticker: ln.side for ln in view.trades.lines if ln.quantity}
    assert sides["AAA.US"] == "sell" and view.trades.total_cost > 0
    [sell] = [ln for ln in view.trades.lines if ln.side == "sell"]
    assert view.tax_known and sell.tax is not None and sell.tax.gain > 0  # lot by lot
    assert set(view.targets) == {"AAA.US", "BBB.US"} and sum(view.targets.values()) <= 1.0
    assert world.sql("SELECT 1 FROM orders WHERE side = 'sell'") == []
    # a wider band of the person's own asks for nothing
    wide = held.terms.model_copy(update={"drift_band": 0.4})
    changed = world.plans.change(world.me(), plan.id, wide)
    assert changed.drift is not None and not changed.drift.suggest


# ---- the way to a broker (PLAN-3) ------------------------------------------------------


def _at_broker(world: PlanWorld, pid: str, *stages: str) -> None:
    with world.state() as state:
        state.execute("UPDATE portfolios SET kind = 'broker' WHERE id = ?", [pid])
        for stage in stages:
            change_stage(
                state,
                pid,
                stage,  # type: ignore[arg-type]
                actor="t",
                reason="r",
                gate_report={"target": stage, "passed": True},
            )


def _paper_days(world: PlanWorld, plan_id: str, n: int) -> None:
    with world.state() as state:
        for day in world.sessions[:n]:
            state.execute(
                "INSERT INTO invest_plan_paper_days (plan_id, day, owner_id) VALUES (?, ?, ?)",
                [plan_id, day.isoformat(), world.owner.user_id],
            )


@pytest.fixture
def ready(world, monkeypatch):
    """A mix plan with its paper days done, on a portfolio at a broker whose
    connection and account checks are clear."""
    monkeypatch.setattr("stonks.accounts.subscriptions.connection_blockers", lambda s, p: [])
    monkeypatch.setattr("stonks.accounts.real_money.real_money_blockers", lambda s, u, *a: [])
    # the broker sells only the real share, so it has nothing to say about the mix
    monkeypatch.setattr(world.execution, "plan_instruments", lambda _pid, _tickers: {})
    pid = world.portfolio("Broker")
    world.at(START)
    plan = world.plan(pid, MIX, amount=300.0)
    _paper_days(world, plan.id, 20)
    return world, pid, plan


def test_a_plan_starts_as_reminders_or_on_paper(world):
    pid = world.portfolio("New")
    world.at(START)
    with pytest.raises(ConflictError, match="simulated"):
        world.plan(pid, MIX, book="broker")
    _at_broker(world, pid)
    with pytest.raises(ConflictError, match="0 of 20 paper days"):
        world.plan(pid, MIX, book="broker")


def test_a_new_plan_never_starts_at_the_broker_even_with_no_paper_days_asked(ready):
    """An install may ask for no paper days. A plan still starts on paper, so
    the move to real money always passes the second factor."""
    world, pid, plan = ready
    world.plans.act(world.me(), plan.id, "end")
    _at_broker(world, pid, "gateway_readonly", "broker_paper", "live_small")
    world.settings.production.live.stages.min_paper_days = 0
    with pytest.raises(ConflictError, match="starts on paper"):
        world.plan(pid, MIX, book="broker")


def test_real_money_opens_only_through_paper_days_stage_and_checks(ready):
    world, pid, plan = ready
    at_broker = PlanTerms.model_validate(plan.terms.model_dump() | {"book": "broker"})
    _at_broker(world, pid)
    with pytest.raises(ConflictError, match="live stage"):
        world.plans.change(world.me(fresh=True), plan.id, at_broker)
    _at_broker(world, pid, "gateway_readonly", "broker_paper")
    paper = world.plans.change(world.me(), plan.id, at_broker)  # the broker's paper account
    assert (paper.next_book, paper.money) == ("broker_paper", "paper")
    _at_broker(world, pid, "live_small")
    now = world.plans.get(world.me(), plan.id)
    assert (now.next_book, now.money) == ("real", "real")
    with world.state() as state:
        assert real_money_books(state) == 1
    # more real money asks for a second factor, less never does
    more = at_broker.model_copy(update={"amount": 400.0})
    with pytest.raises(StepUpRequired):
        world.plans.change(world.me(), plan.id, more)
    world.plans.change(world.me(), plan.id, at_broker.model_copy(update={"amount": 200.0}))
    assert world.plans.change(world.me(fresh=True), plan.id, more).terms.amount == 400.0
    assert world.plans.act(world.me(), plan.id, "pause").status == "paused"
    with pytest.raises(StepUpRequired):
        world.plans.act(world.me(), plan.id, "resume")


def test_the_first_gate_counts_the_plans_own_paper_days(ready):
    world, pid, plan = ready
    _at_broker(world, pid)
    with world.state() as state:
        report = gate_report(state, pid, facts=GateFacts(broker_linked=True))
        path = real_money_path(
            state,
            pid,
            report=report,
            facts=GateFacts(broker_linked=True),
            account_blockers=[],
            settings=StageGateSettings(),
            today=START,
        )
    assert report.passed, [c for c in report.checks if c.passed is False]
    items = {i.key: i for i in path.items}
    assert items["paper_days"].state == "done" and items["go_live"].state == "done"
    world.plans.act(world.me(), plan.id, "pause")
    with world.state() as state:
        paused = gate_report(state, pid, facts=GateFacts(broker_linked=True))
    assert not paused.passed
    with world.state() as state:
        running = mix_plan_running(state, pid)
    assert running is not None and running.paper_days == 20


# ---- only a draft from outside (EASE-3) --------------------------------------------------


@pytest.fixture
def real(ready):
    world, pid, plan = ready
    _at_broker(world, pid, "gateway_readonly", "broker_paper", "live_small")
    terms = PlanTerms.model_validate(plan.terms.model_dump() | {"book": "broker"})
    return world, world.plans.change(world.me(fresh=True), plan.id, terms)


def test_less_real_money_is_possible_while_the_link_to_the_broker_is_down(real, monkeypatch):
    """The checks guard the step to the broker. A person who is there may
    always put in less, and more still asks for the second factor."""
    world, plan = real
    down = ["the portfolio is not linked to a broker connection"]
    monkeypatch.setattr("stonks.accounts.subscriptions.connection_blockers", lambda s, p: down)
    less = plan.terms.model_copy(update={"amount": 100.0})
    assert world.plans.change(world.me(), plan.id, less).terms.amount == 100.0
    with pytest.raises(StepUpRequired):
        world.plans.change(world.me(), plan.id, plan.terms)
    # a step away and back meets them again
    world.plans.change(world.me(), plan.id, less.model_copy(update={"book": "paper"}))
    with pytest.raises(ConflictError, match="not linked"):
        world.plans.change(world.me(fresh=True), plan.id, less)


@pytest.mark.parametrize("via", ["token", "assistant", "telegram"])
def test_a_machine_can_only_draft_a_change_to_a_real_money_plan(real, via):
    world, plan = real
    who = world.me(via)
    lower = plan.terms.model_copy(update={"amount": 100.0})
    with pytest.raises(DraftOnlyError):
        world.plans.change(who, plan.id, lower)
    with pytest.raises(DraftOnlyError):
        world.plans.act(who, plan.id, "pause")
    draft = world.plans.draft(who, plan.id, PlanDraftCreate(action="change", terms=lower))
    now = world.plans.get(world.me(), plan.id)
    assert now.terms.amount == 300.0 and [d.id for d in now.drafts] == [draft.id]
    with pytest.raises(DraftOnlyError):
        world.plans.apply_draft(who, plan.id, draft.id)
    done = world.plans.apply_draft(world.me(), plan.id, draft.id)
    assert done.terms.amount == 100.0 and done.drafts == []
    with pytest.raises(ConflictError, match="applied already"):
        world.plans.apply_draft(world.me(), plan.id, draft.id)


def test_a_draft_that_raises_the_stake_asks_the_person_for_the_second_factor(real):
    world, plan = real
    more = plan.terms.model_copy(update={"amount": 900.0})
    draft = world.plans.draft(
        world.me("assistant"), plan.id, PlanDraftCreate(action="change", terms=more)
    )
    assert draft.created_by == "the assistant"
    with pytest.raises(StepUpRequired):
        world.plans.apply_draft(world.me(), plan.id, draft.id)
    # still open: the refused try changed nothing
    assert [d.id for d in world.plans.get(world.me(), plan.id).drafts] == [draft.id]
    kept = world.plans.discard_draft(world.me(), plan.id, draft.id)
    assert kept.drafts == [] and kept.terms.amount == 300.0


def test_a_machine_changes_a_paper_plan_directly(world):
    pid = world.portfolio("Paper")
    world.at(START)
    plan = world.plan(pid, MIX)
    changed = plan.terms.model_copy(update={"amount": 250.0})
    assert world.plans.change(world.me("token"), plan.id, changed).terms.amount == 250.0


def test_a_machine_only_drafts_a_change_to_a_reminder_plan(world):
    """The person buys its list with their own money, so it is real money too."""
    pid = world.portfolio("By hand")
    world.at(START)
    plan = world.plan(pid, MIX, acts="remind")
    assert plan.money == "real"
    more = plan.terms.model_copy(update={"amount": 5_000.0})
    with pytest.raises(DraftOnlyError):
        world.plans.change(world.me("assistant"), plan.id, more)
    # a paper plan never becomes one without the person either
    paper = world.plan(world.portfolio("Paper"), MIX)
    by_hand = paper.terms.model_copy(update={"acts": "remind"})
    with pytest.raises(DraftOnlyError):
        world.plans.change(world.me("token"), paper.id, by_hand)
    assert world.plans.change(world.me(), plan.id, more).terms.amount == 5_000.0


def test_another_persons_plan_reads_as_missing(world):
    from stonks.accounts import Role, UserRepository
    from stonks.auth.principal import ROLE_SCOPES, Principal

    pid = world.portfolio("Mine")
    world.at(START)
    plan = world.plan(pid, MIX)
    with world.state() as state:
        bob = UserRepository(state).create(display_name="Bob", role=Role.ADMIN, actor="t")
    other = Principal.create(
        user_id=bob.id,
        kind="human",
        role=Role.ADMIN,
        scopes=ROLE_SCOPES[Role.ADMIN],
        mfa_fresh=True,
        via="session",
    )
    for call in (
        lambda: world.plans.get(other, plan.id),
        lambda: world.plans.act(other, plan.id, "end"),
        lambda: world.plans.replay(other, plan.id),
        lambda: world.plans.rebalance(other, plan.id),
        lambda: world.plans.draft(other, plan.id, PlanDraftCreate(action="end")),
    ):
        with pytest.raises(NotFoundError):
            call()


# ---- asking first, splits, stops (PLAN-3, PLAN-11, PLAN-12) --------------------------------


def test_ask_me_first_waits_for_the_yes(world):
    pid = world.portfolio("Asks")
    world.at(START)
    plan = world.plan(pid, MIX, acts="ask")
    world.run(START)
    assert world.sql("SELECT 1 FROM orders") == []
    assert world.sql("SELECT 1 FROM portfolio_cash_flows") == []
    [day] = world.plans.dates(world.me(), plan.id)
    assert day.answer == "waiting"
    done = world.plans.answer(world.me(), plan.id, START, yes=True)
    assert (done.state, done.answer) == ("bought", "approved")
    assert len(world.sql("SELECT 1 FROM orders")) == 2
    with pytest.raises(ConflictError):
        world.plans.answer(world.me(), plan.id, START, yes=False)


def test_a_fill_in_old_shares_is_asked_about(world):
    pid = world.portfolio("Hand")
    world.at(START)
    plan = world.plans.create(world.me(), _body(world, pid, {"BBB.US": 1.0}, amount=520.0))
    world.run(START)
    [line] = world.plans.dates(world.me(), plan.id)[0].lines
    assert line.shares == 10
    split_day = world.sessions[3]
    with world.lake() as lake:
        lake.upsert_stock_splits(
            pd.DataFrame([{"ticker": "BBB.US", "date": split_day, "ratio": 5.0}])
        )
    world.at(split_day)
    typed = PlanLineMark(mark="changed", shares=10, price=50.0)
    with pytest.raises(SplitQuestionError) as asked:
        world.plans.mark(world.me(), plan.id, START, "BBB.US", typed)
    extra = asked.value.problem_extensions()["split"]
    assert (extra["factor"], extra["new_shares"]) == (5.0, 50.0)
    [line] = world.plans.dates(world.me(), plan.id)[0].lines
    assert line.status == "open" and (line.shares, line.listed_shares) == (50, 10)
    old = typed.model_copy(update={"counted": "old"})
    world.plans.mark(world.me(), plan.id, START, "BBB.US", old)
    assert world.plans.get(world.me(), plan.id).holdings == {"BBB.US": 50.0}


def test_a_delisted_ticker_is_told_the_same_day_and_its_money_is_kept(world):
    pid = world.portfolio("Stops")
    world.at(START)
    plan = world.plan(pid, MIX, amount=400.0)
    world.run(START)
    gone = world.sessions[10]
    with world.lake() as lake:
        lake.con.execute(
            "UPDATE instruments SET is_delisted = TRUE, delisted_date = ? WHERE id = 'AAA.US'",
            [gone],
        )
    world.sent.clear()
    world.run(gone)
    assert any("AAA.US" in e.body for e in world.sent)
    due = next(d for d in world.sessions if d >= date(2025, 2, 2))
    world.run(due)
    view = world.plans.get(world.me(), plan.id)
    [stop] = view.stops
    assert (stop.ticker, stop.kind) == ("AAA.US", "delisted")
    assert stop.kept == pytest.approx(200.0)  # its half of the date, for nobody else
    latest = world.plans.dates(world.me(), plan.id)[0]
    bought = {ln.ticker: ln.money for ln in latest.lines if ln.filled_shares}
    assert set(bought) == {"BBB.US"} and bought["BBB.US"] <= 400.0


# ---- the past (EASE-3) --------------------------------------------------------------------


def test_a_replay_runs_the_plans_own_terms_beside_cash_and_a_benchmark(world):
    pid = world.portfolio("Replay")
    world.at(END)
    plan = world.plans.create(world.me(), _body(world, pid, MIX, first_date=date(2025, 7, 15)))
    view = world.plans.replay(world.me(), plan.id, start=START, end=END, benchmark="bbb.us")
    assert view.dates == 7  # the 15th of January to July
    assert view.plan.deposited == view.cash.deposited == 300.0 * 7
    assert view.plan.value > view.cash.value and view.benchmark is not None
    assert view.curve[-1].deposited == 2_100.0 and view.curve[0].day >= date(2025, 1, 15)
    assert any("past" in n.lower() for n in view.notes)
    with pytest.raises(ConflictError, match="no prices"):
        world.plans.replay(world.me(), plan.id, start=START, end=END, benchmark="NOPE.US")
    with pytest.raises(ValidationError):
        world.plans.replay(world.me(), plan.id, start=END, end=START)


def test_a_short_replay_names_no_start_month(world):
    """REQ-LEAD-SIM-3: each start needs a year, so half a year names none."""
    pid = world.portfolio("Starts")
    world.at(END)
    plan = world.plans.create(world.me(), _body(world, pid, MIX, first_date=date(2025, 7, 15)))
    short = world.plans.replay(world.me(), plan.id, start=START, end=END)
    assert short.start_months is None  # seven months hold no year


def test_a_plan_on_a_strategy_is_replayed_as_a_backtest_with_its_deposits(world):
    """REQ-LEAD-SIM-4: the strategy gets the plan's amount on every due date,
    beside the same money in cash and in the benchmark."""
    from stonks.app.plan_strategy_replay import replay_now
    from stonks.plans.store import create_plan
    from stonks.registry.store import StrategyRegistry
    from stonks.strategies.examples.buy_and_hold import BuyAndHold

    pid = world.portfolio("Follows")
    terms = PlanTerms.model_validate(
        {
            "name": "Follow",
            "amount": 300.0,
            "currency": "USD",
            "cadence": "monthly",
            "first_date": date(2025, 7, 15),
            "target": {"kind": "strategy", "strategy_id": "hold"},
        }
    )
    with world.state() as state:
        registry = StrategyRegistry(state, world.settings.registry.artifacts_dir)
        registry.register(BuyAndHold({"ticker": "AAA.US"}), [], strategy_id="hold")
        plan = create_plan(
            state,
            owner_id=world.owner.user_id,
            portfolio_id=pid,
            terms=terms,
            actor="t",
            today=START,
        )
    world.at(END)
    request = world.plans.strategy_replay(
        world.me(), plan.id, start=START, end=END, benchmark="bbb.us"
    )
    assert request.start == date(2025, 1, 15) and request.initial_cash == 300.0
    assert [d.day.isoformat() for d in request.deposits] == [
        f"2025-{month:02d}-15" for month in range(2, 8)
    ]
    result = replay_now(world.context, request, owner_id=world.owner.user_id)
    money = result.money
    assert money is not None and money.deposits == 7
    assert money.strategy.deposited == money.cash.deposited == 2_100.0
    assert money.cash.value == 2_100.0 and money.cash.money_return == pytest.approx(0.0, abs=1e-9)
    assert money.benchmark is not None
    assert money.benchmark.value == pytest.approx(2_100.0)  # a flat price
    # the return of the money is not the money put in
    assert result.final_return is not None and result.final_return < 2.0
    with pytest.raises(ValidationError, match="backtest of the strategy"):
        world.plans.replay(world.me(), plan.id, start=START, end=END)
    mix = world.plans.create(world.me(), _body(world, world.portfolio("Mix"), MIX, first_date=END))
    with pytest.raises(ValidationError, match="fixed mix"):
        world.plans.strategy_replay(world.me(), mix.id)


def test_erasing_a_person_takes_every_plan_table(world):
    from stonks.accounts.hooks.plans import PlansHook

    with world.state() as state:
        owned = {
            r["name"]
            for r in state.sql("SELECT name FROM sqlite_master WHERE type = 'table'")
            if str(r["name"]).startswith("invest_plan")
        }
    assert owned == {table for table, _ in PlansHook.personal}


def test_the_hint_of_the_next_date_never_touches_the_state(world, tmp_path):
    pid = world.portfolio("Quiet")
    world.at(START)
    plan = world.plan(pid, MIX)
    with SqliteState(world.settings.state.path) as state:
        before = state.sql("SELECT COUNT(*) AS n FROM audit_log")[0]["n"]
    world.plans.get(world.me(), plan.id)
    world.plans.preview(world.me(), _body(world, pid, MIX, plan_id=plan.id))
    world.at(START + timedelta(days=1))
    world.plans.list(world.me())
    with SqliteState(world.settings.state.path) as state:
        assert state.sql("SELECT COUNT(*) AS n FROM audit_log")[0]["n"] == before


def test_approving_a_ticket_after_a_split_approves_it_in_new_shares(world, monkeypatch):
    """The ticket waits over a split: the yes is to the shares that go out
    (REQ-LEAD-PLAN-12)."""
    monkeypatch.setattr("stonks.accounts.real_money.require_real_money", lambda *a, **k: None)
    pid = world.portfolio("Broker")
    decided, split_day = world.sessions[0], world.sessions[1]
    order = Order(
        client_id="c_split",
        ticker="BBB.US",
        side="buy",
        quantity=10.0,
        order_type="limit",
        limit_price=50.0,
        decision_price=50.0,
    )
    with world.state() as state:
        [ticket] = write_tickets(
            state,
            [order],
            portfolio_id=pid,
            tick_id=None,
            as_of=decided,
            window=lambda o: submit_window(decided, SubmitSettings(), o.ticker),
            hold=lambda _o: "approve_mode",
            now=datetime.combine(decided, time(22, 0), UTC),
        )
    with world.lake() as lake:
        lake.upsert_stock_splits(
            pd.DataFrame([{"ticker": "BBB.US", "date": split_day, "ratio": 5.0}])
        )
    morning = datetime.combine(split_day, time(9, 0), UTC)
    tickets = TicketService(world.context, clock=lambda: morning)
    [view] = tickets.approve(
        world.owner,
        TicketApproval(ticket_ids=[ticket.id], reason="the split is fine"),
        confirmation=APPROVE_PHRASE,
    ).items
    assert (view.status, view.quantity, view.limit_price) == ("approved", 50.0, 10.0)


def test_an_order_that_ended_early_keeps_what_it_bought(real, monkeypatch):
    """A cancelled ticket with 1 of 3 shares filled is 1 share bought, so its
    money is not carried and spent again."""
    world, plan = real
    now = world.now.isoformat()
    with world.state() as state, state.transaction():
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " created_at, updated_at, portfolio_id, origin) VALUES ('c1', ?, 'buy', 3, 'limit',"
            " 'cancelled', ?, ?, ?, 'manual')",
            ["AAA.US", now, now, plan.portfolio_id],
        )
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES ('c1', ?, 1, 100, 1, ?, ?)",
            ["AAA.US", now, plan.portfolio_id],
        )
    ticket = SimpleNamespace(
        status="cancelled",
        hold=None,
        decided_at=None,
        client_id="c1",
        ticker="AAA.US",
        status_reason=None,
        decision_reason=None,
    )
    monkeypatch.setattr("stonks.production.tickets.get_ticket", lambda _state, _id: ticket)
    with world.state() as state:
        actions = AppPlanActions(world.context, state, world.sent.append)
        fill = actions.outcome(load_plan(state, plan.id), "tkt_1")
    assert fill is not None and (fill.status, fill.shares, fill.price) == ("filled", 1.0, 100.0)
    assert fill.reason == "the order was cancelled"
