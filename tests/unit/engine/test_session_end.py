"""What happens to the engine's working orders when a session ends or a
person stops the engine (REQ-ADV-ROUTER-10, REQ-ADV-PROC-10)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.core.clock import FakeClock
from stonks.core.types import Order, Portfolio
from stonks.engine.control import EngineControl
from stonks.engine.process import RoutedDecision
from stonks.engine.session_end import end_working_orders, open_engine_orders
from stonks.engine.sim_broker import IntradaySimBroker
from stonks.execution.order_state import current_state, write_state
from stonks.production.tick import _record_order
from tests.unit.engine.engine_fixtures import PARITY_FILLS, book, day_frame, record, replay_process
from tests.unit.engine.minute_lake import DAYS, minute_lake, session_minutes
from tests.unit.engine.test_process import _AccountBroker, _HoldsAAA, _NeverFills

PF = DEFAULT_PORTFOLIO_ID
DAY = DAYS[0]
NOW = datetime(2026, 9, 24, 20, 10, tzinfo=UTC)
OPEN = session_minutes(DAY)[0].replace(tzinfo=UTC)
CLOSE = session_minutes(DAY)[-1].replace(tzinfo=UTC) + timedelta(minutes=1)


@pytest.fixture(scope="module")
def lake():
    lk = minute_lake()
    yield lk
    lk.close()


@pytest.fixture(scope="module")
def recording(tmp_path_factory):
    return record(day_frame(DAY), tmp_path_factory.mktemp("rec"))


def order(cid: str, side="buy", ticker="AAA.US", *, engine=True, decided=NOW, **kw) -> Order:
    if engine:
        kw.setdefault("decision_context", {"interval": "1m"})
    return Order(cid, ticker, side, 5.0, decided_at=decided, **kw)


def put(state, o: Order, order_state: str = "accepted") -> None:
    _record_order(state, o, status="pending", portfolio_id=PF)
    if order_state != "pending":
        write_state(state, o.client_id, "submitted")
        if order_state != "submitted":
            write_state(state, o.client_id, order_state)  # type: ignore[arg-type]


def row(state, cid: str) -> dict:
    return dict(state.sql("SELECT * FROM orders WHERE client_id = ?", [cid])[0])


class _Keeps:
    """A broker that still lists the order as working and takes no cancel."""

    def __init__(self, sim: IntradaySimBroker, *, down: bool = False) -> None:
        self.sim, self.down = sim, down

    def get_order_state(self, cid: str):
        if self.down:
            raise ConnectionError("gateway down")
        return self.sim.get_order_state(cid)


def sim(*orders: Order) -> IntradaySimBroker:
    broker = IntradaySimBroker(Portfolio(cash=1e6), clock=FakeClock(NOW), session_key=None)
    for o in orders:
        broker.place_order(o)
    return broker


# ---- which orders are the engine's -----------------------------------------------------


def test_only_the_engines_own_orders_are_ended(state) -> None:
    """A portfolio may be shared with the daily run: its queued orders, a
    person's orders and a protective stop are never touched."""
    put(state, order("eng"))
    state.execute(
        "INSERT INTO tick_runs (id, started_at, status) VALUES ('tick_1', '2026-09-24T20:00:00', 'ok')"
    )
    put(state, order("daily", tick_id="tick_1"))
    put(state, order("person", engine=False))
    assert [o.client_id for o in open_engine_orders(state, PF)] == ["eng"]


def test_before_keeps_this_sessions_orders(state) -> None:
    put(state, order("old", decided=NOW - timedelta(days=1)))
    put(state, order("new", decided=NOW))
    found = open_engine_orders(state, PF, before=NOW - timedelta(hours=1))
    assert [o.client_id for o in found] == ["old"]


# ---- ending them -----------------------------------------------------------------------


def test_the_sweep_marks_an_order_the_broker_still_lists(state) -> None:
    o = order("a")
    put(state, o)
    out = end_working_orders(_Keeps(sim(o)), state, PF, session_over=True, clock=FakeClock(NOW))
    assert out.ended == ("a",) and not out.left
    assert current_state(state, "a") == "expired"
    assert row(state, "a")["status_reason"] == (
        "The session ended before this order to buy AAA.US was done, so the rest of it expired."
    )


def test_the_sweep_waits_when_the_broker_does_not_answer(state) -> None:
    o = order("a")
    put(state, o)
    broker = _Keeps(sim(o), down=True)
    out = end_working_orders(broker, state, PF, session_over=True, clock=FakeClock(NOW))
    assert out.left == ("a",)
    assert current_state(state, "a") == "accepted", "a fill may still come in"


def test_the_sweep_never_settles_an_unknown_order(state) -> None:
    put(state, order("a"), "unknown")
    out = end_working_orders(_Keeps(sim()), state, PF, session_over=True, clock=FakeClock(NOW))
    assert out.left == ("a",)
    assert current_state(state, "a") == "unknown"


def test_a_stop_cancels_openings_and_lets_closes_work(state) -> None:
    opening = order("open", position_effect="open")
    closing = order("close", "sell", position_effect="close")
    put(state, opening)
    put(state, closing)
    out = end_working_orders(
        sim(opening, closing),
        state,
        PF,
        session_over=False,
        openings_only=True,
        clock=FakeClock(NOW),
    )
    assert out.ended == ("open",) and out.left == ()
    assert current_state(state, "open") == "cancelled"
    assert "The engine was stopped" in row(state, "open")["status_reason"]
    assert current_state(state, "close") == "accepted"


# ---- through the engine ------------------------------------------------------------------


def _working(lake, state, recording, **kw):
    clock = FakeClock(datetime(2026, 9, 24, tzinfo=UTC))
    broker = IntradaySimBroker(
        Portfolio(cash=100_000.0), fill=PARITY_FILLS, clock=clock, session_key=None
    )
    account = _NeverFills(broker, {})
    process = replay_process(
        lake,
        state,
        recording,
        [book(PF, broker=account)],
        strategy=_HoldsAAA({"lookback": 10}),
        **kw,
    )
    return process, account


def test_after_the_close_nothing_is_left_working(lake, state, recording) -> None:
    process, _ = _working(lake, state, recording, session_window=(OPEN, CLOSE))
    process.run()
    rows = state.sql("SELECT state, status_reason FROM orders")
    assert len(rows) == 1
    assert rows[0]["state"] in ("expired", "cancelled")
    assert rows[0]["status_reason"].startswith("The session ended")
    assert process.stats.orders_ended == 1


def _stopped_mid_session(lake, state, recording, tmp_path, policy):
    control = EngineControl(tmp_path / "engine")

    def stop_at_30(routed: RoutedDecision) -> None:
        if process.stats.bar_closes == 30:
            control.request_stop("checking the feed", actor="user:ada")

    process, account = _working(
        lake,
        state,
        recording,
        session_window=(OPEN, CLOSE),
        control=control,
        on_stop_orders=policy,
    )
    process.decision_subscribers.append(stop_at_30)
    process.run()
    return process, account


def test_a_stop_says_who_and_why_and_writes_the_checkpoint(
    lake, state, recording, tmp_path
) -> None:
    process, _ = _stopped_mid_session(lake, state, recording, tmp_path, "cancel_openings")
    run = dict(state.sql("SELECT * FROM engine_runs")[0])
    assert run["status"] == "stopped"
    # the bar in hand is finished and is the checkpoint
    assert run["last_close_at"] == process.stats.last_close_at.isoformat()
    assert run["bar_closes"] == process.stats.bar_closes >= 30
    summary = json.loads(run["summary_json"])
    assert summary["stop_reason"] == "checking the feed"
    assert summary["stopped_by"] == "user:ada"
    assert summary["on_stop_orders"] == "cancel_openings"


@pytest.mark.parametrize("policy", ["cancel", "cancel_openings"])
def test_a_stop_cancels_the_working_entry(lake, state, recording, tmp_path, policy) -> None:
    _, account = _stopped_mid_session(lake, state, recording, tmp_path, policy)
    rows = state.sql("SELECT client_id, state, status_reason FROM orders")
    assert [r["state"] for r in rows] == ["cancelled"]
    assert "The engine was stopped" in rows[0]["status_reason"]
    assert account.get_order_state(rows[0]["client_id"]).state == "cancelled"


def test_keep_leaves_the_order_at_the_broker(lake, state, recording, tmp_path) -> None:
    _, account = _stopped_mid_session(lake, state, recording, tmp_path, "keep")
    rows = state.sql("SELECT client_id, state FROM orders")
    assert [r["state"] for r in rows] == ["accepted"]
    assert account.get_order_state(rows[0]["client_id"]).state == "accepted"


def test_a_start_sweeps_what_an_earlier_session_left(lake, state, recording) -> None:
    """The engine died before the close: the next start ends its order."""
    old = order("old", decided=OPEN - timedelta(days=1))
    put(state, old)
    today = order("today", ticker="BBB.US", decided=OPEN + timedelta(minutes=5))
    put(state, today)
    account = _AccountBroker(sim(old, today), {})
    process = replay_process(
        lake, state, recording, [book(PF, broker=account)], session_window=(OPEN, CLOSE)
    )
    report = process.start()
    assert report.swept_orders == {"intraday": ["old"]}
    assert current_state(state, "old") in ("expired", "cancelled")
    assert current_state(state, "today") == "accepted"
