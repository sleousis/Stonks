"""A rule strategy in the intraday engine: each book's stop counts from what
that book paid, and a restart reads the same (REQ-FLOW-BLOCK-18)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pandas as pd
import pytest

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID as PF
from stonks.backtest.intraday import IntradayBacktestConfig, IntradayBacktester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.types import Fill, Order, Portfolio
from stonks.engine.process import RoutedDecision
from stonks.engine.recovery import record_owner
from stonks.production.tick import _record_fill, _record_order
from stonks.strategies.rule_based import RuleStrategy
from tests.fixtures.fresh_strategy import FreshEachBar
from tests.unit.engine.engine_fixtures import add_portfolio, book, day_frame, record, replay_process
from tests.unit.engine.minute_lake import DAYS, TICKERS, minute_frame, minute_lake

DAY = DAYS[0]
OTHER = "pf_other"


def _spec(risk: dict[str, Any], *, buys: bool = True) -> dict[str, Any]:
    close = {"type": "indicator", "id": "close"}
    return {
        "version": 1,
        "name": "Minutes above their average",
        "interval": "1m",
        "universe": {"asset_classes": ["equity"]},
        "indicators": [
            {"id": "close", "kind": "close"},
            {"id": "avg", "kind": "sma", "period": 20},
        ],
        "entry": {
            "type": "compare",
            "left": close,
            "op": ">",
            "right": {"type": "indicator", "id": "avg"}
            if buys
            else {"type": "constant", "value": 1e9},
        },
        "rank": {"by": "close"},
        "sizing": {"max_positions": 2, "allocation": 0.9},
        "risk": risk,
    }


SPECS = {
    "stop_loss": _spec({"stop_loss_pct": 0.004, "take_profit_pct": 0.03}),
    "trailing": _spec({"trailing_stop_atr_multiple": 2.0, "trailing_stop_period": 10}),
}


@pytest.fixture(scope="module")
def lake():
    lk = minute_lake()
    yield lk
    lk.close()


@pytest.fixture(scope="module")
def recording(tmp_path_factory):
    return record(day_frame(DAY), tmp_path_factory.mktemp("rec"))


def _fills(state, portfolio_id: str = PF) -> list[tuple]:
    rows = state.sql(
        "SELECT f.filled_at, f.ticker, o.side, f.quantity, f.price FROM fills f"
        " JOIN orders o ON o.client_id = f.order_client_id WHERE f.portfolio_id = ? ORDER BY f.id",
        [portfolio_id],
    )
    return [tuple(r) for r in rows]


@pytest.mark.parametrize("name", list(SPECS))
def test_a_fresh_instance_each_minute_trades_like_one_that_never_stopped(
    lake, recording, tmp_path, name
) -> None:
    from stonks.store.state import SqliteState

    got = []
    for i, strategy in enumerate((RuleStrategy({"spec": SPECS[name]}), FreshEachBar(SPECS[name]))):
        with SqliteState(tmp_path / f"{i}.sqlite") as state:
            state.migrate()
            stats = replay_process(lake, state, recording, [book(PF)], strategy=strategy).run()
            assert stats.step_errors == 0
            got.append(_fills(state))
    assert len(got[0]) >= 10, "the stops must sell and the rule must buy again"
    assert got[1] == got[0]


def _holds(state, portfolio_id: str, price: float) -> None:
    """``portfolio_id`` bought 10 AAA.US for the strategy at ``price`` the
    evening before."""
    at = datetime(DAY.year, DAY.month, DAY.day, tzinfo=UTC) - timedelta(hours=5)
    order = Order(f"{portfolio_id}:seed", "AAA.US", "buy", 10.0)
    _record_order(state, order, status="filled", portfolio_id=portfolio_id)
    fill = Fill(order.client_id, "AAA.US", 10.0, price, 0.0, at, "buy")
    _record_fill(state, fill, portfolio_id=portfolio_id)
    record_owner(state, order.client_id, "0")


def test_books_that_share_a_strategy_keep_their_own_entries(lake, state, recording) -> None:
    """The day trades between 97 and 107. A book that paid 90 keeps its
    shares and one that paid 130 is far past its stop."""
    add_portfolio(state, OTHER)
    _holds(state, PF, 90.0)
    _holds(state, OTHER, 130.0)
    routed: list[RoutedDecision] = []
    strategy = RuleStrategy({"spec": _spec({"stop_loss_pct": 0.1}, buys=False)})
    books = [book(PF, book_id="a"), book(OTHER, book_id="b")]
    replay_process(lake, state, recording, books, strategy=strategy, decisions=routed).run()
    assert {(r.decision.book_id, o.side) for r in routed for o in r.orders} == {("b", "sell")}
    assert [f[2] for f in _fills(state, OTHER)] == ["buy", "sell"]


@pytest.mark.parametrize(("split", "sides"), [(True, ["buy"]), (False, ["buy", "sell"])])
def test_a_split_overnight_is_no_loss_for_the_stop(recording, state, split, sides) -> None:
    lk = minute_lake()
    try:
        if split:
            lk.upsert_stock_splits(pd.DataFrame([{"ticker": "AAA.US", "date": DAY, "ratio": 4.0}]))
        _holds(state, PF, 400.0)
        strategy = RuleStrategy({"spec": _spec({"stop_loss_pct": 0.1}, buys=False)})
        replay_process(lk, state, recording, [book(PF)], strategy=strategy).run()
    finally:
        lk.close()
    assert [f[2] for f in _fills(state)] == sides


def _backtest(lake, strategy: Any, start: date, end: date) -> list[tuple]:
    broker = SimulatedBroker(Portfolio(cash=100_000.0), slippage_bps=2.0, fee_per_trade=1.0)
    config = IntradayBacktestConfig(
        start=start, end=end, universe=TICKERS, construction="single_winner"
    )
    IntradayBacktester([strategy], broker, lake, config).run()
    return [(f.filled_at, f.ticker, f.side, f.quantity, f.price) for f in broker.fills]


@pytest.mark.parametrize("name", list(SPECS))
def test_the_intraday_backtest_agrees_too(lake, name) -> None:
    kept = _backtest(lake, RuleStrategy({"spec": SPECS[name]}), DAY, DAY)
    fresh = _backtest(lake, FreshEachBar(SPECS[name]), DAY, DAY)
    assert len(kept) >= 10
    assert fresh == kept


def test_the_intraday_backtest_follows_a_split_overnight() -> None:
    """AAA.US splits 4:1 between the two days: the stop does not fire on it."""
    frame = minute_frame(tickers=TICKERS[:1])
    second = pd.to_datetime(frame["timestamp"]).dt.date == DAYS[1]
    for col in ("open", "high", "low", "close", "adj_close"):
        frame.loc[~second, col] *= 4.0
    first = pd.Timestamp(frame.loc[second, "timestamp"].min())
    lk = minute_lake(frame)
    try:
        lk.upsert_stock_splits(pd.DataFrame([{"ticker": "AAA.US", "date": DAYS[1], "ratio": 4.0}]))
        spec = _spec({"stop_loss_pct": 0.2})
        fills = _backtest(lk, RuleStrategy({"spec": spec}), DAYS[0], DAYS[1])
    finally:
        lk.close()
    assert fills[0][2] == "buy"
    assert not [
        f for f in fills if f[2] == "sell" and pd.Timestamp(f[0]).tz_localize(None) >= first
    ]


def test_the_replay_after_the_close_stops_out_from_the_same_price(
    lake, state, recording, tmp_path
) -> None:
    """The log keeps what each position cost, so the replay sells on the
    stop the engine sold on (REQ-LEAD-INTRA-5)."""
    from stonks.engine.parity import replay_run
    from stonks.engine.session_log import SessionLog, read_log

    _holds(state, PF, 130.0)
    spec = _spec({"stop_loss_pct": 0.1}, buys=False)
    process = replay_process(
        lake, state, recording, [book(PF)], strategy=RuleStrategy({"spec": spec})
    )
    SessionLog(tmp_path / "day.jsonl").attach(process)
    process.run()
    [run] = read_log(tmp_path / "day.jsonl")
    [sold] = [d for d in run.decisions if d.orders]
    assert sold.portfolio.entries is not None
    assert sold.portfolio.entries["AAA.US"].price == 130.0
    assert replay_run(run, lake, {"0": RuleStrategy({"spec": spec})}, DAY) == []
