"""Whose a holding is: the last attribution row, or the order that opened or
raised the position when that order was decided after the row."""

from __future__ import annotations

import json
from datetime import date

import pytest

from stonks.production.hooks.attribution import holding_shares

PF = "pf_default"
AS_OF = date(2026, 3, 20)


@pytest.fixture
def ledger(state):
    state.execute("INSERT INTO tick_runs (id, started_at, status) VALUES ('t0', 'x', 'ok')")
    for sid in ("old", "new", "third"):
        state.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
            " VALUES (?, 'x.Y', '{}', 'active', 'x', 'x')",
            [sid],
        )
    return Ledger(state)


class Ledger:
    def __init__(self, state) -> None:
        self.state = state

    def row(self, ticker, day, **shares):
        for sid, share in shares.items():
            self.state.execute(
                "INSERT INTO position_attribution (tick_id, portfolio_id, as_of, ticker,"
                " strategy_id, quantity, weight_share, source, created_at)"
                " VALUES ('t0', ?, ?, ?, ?, 1.0, ?, 'decision', 'x')",
                [PF, day, ticker, sid, share],
            )

    def order(
        self, ticker, sid, day, side="buy", status="filled", fill=0.0, portfolio=PF, **context
    ):
        cid = f"{day}:{sid}:{ticker}:{side}:{portfolio}"
        self.state.execute(
            "INSERT INTO orders (client_id, strategy_id, ticker, side, quantity, order_type,"
            " status, created_at, updated_at, decided_at, portfolio_id, decision_context_json)"
            " VALUES (?, ?, ?, ?, 5.0, 'market', ?, '2026-03-21', '2026-03-21', ?, ?, ?)",
            [cid, sid, ticker, side, status, f"{day}T00:00:00+00:00", portfolio,
             json.dumps(context) if context else None],
        )  # fmt: skip
        if fill:
            self.state.execute(
                "INSERT INTO fills (order_client_id, ticker, quantity, price, filled_at,"
                " portfolio_id) VALUES (?, ?, ?, 10.0, 'x', ?)",
                [cid, ticker, fill, portfolio],
            )
        return cid

    def owners(self, just_filled=(), as_of=AS_OF, **positions):
        return holding_shares(self.state, PF, positions, as_of, just_filled=just_filled)


def test_the_row_of_the_decision_says_whose_it_is(ledger):
    """The row was written by the run that decided the order, or later."""
    ledger.row("A", "2026-03-18", old=0.5, new=0.5)
    ledger.order("A", "old", "2026-03-18")
    ledger.row("B", "2026-03-19", old=1.0)
    ledger.order("B", "new", "2026-03-17")
    assert ledger.owners(A=1.0, B=1.0) == {"A": {"old": 0.5, "new": 0.5}, "B": {"old": 1.0}}


def test_an_order_decided_after_the_row_has_the_position(ledger):
    ledger.row("A", "2026-03-10", old=1.0)
    ledger.order("A", "new", "2026-03-17")
    ledger.order("B", "third", "2026-03-16")
    ledger.order("B", "new", "2026-03-17", shares={"new": 0.6, "old": 0.4})
    assert ledger.owners(A=1.0, B=1.0) == {"A": {"new": 1.0}, "B": {"new": 0.6, "old": 0.4}}


def test_only_an_order_on_the_side_of_the_position_opened_it(ledger):
    """A sell never makes the seller the owner of what is left of a long."""
    ledger.row("A", "2026-03-10", old=1.0)
    ledger.order("A", "new", "2026-03-17", side="sell")
    ledger.row("B", "2026-03-10", old=1.0)
    ledger.order("B", "new", "2026-03-17", side="sell")
    assert ledger.owners(A=1.0, B=-1.0) == {"A": {"old": 1.0}, "B": {"new": 1.0}}


def test_an_order_counts_once_it_traded(ledger):
    """A cancelled order that filled in part did. A working order did when
    this run filled it, before the ledger says so."""
    ledger.order("A", "new", "2026-03-17", status="cancelled", fill=2.0)
    ledger.order("B", "new", "2026-03-17", status="cancelled")
    working = ledger.order("C", "new", "2026-03-19", status="pending")
    assert ledger.owners(A=2.0, B=1.0, C=5.0) == {"A": {"new": 1.0}}
    assert ledger.owners(just_filled=[working], C=5.0) == {"C": {"new": 1.0}}


def test_other_portfolios_and_later_decisions_do_not_count(ledger):
    ledger.order("A", "old", "2026-03-10")
    ledger.order("A", "new", "2026-03-19")
    assert ledger.owners(as_of=date(2026, 3, 12), A=1.0) == {"A": {"old": 1.0}}
    ledger.state.execute(
        "INSERT INTO users (id, display_name, role, created_at) VALUES ('u_x', 'x', 'trader', 'x')"
    )
    ledger.state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
        " VALUES ('pf_x', 'u_x', 'x', 'simulated', 'x')"
    )
    ledger.order("B", "new", "2026-03-19", portfolio="pf_x")
    assert ledger.owners(B=1.0) == {}
