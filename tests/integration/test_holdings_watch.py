"""A holding with real money that stops trading (REQ-LEAD-BRK-14): its owner
is told once, no new buy goes out, and the shares and the cash change only
when the broker reports them."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pandas as pd
import pytest

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.config import RiskPolicy
from stonks.core.clock import FixedClock
from stonks.production.halts import active_halts
from stonks.production.hooks import registered_hooks
from stonks.production.live.holdings_watch import (
    STOPPED_ACTION,
    TRADES_AGAIN_ACTION,
    recorded_not_trading,
    watch_holdings,
)
from stonks.production.live.stages import change_stage
from stonks.production.manual import ManualBook, ManualOrder, ManualOrderRefused, place_manual_order
from stonks.production.not_trading import not_trading_reader
from stonks.production.tick import TickSettings, run_tick
from stonks.store.lake import DuckDBLake
from tests.fakes.ib_gateway import AAPL, T0, FakeIbGateway
from tests.integration.test_live_checks import PF, bought, check, ib_broker
from tests.integration.test_not_trading import DAY, NOW, PEERS, bars, profile

AT = FixedClock(datetime(2026, 8, 3, 12, 0, tzinfo=UTC))
DAILY = [*PEERS, "GONE.US"]


@pytest.fixture
def lake(tmp_path):
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        lake.upsert_prices(pd.concat([bars(t, "2026-09-28") for t in PEERS]))
        lake.upsert_prices(bars("GONE.US", "2026-09-25"))
        for t in DAILY:
            profile(lake, t)
        yield lake


@pytest.fixture
def owner(state):
    return UserRepository(state).create(display_name="Bob", role=Role.TRADER, actor="t").id


def _book(state, owner, name, *, kind="simulated", live=False):
    pid = PortfolioRepository(state).create(
        Scope(user_id=owner, role=Role.TRADER), name=name, kind=kind
    ).id  # fmt: skip
    if live:
        for to in ("gateway_readonly", "broker_paper", "live_small"):
            change_stage(
                state, pid, to, actor="t", reason="r",
                gate_report={"target": to, "passed": True}, clock=AT,
            )  # fmt: skip
    return pid


def _holds(state, pid, **positions):
    state.execute(
        "INSERT INTO portfolio_snapshots (portfolio_id, as_of, taken_at, cash, positions_json,"
        " total_value) VALUES (?, '2026-09-28', '2026-09-28T21:00:00+00:00', 0, ?, 100)",
        [pid, json.dumps({f"{t}.US": q for t, q in positions.items()})],
    )


def _watch(state, lake, day=DAY, now=NOW):
    sent: list = []
    found = watch_holdings(state, lake, day, daily=DAILY, now=now, publish=sent.append)
    return found, sent


def _audit(state, action):
    return state.sql("SELECT * FROM audit_log WHERE action = ?", [action])


# ---- the alert -----------------------------------------------------------------------


def test_the_owner_hears_once_the_same_day(state, lake, owner):
    pid = _book(state, owner, "Growth", live=True)
    _holds(state, pid, GONE=5, P0=1)
    found, [event] = _watch(state, lake)
    assert found == {pid: ["GONE.US"]}
    assert (event.category, event.urgency, event.level) == ("risk", "high", "warning")
    assert event.title == "No longer trading: GONE.US"
    assert "25 September 2026" in event.body and "Growth keeps the holding" in event.body
    assert (event.audience.kind, event.audience.portfolio_id) == ("owner", pid)
    [row] = _audit(state, STOPPED_ACTION)
    assert row["portfolio_id"] == pid and row["target_id"] == "GONE.US"
    # the next run of the same day, and the next day, say nothing new
    assert _watch(state, lake)[1] == []
    assert recorded_not_trading(state, pid)["GONE.US"].last_price_date == date(2026, 9, 25)


def test_a_takeover_that_becomes_known_later_is_told_as_one(state, lake, owner):
    pid = _book(state, owner, "Growth", live=True)
    _holds(state, pid, GONE=5)
    _watch(state, lake)
    profile(lake, "GONE.US", is_delisted=True, delisted_date=DAY, delisting_reason="merger")
    _, [event] = _watch(state, lake)
    assert "was taken over" in event.body and "when your broker books them" in event.body
    assert recorded_not_trading(state, pid)["GONE.US"].reason == "taken_over"


def test_shares_gone_before_the_takeover_is_known_are_still_explained(state, lake, owner):
    """The broker is often faster than the reference data: the row that
    explains the missing shares is written later, with no second alert."""
    pid = _book(state, owner, "Growth", live=True)
    _holds(state, pid, GONE=5)
    _watch(state, lake)
    _holds(state, pid, P0=1)
    assert _watch(state, lake) == ({}, [])
    profile(lake, "GONE.US", is_delisted=True, delisted_date=DAY, delisting_reason="merger")
    assert _watch(state, lake) == ({}, [])
    assert recorded_not_trading(state, pid)["GONE.US"].reason == "taken_over"
    [first, _] = _audit(state, STOPPED_ACTION)
    assert json.loads(first["details_json"])["reason"] == "suspended"


def test_prices_that_come_back_end_the_episode(state, lake, owner):
    pid = _book(state, owner, "Growth", live=True)
    _holds(state, pid, GONE=5)
    _watch(state, lake)
    lake.upsert_prices(bars("GONE.US", "2026-09-28"))
    found, [event] = _watch(state, lake)
    assert found == {} and event.title == "Trading again: GONE.US"
    assert len(_audit(state, TRADES_AGAIN_ACTION)) == 1
    assert recorded_not_trading(state, pid) == {}


def test_only_real_money_and_linked_accounts_are_told(state, lake, owner):
    paper = _book(state, owner, "Paper")
    linked = _book(state, owner, "Linked", kind="broker")
    for pid in (paper, linked):
        _holds(state, pid, GONE=5)
    found, events = _watch(state, lake)
    assert set(found) == {linked}
    assert [e.audience.portfolio_id for e in events] == [linked]


def test_an_alert_that_fails_never_breaks_the_run(state, lake, owner):
    pid = _book(state, owner, "Growth", live=True)
    _holds(state, pid, GONE=5)

    def boom(event):
        raise RuntimeError("push down")

    assert watch_holdings(state, lake, DAY, daily=DAILY, now=NOW, publish=boom) == {
        pid: ["GONE.US"]
    }


def test_the_hook_runs_after_every_trading_run_and_not_in_a_dry_run(state, lake, owner):
    pid = _book(state, owner, "Growth", live=True)
    _holds(state, pid, GONE=5)
    [hook] = [h for h in registered_hooks("tick") if h.name == "not_trading_holdings"]
    settings = TickSettings(universe=DAILY, fetched_daily=DAILY)

    def ctx(dry_run):
        return SimpleNamespace(
            state=state, lake=lake, as_of=DAY, dry_run=dry_run, settings=settings
        )

    assert hook.run(ctx(True)) is None and _audit(state, STOPPED_ACTION) == []
    assert hook.run(ctx(False)) == {"holdings_not_trading": 1}
    [sent] = state.sql("SELECT title, urgency FROM notification_outbox WHERE user_id = ?", [owner])
    assert sent["title"] == "LIVE · No longer trading: GONE.US" and sent["urgency"] == "high"


# ---- no new buy ------------------------------------------------------------------------


def _tick_env(state, lake, tmp_path):
    from stonks.core.protocols import SurvivalReport
    from stonks.registry.store import StrategyRegistry
    from stonks.strategies.examples.buy_and_hold import BuyAndHold
    from tests.fixtures.governance import seed_status

    registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
    sid = registry.register(
        BuyAndHold({"ticker": "GONE.US", "allocation": 0.5}),
        reports=[SurvivalReport(test_id="oos", passed=True, metrics={})],
    )
    seed_status(registry, sid, "active")
    return registry


def _tick(state, lake, registry, **more):
    settings = TickSettings(universe=DAILY, fetched_daily=DAILY, **more)
    return run_tick(state, lake, registry, settings, as_of=DAY)


def test_the_run_never_buys_it_and_says_so(state, lake, tmp_path):
    registry = _tick_env(state, lake, tmp_path)
    result = _tick(state, lake, registry)
    assert state.sql("SELECT COUNT(*) FROM orders")[0][0] == 0
    [row] = state.sql("SELECT summary_json FROM tick_runs WHERE id = ?", [result.tick_id])
    summary = json.loads(row["summary_json"])
    book = summary.get("portfolios", {}).get(PF, summary)
    assert book["not_trading_dropped"] == ["GONE.US"]


def test_a_model_book_never_buys_it_either(state, lake, tmp_path):
    _tick(state, lake, _tick_env(state, lake, tmp_path), model_books="all")
    assert state.count_rows("shadow_portfolio_snapshots") == 1  # the day was evaluated
    assert state.count_rows("shadow_decisions") == 0


def test_the_same_run_buys_a_name_that_trades(state, lake, tmp_path):
    lake.upsert_prices(bars("GONE.US", "2026-09-28"))
    _tick(state, lake, _tick_env(state, lake, tmp_path))
    [order] = state.sql("SELECT ticker, side FROM orders")
    assert (order["ticker"], order["side"]) == ("GONE.US", "buy")


def test_a_manual_buy_is_refused_and_a_manual_sell_goes_out(state, lake, owner):
    pid = _book(state, owner, "Mine")
    _holds(state, pid, GONE=5)
    book = ManualBook(portfolio_id=pid, owner_id=owner, risk=RiskPolicy(), initial_cash=10_000.0)
    order = ManualOrder(
        portfolio_id=pid, ticker="GONE.US", side="buy", quantity=1.0, reason="my idea",
        actor=f"user:{owner}", client_key="k1",
    )  # fmt: skip
    tick = TickSettings(universe=[], fetched_daily=DAILY)
    with pytest.raises(ManualOrderRefused, match="25 September 2026") as refused:
        place_manual_order(state, lake, order, book, tick, preview=True, now=NOW)
    assert refused.value.field == "ticker"
    sell = replace(order, side="sell", client_key="k2")
    assert place_manual_order(state, lake, sell, book, tick, preview=True, now=NOW).order


def test_the_submit_reader_names_it_and_a_broken_lake_names_nothing(lake):
    import contextlib

    read = not_trading_reader(lambda: contextlib.nullcontext(lake), DAILY)
    assert set(read(["GONE.US", "P0.US"], NOW)) == {"GONE.US"}
    assert read([], NOW) == {}

    def broken():
        raise OSError("held by another process")

    assert not_trading_reader(broken, DAILY)(["GONE.US"], NOW) == {}


# ---- booked only when the broker reports it ------------------------------------------------


def _live_aapl(state):
    gw = FakeIbGateway()
    broker = ib_broker(state, gw)
    bought(state, gw, broker)
    gw.set_position(AAPL, 10)
    assert check(state, broker).status == "clean"
    return gw, broker


def _now_holds(gw, shares):
    gw.positions_by_account.clear()
    if shares:
        gw.set_position(AAPL, shares)


def _record(state, reason):
    from stonks.accounts.audit import AuditLog

    AuditLog(state).record(
        "system:holdings", STOPPED_ACTION, "holding", "AAPL.US", portfolio_id=PF,
        details={"reason": reason, "last_price_date": "2026-09-25"},
    )  # fmt: skip


@pytest.mark.parametrize("reason", ["delisted", "taken_over"])
def test_shares_the_broker_took_away_are_explained_and_halt_nothing(state, reason):
    gw, broker = _live_aapl(state)
    _record(state, reason)
    # while the broker still shows the shares nothing changes and nothing is booked
    before = (state.sql("SELECT COUNT(*) FROM fills")[0][0], broker.fetch_portfolio().cash)
    assert check(state, broker).status == "clean"
    assert broker.fetch_portfolio().positions["AAPL.US"] == 10
    _now_holds(gw, 0)
    gw.values_by_account.clear()
    gw.set_values(NetLiquidation="100000", TotalCashValue="52100")
    result = check(state, broker)
    assert result.status == "clean" and result.may_submit
    [gone] = [i for i in result.report.explained if i.key == "AAPL.US"]
    assert (gone.ours, gone.broker) == (10, 0) and "no longer trades" in gone.detail
    assert not active_halts(state, T0.date(), portfolio_id=PF)
    # the cash is what the broker reports: no fill was invented for it
    assert state.sql("SELECT COUNT(*) FROM fills")[0][0] == before[0]
    assert broker.fetch_portfolio().cash == pytest.approx(52_100)


@pytest.mark.parametrize(("reason", "left"), [("suspended", 0), ("delisted", 4), (None, 0)])
def test_any_other_missing_share_is_still_drift(state, reason, left):
    gw, broker = _live_aapl(state)
    if reason:
        _record(state, reason)
    _now_holds(gw, left)
    assert check(state, broker).status == "drift"
