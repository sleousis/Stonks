"""Automation modes in the tick (roadmap 15.5, S6): one tick serves notify,
paper and auto subscriptions of several traders. Paper trades a simulated
account per portfolio, auto trades the portfolio's connected account and
pauses itself on a broker error, the kill switch works at global, user and
portfolio scope, owners' risk limits tighten their books, and every book
writes one ``portfolio_runs`` row, which the paper-day count reads."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date

import pytest

from stonks.accounts import (
    Mode,
    PortfolioRepository,
    Role,
    Scope,
    SubscriptionRepository,
    UserRepository,
)
from stonks.accounts.paper import paper_account_id
from stonks.connections.base import ProviderError
from stonks.connections.providers import fake
from stonks.connections.ratelimit import reset_limiters
from stonks.connections.service import ConnectionService
from stonks.connections.settings import ConnectionsConfig
from stonks.core.protocols import SurvivalReport
from stonks.production.halts import trip_halt
from stonks.production.portfolio_runs import list_runs
from stonks.production.tick import TickSettings, load_tick_plan, run_tick
from stonks.registry.store import StrategyRegistry
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.fixtures.governance import seed_status

DAY1, DAY2, DAY3 = date(2026, 3, 17), date(2026, 3, 18), date(2026, 3, 19)
UNIVERSE = ["UP.US", "FLAT.US", "DOWN.US"]
SETTINGS = TickSettings(universe=UNIVERSE, initial_cash=10_000.0)
TOKEN = "tok-bob"
SCHEDULER = Scope.service("scheduler")


@pytest.fixture(autouse=True)
def _clean_fakes():
    fake.FAKE_BOOKS.clear()
    reset_limiters()
    yield
    fake.FAKE_BOOKS.clear()
    reset_limiters()


class World:
    """Alice: a simulated portfolio (paper). Bob: a broker portfolio on a
    fake_trading connection with an auto and a paper subscription. Carol:
    notify only."""

    def __init__(self, tmp_path, lake) -> None:
        self.lake = lake
        self.state = state = SqliteState(tmp_path / "state.sqlite")
        state.migrate()
        self.registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
        reports = [SurvivalReport(test_id="oos", passed=True, metrics={})]
        for sid, ticker in [("bh_up", "UP.US"), ("bh_down", "DOWN.US"), ("bh_flat", "FLAT.US")]:
            self.registry.register(
                BuyAndHold({"ticker": ticker, "allocation": 0.4}), reports=reports, strategy_id=sid
            )
            seed_status(self.registry, sid, "active")
        users = UserRepository(state)
        self.users = users
        self.subs = SubscriptionRepository(state)
        portfolios = PortfolioRepository(state)

        def person(name: str) -> Scope:
            return Scope.for_user(users.create(display_name=name, role=Role.TRADER, actor="t"))

        self.alice, self.bob, self.carol = person("Alice"), person("Bob"), person("Carol")
        self.sim = portfolios.create(self.alice, name="Sim").id
        self.alice_paper = self.subs.subscribe(
            self.alice, strategy_id="bh_up", mode=Mode.PAPER, portfolio_id=self.sim
        ).id

        box = SecretBox(KeyRing.parse(f"k1:{generate_key()}"))
        self.connections = ConnectionService(
            state, ConnectionsConfig(enabled_providers=("fake_trading",)), box=box
        )
        self.connections.connect_with_keys(self.bob, "fake_trading", {"token": TOKEN})
        [live] = portfolios.list(self.bob)
        self.live = live.id
        self.book = fake.book_for(TOKEN)
        [account] = self.book.accounts
        self.book.positions = {account.id: []}
        self.book.quotes = {"UP.US": 150.0, "DOWN.US": 80.0, "FLAT.US": 50.0}
        self.bob_auto = self.subs.subscribe(
            self.bob, strategy_id="bh_up", mode=Mode.PAPER, portfolio_id=self.live
        ).id
        state.execute("UPDATE subscriptions SET mode = 'auto' WHERE id = ?", [self.bob_auto])
        self.bob_paper = self.subs.subscribe(
            self.bob, strategy_id="bh_down", mode=Mode.PAPER, portfolio_id=self.live
        ).id
        self.subs.subscribe(self.carol, strategy_id="bh_flat", mode=Mode.NOTIFY)

    def traders(self, account):
        return self.connections.open_trader(SCHEDULER, account.id)

    def tick(self, as_of: date, **kw):
        plan = load_tick_plan(self.state, SETTINGS, traders=self.traders)
        return run_tick(
            self.state, self.lake, self.registry, SETTINGS, as_of=as_of, plan=plan, **kw
        )

    def orders(self, portfolio_id: str) -> list[dict]:
        rows = self.state.sql(
            "SELECT client_id, strategy_id, ticker, side, status FROM orders"
            " WHERE portfolio_id = ? ORDER BY client_id",
            [portfolio_id],
        )
        return [dict(r) for r in rows]


@pytest.fixture
def world(tmp_path, lake_trending):
    w = World(tmp_path, lake_trending)
    yield w
    w.state.close()


def test_one_tick_serves_notify_paper_and_auto(world):
    result = world.tick(DAY1)
    assert result.status == "ok"
    paper_account = paper_account_id(world.live)

    # paper: Alice's simulated portfolio, and Bob's paper account; never Bob's broker
    [alice_order] = world.orders(world.sim)
    assert alice_order["client_id"] == f"2026-03-17:{world.sim}:bh_up:UP.US:buy"
    assert alice_order["status"] == "filled"
    [paper_order] = world.orders(paper_account)
    assert (paper_order["strategy_id"], paper_order["ticker"]) == ("bh_down", "DOWN.US")
    # auto: through the connection, booked from the broker's own state
    [auto_order] = world.orders(world.live)
    assert auto_order["client_id"] == f"2026-03-17:{world.live}:bh_up:UP.US:buy"
    assert auto_order["status"] == "filled"
    assert list(world.book.orders) == [auto_order["client_id"]]
    assert "place_order" in world.book.calls
    # notify: Carol's signal waits in the outbox, nothing placed for her
    [outbox] = world.state.sql("SELECT * FROM notification_outbox WHERE category = 'signal'")
    assert outbox["strategy_id"] == "bh_flat" and outbox["user_id"] == world.carol.user_id

    runs = {pid: list_runs(world.state, pid) for pid in (world.sim, world.live, paper_account)}
    [sim_run], [live_run], [paper_run] = runs.values()
    assert (sim_run.mode, sim_run.status, sim_run.orders_placed) == ("paper", "ok", 1)
    assert sim_run.paper_subscriptions == (world.alice_paper,)
    assert (live_run.mode, live_run.auto_subscriptions) == ("auto", (world.bob_auto,))
    assert (paper_run.mode, paper_run.paper_subscriptions) == ("paper", (world.bob_paper,))
    assert world.subs.get(world.alice, world.alice_paper).paper_days_completed == 1
    assert world.subs.get(world.bob, world.bob_paper).paper_days_completed == 1

    world.tick(DAY1)  # a same-day re-run places nothing twice
    assert len(world.book.orders) == 1 and len(world.orders(world.sim)) == 1
    assert world.subs.get(world.alice, world.alice_paper).paper_days_completed == 1
    world.tick(DAY2)
    assert world.subs.get(world.alice, world.alice_paper).paper_days_completed == 2


def test_role12_a_viewers_notify_follow_gets_its_signal_alert(world):
    """REQ-ACCT-ROLE-12: a viewer's notify follow gets the strategy's signal
    in the outbox, and no order is placed for the viewer."""
    viewer = Scope.for_user(world.users.create(display_name="Vic", role=Role.VIEWER, actor="t"))
    world.subs.subscribe(viewer, strategy_id="bh_up", mode=Mode.NOTIFY)
    world.tick(DAY1)
    [alert] = world.state.sql(
        "SELECT strategy_id FROM notification_outbox WHERE category = 'signal' AND user_id = ?",
        [viewer.user_id],
    )
    assert alert["strategy_id"] == "bh_up"
    owned = world.state.sql(
        "SELECT COUNT(*) FROM orders o JOIN portfolios p ON p.id = o.portfolio_id"
        " WHERE p.owner_id = ?",
        [viewer.user_id],
    )
    assert owned[0][0] == 0


def test_a_broker_error_pauses_auto_and_the_other_books_go_on(world):
    world.tick(DAY1)
    world.book.fail = ProviderError("fake broker is down", status=503)
    result = world.tick(DAY2)

    assert result.status == "partial"
    auto = world.subs.get(world.bob, world.bob_auto)
    assert auto.mode is Mode.AUTO
    assert auto.paused_reason is not None and auto.paused_reason.startswith("broker_error: ")
    [live] = [r for r in result.portfolios if r.portfolio_id == world.live]
    assert live.status == "error" and live.summary["auto_paused"] == [world.bob_auto]
    [run] = [r for r in list_runs(world.state, world.live) if r.as_of == DAY2]
    assert run.status == "paused" and run.error is not None
    [audit] = world.state.sql("SELECT * FROM audit_log WHERE action = 'subscription.auto_paused'")
    assert audit["actor"] == "service:system" and audit["target_id"] == world.bob_auto
    # besides the admins' closer watch on new strategies (REQ-STRAT-MON-6)
    [notice] = world.state.sql(
        "SELECT * FROM notification_outbox WHERE category = 'risk'"
        " AND dedupe_key NOT LIKE 'watch_rule:%'"
    )
    assert notice["user_id"] == world.bob.user_id
    # the paper books were untouched by Bob's broker
    assert all(
        r.status in ("ok", "noop") for r in result.portfolios if r.portfolio_id != world.live
    )

    # paused: the next tick has no auto book and calls the broker no more
    world.book.fail = None
    world.book.calls.clear()
    plan = load_tick_plan(world.state, SETTINGS)
    assert world.live not in {b.portfolio_id for b in plan.books}
    world.tick(DAY3)
    assert world.book.calls == []


def test_a_short_broker_outage_skips_the_day_without_pausing(world):
    """Roadmap 19.5: an unreachable broker is a short outage. The book skips
    and the next day decides afresh. Only a long outage or a fault pauses."""
    from stonks.execution.brokers.base import BrokerUnavailableError

    world.book.fail = BrokerUnavailableError("gateway down")
    result = world.tick(DAY1)

    [live] = [r for r in result.portfolios if r.portfolio_id == world.live]
    assert live.status == "error" and "auto_paused" not in live.summary
    assert live.summary["broker_outage"] is True
    assert world.subs.get(world.bob, world.bob_auto).paused_reason is None

    world.book.fail = None
    result = world.tick(DAY2)
    [live] = [r for r in result.portfolios if r.portfolio_id == world.live]
    assert live.status == "ok"


def test_an_order_error_at_the_broker_pauses_auto(world):
    world.book.fail_orders = ProviderError("order endpoint failed", status=500)
    result = world.tick(DAY1)
    assert result.status == "partial"
    assert world.subs.get(world.bob, world.bob_auto).paused_reason is not None


def test_a_plain_rejection_does_not_pause_auto(world):
    world.book.quotes.pop("UP.US")  # the fake broker rejects orders it can't price
    world.tick(DAY1)
    [order] = world.orders(world.live)
    assert order["status"] == "rejected"
    assert world.subs.get(world.bob, world.bob_auto).paused_reason is None
    [run] = list_runs(world.state, world.live)
    assert run.orders_rejected == 1


def test_auto_books_without_a_trader_factory_are_skipped(world):
    plan = load_tick_plan(world.state, SETTINGS)
    run_tick(world.state, world.lake, world.registry, SETTINGS, as_of=DAY1, plan=plan)
    assert world.orders(world.live) == [] and world.book.orders == {}


def test_the_kill_switch_stops_a_user_and_a_portfolio_with_its_paper_account(world):
    trip_halt(world.state, "kill", reason="stop", actor="t", scope="user",
              user_id=world.alice.user_id, halt="all")  # fmt: skip
    trip_halt(world.state, "kill", reason="stop", actor="t", portfolio_id=world.live, halt="all")
    result = world.tick(DAY1)
    assert world.orders(world.sim) == []
    assert world.orders(world.live) == [] and world.book.orders == {}
    assert world.orders(paper_account_id(world.live)) == []
    halted = {r.portfolio_id: r.summary.get("halted") for r in result.portfolios}
    assert all(h and h["halt"] == "all" for h in halted.values())
    [run] = list_runs(world.state, world.sim)
    assert run.halted == "all" and run.risk_breached is False


def test_a_global_kill_switch_stops_every_book(world):
    trip_halt(world.state, "kill", reason="stop", actor="t", scope="global", halt="all")
    world.tick(DAY1)
    assert world.state.count_rows("orders") == 0


def test_a_breaker_halt_marks_the_run_and_restarts_the_paper_count(world):
    world.tick(DAY1)
    assert world.subs.get(world.alice, world.alice_paper).paper_days_completed == 1
    trip_halt(world.state, "drawdown", reason="deep", actor="system", portfolio_id=world.sim)
    world.tick(DAY2)
    [latest, _] = list_runs(world.state, world.sim)
    assert latest.risk_breached is True and latest.halted == "buys"
    assert world.subs.get(world.alice, world.alice_paper).paper_days_completed == 0


def test_owner_risk_limits_tighten_every_book_they_own(world):
    world.users.set_risk_policy(world.alice.user_id, {"max_weight_per_ticker": 0.05}, actor="t")
    plan = load_tick_plan(world.state, SETTINGS)
    by_id = {b.portfolio_id: b for b in plan.books}
    assert by_id[world.sim].spec.risk.max_weight_per_ticker == 0.05
    assert by_id[paper_account_id(world.live)].spec.risk.max_weight_per_ticker != 0.05
    world.tick(DAY1)
    [order] = world.orders(world.sim)
    qty = world.state.sql("SELECT quantity FROM orders WHERE client_id = ?", [order["client_id"]])
    assert qty[0][0] * 150.0 <= 10_000.0 * 0.05 + 1e-6


def test_a_dry_run_writes_no_runs_and_pauses_nothing(world):
    world.book.fail = ProviderError("down", status=503)
    world.tick(DAY1, dry_run=True)
    assert world.state.count_rows("portfolio_runs") == 0
    assert world.subs.get(world.bob, world.bob_auto).paused_reason is None


# ---- BE-01: auto only while the strategy is active --------------------------------------


def test_be01_a_demotion_pauses_auto_and_the_tick_places_nothing_at_the_broker(world):
    world.registry.set_status("bh_up", "shadow", actor="service:system", reason="quit rule")
    auto = world.subs.get(world.bob, world.bob_auto)
    assert auto.mode is Mode.AUTO
    assert auto.paused_reason == "strategy_not_active: shadow"
    [audit] = world.state.sql("SELECT * FROM audit_log WHERE action = 'subscription.auto_paused'")
    assert audit["target_id"] == world.bob_auto and audit["actor"] == "service:system"
    [notice] = world.state.sql("SELECT * FROM notification_outbox WHERE category = 'risk'")
    assert notice["user_id"] == world.bob.user_id

    world.tick(DAY1)
    assert world.book.orders == {}
    assert world.orders(world.live) == []
    # the paper follow that ran while it was approved opens nothing either
    # (REQ-EXEC-X-11)
    assert world.orders(world.sim) == []


def test_be01_the_tick_refuses_and_pauses_an_auto_subscription_on_an_inactive_strategy(world):
    # e.g. a strategy demoted before the pause existed: its auto row still runs
    world.registry.set_status("bh_up", "retired", actor="t", reason="gone for good")
    world.state.execute("UPDATE subscriptions SET paused_reason = NULL WHERE id = ?",
                        [world.bob_auto])  # fmt: skip
    result = world.tick(DAY1)
    assert world.book.orders == {}
    assert world.orders(world.live) == []
    assert world.subs.get(world.bob, world.bob_auto).paused_reason == (
        "strategy_not_active: retired"
    )
    [live] = [r for r in result.portfolios if r.portfolio_id == world.live]
    assert live.summary.get("auto_paused") == [world.bob_auto]


def test_be01_a_dry_run_pauses_nothing_for_an_inactive_strategy(world):
    world.registry.set_status("bh_up", "shadow", actor="t", reason="quit rule")
    world.state.execute("UPDATE subscriptions SET paused_reason = NULL WHERE id = ?",
                        [world.bob_auto])  # fmt: skip
    world.tick(DAY1, dry_run=True)
    assert world.book.orders == {}
    assert world.subs.get(world.bob, world.bob_auto).paused_reason is None


# ---- BE-02: an auto book trades only what it owns ----------------------------------------


def _momentum_auto(world):
    from stonks.strategies.examples.momentum import Momentum

    reports = [SurvivalReport(test_id="oos", passed=True, metrics={})]
    params = {"lookback_days": 5, "skip_days": 0, "threshold": 0.0, "allocation": 0.5}
    world.registry.register(Momentum(params), reports=reports, strategy_id="mom")
    seed_status(world.registry, "mom", "active")
    world.state.execute("UPDATE subscriptions SET strategy_id = 'mom' WHERE id = ?",
                        [world.bob_auto])  # fmt: skip


def test_be02_an_auto_book_never_sells_the_users_own_holdings(world):
    from stonks.connections.base import ExternalPosition

    _momentum_auto(world)
    [account] = world.book.accounts
    world.book.positions = {
        account.id: [
            ExternalPosition(raw_symbol="FLAT", ticker="FLAT.US", quantity=10, price=50.0),
            ExternalPosition(raw_symbol="UP", ticker="UP.US", quantity=5, price=150.0),
        ]
    }
    world.tick(DAY1)
    placed = [(o.ticker, o.side) for o in world.book.orders.values()]
    assert ("FLAT.US", "sell") not in placed
    # momentum picks UP: the book buys its own UP even though Bob holds some
    assert placed == [("UP.US", "buy")]
    [bought] = world.book.orders.values()

    world.tick(DAY2)  # the book holds its UP now: nothing new, still no FLAT sell
    assert [(o.ticker, o.side) for o in world.book.orders.values()] == placed
    held = {p.ticker: p.quantity for p in world.book.positions[account.id]}
    assert held == {"FLAT.US": 10, "UP.US": 5 + bought.quantity}
    # the snapshot still marks the whole account
    [snap] = world.state.sql(
        "SELECT positions_json FROM portfolio_snapshots WHERE portfolio_id = ?"
        " ORDER BY as_of DESC LIMIT 1",
        [world.live],
    )
    assert "FLAT.US" in snap["positions_json"]


# ---- BE-03: a scoped tick trades only its scope ---------------------------------------------


@pytest.mark.parametrize("own_universe", [False, True])
def test_be03_a_scoped_tick_never_orders_outside_its_scope(world, own_universe):
    import json
    from dataclasses import replace

    from stonks.strategies.examples.momentum import Momentum

    reports = [SurvivalReport(test_id="oos", passed=True, metrics={})]
    params = {"lookback_days": 5, "skip_days": 0, "threshold": 0.0, "allocation": 0.5}
    world.registry.register(Momentum(params), reports=reports, strategy_id="mom")
    seed_status(world.registry, "mom", "active")
    world.state.execute("UPDATE subscriptions SET strategy_id = 'mom' WHERE id = ?",
                        [world.alice_paper])  # fmt: skip
    if own_universe:
        world.state.execute("UPDATE portfolios SET universe = ? WHERE id = ?",
                            [json.dumps(UNIVERSE), world.sim])  # fmt: skip
    world.tick(DAY1)
    [bought] = world.orders(world.sim)
    assert bought["ticker"] == "UP.US"

    scoped = replace(SETTINGS, universe=["DOWN.US"], scoped=True)
    plan = load_tick_plan(world.state, scoped, traders=world.traders)
    run_tick(world.state, world.lake, world.registry, scoped, as_of=DAY2, plan=plan)
    day2 = [o for o in world.orders(world.sim) if o["client_id"].startswith("2026-03-18")]
    assert all(o["ticker"] == "DOWN.US" for o in day2), day2


def test_be52_a_dry_run_plan_writes_no_paper_account(world):
    plan = load_tick_plan(world.state, SETTINGS, traders=world.traders, dry_run=True)
    assert paper_account_id(world.live) in {b.portfolio_id for b in plan.books}
    assert not world.state.sql("SELECT 1 FROM portfolios WHERE paper_of IS NOT NULL")
    run_tick(world.state, world.lake, world.registry, SETTINGS, as_of=DAY1, plan=plan,
             dry_run=True)  # fmt: skip
    assert not world.state.sql("SELECT 1 FROM portfolios WHERE paper_of IS NOT NULL")


# ---- BE-18: a retired strategy's holdings are exited, then its subscription ends -----------


def test_be18_a_retired_strategys_paper_holdings_are_sold_then_the_subscription_ends(world):
    # Alice's book also follows bh_down, which keeps its own holding
    world.subs.subscribe(world.alice, strategy_id="bh_down", mode=Mode.PAPER,
                         portfolio_id=world.sim)  # fmt: skip
    world.tick(DAY1)
    bought = {o["ticker"] for o in world.orders(world.sim)}
    assert "UP.US" in bought
    world.registry.set_status("bh_up", "retired", actor="t", reason="no edge left")

    world.tick(DAY2)
    day2 = [o for o in world.orders(world.sim) if o["client_id"].startswith("2026-03-18")]
    sells = [(o["ticker"], o["side"], o["strategy_id"]) for o in day2 if o["side"] == "sell"]
    assert sells == [("UP.US", "sell", "bh_up")]
    assert world.subs.get(world.alice, world.alice_paper).enabled is False
    [audit] = world.state.sql(
        "SELECT * FROM audit_log WHERE action = 'subscription.disable' AND target_id = ?",
        [world.alice_paper],
    )
    assert audit["actor"] == "service:system"
    [snap] = world.state.sql(
        "SELECT positions_json FROM portfolio_snapshots WHERE portfolio_id = ?"
        " ORDER BY as_of DESC, id DESC LIMIT 1",
        [world.sim],
    )
    assert "UP.US" not in snap["positions_json"]


# ---- BE-27: no future ticks ---------------------------------------------------------------


def test_be27_a_future_tick_is_refused_unless_it_is_a_dry_run(world):
    from stonks.production.tick import BackdatedTickError, FutureTickError

    future = date(2099, 1, 5)
    with pytest.raises(FutureTickError):
        world.tick(future)
    assert issubclass(FutureTickError, BackdatedTickError)
    assert world.state.count_rows("tick_runs") == 0
    world.tick(future, dry_run=True)  # a dry run may look ahead
    world.tick(DAY1)  # and real ticks still run
    assert world.orders(world.sim)


# ---- review 2026-09-27: approve mode trades live, so every pause covers it --------------


def _approve(world) -> None:
    world.state.execute("UPDATE subscriptions SET mode = 'approve' WHERE id = ?", [world.bob_auto])


def test_a_demotion_pauses_an_approve_subscription(world):
    _approve(world)
    world.registry.set_status("bh_up", "shadow", actor="service:system", reason="quit rule")
    sub = world.subs.get(world.bob, world.bob_auto)
    assert sub.mode is Mode.APPROVE and sub.paused_reason == "strategy_not_active: shadow"
    assert sub.auto_paused


def test_a_broker_error_pauses_an_approve_subscription(world):
    _approve(world)
    world.book.fail = ProviderError("fake broker is down", status=503)
    world.tick(DAY1)
    sub = world.subs.get(world.bob, world.bob_auto)
    assert sub.paused_reason is not None and sub.paused_reason.startswith("broker_error: ")


def test_disabling_a_user_pauses_their_approve_subscriptions(world):
    _approve(world)
    world.users.set_status(world.bob.user_id, "disabled", actor="t")
    [row] = world.state.sql(
        "SELECT paused_reason FROM subscriptions WHERE id = ?", [world.bob_auto]
    )
    assert row["paused_reason"] == "user_disabled"


def test_a_real_money_connection_below_live_small_opens_nothing(world):
    """Roadmap 19.9 outside IBKR: a linked account that trades real money
    sends no opening order while its portfolio stands below live_small.
    The guard sits on the trader the connection opens, so the tick, manual
    orders and tickets all meet it."""
    from stonks.production.live.stages import change_stage

    world.book.real_money = True
    world.tick(DAY1)
    assert world.book.orders == {}, "no opening order reached the real-money account"
    for stage in ("gateway_readonly", "broker_paper", "live_small"):
        change_stage(world.state, world.live, stage, actor="t", reason="gates passed",
                     gate_report={"target": stage, "passed": True})  # fmt: skip
    world.tick(DAY2)
    assert world.book.orders, "at live_small the book opens"


def test_a_rejection_alert_names_holdings_only_to_the_owner(world):
    """Admins never see holdings: the operator alert of rejected orders
    counts them, and the owner's own alert names the tickers."""
    import json

    from tests.integration.test_production_tick_notify import Recorder

    world.book.quotes.pop("UP.US")  # the fake broker rejects an order without a quote
    recorder = Recorder()
    plan = load_tick_plan(world.state, SETTINGS, traders=world.traders)
    run_tick(world.state, world.lake, world.registry, SETTINGS, as_of=DAY1, plan=plan,
             notifier=recorder)  # fmt: skip
    [alert] = [n for n in recorder.sent if n.title == "orders rejected"]
    shown = alert.message + json.dumps(alert.fields, default=str)
    assert "UP.US" not in shown and world.live not in shown
    assert alert.fields["rejected"] == 1
    owner = world.state.sql(
        "SELECT message FROM alerts WHERE user_id = ? AND title LIKE '%rejected%'",
        [world.bob.user_id],
    )
    assert owner and "UP.US" in owner[0]["message"]


def test_a_second_rejection_batch_on_the_same_day_notifies_again(world):
    """REQ-NOTIF-ROUTE-15: the dedupe key names the run."""
    world.book.quotes.pop("UP.US")
    first = world.tick(DAY1)
    second = world.tick(DAY1)
    keys = {
        r["dedupe_key"]
        for r in world.state.sql(
            "SELECT dedupe_key FROM notification_outbox WHERE dedupe_key LIKE 'rejected:%'"
        )
    }
    assert keys == {f"rejected:{world.live}:{t.tick_id}" for t in (first, second)}


# ---- REQ-STRAT-XA-2: the owner decides what happens to a retired strategy's positions --


def _retire_and_ask(world) -> str:
    from stonks.accounts.retirement import ask_retirement_choices, open_choices

    world.subs.subscribe(world.alice, strategy_id="bh_down", mode=Mode.PAPER,
                         portfolio_id=world.sim)  # fmt: skip
    world.tick(DAY1)
    world.registry.set_status("bh_up", "retired", actor="t", reason="no edge left")
    asked = ask_retirement_choices(world.state, "bh_up")
    assert [(c.portfolio_id, c.tickers) for c in asked if c.portfolio_id == world.sim] == [
        (world.sim, ("UP.US",))
    ]
    [mine] = open_choices(world.state, world.alice)
    return mine.id


def _day2_sells(world) -> list[tuple[str, str]]:
    day2 = [o for o in world.orders(world.sim) if o["client_id"].startswith("2026-03-18")]
    return [(o["ticker"], o["side"]) for o in day2 if o["side"] == "sell"]


def test_xa2_positions_are_held_until_the_owner_answers(world):
    """REQ-STRAT-XA-2: while the question is open the tick neither exits the
    retired strategy's positions nor ends its follow."""
    _retire_and_ask(world)
    world.tick(DAY2)
    assert _day2_sells(world) == []
    assert world.subs.get(world.alice, world.alice_paper).enabled is True


def test_xa2_exit_sells_at_the_next_run(world):
    from stonks.accounts.retirement import answer_choice

    choice_id = _retire_and_ask(world)
    answer_choice(world.state, world.alice, choice_id, "exit")
    world.tick(DAY2)
    assert _day2_sells(world) == [("UP.US", "sell")]
    assert world.subs.get(world.alice, world.alice_paper).enabled is False


def test_xa2_keep_holds_the_positions(world):
    from stonks.accounts.retirement import answer_choice

    choice_id = _retire_and_ask(world)
    answer_choice(world.state, world.alice, choice_id, "keep")
    world.tick(DAY2)
    assert _day2_sells(world) == []
    [snap] = world.state.sql(
        "SELECT positions_json FROM portfolio_snapshots WHERE portfolio_id = ?"
        " ORDER BY as_of DESC, id DESC LIMIT 1",
        [world.sim],
    )
    assert "UP.US" in snap["positions_json"]


def _demote_and_ask(world) -> None:
    world.tick(DAY1)
    assert _demote_and_ask_held(world) == {world.sim, world.live}


def _demote_and_ask_held(world) -> set[str]:
    """Demote ``bh_up`` and ask. The portfolios whose owners were asked."""
    from stonks.accounts.retirement import ask_retirement_choices

    world.registry.set_status("bh_up", "shadow", actor="t", reason="weak on new data")
    asked = ask_retirement_choices(world.state, "bh_up")
    return {c.portfolio_id for c in asked}


def _answer(world, scope: Scope, choice) -> None:
    from stonks.accounts.retirement import answer_choice, open_choices

    [mine] = open_choices(world.state, scope)
    answer_choice(world.state, scope, mine.id, choice)


def _sides(world, portfolio_id: str, day: date) -> list[tuple[str, str]]:
    return [
        (o["ticker"], o["side"])
        for o in world.orders(portfolio_id)
        if o["client_id"].startswith(day.isoformat())
    ]


@pytest.mark.parametrize("choice", [None, "keep"])
def test_xa2_a_demoted_strategys_positions_are_held(world, choice):
    """Back On trial asks like retiring does. Open or "keep": no sale, on
    paper and at the broker, and the follow stays."""
    _demote_and_ask(world)
    if choice:
        _answer(world, world.alice, choice)
        _answer(world, world.bob, choice)
    world.tick(DAY2)
    assert _sides(world, world.sim, DAY2) == [] == _sides(world, world.live, DAY2)
    assert world.subs.get(world.alice, world.alice_paper).enabled is True


def test_xa2_exit_sells_a_demoted_strategys_positions_and_opens_nothing(world):
    """The status change paused Bob's auto follow. His "sell" still reaches
    the broker, as a closing order only, and the follow stays paused."""
    _demote_and_ask(world)
    _answer(world, world.alice, "exit")
    _answer(world, world.bob, "exit")
    world.tick(DAY2)
    assert _sides(world, world.sim, DAY2) == [("UP.US", "sell")]
    assert _sides(world, world.live, DAY2) == [("UP.US", "sell")]
    world.tick(DAY3)  # flat: nothing is bought back
    assert _sides(world, world.sim, DAY3) == [] == _sides(world, world.live, DAY3)
    auto = world.subs.get(world.bob, world.bob_auto)
    assert auto.enabled and auto.paused_reason == "strategy_not_active: shadow"


def test_xa2_a_viewers_live_book_sells_nothing(world):
    """Bob answered "exit" and then lost the right to trade (a viewer, or a
    deputy, which is stored as one). His live book sends no order."""
    _demote_and_ask(world)
    _answer(world, world.bob, "exit")
    world.state.execute("UPDATE users SET role = 'viewer' WHERE id = ?", [world.bob.user_id])
    world.tick(DAY2)
    assert _sides(world, world.live, DAY2) == []


def test_xa2_an_answer_ends_with_the_next_approval_or_a_new_paper_start(world):
    """An old "exit" never sells what the strategy buys in a later life."""
    from stonks.accounts.retirement import open_choices, stopped_follows

    _demote_and_ask(world)
    _answer(world, world.alice, "exit")
    assert stopped_follows(world.state, world.sim) == {world.alice_paper: "exit"}
    world.state.execute(
        "UPDATE subscriptions SET paper_since = '2099-01-01T00:00:00+00:00' WHERE id = ?",
        [world.alice_paper],
    )
    assert stopped_follows(world.state, world.sim) == {}
    seed_status(world.registry, "bh_up", "active")
    assert stopped_follows(world.state) == {}
    assert open_choices(world.state, world.bob) == []  # approved again: nothing to ask


def test_con17_a_failing_constructor_fails_its_books_and_keeps_their_holdings(world, monkeypatch):
    """REQ-PORT-CON-17: a constructor that raises fails only the books that
    run it. They keep what they hold, place nothing and name it."""
    from stonks.portfolio.settings import ConstructionSettings

    world.tick(DAY1)
    before = world.orders(world.sim)
    real_build = ConstructionSettings.build

    class Broken:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def target_weights(self, inp):
            raise RuntimeError("solver did not converge")

    monkeypatch.setattr(ConstructionSettings, "build", lambda self: Broken(real_build(self)))
    result = world.tick(DAY2)

    [sim] = [r for r in result.portfolios if r.portfolio_id == world.sim]
    assert sim.status == "error" and sim.orders_placed == 0
    assert sim.summary["error_type"] == "ConstructorFailed"
    assert (
        "constructor" in sim.summary["error"] and "solver did not converge" in sim.summary["error"]
    )
    assert world.orders(world.sim) == before


def test_rule21_every_book_run_records_the_limits_it_applied(world):
    """REQ-PORT-RULE-21: the run keeps the risk limits in force for the book."""
    world.users.set_risk_policy(world.alice.user_id, {"max_weight_per_ticker": 0.05}, actor="t")
    result = world.tick(DAY1)
    [sim] = [r for r in result.portfolios if r.portfolio_id == world.sim]
    named = sim.summary["risk_limits_hash"]
    [stored] = world.state.sql("SELECT limits_json FROM risk_limit_sets WHERE hash = ?", [named])
    limits = json.loads(stored["limits_json"])
    assert limits["policy"]["max_weight_per_ticker"] == 0.05
    assert limits["policy"]["rules"]["live_notional_caps"]["max_order_notional"] == 5000.0
    assert limits["strategies"]["bh_up"]["max_weight_per_ticker"] == 0.05
    [row] = world.state.sql("SELECT summary_json FROM tick_runs WHERE id = ?", [result.tick_id])
    stored = json.loads(row["summary_json"])["portfolios"][world.sim]
    assert stored["risk_limits_hash"] == named


# ---- REQ-DATA-INT-3: the owner hears when data held their orders ------------------


def _data_notes(world) -> list[dict]:
    rows = world.state.sql(
        "SELECT user_id, title, message FROM alerts WHERE title LIKE 'New buys are waiting%'"
        " ORDER BY user_id"
    )
    return [dict(r) for r in rows]


def test_only_the_owners_hear_that_a_missing_price_held_their_buys(world):
    """UP.US has no bar for the day's session: Alice's and Bob's buys of it
    wait. Carol only follows signals, so nothing of hers was held."""
    admin = world.users.create(display_name="Ada", role=Role.ADMIN, actor="t")
    plan = load_tick_plan(world.state, SETTINGS, traders=world.traders)
    settings = replace(SETTINGS, bars_due={"UP.US": DAY3})
    run_tick(world.state, world.lake, world.registry, settings, as_of=DAY1, plan=plan)
    notes = _data_notes(world)
    assert {n["user_id"] for n in notes} == {world.alice.user_id, world.bob.user_id}
    assert admin.id not in {n["user_id"] for n in notes}
    assert all("UP.US" in n["message"] and "DOWN.US" not in n["message"] for n in notes)
    assert all("Sells still go out." in n["message"] for n in notes)


def test_a_halt_for_stale_prices_is_a_data_note_and_a_kill_switch_is_not(world):
    trip_halt(
        world.state, "operational", scope="global", reason="health: freshness:UP.US", actor="t"
    )
    world.tick(DAY1)
    assert world.orders(world.sim) == []
    assert world.alice.user_id in {n["user_id"] for n in _data_notes(world)}
    before = len(_data_notes(world))
    trip_halt(world.state, "kill", scope="global", halt="all", reason="stop", actor="t")
    plan = load_tick_plan(world.state, SETTINGS, traders=world.traders)
    settings = replace(SETTINGS, bars_due={"UP.US": DAY3})
    run_tick(world.state, world.lake, world.registry, settings, as_of=DAY2, plan=plan)
    assert len(_data_notes(world)) == before


def test_a_halt_for_a_stuck_run_and_a_dry_run_leave_no_data_note(world):
    trip_halt(world.state, "operational", scope="global", reason="health: stuck_ticks", actor="t")
    world.tick(DAY1)
    assert _data_notes(world) == []
    plan = load_tick_plan(world.state, SETTINGS, traders=world.traders)
    settings = replace(SETTINGS, bars_due={"UP.US": DAY3})
    run_tick(world.state, world.lake, world.registry, settings, as_of=DAY2, plan=plan, dry_run=True)
    assert _data_notes(world) == []


def test_a_day_with_every_price_leaves_no_data_note(world):
    world.tick(DAY1)
    assert _data_notes(world) == []


# ---- REQ-STRAT-XA-3, REQ-ACCT-SUB-14: a status change tells every follower once ---------


def _status_notices(world, strategy_id: str) -> list[dict]:
    rows = world.state.sql(
        "SELECT user_id, category, title, body FROM notification_outbox"
        " WHERE dedupe_key LIKE ? ORDER BY user_id",
        [f"strategy_status:{strategy_id}:%"],
    )
    return [dict(r) for r in rows]


def test_xa3_a_demotion_tells_every_follower_once_with_the_status_and_reason(world):
    world.subs.subscribe(world.carol, strategy_id="bh_up", mode=Mode.NOTIFY)
    world.registry.set_status("bh_up", "shadow", actor="service:system", reason="quit rule")
    notices = _status_notices(world, "bh_up")
    by_user = {n["user_id"]: n for n in notices}
    # Alice (paper), Bob (auto) and Carol (notify), one notice each
    assert len(notices) == 3
    assert set(by_user) == {world.alice.user_id, world.bob.user_id, world.carol.user_id}
    for notice in notices:
        # the plain name people read, never the registry key (UX-27), after
        # the PAPER or LIVE stamp a notice about one book carries (NOTIF-FEED-7)
        title = notice["title"].split(" \u00b7 ", 1)[-1]
        assert title.startswith("Bh up is now")
        assert "bh_up" not in notice["title"]
        assert "quit rule" in notice["body"]
        assert "on trial" in notice["body"].lower()
    # SUB-14: Bob's auto follow paused, and his one notice says so
    assert "paused" in by_user[world.bob.user_id]["body"]
    assert "paused" not in by_user[world.carol.user_id]["body"]
    # no second "auto trading paused" notice on top of it
    bob_rows = world.state.sql(
        "SELECT category FROM notification_outbox WHERE user_id = ?", [world.bob.user_id]
    )
    assert [r["category"] for r in bob_rows] == ["risk"]


def test_sub14_a_retirement_pauses_approve_follows_with_a_reason_naming_it(world):
    _approve(world)
    world.registry.set_status("bh_up", "retired", actor="t", reason="gone for good")
    sub = world.subs.get(world.bob, world.bob_auto)
    assert sub.paused_reason == "strategy_not_active: retired"
    [bob] = [n for n in _status_notices(world, "bh_up") if n["user_id"] == world.bob.user_id]
    assert "stopped" in bob["body"].lower() and "gone for good" in bob["body"]
    assert "paused" in bob["body"]


def test_xa3_a_change_with_no_followers_sends_nothing(world):
    world.state.execute("DELETE FROM subscriptions WHERE strategy_id = 'bh_flat'")
    world.registry.set_status("bh_flat", "shadow", actor="t", reason="quiet")
    assert _status_notices(world, "bh_flat") == []
