"""Fixtures for the service layer and REST API: a tmp workspace with a seeded
lake + state, a fake data source, and a ready ``Services`` container."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.schedule import ScheduleService
from stonks.app.services import Services
from stonks.config import ApiConfig, LakeConfig, RegistryConfig, Settings, StateConfig
from stonks.core.protocols import SurvivalReport
from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.schemas import FinancialStatementsBundle, RawPriceBar, TickerProfile
from stonks.ingest.sources.base import DataSource
from stonks.production.tick import TickSettings, run_tick
from stonks.registry.store import StrategyRegistry
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.fixtures.db_templates import cached_workspace
from tests.fixtures.governance import seed_status

API_TOKEN = "test-token-123"
#: Client addresses for ``TestClient``: loopback, and a remote peer.
LOOPBACK = ("127.0.0.1", 50000)
REMOTE = ("203.0.113.7", 50000)
AUTH = {"Authorization": f"Bearer {API_TOKEN}"}


class FakeDataSource(DataSource):
    source_id = "fake"

    def __init__(self, prices: dict[str, list[RawPriceBar]] | None = None) -> None:
        self._prices = prices or {}

    def list_tickers(self, exchange: str) -> list[str]:
        return sorted(self._prices)

    def fetch_prices(
        self, ticker: str, since: date | None = None, until: date | None = None
    ) -> Iterable[RawPriceBar]:
        return list(self._prices.get(ticker, []))

    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        return FinancialStatementsBundle()


def _seed_lake(path) -> None:
    lake = DuckDBLake(path)
    lake.migrate()
    dates = pd.bdate_range(start="2025-10-01", end="2026-04-01")
    n = len(dates)
    rows = []
    for ticker, closes in [
        ("UP.US", [100.0 + 100.0 * i / (n - 1) for i in range(n)]),
        ("FLAT.US", [50.0] * n),
        ("DOWN.US", [100.0 - 40.0 * i / (n - 1) for i in range(n)]),
    ]:
        for d, c in zip(dates, closes, strict=True):
            rows.append(
                {
                    "ticker": ticker,
                    "date": d.date(),
                    "open": c,
                    "high": c + 0.5,
                    "low": c - 0.5,
                    "close": c,
                    "adj_close": c,
                    "volume": 1_000_000,
                }
            )
    lake.upsert_prices(pd.DataFrame(rows))
    lake.upsert_instrument_profile(
        _rows_to_df(
            [
                TickerProfile(id="UP.US", name="Up Corp", asset_class="equity"),
                TickerProfile(id="FLAT.US", name="Flat Inc", asset_class="equity"),
                TickerProfile(id="DOWN.US", name="Down Ltd", asset_class="equity"),
            ]
        )
    )
    lake.close()


def make_settings(root) -> Settings:
    """The workspace settings under ``root`` (the ``settings`` fixture, without
    the env token, for module-scoped workspaces)."""
    return Settings(
        lake=LakeConfig(path=root / "lake.duckdb"),
        state=StateConfig(path=root / "state.sqlite"),
        registry=RegistryConfig(artifacts_dir=root / "artifacts"),
        # Like the dev profile: loopback reads need no credential, and the
        # Angular dev server's origin passes CORS.
        api=ApiConfig(ui_dist=root / "no-dist", open_reads_on_loopback=True, cors_ui_origin=True),
    )


@pytest.fixture
def settings(tmp_path, monkeypatch) -> Settings:
    monkeypatch.setenv("STONKS_API_TOKEN", API_TOKEN)
    return make_settings(tmp_path)


@pytest.fixture
def no_trading_due(monkeypatch) -> None:
    """No trading job comes due. A drain is refused in the minutes before one
    (REQ-OPS-CD-50) and reads the real clock, so without this a test that
    drains fails when it runs shortly before the evening trading run."""
    monkeypatch.setattr(ScheduleService, "next_trading_fire", lambda self, now=None: None)


def make_fake_source() -> FakeDataSource:
    return FakeDataSource(
        prices={
            "NEW.US": [
                RawPriceBar(
                    ticker="NEW.US",
                    date=date(2026, 4, d),
                    open=10.0,
                    high=11.0,
                    low=9.0,
                    close=10.5,
                    adj_close=10.5,
                    volume=100,
                )
                for d in (1, 2, 3)
            ]
        }
    )


@pytest.fixture
def fake_source() -> FakeDataSource:
    return make_fake_source()


@pytest.fixture
def seeded(settings) -> dict:
    """Seed prices, profiles, one active BuyAndHold strategy with a report,
    one shadow strategy, and one executed tick (orders, fills, snapshot)."""
    return seed_workspace(settings)


def seed_workspace(settings: Settings) -> dict:
    """The ``seeded`` fixture's work, callable from module-scoped fixtures.

    The workspace is built once per test process and copied after that
    (tests/fixtures/db_templates.py). A workspace that already has a lake,
    state or artifacts file is seeded in place, as before.
    """
    places = {
        "lake.duckdb": settings.lake.path,
        "state.sqlite": settings.state.path,
        "artifacts": settings.registry.artifacts_dir,
    }
    if any(dest.exists() for dest in places.values()):
        return _seed_in_place(settings)
    ids = cached_workspace(
        "seeded-workspace", lambda root: _seed_in_place(make_settings(root)), places
    )
    return dict(ids)


def _seed_in_place(settings: Settings) -> dict:
    _seed_lake(settings.lake.path)
    with SqliteState(settings.state.path) as state:
        state.migrate()
        registry = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        active_id = registry.register(
            BuyAndHold({"ticker": "UP.US", "allocation": 0.5}),
            reports=[SurvivalReport(test_id="oos", passed=True, metrics={"sharpe_oos": 1.5})],
            strategy_id="bah_active",
        )
        seed_status(registry, active_id, "active", default_book=True)
        shadow_id = registry.register(
            BuyAndHold({"ticker": "DOWN.US", "allocation": 1.0}),
            reports=[],
            strategy_id="bah_shadow",
        )
        lake = DuckDBLake(settings.lake.path)
        try:
            result = run_tick(
                state=state,
                lake=lake,
                registry=registry,
                settings=TickSettings(universe=["UP.US"], initial_cash=10_000.0),
                as_of=date(2026, 3, 20),
            )
        finally:
            lake.close()
    return {"active_id": active_id, "shadow_id": shadow_id, "tick_id": result.tick_id}


@pytest.fixture
def services(settings, seeded, fake_source):
    ctx = AppContext(settings, source_factory=lambda: fake_source)
    svc = Services.create(ctx)
    svc.start()
    yield svc
    svc.shutdown()


@pytest.fixture
def app(settings, seeded, fake_source):
    """The REST app over the seeded workspace (TT-09, BE-25). A module that
    needs auth or other services overrides it; ``client`` and ``remote``
    then use the override."""
    settings.api.allowed_hosts = ["testserver"]
    return create_app(settings, source_factory=lambda: fake_source, sse_poll_seconds=0.02)


@pytest.fixture
def client(app):
    with TestClient(app, client=LOOPBACK) as c:
        yield c


@pytest.fixture
def remote(app):
    with TestClient(app, client=REMOTE) as c:
        yield c
