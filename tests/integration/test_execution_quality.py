"""Execution quality by order type (REQ-EXEC-TCA-3): what kind of order each
row is, the figures per kind, and real money kept apart from paper."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.core.clock import FixedClock
from stonks.production.execution_quality import price_improvement, quality_groups
from stonks.production.live.stages import change_stage, stage_timeline
from stonks.production.order_kinds import OrderRoute, kind_words, order_kind, order_routes
from stonks.production.tca import FillLeg, OrderTca, compute_shortfall, load_order_tca, summarize

IBKR = OrderRoute(default_tif="opg", collars_market=True)
PF = "pf_default"


@pytest.mark.parametrize(
    ("row", "route", "kind"),
    [
        ({"order_type": "market", "decision_price": 10}, OrderRoute(), "market"),
        ({"order_type": "market", "decision_price": 10}, IBKR, "limit_on_open"),
        ({"order_type": "market", "decision_price": None}, IBKR, "market"),
        (
            {"order_type": "market", "decision_price": 10, "time_in_force": "day"},
            IBKR,
            "collared_limit",
        ),
        ({"order_type": "limit", "time_in_force": "opg"}, OrderRoute(), "limit_on_open"),
        ({"order_type": "limit", "origin": "strategy"}, OrderRoute(), "collared_limit"),
        ({"order_type": "limit", "origin": "manual"}, OrderRoute(), "limit"),
        ({"order_type": "stop", "time_in_force": "gtc"}, IBKR, "stop"),
        ({"order_type": "stop_limit"}, OrderRoute(), "stop"),
        ({"order_type": "limit", "exec_algo": "adaptive"}, IBKR, "algo"),
    ],
)
def test_the_kind_of_an_order(row, route, kind):
    assert order_kind(row, route) == kind


def test_kinds_in_words():
    assert kind_words("limit_on_open") == "limit on open"
    assert kind_words("algo:vwap") == "vwap algo"


def _row(cid, *, side="buy", fill=100.0, quantity=10.0, filled=None, status="filled", **kw):
    legs = [FillLeg(filled or quantity, fill, 0.0, 100.0)] if fill is not None else []
    shortfall = compute_shortfall(side, 100.0, quantity, legs, expected_bps=5.0)
    return OrderTca(
        client_id=cid, portfolio_id="pf", strategy_id=None, ticker="X", side=side,
        status=status, decided_at=None, shortfall=shortfall, **{"kind": "limit_on_open", **kw},
    )  # fmt: skip


def test_a_fill_is_judged_on_the_far_side_of_the_quote():
    quote = {"arrival_bid": 99.0, "arrival_ask": 101.0}
    buy, sell = _row("a", fill=100.5, **quote), _row("b", side="sell", fill=99.5, **quote)
    for row in (buy, sell):
        got = price_improvement(row)
        assert got is not None and got.against_quote
        assert got.per_share == pytest.approx(0.5)
    no_quote = price_improvement(_row("c", fill=100.5))
    assert no_quote is not None and not no_quote.against_quote
    assert no_quote.per_share == pytest.approx(-0.5)
    assert price_improvement(_row("d", fill=None, status="cancelled")) is None


def test_the_figures_of_one_kind():
    rows = [
        _row("full", fill=99.0),
        _row("part", fill=101.0, filled=5.0, status="cancelled"),
        _row("none", fill=None, status="cancelled"),
        _row("working", fill=None, status="pending"),
        _row("refused", fill=None, status="rejected"),
        _row("algo", kind="algo", algo="twap"),
        _row("no-rate"),
    ]
    weights = dict.fromkeys(("full", "part", "none", "working", "refused", "algo"), 1.0)
    opening, algo = quality_groups(rows, weights)
    assert (opening.key, algo.key, algo.algo) == ("limit_on_open", "algo:twap", "twap")
    assert opening.orders == 5
    counts = (opening.filled, opening.part_filled, opening.unfilled)
    assert (*counts, opening.working, opening.rejected) == (1, 1, 1, 1, 1)
    assert opening.fill_rate == pytest.approx(15 / 30)
    assert (opening.improved, opening.worse, opening.measured) == (1, 1, 2)
    assert opening.improvement_bps == pytest.approx(5 / 1500 * 10_000)
    assert opening.is_bps == pytest.approx(-5 / 1500 * 10_000)
    assert opening.expected_bps == pytest.approx(5.0)
    assert algo.improved == algo.worse == 0


def test_an_order_weighs_by_its_value_in_one_currency():
    """A yen order is not worth 150 times a dollar one."""
    rows = [_row("usd", fill=101.0), _row("jpy", fill=99.0)]
    [group] = quality_groups(rows, {"usd": 1.0, "jpy": 0.0})
    assert group.improvement_bps == pytest.approx(-100.0)


def _order(state, cid, at, *, pid=PF, price=100.0):
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, portfolio_id,"
        " created_at, updated_at, decision_price, decided_at, expected_cost_bps)"
        " VALUES (?, 'UP.US', 'buy', 10, 'market', 'filled', ?, ?, ?, 100, ?, 5)",
        [cid, pid, at, at, at],
    )
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id, arrival_price) VALUES (?, 'UP.US', 10, ?, 0, ?, ?, 100)",
        [cid, price, at, pid],
    )


def test_the_default_portfolio_takes_the_route_of_the_system_broker(state):
    _order(state, "o1", "2026-03-02T20:00:00+00:00")
    assert order_routes(state) == {}
    [paper] = load_order_tca(state, PF)
    [live] = load_order_tca(state, PF, default_broker="ibkr")
    assert (paper.kind, live.kind) == ("market", "limit_on_open")
    assert [g.key for g in summarize([live], "order_type")] == ["limit_on_open"]


def _go_live(state, pid, at):
    for stage in ("gateway_readonly", "broker_paper", "live_small"):
        change_stage(
            state, pid, stage, actor="t", reason="r",
            gate_report={"target": stage, "passed": True}, clock=FixedClock(at),
        )  # fmt: skip


def test_the_stage_at_a_moment(state):
    at = stage_timeline(state, PF)
    assert at(datetime(2026, 3, 1, tzinfo=UTC)) == "sim_paper"
    moved = datetime(2026, 3, 10, 12, 0, 0, 500_000, tzinfo=UTC)
    _go_live(state, PF, moved)
    at = stage_timeline(state, PF)
    assert at(datetime(2026, 3, 10, 11, 59, 59, tzinfo=UTC)) == "sim_paper"
    assert at(datetime(2026, 3, 10, 12, 0, 0, tzinfo=UTC)) == "live_small"
