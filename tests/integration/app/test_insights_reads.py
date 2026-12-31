"""How much the insights read: one read per price series, however many
strategies judge a holding, and one pass over the lake, however many
portfolios the admin totals add up."""

from __future__ import annotations

import json
import threading

import pytest

from stonks.accounts import PortfolioRepository, Role
from stonks.accounts.models import DEFAULT_OWNER_ID
from stonks.accounts.scope import Scope
from stonks.auth.policy import ApiScope
from stonks.auth.principal import Principal
from stonks.registry.store import StrategyRegistry
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.strategies.examples.momentum import Momentum
from tests.fixtures.governance import seed_status

HELD = {"UP.US": 10, "FLAT.US": 100, "DOWN.US": 5}


def _book(settings, cash: float = 1_000.0, held: dict[str, float] = HELD) -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=DEFAULT_OWNER_ID, role=Role.ADMIN)
        books = PortfolioRepository(state)
        pid = books.create(scope, name=f"book {cash}", kind="simulated").id
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, as_of, cash, positions_json, total_value,"
            " portfolio_id, source) VALUES ('2026-03-31T21:00:00+00:00', '2026-03-31', ?, ?, ?, ?,"
            " 'tick')",
            [cash, json.dumps(held), cash, pid],
        )
    return pid


def _momentum(settings, count: int) -> None:
    with SqliteState(settings.state.path) as state:
        registry = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        for i in range(count):
            strategy = Momentum({"lookback_days": 20 + i})
            sid = registry.register(strategy, reports=[], strategy_id=f"mom_{i}")
            seed_status(registry, sid, "active")


def test_every_strategy_shares_one_read_of_a_holdings_bars(settings, services, monkeypatch):
    pid = _book(settings)
    _momentum(settings, 3)
    reads: list[str] = []
    real = DuckDBLake.get_bars

    def counted(self, ticker, *args, **kwargs):
        reads.append(ticker)
        return real(self, ticker, *args, **kwargs)

    monkeypatch.setattr(DuckDBLake, "get_bars", counted)
    view = services.insights.agreement(pid)
    assert sorted(reads) == sorted(HELD)
    stances = {
        h.symbol: {o.strategy_id: o.stance for o in h.opinions if o.strategy_id.startswith("mom_")}
        for h in view.holdings
    }
    assert set(stances["UP.US"].values()) == {"agree"}
    assert set(stances["DOWN.US"].values()) == {"no_view"}  # buys risers only
    assert len(stances["UP.US"]) == 3


def _admin() -> Principal:
    return Principal.create(
        user_id=DEFAULT_OWNER_ID,
        kind="human",
        role=Role.ADMIN,
        scopes=ApiScope,
        mfa_fresh=True,
        via="session",
    )


def test_the_totals_open_the_lake_once_for_every_portfolio(settings, services, monkeypatch):
    """More portfolios add no opened lake and no opened state."""
    opened = {"lake": 0, "state": 0}
    reader = threading.get_ident()  # the started app opens the state in its own threads
    context = type(services.context)
    for name in opened:
        real = getattr(context, name)

        def counted(self, *args, _name=name, _real=real, **kwargs):
            opened[_name] += threading.get_ident() == reader
            return _real(self, *args, **kwargs)

        monkeypatch.setattr(context, name, counted)

    def read() -> tuple[float, dict[str, int]]:
        opened.update(lake=0, state=0)
        view = services.insights.totals(_admin())
        assert not view.suppressed
        return sum(s.value for s in view.asset_class), dict(opened)

    settings.accounts.totals_currency = "USD"
    first, few = read()
    pids = [_book(settings, cash=1_000.0 + i) for i in range(6)]
    alone = [services.insights.book(pid).total_value for pid in pids]
    total, many = read()
    assert many == few
    assert total == pytest.approx(first + sum(alone))


def test_a_book_of_cash_needs_no_lake(settings, services, monkeypatch):
    pid = _book(settings, held={})

    def closed(self):
        raise RuntimeError("the lake is not open")

    monkeypatch.setattr(type(services.context), "lake", closed)
    assert services.insights.book(pid).total_value == 1_000.0
    assert services.portfolio.current(pid).total_value == 1_000.0
