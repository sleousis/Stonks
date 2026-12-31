"""The quarterly report per live route (REQ-LEAD-BRK-13).

Per route: the orders sent, the orders sent twice (target 0), the
unexplained differences (target 0) and the share of positions with a
resting stop or a written acceptance (target 100%). It names routes only,
never a person, a portfolio, an account or a ticker."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest

from stonks.accounts import Scope
from stonks.accounts.portfolios import PortfolioRepository
from stonks.core.clock import FixedClock
from stonks.production.live.route_report import route_report
from stonks.production.live.stages import change_stage, stage_path
from stonks.production.live.stop_choice import accept_stop_risk
from stonks.production.rules._stop_settings import ProtectiveStopSettings
from stonks.store.state import SqliteState
from tests.integration.app.test_halts import make_people

LIVE_AT = datetime(2026, 10, 2, 9, 0, tzinfo=UTC)
Q = "2026-Q4"


@pytest.fixture
def people(settings, services):
    return make_people(settings)


def _connect(state, user_id, cid, provider):
    state.execute(
        "INSERT INTO broker_connections (id, user_id, provider, status, created_at, updated_at)"
        " VALUES (?, ?, ?, 'active', 'x', 'x')",
        [cid, user_id, provider],
    )


def _live_book(state, owner, name, cid, account):
    pid = PortfolioRepository(state).create(owner, name=name).id
    state.execute(
        "UPDATE portfolios SET kind = 'broker', broker_connection_id = ?,"
        " external_account_id = ? WHERE id = ?",
        [cid, account, pid],
    )
    path = stage_path()
    for stage in path[1 : path.index("live_small") + 1]:
        change_stage(
            state, pid, stage, actor="t", reason="test",
            gate_report={"target": stage, "passed": True}, clock=FixedClock(LIVE_AT),
        )  # fmt: skip
    return pid


def _order(state, pid, cid, *, tick="t1", ticker="AAA.US", side="buy", sent=True,
           at="2026-11-03T14:30:00+00:00", status="filled", protective=0, state_=None,
           strategy="s1"):  # fmt: skip
    state.execute(
        "INSERT INTO orders (client_id, tick_id, strategy_id, ticker, side, quantity, order_type,"
        " status, state, broker_ref, portfolio_id, protective, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, 10, ?, ?, ?, ?, ?, ?, ?, ?)",
        [cid, tick, strategy, ticker, side, "stop" if protective else "market", status, state_,
         cid if sent else None, pid, protective, at, at],
    )  # fmt: skip
    if status == "filled":
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES (?, ?, 10, 100, 0, ?, ?)",
            [cid, ticker, at, pid],
        )


def _drift(state, pid, items, *, status="drift", as_of="2026-11-04"):
    state.execute(
        "INSERT INTO reconcile_reports (id, portfolio_id, kind, as_of, taken_at, status,"
        " items_json) VALUES (?, ?, 'eod', ?, 'x', ?, ?)",
        [f"rec_{pid}_{as_of}_{status}", pid, as_of, status, json.dumps(items)],
    )


def _seed_ticks(state):
    for tick in ("t1", "t2"):
        state.execute(
            "INSERT INTO tick_runs (id, started_at, status) VALUES (?, 'x', 'ok')",
            [tick],
        )
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, artifact_path, status, created_at,"
        " updated_at) VALUES ('s1', 'x.Y', '{}', 'a', 'active', 'x', 'x')"
    )


def test_each_live_route_gets_its_counts_and_no_personal_data(services, people, settings):
    trader = people["trader"]
    with SqliteState(settings.state.path) as state:
        _seed_ticks(state)
        _connect(state, trader.user_id, "con_ib", "ibkr")
        _connect(state, trader.user_id, "con_et", "etoro")
        ib = _live_book(state, trader, "Secret name", "con_ib", "U1234567")
        et = _live_book(state, trader, "Other", "con_et", "ET-999")
        paper = PortfolioRepository(state).create(trader, name="paper").id

        _order(state, ib, "ib-1")
        _order(state, ib, "ib-2", ticker="BBB.US")
        # the same decision reached the broker twice
        _order(state, ib, "ib-3", tick="t2", ticker="CCC.US", status="pending")
        _order(state, ib, "ib-4", tick="t2", ticker="CCC.US", status="pending")
        # never sent and before the quarter: not counted. The protective
        # stop counts as sent but never as a second send of its entry
        _order(state, ib, "ib-5", ticker="DDD.US", sent=False, status="pending")
        _order(state, ib, "ib-6", at="2026-09-30T10:00:00+00:00", status="pending")
        _order(state, ib, "ib-st", side="sell", protective=1, status="pending",
               state_="accepted")  # fmt: skip
        _order(state, et, "et-1", ticker="EEE.US")
        _order(state, paper, "pp-1", ticker="FFF.US")
        _drift(state, ib, [{"kind": "position"}, {"kind": "cash"}])
        _drift(state, ib, [{"kind": "order"}], status="warn")
        _drift(state, et, [{"kind": "position"}], as_of="2026-09-01")
        accept_stop_risk(state, Scope.service("t"), et)

        report = route_report(
            state,
            settings,
            Q,
            today=date(2026, 12, 15),
            settings_for=lambda pid: lambda sid: ProtectiveStopSettings(enabled=True),
        )

    routes = {r.route: r for r in report.routes}
    assert set(routes) == {"ibkr", "etoro"}
    ibr = routes["ibkr"]
    assert (ibr.portfolios, ibr.orders_sent, ibr.sent_twice, ibr.unexplained) == (1, 5, 1, 2)
    # AAA and BBB held, the confirmed stop covers AAA only
    assert (ibr.positions, ibr.protected, ibr.protected_share) == (2, 1, 0.5)
    etr = routes["etoro"]
    assert (etr.orders_sent, etr.sent_twice, etr.unexplained) == (1, 0, 0)
    assert (etr.positions, etr.protected, etr.protected_share) == (1, 1, 1.0)
    assert not ibr.on_target and etr.on_target

    text = json.dumps(report.to_dict())
    for secret in ("Secret name", "U1234567", "ET-999", ib, et, trader.user_id, "AAA.US"):
        assert secret not in text


def test_a_quarter_with_no_live_route_is_empty(services, people, settings):
    with SqliteState(settings.state.path) as state:
        report = route_report(state, settings, Q, today=date(2026, 12, 15))
    assert report.routes == ()
    assert report.quarter == Q


def test_a_bad_quarter_is_refused(services, settings):
    with SqliteState(settings.state.path) as state, pytest.raises(ValueError):
        route_report(state, settings, "2026-Q5")
