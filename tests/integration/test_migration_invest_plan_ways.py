"""The invest_plan_ways migration: a plan from before the three ways keeps doing what it did,
and what it bought on paper stays on paper (REQ-LEAD-PLAN-3, -12)."""

from __future__ import annotations

import json
from datetime import date

import pytest

from stonks.accounts import Role
from stonks.plans.guard import plan_portfolios
from stonks.plans.runner import holdings, load_plan, versions
from stonks.store import state as state_module
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import add_user

NOW = "2026-12-01T00:00:00+00:00"
OLD = {
    "name": None,
    "amount": 200.0,
    "currency": "USD",
    "cadence": "monthly",
    "first_date": "2026-11-02",
    "target": {"kind": "mix", "weights": {"AAA.US": 1.0}},
}
LINE = (
    "INSERT INTO invest_plan_lines (plan_id, due_date, owner_id, ticker, trade_date, shares,"
    " price, price_date, status, entered_shares, entered_price, entered_at, filled_shares,"
    " fill_price, created_at, updated_at) VALUES (?, ?, ?, 'AAA.US', ?, 2, 50, ?, ?, ?, ?, ?, ?,"
    " ?, ?, ?)"
)


@pytest.fixture
def old(tmp_path, monkeypatch):
    """A state file with one plan on paper and one that reminds, as
    migration 158 left them."""
    path = tmp_path / "old.sqlite"
    real = state_module.migration_files
    monkeypatch.setattr(
        state_module, "migration_files", lambda d: [f for f in real(d) if f[0] < 165]
    )
    with SqliteState(path) as state:
        state.migrate()
    owner = add_user(path, "pat@example.com", Role.TRADER)
    with SqliteState(path) as state:
        for plan, runs_as in (("pln_sim", "simulated"), ("pln_hand", "remind")):
            terms = json.dumps(OLD | {"runs_as": runs_as})
            state.execute(
                "INSERT INTO invest_plans (id, owner_id, portfolio_id, terms_json, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                [plan, owner, f"pf_{plan}", terms, NOW, NOW],
            )
            state.execute(
                "INSERT INTO invest_plan_versions (plan_id, version, owner_id, terms_json,"
                " effective_from, changed_by, changed_at) VALUES (?, 1, ?, ?, '2026-11-02', 't', ?)",
                [plan, owner, terms, NOW],
            )
        dates = [
            ("pln_sim", "2026-11-02", "bought", "2026-11-03"),
            ("pln_sim", "2026-12-02", "working", "2026-12-02"),  # waited, no deposit yet
            ("pln_hand", "2026-11-02", "carried", "2026-11-02"),
        ]
        for plan, due, final, worked in dates:
            state.execute(
                "INSERT INTO invest_plan_dates (plan_id, due_date, owner_id, version, state,"
                " work_date, amount, created_at, updated_at) VALUES (?, ?, ?, 1, ?, ?, 200, ?, ?)",
                [plan, due, owner, final, worked, NOW, NOW],
            )
        due = "2026-11-02"
        filled = ["ordered", None, None, None, 2, 50, NOW, NOW]
        typed = ["done", 2, 50, "2026-11-05T09:00:00+00:00", None, None, NOW, NOW]
        state.execute(LINE, ["pln_sim", due, owner, due, due, *filled])
        state.execute(LINE, ["pln_hand", due, owner, due, due, *typed])
    monkeypatch.setattr(state_module, "migration_files", real)
    with SqliteState(path) as state:
        state.migrate()
        yield state


def test_each_plan_keeps_doing_what_it_did(old):
    simulated, by_hand = load_plan(old, "pln_sim").terms, load_plan(old, "pln_hand").terms
    assert (simulated.acts, simulated.book) == ("auto", "paper")
    assert (by_hand.acts, by_hand.book) == ("remind", "paper")
    assert [v.effective_from for v in versions(old, "pln_sim")] == [date(2026, 11, 2)]
    # the trading run keeps the book of the one that buys on paper
    assert plan_portfolios(old) == {"pf_pln_sim"}


def test_what_was_bought_stays_on_its_own_book(old):
    books = {
        (r["plan_id"], r["due_date"]): r["book"] for r in old.sql("SELECT * FROM invest_plan_dates")
    }
    assert books == {
        ("pln_sim", "2026-11-02"): "paper",
        ("pln_sim", "2026-12-02"): "paper",
        ("pln_hand", "2026-11-02"): "own",
    }
    assert holdings(old, "pln_sim", "paper") == {"AAA.US": 2.0}
    assert holdings(old, "pln_hand", "own") == {"AAA.US": 2.0}
    basis = {r["plan_id"]: r["basis_date"] for r in old.sql("SELECT * FROM invest_plan_lines")}
    assert basis == {"pln_sim": "2026-11-03", "pln_hand": "2026-11-05"}


def test_a_stored_version_still_refuses_an_update(old):
    with pytest.raises(Exception, match="append-only"):
        old.execute("UPDATE invest_plan_versions SET terms_json = '{}'")
