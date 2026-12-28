"""The replay after the close (REQ-LEAD-INTRA-5): the day's minutes decide
again, and only a real difference is reported, once, to the owner."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import ClassVar

import pytest

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.engine.parity import (
    bars_ready,
    check_day,
    ledger_differences,
    record_sessions,
    replay_run,
)
from stonks.engine.session_log import SessionLog, prune_logs, read_log
from stonks.engine.sessions import SessionRules
from stonks.execution.brokers.base import OrderRejectedError
from tests.unit.engine.engine_fixtures import book, day_frame, record, replay_process
from tests.unit.engine.minute_lake import DAYS, TICKERS, MinuteMomentum, minute_frame, minute_lake

PF = DEFAULT_PORTFOLIO_ID
DAY = DAYS[0]
OPEN = datetime(2026, 9, 24, 13, 30, tzinfo=UTC)
WINDOW = (OPEN, OPEN + timedelta(minutes=390))
RULES = SessionRules(flatten_at_close=True)


def strategies() -> dict:
    return {"0": MinuteMomentum({"lookback": 10})}


@pytest.fixture(scope="module")
def lake():
    lk = minute_lake()
    yield lk
    lk.close()


@pytest.fixture(scope="module")
def recording(tmp_path_factory):
    return record(day_frame(DAY), tmp_path_factory.mktemp("rec"))


@pytest.fixture
def log(lake, state, recording, tmp_path):
    """The log of a full day the engine traded."""
    path = tmp_path / "sessions" / f"{DAY.isoformat()}.jsonl"
    process = replay_process(lake, state, recording, [book(PF, sessions=RULES)])
    SessionLog(path).attach(process)
    process.run()
    assert process.stats.orders_sent > 10
    return path


def tamper(path, change) -> None:
    lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    change([x for x in lines if x["kind"] == "decision"])
    path.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")


def row(state) -> dict:
    return dict(state.sql("SELECT * FROM intraday_sessions")[0])


def test_the_same_day_decides_the_same(log, lake, state):
    runs = read_log(log)
    assert len(runs) == 1 and len(runs[0].decisions) == 390
    assert bars_ready(lake, runs, DAY)
    assert record_sessions(state, runs, DAY, WINDOW) == [PF]
    waiting = row(state)
    assert (waiting["finished"], waiting["paper"], waiting["check_status"]) == (1, 1, "waiting")
    assert waiting["filled_orders"] > 5
    # the strategy picks nothing on some minutes and its exit still decides
    assert any(o.side == "sell" for d in runs[0].decisions for o in d.orders)
    sent: list = []
    assert check_day(state, lake, runs, DAY, strategies(), publish=sent.append) == {PF: "same"}
    assert sent == [] and row(state)["check_status"] == "same"


def test_the_replay_lists_the_names_the_engine_listed(lake, state, recording, tmp_path):
    """A strategy that ranks sees the benchmark too, so the replay must."""

    class Names(MinuteMomentum):
        names: ClassVar[set] = set()

        def estimate_return(self, ticker, as_of, lake):
            self.names.add(lake.listed)
            return super().estimate_return(ticker, as_of, lake)

    path = tmp_path / "sessions" / f"{DAY.isoformat()}.jsonl"
    universe = list(TICKERS)
    process = replay_process(
        lake, state, recording, [book(PF, sessions=RULES)], listed=[*universe, "SPY.US"]
    )
    SessionLog(path).attach(process)
    process.run()
    [run] = read_log(path)
    assert run.listed == [*universe, "SPY.US"]
    replay_run(run, lake, {"0": Names({"lookback": 10})}, DAY)
    assert Names.names == {(*universe, "SPY.US")}


def test_a_changed_decision_is_told_to_the_owner(log, lake, state):
    changed: dict = {}

    def drop_first(decisions: list[dict]) -> None:
        first = next(d for d in decisions if d["orders"])
        changed["order"], first["orders"] = first["orders"][0], []

    tamper(log, drop_first)
    runs = read_log(log)
    record_sessions(state, runs, DAY, WINDOW)
    sent: list = []
    assert check_day(state, lake, runs, DAY, strategies(), publish=sent.append) == {PF: "differs"}
    details = json.loads(row(state)["check_json"])
    assert f"{changed['order'][1]}: no order, the replay" in details[0]
    [event] = sent
    assert event.portfolio_id == PF and event.audience.kind == "owner"
    assert event.dedupe_key == f"intraday-parity:{PF}:{DAY.isoformat()}"
    assert details[0] in event.body


def test_a_minute_the_engine_knew_it_missed_is_no_difference(log, lake, state):
    def miss(decisions: list[dict]) -> None:
        first = next(d for d in decisions if d["orders"])
        first["marked"] = [o[1] for o in first["orders"]]
        first["orders"] = []

    tamper(log, miss)
    [run] = read_log(log)
    assert replay_run(run, lake, strategies(), DAY) == []


def test_minutes_the_engine_was_down_for_count(log, lake):
    lines = log.read_text(encoding="utf-8").splitlines()
    cut = next(i for i, x in enumerate(lines) if json.loads(x).get("orders") and i > 30)
    del lines[cut]
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    [run] = read_log(log)
    found = replay_run(run, lake, strategies(), DAY)
    assert found and found[0].engine == 0.0


def test_an_order_the_ledger_does_not_have_is_a_difference(log, lake, state):
    def send_one_more(decisions: list[dict]) -> None:
        decisions[-1]["sent"].append("lost-order")

    tamper(log, send_one_more)
    runs = read_log(log)
    record_sessions(state, runs, DAY, WINDOW)
    assert check_day(state, lake, runs, DAY, strategies(), publish=lambda _e: None) == {
        PF: "differs"
    }
    assert json.loads(row(state)["check_json"]) == [
        "order lost-order was sent and is not in the ledger"
    ]


def test_an_order_the_broker_refused_is_no_difference(lake, state, recording, tmp_path):
    process = replay_process(lake, state, recording, [book(PF, sessions=RULES)])
    path = tmp_path / "sessions" / f"{DAY.isoformat()}.jsonl"
    SessionLog(path).attach(process)
    process.start()
    broker = process.broker(process.books[0].id)
    place, asked = broker.place_order, []

    def refuse_the_first(order):
        asked.append(order.client_id)
        if len(asked) == 1:
            raise OrderRejectedError("no shares to borrow")
        if len(asked) == 2:
            raise TimeoutError("no answer")
        return place(order)

    broker.place_order = refuse_the_first
    process.run()
    runs = read_log(path)
    record_sessions(state, runs, DAY, WINDOW)
    assert frozenset().union(*(d.refused for d in runs[0].decisions)) == set(asked[:2])
    assert ledger_differences(state, runs, PF, DAY) == []


def test_a_day_cut_short_is_not_a_finished_session(log, state):
    runs = read_log(log)
    runs[0].decisions = runs[0].decisions[:200]
    record_sessions(state, runs, DAY, WINDOW, real_money=[PF])
    assert (row(state)["finished"], row(state)["paper"]) == (0, 0)


def test_the_check_waits_for_the_last_minute(log):
    frame = minute_frame()
    short = minute_lake(frame[frame["timestamp"] < datetime(2026, 9, 24, 19, 59)])
    try:
        assert not bars_ready(short, read_log(log), DAY)
    finally:
        short.close()


def test_old_logs_are_removed_and_nothing_else(log, tmp_path):
    other = log.parent / "notes.txt"
    other.write_text("mine", encoding="utf-8")
    assert prune_logs(tmp_path, DAY) == 0
    assert prune_logs(tmp_path, date(2026, 12, 1)) == 1
    assert other.exists() and not log.exists()


def test_a_log_that_cannot_be_written_never_stops_the_engine(lake, state, recording, tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("x", encoding="utf-8")
    log = SessionLog(blocked / "day.jsonl")
    process = replay_process(lake, state, recording, [book(PF)])
    log.attach(process)
    assert process.run().bar_closes == 390
    assert log.failed
