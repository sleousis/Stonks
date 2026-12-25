"""A book at a real broker sizes in its own currency at the FX rate known
at the decision, and drops an opening order with no rate
(REQ-PORT-CON-19). A simulated book keeps one unit: its ledger settles
fills in the instrument's currency."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date

import pytest

from stonks.core.protocols import SurvivalReport
from stonks.execution.brokers import AlpacaBroker
from stonks.production.tick import TickBook, TickPlan, TickSettings, run_tick
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.fixtures.governance import seed_status
from tests.unit.test_alpaca_broker import FakeClient

AS_OF = date(2026, 3, 20)
LIVE = TickSettings(universe=["UP.US"], initial_cash=10_000.0, broker_kind="alpaca")


def _tick(tmp_path, lake, name: str, currency: str | None, settings=LIVE, positions=()):
    state = SqliteState(tmp_path / f"{name}.sqlite")
    state.migrate()
    registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / f"{name}-artifacts")
    sid = registry.register(
        BuyAndHold({"ticker": "UP.US", "allocation": 0.5}),
        reports=[SurvivalReport(test_id="oos", passed=True, metrics={})],
    )
    seed_status(registry, sid, "active")
    client = FakeClient()
    client.account = {"cash": "10000", "currency": "EUR", "status": "ACTIVE"}
    client.positions = list(positions)

    def factory(portfolio):
        return AlpacaBroker(client, max_retries=0, retry_backoff_seconds=0.0, sleep=lambda s: 0)

    [book] = TickPlan.default(settings).books
    plan = TickPlan(books=(TickBook(spec=replace(book.spec, currency=currency), legacy=True),))
    result = run_tick(
        state, lake, registry, settings, as_of=AS_OF, broker_factory=factory, plan=plan
    )
    summary = json.loads(
        state.sql("SELECT summary_json FROM tick_runs WHERE id = ?", [result.tick_id])[0][0]
    )
    bought = sum(float(o.qty) for o in client.submitted if str(o.side).lower().endswith("buy"))
    snap = state.sql("SELECT total_value FROM portfolio_snapshots ORDER BY id DESC LIMIT 1")
    state.close()
    return bought, summary, float(snap[0]["total_value"]) if snap else None


@pytest.fixture
def lake(lake_trending):
    lake_trending.con.execute("UPDATE instruments SET currency = 'USD' WHERE id = 'UP.US'")
    return lake_trending


def test_a_eur_book_at_a_broker_buys_a_usd_stock_at_the_rate_known_at_the_tick(tmp_path, lake):
    lake.con.execute(
        "INSERT INTO fx_rates VALUES ('EUR', 'USD', '2026-03-19', 1.25, 'test'),"
        " ('EUR', 'USD', '2026-03-23', 2.0, 'test')"  # after the tick: never read
    )
    plain, _, _ = _tick(tmp_path, lake, "plain", None)
    eur, _, _ = _tick(tmp_path, lake, "eur", "EUR")
    assert plain > 0
    # 5,000 EUR buys 1.25 times the shares 5,000 read as USD would
    assert eur == pytest.approx(plain * 1.25, rel=0.05)


def test_an_opening_order_with_no_rate_is_dropped_and_named(tmp_path, lake):
    bought, summary, _ = _tick(tmp_path, lake, "eur", "EUR")
    assert bought == 0
    assert summary["fx_missing"] == {"UP.US": "USD"}


def test_the_snapshot_values_a_broker_book_in_its_own_currency(tmp_path, lake):
    """REQ-PORT-PNL-18: the P&L reads snapshots, so a USD holding of a EUR
    book is valued in EUR at the rate known at the tick."""
    lake.con.execute("INSERT INTO fx_rates VALUES ('EUR', 'USD', '2026-03-19', 1.25, 'test')")
    held = [{"symbol": "UP", "qty": "10", "side": "long", "asset_class": "us_equity"}]
    _, _, plain = _tick(tmp_path, lake, "plain", None, positions=held)
    _, _, eur = _tick(tmp_path, lake, "eur", "EUR", positions=held)
    assert plain is not None and eur is not None and plain > 10_000.0
    assert eur - 10_000.0 == pytest.approx((plain - 10_000.0) * 0.8)


def test_safe14_a_rate_two_trading_days_old_opens_nothing_and_names_the_pair(tmp_path, lake):
    """REQ-EXEC-SAFE-14: Wednesday's rate is too old on Friday."""
    lake.con.execute("INSERT INTO fx_rates VALUES ('EUR', 'USD', '2026-03-18', 1.25, 'test')")
    bought, summary, _ = _tick(tmp_path, lake, "stale", "EUR")
    assert bought == 0
    assert "from USD to EUR is from 2026-03-18" in json.dumps(summary)


def test_pre9_a_paper_tick_runs_the_order_caps_and_the_price_band(tmp_path, lake_trending):
    """REQ-PORT-PRE-9: the same order, with and without the live controls."""
    plain = TickSettings(universe=["UP.US"], initial_cash=100_000.0)

    def order(name: str, settings: TickSettings):
        state = SqliteState(tmp_path / f"{name}.sqlite")
        state.migrate()
        registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / f"{name}-artifacts")
        sid = registry.register(
            BuyAndHold({"ticker": "UP.US", "allocation": 0.2}),
            reports=[SurvivalReport(test_id="oos", passed=True, metrics={})],
        )
        seed_status(registry, sid, "active")
        run_tick(state, lake_trending, registry, settings, as_of=AS_OF)
        row = dict(
            state.sql("SELECT quantity, order_type, limit_price, decision_price FROM orders")[0]
        )
        state.close()
        return row

    off = order("off", plain)
    on = order("on", replace(plain, paper_controls=True))
    assert off["order_type"] == "market"
    assert off["quantity"] * off["decision_price"] > 5_100.0
    assert on["quantity"] * on["decision_price"] <= 5_000.0
    assert on["order_type"] == "limit"
    assert on["limit_price"] == pytest.approx(on["decision_price"] * 1.01)
