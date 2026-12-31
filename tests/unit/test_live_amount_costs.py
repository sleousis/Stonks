"""What the chosen live amount costs, before live_small (REQ-LEAD-START-6)."""

from __future__ import annotations

import pytest

from stonks.production.live.allocation import set_allocation
from stonks.production.live.amount_costs import PaperFill, amount_checks, amount_costs
from stonks.production.live.settings import StageGateSettings

PF = "pf_live"
#: Twenty sessions of broker paper in a 100,000 book: one 50-share order a day.
FILLS = [PaperFill("AAPL.US", 50.0 if i % 2 else -50.0, 200.0) for i in range(20)]


def test_a_small_amount_pays_minimums_and_rounds_orders_away():
    # 2,000 is 2% of the paper book: each 50-share order becomes 1 share
    small = amount_costs(
        FILLS, paper_value=100_000, amount=2_000, sessions=20, schedule="ibkr_fixed"
    )
    assert small.zero_orders == 0
    # IBKR fixed: at least 1 USD an order, one order a session, 252 a year
    assert small.yearly_cost == pytest.approx(252.0)
    assert small.yearly_cost_share == pytest.approx(0.126)
    # 1,000 is 1%: 0.5 shares round down to nothing
    tiny = amount_costs(
        FILLS, paper_value=100_000, amount=1_000, sessions=20, schedule="ibkr_fixed"
    )
    assert tiny.zero_orders == 20 and tiny.zero_share == 1.0 and tiny.yearly_cost == 0.0


def test_a_large_amount_stays_under_the_limits():
    big = amount_costs(
        FILLS, paper_value=100_000, amount=100_000, sessions=20, schedule="ibkr_fixed"
    )
    assert big.zero_orders == 0
    assert big.yearly_cost_share < 0.01


def test_an_order_in_fractions_never_rounds_away():
    """Crypto trades in fractions, and so does an instrument the broker
    already filled a fraction of."""
    fills = [
        PaperFill("BTC-USD.CC", 1.0, 60_000.0),
        PaperFill("AAPL.US", 2.5, 200.0),
        PaperFill("AAPL.US", 3.0, 200.0),
        PaperFill("MSFT.US", 3.0, 400.0),
    ]
    costs = amount_costs(
        fills, paper_value=100_000, amount=1_000, sessions=20, schedule="ibkr_fixed"
    )
    assert costs.zero_orders == 1  # the whole-share one


@pytest.fixture
def book(state):
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
        " VALUES (?, 'usr_owner', 'Live book', 'broker', '2026-01-01')",
        [PF],
    )
    state.execute(
        "INSERT INTO portfolio_snapshots (as_of, taken_at, cash, positions_json, total_value,"
        " portfolio_id) VALUES ('2027-02-01', 'x', 0, '{}', 100000, ?)",
        [PF],
    )
    for i, f in enumerate(FILLS):
        cid = f"o{i}"
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " portfolio_id, created_at, updated_at) VALUES (?, ?, ?, ?, 'market', 'filled', ?,"
            " 'x', 'x')",
            [cid, f.ticker, "buy" if f.quantity > 0 else "sell", abs(f.quantity), PF],
        )
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES (?, ?, ?, ?, 1.0, ?, ?)",
            [cid, f.ticker, f.quantity, f.price, f"2027-01-{i + 2:02d}T14:31:00Z", PF],
        )
    return state


def _checks(state, amount=None):
    if amount is not None:
        set_allocation(state, PF, amount, currency="USD", actor="usr_owner", reason="first money")
    checks = amount_checks(
        state,
        PF,
        since=None,
        sessions=20,
        settings=StageGateSettings(cost_schedule="ibkr_fixed"),
    )
    return {c.name: c for c in checks}


def test_without_an_amount_the_report_asks_for_one(book):
    checks = _checks(book)
    assert all(c.passed is None for c in checks.values())
    assert "set the amount" in checks["amount_yearly_cost"].detail


def test_costs_above_one_percent_warn_without_blocking(book):
    checks = _checks(book, amount=2_000)
    cost = checks["amount_yearly_cost"]
    assert cost.passed is None  # a warning never blocks
    assert cost.detail.startswith("warning:") and "12.6%" in cost.detail
    assert checks["amount_whole_shares"].passed is True


def test_orders_that_round_to_zero_warn(book):
    checks = _checks(book, amount=1_000)
    zero = checks["amount_whole_shares"]
    assert zero.passed is None and zero.value == 1.0
    assert "20 of 20" in zero.detail


def test_a_fitting_amount_passes_both(book):
    checks = _checks(book, amount=100_000)
    assert checks["amount_yearly_cost"].passed is True
    assert checks["amount_whole_shares"].passed is True


def test_the_live_small_gate_carries_both(state):
    from stonks.production.live.gates import GateFacts, gate_report

    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, created_at, live_stage)"
        " VALUES ('pf_bp', 'usr_owner', 'Paper at the broker', 'broker', '2026-01-01',"
        " 'broker_paper')"
    )
    report = gate_report(state, "pf_bp", facts=GateFacts())
    assert report.target == "live_small"
    checks = {c.name: c for c in report.checks}
    assert checks["amount_yearly_cost"].passed is None
    assert checks["amount_whole_shares"].passed is None
