"""Money moved in or out of a portfolio is not a gain or a loss: the risk
figures of its value history leave it out, as the returns, the period report
and the drawdown halt do (REQ-BOOKS-INS-3)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from stonks.accounts import PortfolioRepository, Role
from stonks.accounts.models import DEFAULT_OWNER_ID
from stonks.accounts.scope import Scope
from stonks.app.period_report import PeriodReportService
from stonks.production.pnl import load_pnl
from stonks.production.risk_curve import adjusted_curve
from stonks.store.state import SqliteState

START = date(2026, 3, 2)
#: What the money did each day, whatever was paid in or out.
MOVES = [0.01, -0.02, 0.015, -0.01, 0.02, -0.03, 0.01, 0.005]


def _book(settings, flows: dict[int, float] | None = None, moves: list[float] = MOVES) -> str:
    """A USD book of 100,000 that makes ``moves``, one a day, with
    ``flows[i]`` paid in (or out) at the start of day ``i + 1``."""
    flows = flows or {}
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=DEFAULT_OWNER_ID, role=Role.TRADER)
        pid = PortfolioRepository(state).create(scope, name=f"{flows}", kind="simulated").id
        state.execute("UPDATE portfolios SET base_currency = 'USD' WHERE id = ?", [pid])
        value = 100_000.0
        values = [value]
        for i, move in enumerate(moves):
            value = (value + flows.get(i, 0.0)) * (1.0 + move)
            values.append(value)
        for i, total in enumerate(values):
            day = START + timedelta(days=i)
            state.execute(
                "INSERT INTO portfolio_snapshots (taken_at, as_of, cash, positions_json,"
                " total_value, portfolio_id, source) VALUES (?, ?, ?, '{}', ?, ?, 'tick')",
                [f"{day}T21:00:00+00:00", day.isoformat(), total, total, pid],
            )
        for i, amount in flows.items():
            state.execute(
                "INSERT INTO portfolio_cash_flows (portfolio_id, flow_date, kind, amount,"
                " created_at, created_by) VALUES (?, ?, ?, ?, '2026-04-01', 'user:x')",
                [
                    pid,
                    (START + timedelta(days=i + 1)).isoformat(),
                    "deposit" if amount > 0 else "withdrawal",
                    abs(amount),
                ],
            )
    return pid


@pytest.mark.parametrize("paid", [{3: -40_000.0}, {3: 40_000.0}, {2: 25_000.0, 6: -60_000.0}])
def test_a_deposit_or_withdrawal_changes_no_risk_figure(settings, services, paid):
    still = services.insights.insights(_book(settings)).risk.history
    moved = services.insights.insights(_book(settings, paid)).risk.history
    assert still is not None and moved is not None
    assert moved.model_dump() == pytest.approx(still.model_dump())


def test_a_deposit_does_not_hide_a_loss(settings, services):
    pid = _book(settings, {1: 50_000.0}, [-0.2, 0.0, 0.0])
    history = services.insights.insights(pid).risk.history
    assert history is not None
    assert history.current_drawdown == pytest.approx(-0.2)
    assert history.max_drawdown == pytest.approx(-0.2)


def test_the_page_the_report_and_the_halt_read_one_drawdown(settings, services):
    pid = _book(settings, {3: -40_000.0})
    history = services.insights.insights(pid).risk.history
    assert history is not None
    report = PeriodReportService(services.context).report(pid, "2026-03")
    assert history.max_drawdown == pytest.approx(report.largest_drawdown)
    with SqliteState(settings.state.path) as state:
        points = [(r.day, r.total_value) for r in load_pnl(state, portfolio_id=pid)]
        curve = [v for _, v in adjusted_curve(state, pid, points)]
    assert history.current_drawdown == pytest.approx(curve[-1] / max(curve) - 1.0)


def test_a_flow_with_no_rate_leaves_the_risk_figures_empty_and_says_so(settings, services):
    pid = _book(settings)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
            " updated_at) VALUES ('con_1', ?, 'ibkr', 'active', '2026-01-01', '2026-01-01')",
            [DEFAULT_OWNER_ID],
        )
        state.execute(
            "INSERT INTO broker_activities (connection_id, portfolio_id, external_account_id,"
            " provider_activity_id, kind, amount, currency, trade_date, synced_at) VALUES"
            " ('con_1', ?, 'x', 'a1', 'deposit', 5000, 'CHF', '2026-03-04', '2026-03-05')",
            [pid],
        )
    view = services.insights.insights(pid)
    assert view.risk.history is None and view.risk.flow_fx_missing == "CHF"
    assert view.fx_missing == ["CHF"]
    note = "Returns and drawdown are left out until an exchange rate for a CHF deposit"
    assert any(n.startswith(note) for n in view.notes)


def test_a_book_emptied_and_filled_again_has_no_drawdown_to_read(settings, services):
    """No return can be measured over a day the book was empty."""
    pid = _book(settings, {1: -100_000.0, 3: 90_000.0}, [0.0] * 5)
    assert services.insights.insights(pid).risk.history is None
