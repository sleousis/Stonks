"""Manual orders (roadmap 20.1): checks, execution, idempotency, cancel and
change, on a tmp lake and state."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime

import pandas as pd
import pytest

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.config import LakeConfig, RiskPolicy, Settings, StateConfig
from stonks.core.corporate_actions import Split
from stonks.core.types import Order, Portfolio
from stonks.execution.brokers.base import BrokerOrderState
from stonks.execution.refusals import SENTENCES
from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.schemas import TickerProfile
from stonks.production.asked_price import asked_price
from stonks.production.corporate_actions import adjust_orders_for_splits
from stonks.production.halts import trip_halt
from stonks.production.manual import (
    ManualBook,
    ManualOrder,
    ManualOrderNotFound,
    ManualOrderRefused,
    cancel_order,
    change_manual_order,
    manual_client_id,
    place_manual_order,
)
from stonks.production.settings_builder import build_tick_settings
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

NOW = datetime(2026, 4, 2, 15, 0, tzinfo=UTC)


@pytest.fixture
def lake(tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb")
    lk.migrate()
    days = pd.bdate_range("2026-03-02", "2026-04-01")
    rows = [
        {
            "ticker": t,
            "date": d.date(),
            "open": c,
            "high": c,
            "low": c,
            "close": c,
            "adj_close": c,
            "volume": 1_000_000,
        }
        for t, c in (("UP.US", 100.0), ("FLAT.US", 50.0))
        for d in days
    ]
    lk.upsert_prices(pd.DataFrame(rows))
    lk.upsert_instrument_profile(
        _rows_to_df(
            [
                TickerProfile(id="UP.US", name="Up", asset_class="equity"),
                TickerProfile(id="FLAT.US", name="Flat", asset_class="equity"),
            ]
        )
    )
    yield lk
    lk.close()


@pytest.fixture
def state(tmp_path):
    st = SqliteState(tmp_path / "state.sqlite")
    st.migrate()
    yield st
    st.close()


@pytest.fixture
def owner(state) -> str:
    return (
        UserRepository(state)
        .create(display_name="alice", role=Role.TRADER, actor="service:test", email="a@x.io")
        .id
    )


@pytest.fixture
def portfolio_id(state, owner) -> str:
    return (
        PortfolioRepository(state)
        .create(Scope(user_id=owner, role=Role.TRADER), name="Book", initial_cash=10_000.0)
        .id
    )


@pytest.fixture
def tick(tmp_path):
    settings = Settings(
        lake=LakeConfig(path=tmp_path / "lake.duckdb"),
        state=StateConfig(path=tmp_path / "state.sqlite"),
    )
    return build_tick_settings(settings, [])


def _book(portfolio_id: str, owner: str, **kw) -> ManualBook:
    return ManualBook(
        portfolio_id=portfolio_id,
        owner_id=owner,
        risk=kw.pop("risk", RiskPolicy()),
        initial_cash=10_000.0,
        **kw,
    )


def _order(portfolio_id: str, owner: str, **kw) -> ManualOrder:
    base = {
        "portfolio_id": portfolio_id,
        "ticker": "UP.US",
        "side": "buy",
        "quantity": 10.0,
        "reason": "my own idea",
        "actor": f"user:{owner}",
    }
    return ManualOrder(**(base | kw))


def test_market_buy_fills_at_latest_close_and_is_recorded_as_manual(
    state, lake, tick, portfolio_id, owner
):
    out = place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner, client_key="k1"),
        _book(portfolio_id, owner),
        tick,
        now=NOW,
    )
    assert out.status == "filled"
    assert out.client_id == manual_client_id(portfolio_id, "k1")
    assert out.fill_price == pytest.approx(100.0)
    row = state.sql("SELECT * FROM orders WHERE client_id = ?", [out.client_id])[0]
    assert row["origin"] == "manual"
    assert row["strategy_id"] is None
    assert row["manual_reason"] == "my own idea"
    assert row["placed_by"] == f"user:{owner}"
    assert row["portfolio_id"] == portfolio_id
    assert json.loads(row["decision_context_json"])["trigger"] == "manual"
    fills = state.sql("SELECT * FROM fills WHERE order_client_id = ?", [out.client_id])
    assert len(fills) == 1 and fills[0]["portfolio_id"] == portfolio_id
    snap = state.sql(
        "SELECT * FROM portfolio_snapshots WHERE portfolio_id = ? ORDER BY id DESC",
        [portfolio_id],
    )[0]
    assert json.loads(snap["positions_json"]) == {"UP.US": 10.0}
    assert snap["cash"] == pytest.approx(10_000.0 - 1_000.0)
    audit = state.sql("SELECT action FROM audit_log WHERE target_id = ?", [out.client_id])
    assert [a["action"] for a in audit] == ["order.place"]


def test_same_client_key_is_idempotent(state, lake, tick, portfolio_id, owner):
    book = _book(portfolio_id, owner)
    first = place_manual_order(
        state, lake, _order(portfolio_id, owner, client_key="k"), book, tick, now=NOW
    )
    again = place_manual_order(
        state, lake, _order(portfolio_id, owner, client_key="k"), book, tick, now=NOW
    )
    assert again.duplicate and again.client_id == first.client_id and again.status == "filled"
    assert state.sql("SELECT COUNT(*) AS n FROM fills")[0]["n"] == 1


def test_same_key_for_another_order_is_refused(state, lake, tick, portfolio_id, owner):
    book = _book(portfolio_id, owner)
    place_manual_order(
        state, lake, _order(portfolio_id, owner, client_key="k"), book, tick, now=NOW
    )
    with pytest.raises(ManualOrderRefused, match="already used"):
        place_manual_order(
            state,
            lake,
            _order(portfolio_id, owner, client_key="k", ticker="FLAT.US"),
            book,
            tick,
            now=NOW,
        )


def test_preview_writes_nothing(state, lake, tick, portfolio_id, owner):
    out = place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner),
        _book(portfolio_id, owner),
        tick,
        preview=True,
        now=NOW,
    )
    assert out.status == "preview" and out.quantity == 10.0 and out.reference_price == 100.0
    assert state.sql("SELECT COUNT(*) AS n FROM orders")[0]["n"] == 0


def test_kill_switch_refuses_every_order(state, lake, tick, portfolio_id, owner):
    trip_halt(
        state, "kill", reason="stop", actor="user:x", portfolio_id=portfolio_id, on=NOW.date()
    )
    with pytest.raises(ManualOrderRefused, match="halted"):
        place_manual_order(
            state, lake, _order(portfolio_id, owner), _book(portfolio_id, owner), tick, now=NOW
        )


def test_user_kill_switch_refuses_too(state, lake, tick, portfolio_id, owner):
    trip_halt(
        state, "kill", reason="stop", actor="user:x", scope="user", user_id=owner, on=NOW.date()
    )
    with pytest.raises(ManualOrderRefused, match="halted"):
        place_manual_order(
            state, lake, _order(portfolio_id, owner), _book(portfolio_id, owner), tick, now=NOW
        )


def test_buys_only_halt_lets_a_sell_of_a_holding_through(state, lake, tick, portfolio_id, owner):
    book = _book(portfolio_id, owner)
    place_manual_order(state, lake, _order(portfolio_id, owner), book, tick, now=NOW)
    trip_halt(
        state,
        "kill",
        reason="buys off",
        actor="user:x",
        portfolio_id=portfolio_id,
        halt="buys",
        on=NOW.date(),
    )
    with pytest.raises(ManualOrderRefused, match="halted"):
        place_manual_order(state, lake, _order(portfolio_id, owner), book, tick, now=NOW)
    sold = place_manual_order(
        state, lake, _order(portfolio_id, owner, side="sell", quantity=4.0), book, tick, now=NOW
    )
    assert sold.status == "filled" and sold.halt is not None


def test_risk_clip_refuses_unless_a_smaller_order_is_allowed(
    state, lake, tick, portfolio_id, owner
):
    book = _book(portfolio_id, owner, risk=RiskPolicy(max_weight_per_ticker=0.05))
    with pytest.raises(ManualOrderRefused, match="allow 5 of the 10") as info:
        place_manual_order(state, lake, _order(portfolio_id, owner), book, tick, now=NOW)
    assert info.value.adjustments and info.value.adjustments[0]["rule"]
    out = place_manual_order(
        state, lake, _order(portfolio_id, owner, allow_reduce=True), book, tick, now=NOW
    )
    assert out.status == "filled" and out.quantity == pytest.approx(5.0)
    assert out.requested_quantity == 10.0


def test_risk_drop_refuses(state, lake, tick, portfolio_id, owner):
    book = _book(portfolio_id, owner, risk=RiskPolicy(max_open_positions=0))
    with pytest.raises(ManualOrderRefused, match="risk rules refuse"):
        place_manual_order(state, lake, _order(portfolio_id, owner), book, tick, now=NOW)


def test_sell_beyond_holding_is_clipped_by_risk(state, lake, tick, portfolio_id, owner):
    with pytest.raises(ManualOrderRefused):
        place_manual_order(
            state,
            lake,
            _order(portfolio_id, owner, side="sell"),
            _book(portfolio_id, owner),
            tick,
            now=NOW,
        )


def test_unpriced_ticker_is_refused(state, lake, tick, portfolio_id, owner):
    with pytest.raises(ManualOrderRefused, match=r"no price for NOPE\.US"):
        place_manual_order(
            state,
            lake,
            _order(portfolio_id, owner, ticker="NOPE.US"),
            _book(portfolio_id, owner),
            tick,
            now=NOW,
        )


def test_limit_not_marketable_is_recorded_rejected(state, lake, tick, portfolio_id, owner):
    out = place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner, order_type="limit", limit_price=90.0),
        _book(portfolio_id, owner),
        tick,
        now=NOW,
    )
    assert out.status == "rejected"
    assert out.reason == (
        "your limit of 90 is below the last close of 100, and a paper order fills at the last"
        " close or not at all"
    )
    assert state.sql("SELECT COUNT(*) AS n FROM fills")[0]["n"] == 0
    ok = place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner, order_type="limit", limit_price=101.0),
        _book(portfolio_id, owner),
        tick,
        now=NOW,
    )
    assert ok.status == "filled" and ok.fill_price == pytest.approx(100.0)


def test_running_tick_refuses(state, lake, tick, portfolio_id, owner):
    state.execute(
        "INSERT INTO tick_runs (id, started_at, status) VALUES ('t1', ?, 'running')",
        [NOW.isoformat()],
    )
    with pytest.raises(ManualOrderRefused, match="tick is running"):
        place_manual_order(
            state, lake, _order(portfolio_id, owner), _book(portfolio_id, owner), tick, now=NOW
        )


def test_limit_without_price_is_refused(state, lake, tick, portfolio_id, owner):
    with pytest.raises((ManualOrderRefused, ValueError)):
        place_manual_order(
            state,
            lake,
            _order(portfolio_id, owner, order_type="limit"),
            _book(portfolio_id, owner),
            tick,
            now=NOW,
        )


# ---- a book at a broker ---------------------------------------------------------------


class WorkingBroker:
    """Accepts orders and keeps them working until cancelled or filled."""

    def __init__(self, cash: float = 50_000.0, reject: bool = False) -> None:
        self.portfolio = Portfolio(cash=cash)
        self.orders: dict[str, BrokerOrderState] = {}
        self.reject = reject

    def fetch_portfolio(self) -> Portfolio:
        return self.portfolio

    def place_order(self, order: Order):
        from stonks.execution.brokers.base import OrderRejectedError

        if self.reject:
            raise OrderRejectedError("account blocked")
        self.orders[order.client_id] = BrokerOrderState(
            client_id=order.client_id,
            broker_order_id=f"b-{len(self.orders)}",
            ticker=order.ticker,
            side=order.side,
            status="pending",
            quantity=order.quantity,
            filled_quantity=0.0,
            avg_fill_price=None,
        )
        return

    def reconcile(self):
        return []

    def get_order_state(self, client_id: str):
        return self.orders.get(client_id)

    def cancel_order(self, client_id: str) -> bool:
        st = self.orders.get(client_id)
        if st is None or st.status != "pending":
            return False
        from dataclasses import replace

        self.orders[client_id] = replace(st, status="cancelled")
        return True


def test_broker_book_places_pending_then_cancel(state, lake, tick, portfolio_id, owner):
    broker = WorkingBroker()
    book = _book(portfolio_id, owner, broker=broker)
    out = place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner, order_type="limit", limit_price=95.0),
        book,
        tick,
        now=NOW,
    )
    assert out.status == "pending"
    row = state.sql("SELECT * FROM orders WHERE client_id = ?", [out.client_id])[0]
    assert row["broker_order_id"] == "b-0" and row["origin"] == "manual"
    done = cancel_order(
        state, portfolio_id, out.client_id, broker=broker, actor=f"user:{owner}", reason="changed"
    )
    assert done.cancelled and done.status == "cancelled"
    with pytest.raises(ManualOrderRefused, match="only a working order"):
        cancel_order(
            state, portfolio_id, out.client_id, broker=broker, actor="user:x", reason="again"
        )


def test_broker_rejection_is_recorded(state, lake, tick, portfolio_id, owner):
    book = _book(portfolio_id, owner, broker=WorkingBroker(reject=True))
    out = place_manual_order(state, lake, _order(portfolio_id, owner), book, tick, now=NOW)
    assert out.status == "rejected" and out.reason == SENTENCES["account_blocked"]


def test_change_cancels_and_replaces(state, lake, tick, portfolio_id, owner):
    broker = WorkingBroker()
    book = _book(portfolio_id, owner, broker=broker)
    first = place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner, order_type="limit", limit_price=95.0, client_key="c"),
        book,
        tick,
        now=NOW,
    )
    changed = change_manual_order(
        state,
        lake,
        first.client_id,
        book,
        tick,
        actor=f"user:{owner}",
        reason="lower",
        quantity=6.0,
        limit_price=94.0,
        now=NOW,
    )
    assert changed.client_id == f"{first.client_id}.r1" and changed.status == "pending"
    new = state.sql("SELECT * FROM orders WHERE client_id = ?", [changed.client_id])[0]
    assert new["replaces_client_id"] == first.client_id
    assert new["quantity"] == 6.0 and new["limit_price"] == 94.0
    old = state.sql("SELECT status FROM orders WHERE client_id = ?", [first.client_id])[0]
    assert old["status"] == "cancelled"
    again = change_manual_order(
        state,
        lake,
        changed.client_id,
        book,
        tick,
        actor="user:x",
        reason="r",
        quantity=5.0,
        now=NOW,
    )
    assert again.client_id == f"{first.client_id}.r2"


def test_change_refuses_strategy_orders_and_unknown_ids(state, lake, tick, portfolio_id, owner):
    book = _book(portfolio_id, owner, broker=WorkingBroker())
    with pytest.raises(ManualOrderNotFound):
        change_manual_order(
            state, lake, "nope", book, tick, actor="user:x", reason="r", quantity=1.0
        )
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at,"
        " updated_at, portfolio_id) VALUES ('s1', 'UP.US', 'buy', 1, 'market', 'pending', ?, ?, ?)",
        [NOW.isoformat(), NOW.isoformat(), portfolio_id],
    )
    with pytest.raises(ManualOrderRefused, match="only a manual order"):
        change_manual_order(state, lake, "s1", book, tick, actor="user:x", reason="r", quantity=2)


def test_simulated_book_has_nothing_to_cancel(state, lake, tick, portfolio_id, owner):
    out = place_manual_order(
        state, lake, _order(portfolio_id, owner), _book(portfolio_id, owner), tick, now=NOW
    )
    with pytest.raises(ManualOrderRefused):
        cancel_order(state, portfolio_id, out.client_id, broker=None, actor="user:x", reason="r")


def test_other_portfolio_order_is_not_found(state, lake, tick, portfolio_id, owner):
    out = place_manual_order(
        state, lake, _order(portfolio_id, owner), _book(portfolio_id, owner), tick, now=NOW
    )
    with pytest.raises(ManualOrderNotFound):
        cancel_order(state, "pf_other", out.client_id, broker=None, actor="user:x", reason="r")


def test_snapshot_date_is_the_order_day(state, lake, tick, portfolio_id, owner):
    place_manual_order(
        state, lake, _order(portfolio_id, owner), _book(portfolio_id, owner), tick, now=NOW
    )
    snap = state.sql("SELECT as_of, tick_id FROM portfolio_snapshots")[0]
    assert snap["as_of"] == date(2026, 4, 2).isoformat() and snap["tick_id"] is None


# ---- review 2026-09-27: live safeguards and the reconcile gate on broker books ----------


def test_live_safeguards_apply_to_a_broker_book(state, lake, tick, portfolio_id, owner):
    from stonks.production.rules.settings import RuleSettings

    risk = RiskPolicy(
        rules=RuleSettings.model_validate({"live_notional_caps": {"max_order_notional": 100.0}})
    )
    book = _book(portfolio_id, owner, broker=WorkingBroker(), risk=risk)
    with pytest.raises(ManualOrderRefused):
        place_manual_order(
            state,
            lake,
            _order(portfolio_id, owner, order_type="limit", limit_price=95.0),
            book,
            tick,
            now=NOW,
        )
    assert state.sql("SELECT client_id FROM orders") == []


def test_unknown_orders_shut_the_gate_for_manual_orders(state, lake, tick, portfolio_id, owner):
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
        " broker_order_id, created_at, updated_at, portfolio_id) VALUES"
        " ('t:1', 'UP.US', 'buy', 1, 'market', 'pending', 'unknown', 'b-x', ?, ?, ?)",
        [NOW.isoformat(), NOW.isoformat(), portfolio_id],
    )

    class Blind(WorkingBroker):
        def get_order_state(self, client_id: str):
            if client_id == "t:1":
                raise TimeoutError("no answer")
            return super().get_order_state(client_id)

    book = _book(portfolio_id, owner, broker=Blind())
    with pytest.raises(ManualOrderRefused, match="unknown"):
        place_manual_order(
            state,
            lake,
            _order(portfolio_id, owner, order_type="limit", limit_price=95.0),
            book,
            tick,
            now=NOW,
        )


def test_a_submit_with_no_answer_marks_the_order_unknown(state, lake, tick, portfolio_id, owner):
    class Silent(WorkingBroker):
        def place_order(self, order: Order):
            raise TimeoutError("gateway went quiet")

    book = _book(portfolio_id, owner, broker=Silent())
    out = place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner, order_type="limit", limit_price=95.0),
        book,
        tick,
        now=NOW,
    )
    row = state.sql("SELECT state FROM orders WHERE client_id = ?", [out.client_id])[0]
    assert row["state"] == "unknown"


def test_change_waits_for_a_confirmed_cancel(state, lake, tick, portfolio_id, owner):
    class SlowCancel(WorkingBroker):
        def cancel_order(self, client_id: str) -> bool:
            return client_id in self.orders  # requested, still working

    broker = SlowCancel()
    book = _book(portfolio_id, owner, broker=broker)
    first = place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner, order_type="limit", limit_price=95.0, client_key="c"),
        book,
        tick,
        now=NOW,
    )
    with pytest.raises(ManualOrderRefused, match="not confirmed"):
        change_manual_order(
            state,
            lake,
            first.client_id,
            book,
            tick,
            actor=f"user:{owner}",
            reason="lower",
            quantity=6.0,
            now=NOW,
        )
    assert list(broker.orders) == [first.client_id]


def _race(monkeypatch, state, lake, tick, portfolio_id, owner, other_key: str) -> None:
    """While the first order is checked, another one lands on the book."""
    import stonks.production.manual as manual

    real = manual.load_prices
    fired = {"done": False}

    def racing(*args, **kw):
        if not fired["done"]:
            fired["done"] = True
            place_manual_order(
                state,
                lake,
                _order(portfolio_id, owner, client_key=other_key),
                _book(portfolio_id, owner),
                tick,
                now=NOW,
            )
        return real(*args, **kw)

    monkeypatch.setattr(manual, "load_prices", racing)


def test_a_concurrent_order_on_a_simulated_book_is_not_lost(
    monkeypatch, state, lake, tick, portfolio_id, owner
):
    _race(monkeypatch, state, lake, tick, portfolio_id, owner, other_key="other")
    with pytest.raises(ManualOrderRefused, match="changed"):
        place_manual_order(
            state,
            lake,
            _order(portfolio_id, owner, client_key="mine"),
            _book(portfolio_id, owner),
            tick,
            now=NOW,
        )
    snap = state.sql(
        "SELECT positions_json FROM portfolio_snapshots WHERE portfolio_id = ?"
        " ORDER BY id DESC LIMIT 1",
        [portfolio_id],
    )[0]
    assert json.loads(snap["positions_json"]) == {"UP.US": 10.0}


def test_a_same_key_race_books_one_fill(monkeypatch, state, lake, tick, portfolio_id, owner):
    _race(monkeypatch, state, lake, tick, portfolio_id, owner, other_key="same")
    out = place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner, client_key="same"),
        _book(portfolio_id, owner),
        tick,
        now=NOW,
    )
    assert out.duplicate
    assert len(state.sql("SELECT id FROM fills WHERE portfolio_id = ?", [portfolio_id])) == 1


def test_a_refused_replacement_keeps_the_original_working(state, lake, tick, portfolio_id, owner):
    """The replacement is checked before anything is cancelled: when the
    risk rules refuse it, the original order still works at the broker, so
    the person can retry with a smaller order."""
    broker = WorkingBroker()
    first = place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner, order_type="limit", limit_price=95.0, client_key="k"),
        _book(portfolio_id, owner, broker=broker),
        tick,
        now=NOW,
    )
    strict = _book(portfolio_id, owner, broker=broker, risk=RiskPolicy(max_weight_per_ticker=0.05))
    with pytest.raises(ManualOrderRefused, match="risk rules"):
        change_manual_order(
            state, lake, first.client_id, strict, tick, actor="user:x", reason="more",
            quantity=400.0, now=NOW,
        )  # fmt: skip
    old = state.sql("SELECT status FROM orders WHERE client_id = ?", [first.client_id])[0]
    assert old["status"] == "pending"
    assert broker.orders[first.client_id].status == "pending"
    assert not state.sql("SELECT 1 FROM orders WHERE client_id = ?", [f"{first.client_id}.r1"])


# ---- REQ-PORT-PRE-14: the fat-finger confirmation -----------------------------------


def _guarded(portfolio_id: str, owner: str) -> ManualBook:
    from stonks.production.fat_finger import FatFingerSettings

    return _book(portfolio_id, owner, fat_finger=FatFingerSettings())


def test_pre14_a_large_opening_order_needs_the_amount_typed(state, lake, tick, portfolio_id, owner):
    """REQ-PORT-PRE-14: above 10% of equity, placing needs the typed amount;
    the preview says so and names the amount."""
    from stonks.production.manual import LargeOrderUnconfirmed

    book = _guarded(portfolio_id, owner)
    big = _order(portfolio_id, owner, quantity=15.0)  # 1,500 of a 10,000 book
    preview = place_manual_order(state, lake, big, book, tick, preview=True, now=NOW)
    assert preview.large_order is not None
    assert preview.large_order.notional == pytest.approx(1_500.0)
    with pytest.raises(LargeOrderUnconfirmed) as refused:
        place_manual_order(state, lake, big, book, tick, now=NOW)
    assert refused.value.large.notional == pytest.approx(1_500.0)
    assert not state.sql("SELECT 1 FROM orders")
    with pytest.raises(LargeOrderUnconfirmed):  # a wrong amount is no confirmation
        place_manual_order(state, lake, replace(big, confirm_amount=150.0), book, tick, now=NOW)
    out = place_manual_order(state, lake, replace(big, confirm_amount=1_500.0), book, tick, now=NOW)
    assert out.status == "filled"


def test_pre14_a_small_order_or_a_sell_needs_no_confirmation(
    state, lake, tick, portfolio_id, owner
):
    book = _guarded(portfolio_id, owner)
    out = place_manual_order(state, lake, _order(portfolio_id, owner), book, tick, now=NOW)
    assert out.status == "filled" and out.large_order is None
    sell = _order(portfolio_id, owner, side="sell", quantity=10.0)
    assert place_manual_order(state, lake, sell, book, tick, now=NOW).status == "filled"


def test_pre14_five_times_the_median_order_is_large(state, lake, tick, portfolio_id, owner):
    from stonks.production.manual import LargeOrderUnconfirmed

    book = _guarded(portfolio_id, owner)
    for i in range(5):  # five orders of 100
        place_manual_order(
            state, lake, _order(portfolio_id, owner, quantity=1.0, client_key=f"s{i}"), book,
            tick, now=NOW,
        )  # fmt: skip
    with pytest.raises(LargeOrderUnconfirmed, match="median"):
        place_manual_order(state, lake, _order(portfolio_id, owner, quantity=6.0), book, tick,
                           now=NOW)  # fmt: skip


def test_pre14_off_without_settings(state, lake, tick, portfolio_id, owner):
    big = _order(portfolio_id, owner, quantity=15.0)
    out = place_manual_order(state, lake, big, _book(portfolio_id, owner), tick, now=NOW)
    assert out.status == "filled"


# ---- a lost price source (REQ-DATA-LOSS-2, REQ-DATA-LOSS-4) ------------------------


def _wrote(lake, source: str, last: str, ticker: str = "UP.US") -> None:
    from stonks.core.interval import Interval

    lake.upsert_bars(
        pd.DataFrame(
            [{"ticker": ticker, "timestamp": pd.Timestamp(last), "open": 100.0, "high": 100.0,
              "low": 100.0, "close": 100.0, "adj_close": 100.0, "volume": 1_000_000}]
        ),
        Interval.DAY_1,
        source=source,
    )  # fmt: skip


def _place(state, lake, tick, portfolio_id, owner, *, live, **order):
    return place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner, **order),
        _book(portfolio_id, owner, live=live),
        tick,
        now=NOW,
    )


def test_real_money_buys_wait_for_the_source_and_sells_go_out(
    state, lake, tick, portfolio_id, owner
):
    _place(state, lake, tick, portfolio_id, owner, live=False)
    _wrote(lake, "eodhd", "2026-03-25")
    with pytest.raises(ManualOrderRefused, match="EODHD gave no prices"):
        _place(state, lake, tick, portfolio_id, owner, live=True)
    sold = _place(state, lake, tick, portfolio_id, owner, live=True, side="sell")
    assert sold.status == "filled"
    # paper is not held back
    assert _place(state, lake, tick, portfolio_id, owner, live=False).status == "filled"


def test_real_money_does_not_open_on_a_fallback_price(state, lake, tick, portfolio_id, owner):
    _wrote(lake, "eodhd", "2026-04-01", "FLAT.US")
    _wrote(lake, "yahoo", "2026-04-01")
    with pytest.raises(ManualOrderRefused, match="not from EODHD"):
        _place(state, lake, tick, portfolio_id, owner, live=True)
    assert _place(state, lake, tick, portfolio_id, owner, live=False).status == "filled"


def test_a_position_without_a_fresh_price_stops_buys_and_can_be_closed(
    state, lake, tick, portfolio_id, owner
):
    _place(state, lake, tick, portfolio_id, owner, live=False)
    lake.con.execute("DELETE FROM bars WHERE ticker = 'UP.US' AND timestamp > '2026-03-10'")
    with pytest.raises(ManualOrderRefused, match=r"UP\.US \(last price 2026-03-10\)"):
        _place(state, lake, tick, portfolio_id, owner, live=False, ticker="FLAT.US")
    sold = _place(state, lake, tick, portfolio_id, owner, live=False, side="sell")
    assert sold.status == "filled"


# ---- REQ-EXEC-SAFE-14 and REQ-PORT-PRE-9 ---------------------------------------------


def _usd_lake(lake, rate_day: str):
    lake.con.execute("UPDATE instruments SET currency = 'USD' WHERE id = 'UP.US'")
    lake.con.execute("INSERT INTO fx_rates VALUES ('EUR', 'USD', ?, 1.25, 'test')", [rate_day])
    return lake


def test_safe14_a_manual_order_is_capped_in_the_portfolios_currency(
    state, lake, tick, portfolio_id, owner
):
    """5,000 EUR at 1.25 is 62.5 shares at 100 USD, and the order goes out
    priced in USD."""
    broker = WorkingBroker()
    out = place_manual_order(
        state,
        _usd_lake(lake, "2026-04-01"),
        _order(portfolio_id, owner, quantity=80.0, allow_reduce=True),
        _book(portfolio_id, owner, broker=broker, currency="EUR"),
        tick,
        now=NOW,
    )
    assert broker.orders[out.client_id].quantity == pytest.approx(62.5, abs=1.0)
    row = state.sql("SELECT limit_price FROM orders WHERE client_id = ?", [out.client_id])[0]
    assert row["limit_price"] == pytest.approx(101.0)


def test_safe14_a_manual_order_on_an_old_rate_is_refused_and_names_the_pair(
    state, lake, tick, portfolio_id, owner
):
    broker = WorkingBroker()
    with pytest.raises(ManualOrderRefused, match="FX rate from USD to EUR is from 2026-03-30"):
        place_manual_order(
            state,
            _usd_lake(lake, "2026-03-30"),
            _order(portfolio_id, owner),
            _book(portfolio_id, owner, broker=broker, currency="EUR"),
            tick,
            now=NOW,
        )
    assert broker.orders == {}


def test_pre9_a_manual_paper_order_runs_the_live_order_caps(state, lake, tick, portfolio_id, owner):
    assert tick.paper_controls
    order = _order(portfolio_id, owner, quantity=80.0, allow_reduce=True)
    out = place_manual_order(state, lake, order, _book(portfolio_id, owner), tick, now=NOW)
    sent = state.sql("SELECT quantity FROM orders WHERE client_id = ?", [out.client_id])[0]
    assert sent["quantity"] == pytest.approx(50.0)  # 5,000 at 100 a share
    assert state.sql("SELECT price FROM fills")[0]["price"] == pytest.approx(100.0, rel=0.01)


def test_a_paper_fill_carries_the_moment_the_order_was_placed(
    state, lake, tick, portfolio_id, owner
):
    """REQ-EXEC-ORD-12: never midnight of the day, hours before the order."""
    out = place_manual_order(
        state, lake, _order(portfolio_id, owner), _book(portfolio_id, owner), tick, now=NOW
    )
    row = state.sql(
        "SELECT o.decided_at, f.filled_at FROM orders o"
        " JOIN fills f ON f.order_client_id = o.client_id WHERE o.client_id = ?",
        [out.client_id],
    )[0]
    assert datetime.fromisoformat(row["filled_at"]) == NOW
    assert row["filled_at"] >= row["decided_at"]


@pytest.mark.parametrize(("limit", "fills"), [(90.0, False), (100.5, True)])
def test_the_preview_of_a_paper_limit_says_whether_it_fills(
    state, lake, tick, portfolio_id, owner, limit, fills
):
    """REQ-EXEC-MAN-21: the review step warns before anything is placed."""
    out = place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner, order_type="limit", limit_price=limit),
        _book(portfolio_id, owner),
        tick,
        preview=True,
        now=NOW,
    )
    assert out.status == "preview" and out.fills_now is fills
    assert (out.reason is None) is fills
    assert not state.sql("SELECT 1 FROM orders")


def test_an_order_keeps_what_the_person_asked_for(state, lake, tick, portfolio_id, owner):
    """REQ-EXEC-ORD-16: the price band's limit is not a limit the person set."""
    band = RiskPolicy(rules={"price_band": {"band_pct": 0.05}})
    out = place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner),
        _book(portfolio_id, owner, risk=band),
        tick,
        now=NOW,
    )
    row = state.sql("SELECT * FROM orders WHERE client_id = ?", [out.client_id])[0]
    assert row["order_type"] == "limit" and row["limit_price"] == pytest.approx(101.0)
    asked = asked_price(
        row["order_type"],
        row["limit_price"],
        ticker=row["ticker"],
        tick_id=row["tick_id"],
        context=row["decision_context_json"],
    )
    assert asked.order_type == "market" and asked.limit_price is None
    assert asked.price_limit == pytest.approx(101.0)


def test_a_new_quantity_keeps_a_market_order_a_market_order(state, lake, tick, portfolio_id, owner):
    """REQ-EXEC-ORD-16: a change resends the band's limit, which nobody set."""
    band = RiskPolicy(rules={"price_band": {"band_pct": 0.05}})
    book = _book(portfolio_id, owner, broker=WorkingBroker(), risk=band)
    first = place_manual_order(state, lake, _order(portfolio_id, owner), book, tick, now=NOW)
    changed = change_manual_order(
        state, lake, first.client_id, book, tick, actor="user:x", reason="less", quantity=4.0,
        now=NOW,
    )  # fmt: skip
    row = state.sql("SELECT * FROM orders WHERE client_id = ?", [changed.client_id])[0]
    asked = json.loads(row["decision_context_json"])["asked"]
    assert row["order_type"] == "limit" and asked == {"order_type": "market", "limit_price": None}


def test_a_split_moves_the_asked_limit_with_the_order(state, lake, tick, portfolio_id, owner):
    book = _book(portfolio_id, owner, broker=WorkingBroker())
    out = place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner, order_type="limit", limit_price=95.0),
        book,
        tick,
        now=NOW,
    )
    split = Split("UP.US", date(2026, 4, 6), 4.0)
    adjust_orders_for_splits(state, [out.client_id], [split], now="now")
    row = state.sql("SELECT * FROM orders WHERE client_id = ?", [out.client_id])[0]
    asked = asked_price(
        row["order_type"],
        row["limit_price"],
        ticker="UP.US",
        tick_id=None,
        context=row["decision_context_json"],
    )
    assert asked.limit_price == pytest.approx(23.75) and asked.price_limit is None
