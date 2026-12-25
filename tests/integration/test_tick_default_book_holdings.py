"""The default portfolio keeps a book while it holds positions, even with no
strategy subscribed, so corporate actions on its holdings still apply on a
day nothing trades (18.7 follow-up to the per-portfolio books). So does a
portfolio a regular investing plan bought into, which a fixed mix plan runs
with no strategy at all (REQ-LEAD-PLAN-9)."""

from __future__ import annotations

import json
from datetime import date

from stonks.accounts import (
    DEFAULT_PORTFOLIO_ID,
    PortfolioRepository,
    Role,
    Scope,
    UserRepository,
)
from stonks.accounts.paper import ensure_paper_account
from stonks.plans.store import create_plan, set_status
from stonks.plans.terms import MixTarget, PlanTerms
from stonks.production.tick import TickSettings, load_tick_plan, run_tick
from tests.integration.test_production_tick_corporate_actions import (  # noqa: F401 - fixture
    UNIVERSE,
    env,
)

SETTINGS = TickSettings(universe=UNIVERSE, initial_cash=10_000.0)


def _snapshot(
    state, as_of: str, positions: dict, cash: float = 0.0, pid: str = DEFAULT_PORTFOLIO_ID
) -> None:
    state.execute(
        "INSERT OR IGNORE INTO tick_runs (id, started_at, status) VALUES ('t0', 'x', 'ok')"
    )
    state.execute(
        "INSERT INTO portfolio_snapshots (tick_id, portfolio_id, as_of, taken_at, cash,"
        " positions_json, total_value) VALUES ('t0', ?, ?, 'x', ?, ?, 0)",
        [pid, as_of, cash, json.dumps(positions)],
    )


def _retire_everything(state) -> None:
    state.execute("DELETE FROM subscriptions")


def test_an_empty_default_portfolio_gets_no_book(env):  # noqa: F811 - the imported fixture
    _, state, _ = env
    _retire_everything(state)
    assert load_tick_plan(state, SETTINGS).books == ()


def test_a_default_portfolio_with_holdings_keeps_its_book(env):  # noqa: F811 - the imported fixture
    _, state, _ = env
    _retire_everything(state)
    _snapshot(state, "2026-03-17", {"FLAT.US": 10.0})
    books = load_tick_plan(state, SETTINGS).books
    assert [b.portfolio_id for b in books] == [DEFAULT_PORTFOLIO_ID]
    assert books[0].mode == "paper" and not books[0].spec.strategy_weights


def test_corporate_actions_apply_with_no_strategy_subscribed(env):  # noqa: F811 - the imported fixture
    lake, state, registry = env
    _retire_everything(state)
    _snapshot(state, "2026-03-17", {"FLAT.US": 10.0}, cash=100.0)
    plan = load_tick_plan(state, SETTINGS)
    result = run_tick(state, lake, registry, SETTINGS, as_of=date(2026, 3, 20), plan=plan)

    assert result.orders_placed == 0
    row = state.sql(
        "SELECT cash, positions_json FROM portfolio_snapshots WHERE portfolio_id = ?"
        " ORDER BY as_of DESC, id DESC LIMIT 1",
        [DEFAULT_PORTFOLIO_ID],
    )[0]
    # the 2:1 split doubled the shares, then 0.5 a share was paid on 20 shares
    assert json.loads(row["positions_json"]) == {"FLAT.US": 20.0}
    assert row["cash"] == 110.0


def _own_portfolio(state) -> tuple[str, str]:
    person = UserRepository(state).create(display_name="Pat", role=Role.TRADER, actor="t")
    made = PortfolioRepository(state).create(Scope.for_user(person), name="Mix")
    return made.id, person.id


def test_a_plan_portfolio_gets_its_splits_and_dividends(env):  # noqa: F811 - the imported fixture
    """A split on a portfolio only a plan runs, even after the plan ended.
    A portfolio no plan bought into is left as it was."""
    lake, state, registry = env
    _retire_everything(state)
    pid, owner_id = _own_portfolio(state)
    _snapshot(state, "2026-03-17", {"FLAT.US": 10.0}, cash=100.0, pid=pid)
    assert load_tick_plan(state, SETTINGS).books == ()
    plan = create_plan(
        state,
        owner_id=owner_id,
        portfolio_id=pid,
        terms=PlanTerms(
            amount=100,
            currency="USD",
            cadence="monthly",
            first_date=date(2026, 3, 2),
            target=MixTarget(weights={"FLAT.US": 1.0}),
            acts="auto",
        ),
        actor="t",
        today=date(2026, 3, 1),
    )
    set_status(state, plan.id, "end", actor="t", today=date(2026, 3, 17))
    books = load_tick_plan(state, SETTINGS)
    assert [b.portfolio_id for b in books.books] == [pid]
    result = run_tick(state, lake, registry, SETTINGS, as_of=date(2026, 3, 20), plan=books)

    assert result.orders_placed == 0
    row = state.sql(
        "SELECT cash, positions_json FROM portfolio_snapshots WHERE portfolio_id = ?"
        " ORDER BY as_of DESC, id DESC LIMIT 1",
        [pid],
    )[0]
    assert json.loads(row["positions_json"]) == {"FLAT.US": 20.0}
    assert row["cash"] == 110.0


def test_the_paper_account_a_plan_bought_into_keeps_its_book(env):  # noqa: F811 - the imported fixture
    """A plan on a portfolio at a broker buys on the paper account beside it
    first. Its splits apply there, and the broker's own book is never made."""
    _, state, _ = env
    _retire_everything(state)
    pid, owner_id = _own_portfolio(state)
    state.execute("UPDATE portfolios SET kind = 'broker' WHERE id = ?", [pid])
    owner = Scope.for_user(UserRepository(state).get(owner_id))
    paper = ensure_paper_account(state, PortfolioRepository(state).get(owner, pid))
    terms = PlanTerms(
        amount=100,
        currency="USD",
        cadence="monthly",
        first_date=date(2026, 3, 2),
        target=MixTarget(weights={"FLAT.US": 1.0}),
        acts="auto",
    )
    create_plan(
        state, owner_id=owner_id, portfolio_id=pid, terms=terms, actor="t", today=date(2026, 3, 1)
    )
    assert load_tick_plan(state, SETTINGS).books == ()  # nothing bought yet
    _snapshot(state, "2026-03-17", {"FLAT.US": 10.0}, cash=100.0, pid=paper.id)
    [book] = load_tick_plan(state, SETTINGS).books
    assert (book.portfolio_id, book.parent_id, book.mode) == (paper.id, pid, "paper")
    assert book.spec.broker == "simulated" and not book.spec.strategy_weights
