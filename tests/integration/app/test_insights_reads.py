"""How much the insights read: one read per price series, however many
strategies judge a holding, and one pass over the lake, however many
portfolios the admin totals add up."""

from __future__ import annotations

import json

import pytest

from stonks.accounts import PortfolioRepository, Role
from stonks.accounts.models import DEFAULT_OWNER_ID
from stonks.accounts.scope import Scope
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
