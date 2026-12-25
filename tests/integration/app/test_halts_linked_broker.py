"""Stop trading reaches the orders of a portfolio linked through a broker
connection (REQ-EXEC-HALT-2, REQ-PORT-HALT-6), found the way the app finds
its broker: no test here hands the service a broker of its own.

The account is a ``fake_trading`` connection: sealed credentials, the
provider registry and ``ConnectionService.open_trader``, as for IBKR and
eToro."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import ClassVar

import pytest

from stonks.accounts import Scope
from stonks.app.errors import ConflictError
from stonks.app.halts import (
    HaltCancelView,
    HaltService,
    KillSwitchRequest,
    ResumeRequest,
    StrategyStopRequest,
)
from stonks.connections.base import ProviderUnavailable
from stonks.connections.providers import fake
from stonks.connections.ratelimit import reset_limiters
from stonks.connections.service import ConnectionService
from stonks.connections.settings import ENABLED_ENV, ConnectionsConfig
from stonks.core.types import Order
from stonks.execution.brokers.base import BrokerOrderState, BrokerUnavailableError
from stonks.security import generate_key
from stonks.store.state import SqliteState
from tests.integration.app.test_halts import _audit, _order_status, make_people

TOKEN = "linked-token"
ACCOUNT = "fake-acc-1"


class Linked:
    """A trader's portfolio at a fake broker, and what waits there."""

    def __init__(self, settings, scope: Scope, provider: str = "fake_trading") -> None:
        self.settings = settings
        self.scope = scope
        with SqliteState(settings.state.path) as state:
            service = ConnectionService(state, ConnectionsConfig.load())
            record = service.connect_with_keys(scope, provider, {"token": TOKEN})
            [account] = service.accounts(scope, record.id)
        assert account.portfolio_id is not None
        self.pid: str = account.portfolio_id
        self.book = fake.book_for(TOKEN)
        self.book.calls.clear()

    def working(self, client_id: str, side: str = "buy", **columns) -> str:
        """An order the ledger and the broker both have working."""
        order = Order(client_id=client_id, ticker="UP.US", side=side, quantity=5.0,
                      order_type="limit", limit_price=1.0)  # fmt: skip
        self.book.resting[client_id] = (ACCOUNT, order)
        self.book.orders[client_id] = BrokerOrderState(
            client_id=client_id, broker_order_id=f"b-{client_id}", ticker="UP.US", side=side,
            status="pending", quantity=5.0, filled_quantity=0.0, avg_fill_price=None,
            state="accepted",
        )  # fmt: skip
        row = {
            "client_id": client_id, "ticker": "UP.US", "side": side, "quantity": 5.0,
            "order_type": "limit", "status": "pending", "created_at": "x", "updated_at": "x",
            "portfolio_id": self.pid, **columns,
        }  # fmt: skip
        with SqliteState(self.settings.state.path) as state:
            state.execute(
                f"INSERT INTO orders ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",
                list(row.values()),
            )
        return client_id


@pytest.fixture(autouse=True)
def _broker_world(monkeypatch):
    monkeypatch.setenv(ENABLED_ENV, "fake,fake_trading")
    monkeypatch.setenv("STONKS_SECRET_KEYS", f"k1:{generate_key()}")
    fake.FAKE_BOOKS.clear()
    reset_limiters()
    yield
    fake.FAKE_BOOKS.clear()
    reset_limiters()


@pytest.fixture
def people(settings, services):
    return make_people(settings)


@pytest.fixture
def linked(settings, people) -> Linked:
    return Linked(settings, people["trader"])


@pytest.fixture
def halts(services) -> HaltService:
    return HaltService(services.context)


def _cancels(row) -> dict:
    """What an audit row says of the cancels, without how long they took."""
    details = json.loads(row["details_json"])
    details.pop("first_cancel_seconds", None)
    return details


def _outcomes(view) -> dict[str, tuple[str, str | None]]:
    return {c.client_id: (c.status, c.next_step) for c in view.cancels}


def _kill(scope: str, linked: Linked, **more) -> KillSwitchRequest:
    portfolio_id = linked.pid if scope == "portfolio" else None
    return KillSwitchRequest(scope=scope, portfolio_id=portfolio_id, reason="stop", **more)


@pytest.mark.parametrize("scope", ["portfolio", "user", "global"])
def test_stop_trading_cancels_the_working_order_at_the_linked_broker(
    halts, people, linked, settings, scope
):
    linked.working("w1")
    who = people["owner"] if scope == "global" else people["trader"]
    view = halts.engage_kill(who, _kill(scope, linked))
    assert "w1" not in linked.book.resting
    assert _order_status(settings, "w1") == "cancelled"
    assert view.cancels_pending == []
    [row] = _audit(settings, "kill_switch.cancel_orders")
    assert row["portfolio_id"] == linked.pid
    assert _cancels(row) == {"cancelled": ["w1"], "failed": []}


def test_the_real_money_stage_never_holds_a_cancel(halts, people, linked, settings):
    """Below ``live_small`` a real-money account opens nothing. A cancel is
    not an order, so it always goes out."""
    linked.book.real_money = True
    linked.working("w1")
    halts.engage_kill(people["trader"], _kill("portfolio", linked))
    assert _order_status(settings, "w1") == "cancelled"


def test_a_buys_only_stop_keeps_the_protective_stop_and_the_exits(halts, people, linked, settings):
    linked.working("open", position_effect="open")
    linked.working("exit", side="sell", position_effect="close")
    linked.working("open:stop", side="sell", position_effect="close", order_type="stop",
                   protective=1)  # fmt: skip
    linked.working("cover", side="buy", position_effect="close")
    linked.working("short", side="sell", position_effect="open")
    halts.engage_kill(people["trader"], _kill("portfolio", linked, buys_only=True))
    assert sorted(linked.book.resting) == ["cover", "exit", "open:stop"]
    [row] = _audit(settings, "kill_switch.cancel_orders")
    assert sorted(json.loads(row["details_json"])["cancelled"]) == ["open", "short"]


def test_a_linked_broker_that_is_down_shows_its_orders_and_is_tried_again(
    halts, people, linked, settings
):
    linked.working("w1")
    linked.book.fail = ProviderUnavailable("the fake broker is down")
    view = halts.engage_kill(people["trader"], _kill("portfolio", linked))
    assert view.active and view.cancels_pending == ["w1"]
    assert _retry(settings) == (0, 1)

    linked.book.fail = None
    assert _retry(settings) == (1, 0)
    assert "w1" not in linked.book.resting
    assert _order_status(settings, "w1") == "cancelled"
    assert halts.get(people["trader"], view.id).cancels_pending == []


def _retry(settings) -> tuple[int, int]:
    """The ``halt_cancels`` job: ``(cancelled, still waiting)``."""
    from stonks.production.halt_cancels import retry_pending_cancels
    from stonks.production.settings_builder import submit_broker_opener

    with SqliteState(settings.state.path) as state:
        run = retry_pending_cancels(state, submit_broker_opener(settings, state))
    return run.cancelled, run.pending


def test_an_order_the_broker_does_not_list_yet_is_shown_and_cancelled_later(
    halts, people, linked, settings
):
    """Its submit timed out: the ledger has it, the broker lists it later."""
    linked.working("w1")
    resting, listed = linked.book.resting.pop("w1"), linked.book.orders.pop("w1")
    view = halts.engage_kill(people["trader"], _kill("portfolio", linked))
    assert view.cancels_pending == ["w1"]
    assert _retry(settings) == (0, 1)

    linked.book.resting["w1"], linked.book.orders["w1"] = resting, listed
    assert _retry(settings) == (1, 0)
    assert _order_status(settings, "w1") == "cancelled"
    assert halts.get(people["trader"], view.id).cancels_pending == []


def test_a_connection_that_lost_its_keys_shows_its_orders(halts, people, linked, settings):
    linked.working("w1")
    with SqliteState(settings.state.path) as state:
        state.execute("DELETE FROM broker_credentials")
    view = halts.engage_kill(people["trader"], _kill("portfolio", linked))
    assert view.cancels_pending == ["w1"]


@pytest.mark.parametrize("why", ["it cannot cancel", "it broke"])
def test_an_order_left_working_is_never_silent(
    services, people, linked, settings, why, monkeypatch
):
    linked.working("w1")
    if why == "it broke":

        def broken(*_a, **_k):
            raise RuntimeError("no such column")

        monkeypatch.setattr("stonks.execution.cancel.cancel_working_orders", broken)
    halts = HaltService(services.context, brokers=lambda _pid: object())
    view = halts.engage_kill(people["trader"], _kill("portfolio", linked))
    by_hand = why == "it cannot cancel"
    assert _outcomes(view) == {"w1": ("failed", "by_hand" if by_hand else "again")}
    assert "1 order at a broker is NOT cancelled." in view.not_cancelled()
    [row] = _audit(settings, "kill_switch.cancel_orders")
    assert _cancels(row) == {
        "cancelled": [], "failed": ["w1"], **({"unsupported": True} if by_hand else {})
    }  # fmt: skip


def test_what_the_first_sweep_cancelled_stays_on_record_when_the_second_breaks(
    halts, people, linked, settings, monkeypatch
):
    linked.working("w1")

    def broken(*_a, **_k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr("stonks.execution.cancel.sweep_after_sends", broken)
    halts.engage_kill(people["trader"], _kill("portfolio", linked))
    assert _order_status(settings, "w1") == "cancelled"
    [row] = _audit(settings, "kill_switch.cancel_orders")
    assert _cancels(row) == {"cancelled": ["w1"], "failed": []}


def test_a_portfolio_with_nothing_working_needs_no_broker(halts, people, linked):
    linked.book.fail = ProviderUnavailable("the fake broker is down")
    view = halts.engage_kill(people["trader"], _kill("portfolio", linked))
    assert view.active and view.cancels_pending == []
    assert linked.book.calls == []


# ---- whose orders they are (REQ-API-AUTH-18) ----------------------------------------


def test_only_the_owner_sees_which_orders_are_left(halts, people, linked, settings):
    linked.working("w1")
    linked.book.fail = ProviderUnavailable("the fake broker is down")
    pressed = halts.engage_kill(people["owner"], _kill("global", linked))
    assert (pressed.cancels_pending, pressed.cancels_failed_elsewhere) == ([], 1)

    def seen(who) -> tuple[list[str], int]:
        [view] = halts.list(who)
        assert halts.get(who, view.id) == view
        assert [c.client_id for c in view.cancels] == view.cancels_pending
        return view.cancels_pending, view.cancels_failed_elsewhere

    assert seen(people["trader"]) == (["w1"], 0)
    assert seen(people["owner"]) == ([], 1)
    assert seen(people["viewer"]) == ([], 0)
    assert seen(Scope.service("cli")) == (["w1"], 0)


# ---- the resume checks ---------------------------------------------------------------


def test_the_resume_checks_ask_the_linked_broker(halts, people, linked):
    view = halts.engage_kill(people["trader"], _kill("portfolio", linked))
    checks = halts.resume_checks(people["trader"], view.id)
    assert {(c.name, c.portfolio_id) for c in checks.checks} >= {("gateway_up", linked.pid)}
    assert checks.passed

    linked.book.fail = ProviderUnavailable("the fake broker is down")
    assert not halts.resume_checks(people["trader"], view.id).passed
    with pytest.raises(ConflictError, match="gateway up"):
        halts.resume_kill(people["trader"], view.id, ResumeRequest(reason="back"))
    linked.book.fail = None
    assert not halts.resume_kill(people["trader"], view.id, ResumeRequest(reason="back")).active


def test_an_admin_sees_how_many_failed_and_nothing_of_the_accounts(halts, people, linked, settings):
    view = halts.engage_kill(people["owner"], _kill("global", linked))
    [line] = halts.resume_checks(people["owner"], view.id).checks
    assert (line.name, line.passed, line.portfolio_id) == ("other_portfolios", True, None)
    assert line.detail == "0 of 1 at a broker failed a check"

    linked.book.fail = ProviderUnavailable("the fake broker is down")
    [line] = halts.resume_checks(people["owner"], view.id).checks
    assert (line.passed, line.detail) == (False, "1 of 1 at a broker failed a check")
    # everyone else reads the checks of their own portfolios only
    assert halts.resume_checks(people["viewer"], view.id).checks == []
    mine = halts.resume_checks(people["trader"], view.id).checks
    assert {c.portfolio_id for c in mine} == {linked.pid}
    halts.resume_kill(people["owner"], view.id, ResumeRequest(reason="ok", override_checks=True))
    [row] = _audit(settings, "kill_switch.resume")
    assert linked.pid not in row["details_json"]


def test_an_account_stonks_only_reads_has_nothing_to_check(halts, people, settings):
    """``fake`` reads balances and places no orders, like SnapTrade."""
    reads = Linked(settings, people["trader"], provider="fake")
    view = halts.engage_kill(people["trader"], _kill("portfolio", reads))
    assert halts.resume_checks(people["trader"], view.id).checks == []
    # an order still working there would be a surprise, so it is said
    reads.working("w1")
    view = halts.engage_kill(people["trader"], _kill("portfolio", reads))
    assert view.cancels_pending == ["w1"]
    assert not halts.resume_checks(people["trader"], view.id).passed


# ---- one strategy, the runbook's reconcile and the drill ------------------------------


def _sliced_parent(settings, linked: Linked) -> str:
    """A TWAP buy of ``bah_active`` whose first slice waits at the broker."""
    from stonks.production.algo_slices import child_client_id, start_parent

    order = Order(client_id="p1", ticker="UP.US", side="buy", quantity=10.0, strategy_id="bah_active",
                  position_effect="open",
                  algo={"name": "twap", "params": {"slices": 2},
                        "window": {"start": "2026-03-17T13:30:00+00:00",
                                   "end": "2026-03-17T14:30:00+00:00"}})  # fmt: skip
    with SqliteState(settings.state.path) as state:
        start_parent(state, order, portfolio_id=linked.pid, ticket_id=None,
                     now=datetime(2026, 3, 17, 13, 0, tzinfo=UTC))  # fmt: skip
        state.execute("UPDATE algo_slices SET status = 'sent' WHERE seq = 1")
    return linked.working(child_client_id("p1", 1), strategy_id="bah_active")


def test_stopping_a_strategy_cancels_its_slice_at_the_linked_broker(
    halts, people, linked, settings
):
    child = _sliced_parent(settings, linked)
    request = StrategyStopRequest(strategy_id="bah_active", portfolio_id=linked.pid, reason="done")
    halts.stop_strategy(people["trader"], request)
    assert child not in linked.book.resting
    # nothing sliced is left, so the next stop opens no broker
    linked.book.calls.clear()
    halts.stop_strategy(people["trader"], request)
    assert linked.book.calls == []


def test_stopping_a_strategy_asks_a_dead_gateway_once(services, people, linked, settings):
    """Its slices are skipped all the same. What already waits at the broker
    is left to the job that works the slices."""

    class DeadGateway:
        asked: ClassVar[list[str]] = []

        def ensure_ready(self) -> None:
            self.asked.append("connect")
            raise BrokerUnavailableError("gateway down")

        def cancel_order(self, client_id: str) -> bool:
            self.asked.append(client_id)
            raise BrokerUnavailableError("gateway down")

    child = _sliced_parent(settings, linked)
    halts = HaltService(services.context, brokers=lambda _pid: DeadGateway())
    request = StrategyStopRequest(strategy_id="bah_active", portfolio_id=linked.pid, reason="done")
    halts.stop_strategy(people["trader"], request)
    assert DeadGateway.asked == ["connect"]
    assert child in linked.book.resting
    with SqliteState(settings.state.path) as state:
        slices = state.sql("SELECT status FROM algo_slices ORDER BY seq")
    assert [s["status"] for s in slices] == ["sent", "skipped"]


def test_the_manual_reconcile_reads_the_linked_broker(linked, settings):
    from stonks.app.drills import reconcile_portfolio

    linked.working("w1")
    linked.book.orders["w1"] = replace(linked.book.orders["w1"], status="cancelled",
                                       state="cancelled")  # fmt: skip
    assert reconcile_portfolio(settings, portfolio_id=linked.pid) is not None
    assert _order_status(settings, "w1") == "cancelled"
    assert reconcile_portfolio(settings, portfolio_id="pf_default") is None


def test_the_drill_finds_its_broker_the_way_the_kill_switch_does(settings, services, monkeypatch):
    """The drill passes through the one rule, so a rule that skips a
    portfolio at a broker fails the drill instead of passing unseen."""
    from stonks.app.drills import run_kill_switch_drill_scratch

    assert run_kill_switch_drill_scratch(settings, record=False).passed
    monkeypatch.setattr(
        "stonks.production.portfolio_broker.trades_at_broker", lambda *_a, **_k: False
    )
    report = run_kill_switch_drill_scratch(settings, record=False, cancel_timeout=0.01)
    assert not report.passed


def test_an_order_the_daily_run_left_at_a_linked_ibkr_account_is_cancelled(
    halts, people, settings, monkeypatch
):
    """The adapter finds the order and its contract in the state store, so
    the store stays open while the kill switch uses the broker."""
    from stonks.execution.brokers.ibkr import factory
    from stonks.execution.brokers.ibkr.shared_sessions import reset_sessions
    from tests.fakes.ib_gateway import FakeIbGateway

    account = "DU1234567"
    gateway = FakeIbGateway([account])
    gateway.set_values(NetLiquidation="100000", TotalCashValue="100000", BuyingPower="100000")
    config = ConnectionsConfig(
        enabled_providers=("ibkr",),
        ibkr={"gateways": {"paper": {"host": "gw", "port": 4004, "mode": "paper",
                                     "account_id": account}}},
    )  # fmt: skip
    monkeypatch.setattr(ConnectionsConfig, "load", classmethod(lambda _cls: config))
    monkeypatch.setattr(factory, "default_client_factory", lambda ep: gateway.session(ep.client_id))
    reset_sessions()
    try:
        with SqliteState(settings.state.path) as state:
            service = ConnectionService(state, config)
            record = service.connect_with_keys(people["trader"], "ibkr", {"gateway": "paper"})
            [linked] = service.accounts(people["trader"], record.id)
            order = Order(client_id="t1-s1-AAPL.US-buy", ticker="AAPL.US", side="buy",
                          quantity=10, decision_price=200.0)  # fmt: skip
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
                " portfolio_id, created_at, updated_at) VALUES (?, 'AAPL.US', 'buy', 10, 'market',"
                " 'pending', 'pending', ?, 'x', 'x')",
                [order.client_id, linked.portfolio_id],
            )
            service.open_trader(people["trader"], linked.portfolio_id).place_order(order)
        view = halts.engage_kill(people["trader"], KillSwitchRequest(scope="user", reason="stop"))
    finally:
        reset_sessions()
    assert view.cancels_pending == []
    assert _order_status(settings, order.client_id) == "cancelled"


# ---- the plain-text replies ------------------------------------------------------------

AGAIN = "Stonks tries again every few minutes. To be sure now, cancel"


@pytest.mark.parametrize(
    ("mine", "elsewhere", "text"),
    [
        ([], 0, ""),
        (["sent"], 0, ""),
        (["by_hand"], 0, "1 order at a broker is NOT cancelled. Cancel it at the broker."),
        (["again", "sent"], 0, f"1 order at a broker is NOT cancelled. {AGAIN} it at the broker."),
        (["by_hand"], 2, f"3 orders at a broker are NOT cancelled. {AGAIN} them at the broker."),
    ],
)
def test_what_is_left_reads_as_one_sentence(halts, people, linked, mine, elsewhere, text):
    view = halts.engage_kill(people["trader"], _kill("portfolio", linked))
    cancels = [
        HaltCancelView(client_id="a", portfolio_id=linked.pid, ticker=None, side=None, quantity=None,
                       status="sent" if what == "sent" else "failed",
                       next_step=None if what == "sent" else what,
                       at="2026-03-17T13:00:00+00:00")
        for what in mine
    ]  # fmt: skip
    left = view.model_copy(update={"cancels": cancels, "cancels_failed_elsewhere": elsewhere})
    assert left.not_cancelled() == text
