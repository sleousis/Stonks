"""Building a live book's context (roadmap 19.6, 19.7): the allocation,
the broker's account and quotes through its capabilities, today's sent
notional, and the account rules' inputs."""

from __future__ import annotations

from datetime import UTC, date, datetime

from stonks.accounts.rules import AccountProfile
from stonks.accounts.rules.profiles import set_profile
from stonks.core.types import Portfolio
from stonks.execution.brokers.base import LiveAccountState, Quote
from stonks.production.live.allocation import set_allocation
from stonks.production.live.context import build_live_context, sent_notional_today

DAY = date(2026, 9, 28)
NOW = datetime(2026, 9, 28, 13, 0, tzinfo=UTC)


class _Broker:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def fetch_portfolio(self):
        return Portfolio(cash=0.0)

    def place_order(self, order):
        return None

    def reconcile(self):
        return []

    def fetch_account(self) -> LiveAccountState:
        if self.fail:
            raise RuntimeError("gateway down")
        return LiveAccountState(
            equity=5_000.0,
            cash=5_000.0,
            settled_cash=5_000.0,
            available_funds=5_000.0,
            buying_power=5_000.0,
            currency="USD",
            account_type="cash",
        )

    def quotes(self, tickers):
        if self.fail:
            raise RuntimeError("no data")
        return {
            t: Quote(t, last=10.0, bid=9.9, ask=10.1, as_of=NOW, delayed=False) for t in tickers
        }


def _order(state, cid, side, qty, limit, *, status="pending", effect=None, day=DAY):
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, limit_price, status,"
        " created_at, updated_at, portfolio_id, position_effect)"
        " VALUES (?, 'A.US', ?, ?, 'limit', ?, ?, ?, 'x', 'pf_default', ?)",
        [cid, side, qty, limit, status, f"{day.isoformat()}T13:00:00+00:00", effect],
    )


def test_sent_notional_counts_todays_live_opening_orders(state):
    _order(state, "a", "buy", 10.0, 20.0)
    _order(state, "b", "buy", 5.0, 20.0, status="rejected")
    _order(state, "c", "sell", 3.0, 20.0)  # a close
    _order(state, "d", "sell", 2.0, 50.0, effect="open")  # a short sale
    _order(state, "e", "buy", 1.0, 20.0, day=date(2026, 9, 25))
    assert sent_notional_today(state, DAY, portfolio_ids=["pf_default"]) == 300.0
    assert sent_notional_today(state, DAY) == 300.0
    assert sent_notional_today(state, DAY, portfolio_ids=["pf_other"]) == 0.0


def test_build_reads_the_broker_and_the_state(state):
    set_allocation(state, "pf_default", 2_000.0, currency="USD", actor="user:u", reason="start")
    set_profile(state, AccountProfile("pf_default", "us"), actor="user:u")
    _order(state, "a", "buy", 10.0, 20.0)
    live = build_live_context(state, "pf_default", DAY, broker=_Broker(), tickers=["A.US"])
    assert live.allocation == 2_000.0
    assert live.account is not None and live.account.equity == 5_000.0
    assert set(live.quotes) == {"A.US"}
    assert live.sent_today == live.sent_today_user == live.sent_today_global == 200.0
    assert live.account_rules is not None and live.account_rules.account is live.account


def test_the_context_carries_the_stored_stage(state):
    from stonks.production.live.stages import change_stage

    assert build_live_context(state, "pf_default", DAY).stage == "sim_paper"
    for stage in ("gateway_readonly", "broker_paper"):
        change_stage(
            state, "pf_default", stage, actor="user:u", reason="soak",
            gate_report={"target": stage, "passed": True},
        )  # fmt: skip
    assert build_live_context(state, "pf_default", DAY).stage == "broker_paper"
    assert build_live_context(state, "pf_default", DAY, stage="live_small").stage == "live_small"


def test_a_failing_broker_leaves_the_account_and_quotes_empty(state):
    live = build_live_context(state, "pf_default", DAY, broker=_Broker(fail=True), tickers=["A"])
    assert live.account is None and live.quotes == {}
    assert live.allocation is None and live.account_rules is None


def test_instrument_facts_from_the_lake(lake):
    from stonks.production.live.context import instrument_facts

    lake.con.execute(
        "INSERT INTO instruments (id, asset_class, security_type, isin, currency)"
        " VALUES ('SPY.US', 'equity', 'etf', 'US78462F1030', 'USD'),"
        " ('SAP.XETRA', 'equity', 'common_stock', NULL, 'EUR')"
    )
    lake.con.execute(
        "INSERT INTO shares_outstanding (ticker, date, shares) VALUES"
        " ('SAP.XETRA', '2026-01-01', 1000.0), ('SAP.XETRA', '2026-06-30', 1200.0)"
    )
    facts = instrument_facts(lake, ["SPY.US", "SAP.XETRA", "NONE.US"])
    assert set(facts) == {"SPY.US", "SAP.XETRA"}
    assert facts["SPY.US"].is_fund and facts["SPY.US"].domicile == "US"
    assert facts["SPY.US"].shares_outstanding is None
    assert facts["SAP.XETRA"].shares_outstanding == 1200.0
    assert facts["SAP.XETRA"].domicile is None
    assert instrument_facts(None, ["SPY.US"]) == {}


def test_a_broker_without_capabilities_is_fine(state):
    live = build_live_context(state, "pf_default", DAY, broker=object())
    assert live.account is None and live.quotes == {}


def test_closed_trades_come_from_the_books_own_fills(state):
    import json

    from stonks.production.live.trades import closed_trades

    for cid, side, qty, price, day, ctx in [
        ("b1", "buy", 10.0, 10.0, "2026-09-21", None),
        ("s1", "sell", 10.0, 8.0, "2026-09-25", {"trigger": "stop"}),
    ]:
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " created_at, updated_at, portfolio_id, decision_context_json)"
            " VALUES (?, 'A.US', ?, ?, 'market', 'filled', 'x', 'x', 'pf_default', ?)",
            [cid, side, qty, json.dumps(ctx) if ctx else None],
        )
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES (?, 'A.US', ?, ?, 0, ?, 'pf_default')",
            [cid, qty, price, f"{day}T14:30:00"],
        )
    (trade,) = closed_trades(state, "pf_default", DAY)
    assert trade.pnl == -20.0 and trade.stop and trade.ticker == "A.US"
    assert closed_trades(state, "pf_default", DAY, lookback_days=1) == []
    live = build_live_context(state, "pf_default", DAY)
    assert len(live.closed_trades) == 1


# ---- the caps in the portfolio currency (REQ-PORT-PRE-15) ----------------------------


def test_sent_notional_converts_each_ticker_into_the_book_currency(state):
    _order(state, "a", "buy", 10.0, 20.0)  # 200 in A.US's currency
    eur = sent_notional_today(
        state, DAY, portfolio_ids=["pf_default"], to_book=lambda _t, amount: amount * 0.8
    )
    assert eur == 160.0


def test_sent_notional_with_no_rate_leaves_no_room(state):
    """A sent order that cannot be valued in the book's currency could be
    any size: the day caps then leave no room (fail closed)."""
    _order(state, "a", "buy", 10.0, 20.0)
    assert sent_notional_today(state, DAY, to_book=lambda _t, _a: None) == float("inf")


def test_build_states_todays_notional_in_the_portfolio_currency(state, lake):
    lake.con.execute(
        "INSERT INTO instruments (id, asset_class, currency) VALUES ('A.US', 'equity', 'USD')"
    )
    lake.con.execute(
        "INSERT INTO fx_rates VALUES ('EUR', 'USD', '2026-09-25', 1.25, 'test'),"
        " ('EUR', 'USD', '2026-09-29', 2.0, 'test')"  # after the day: never read
    )
    _order(state, "a", "buy", 10.0, 20.0)
    live = build_live_context(state, "pf_default", DAY, lake=lake, currency="EUR")
    assert live.sent_today == live.sent_today_user == live.sent_today_global == 160.0
    plain = build_live_context(state, "pf_default", DAY, lake=lake)
    assert plain.sent_today == 200.0
