"""Each strategy's own return in a portfolio (REQ-LEAD-GAP-7)."""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from stonks.app.strategy_returns import _holdings, per_strategy
from stonks.insights.returns import Flow
from stonks.insights.strategy_returns import performance, returns_from_values, sleeve_returns

D0, D1, D2, D3 = (date(2027, 3, 1) + timedelta(days=i) for i in range(4))


def test_ten_thousand_up_20_then_50_thousand_added_then_down_10_is_plus_8():
    points = [(D0, 10_000.0), (D1, 12_000.0), (D2, 62_000.0), (D3, 55_800.0)]
    flows = [Flow(D2, 50_000.0)]
    returns = returns_from_values(points, flows)
    assert returns is not None
    result = performance(returns, start=D0)
    assert result.twr == pytest.approx(0.08)
    assert result.worst_drop == pytest.approx(-0.10)
    assert result.yearly is None  # three days are never shown per year
    assert result.sessions == 3


def test_the_same_from_what_the_sleeve_held():
    """100 shares at 100, up 20%. 50,000 more buys 416.67 shares, then the
    price falls 10%: the buy is a flow, never a return."""
    holdings = {D0: {"A.US": 100.0}, D1: {"A.US": 100.0 + 50_000 / 120}, D2: {"A.US": 516.67}}
    closes = {"A.US": {D0: 100.0, D1: 120.0, D2: 108.0}}
    result = performance(sleeve_returns(holdings, closes), start=D0)
    assert result.twr == pytest.approx(0.08)


def test_yearly_return_and_sharpe_over_a_year():
    start = date(2026, 1, 1)
    days = [start + timedelta(days=i) for i in range(0, 380, 7)]
    returns = [(d, 0.002 if i % 2 else 0.001) for i, d in enumerate(days[1:])]
    result = performance(returns, start=start)
    growth = math.prod(1 + r for _, r in returns)
    span = (returns[-1][0] - start).days
    assert result.yearly == pytest.approx(growth ** (365 / span) - 1)
    values = [r for _, r in returns]
    mean = sum(values) / len(values)
    std = math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))
    assert result.sharpe == pytest.approx(mean / std * math.sqrt(252))
    assert result.worst_drop == 0.0


def test_no_returns_gives_no_numbers():
    result = performance([], start=D0)
    assert (result.twr, result.yearly, result.sharpe, result.worst_drop) == (None,) * 4


PF = "pf_two"


@pytest.fixture
def book(state):
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
        " VALUES (?, 'usr_owner', 'Two strategies', 'simulated', '2026-01-01')",
        [PF],
    )
    state.execute("INSERT INTO tick_runs (id, started_at, status) VALUES ('t1', 'x', 'ok')")
    for sid in ("momentum", "value"):
        state.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
            " VALUES (?, 'x.Y', '{}', 'active', 'x', 'x')",
            [sid],
        )
    for day in (D0, D1, D2, D3):
        state.execute(
            "INSERT INTO portfolio_snapshots (as_of, taken_at, cash, positions_json, total_value,"
            " portfolio_id) VALUES (?, ?, 0, '{}', 1, ?)",
            [day.isoformat(), f"{day}T21:00:00Z", PF],
        )
    rows = [
        # momentum holds A from D0 to D2 and sells it, value holds half of B all along
        (D0, "momentum", "A.US", 10.0, 1.0),
        (D1, "momentum", "A.US", 10.0, 1.0),
        (D0, "value", "B.US", 20.0, 0.5),
        (D1, "value", "B.US", 20.0, 0.5),
        (D2, "value", "B.US", 20.0, 0.5),
        (D3, "value", "B.US", 20.0, 0.5),
    ]
    for day, sid, ticker, qty, share in rows:
        state.execute(
            "INSERT INTO position_attribution (tick_id, portfolio_id, as_of, ticker, strategy_id,"
            " quantity, weight_share, source, created_at) VALUES ('t1', ?, ?, ?, ?, ?, ?,"
            " 'target', 'x')",
            [PF, day.isoformat(), ticker, sid, qty, share],
        )
    return state


def test_each_strategy_gets_its_own_numbers(book):
    days, holdings = _holdings(book, PF, None)
    assert days == [D0, D1, D2, D3]
    closes = {
        "A.US": {D0: 100.0, D1: 110.0, D2: 99.0, D3: 500.0},
        "B.US": {D0: 50.0, D1: 50.0, D2: 55.0, D3: 49.5},
    }
    views = {v.strategy_id: v for v in per_strategy(days, holdings, closes)}
    assert views["momentum"].twr == pytest.approx(1.1 * 0.9 - 1)
    # sold on D2: the jump of A on D3 is not momentum's
    assert views["momentum"].sessions == 2
    assert views["value"].twr == pytest.approx(1.1 * 0.9 - 1)
    assert views["value"].worst_drop == pytest.approx(-0.1)
    assert views["value"].first == D0 and views["value"].last == D3
