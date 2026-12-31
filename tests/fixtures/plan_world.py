"""A small world for regular investing plans: daily closes on real exchange
sessions, one trader with simulated portfolios, and the real plan service
over it with a clock the test moves. No network, no broker."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

import pandas as pd

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.app.buyable import BuyableService
from stonks.app.context import AppContext
from stonks.app.manual_orders import ManualOrdersService
from stonks.app.plan_views import PlanCreate, PlanView
from stonks.app.planner import ExecutionService
from stonks.app.plans import PlanService, PlanServices
from stonks.auth.principal import ROLE_SCOPES, Principal, Via
from stonks.config import LakeConfig, RegistryConfig, Settings, StateConfig
from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.schemas import TickerProfile
from stonks.notify.events import Event
from stonks.scheduling.calendar import get_calendar
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

#: Ticker to its close on the n-th session.
Closes = Mapping[str, Callable[[int], float]]


class PlanWorld:
    def __init__(self, root: Path, closes: Closes, start: date, end: date) -> None:
        self.settings = Settings(
            lake=LakeConfig(path=root / "lake.duckdb"),
            state=StateConfig(path=root / "state.sqlite"),
            registry=RegistryConfig(artifacts_dir=root / "artifacts"),
        )
        #: A mix of few tickers is cut by the default 25% cap on one ticker.
        self.settings.production.risk.max_weight_per_ticker = 1.0
        self.sessions = [s.date for s in get_calendar("XNYS").sessions(start, end)]
        self.now = datetime.combine(start, time(22, 0), UTC)
        self.sent: list[Event] = []
        self._seed(closes)
        with self.state() as state:
            state.migrate()
            who = UserRepository(state).create(display_name="Ann", role=Role.TRADER, actor="t")
            self.owner = Scope.for_user(who)
        self.context = AppContext(self.settings)

        def clock() -> datetime:
            return self.now

        self.orders = ManualOrdersService(self.context, clock=clock)
        self.execution = ExecutionService(self.context, clock=clock)
        self.plans = PlanService(
            self.context,
            services=PlanServices(self.orders, self.execution, BuyableService(self.context)),
            publisher=lambda _state: self.sent.append,
            clock=clock,
        )

    def _seed(self, closes: Closes) -> None:
        rows = [
            {
                "ticker": ticker,
                "date": day,
                "open": price,
                "high": price * 1.01,
                "low": price * 0.99,
                "close": price,
                "adj_close": price,
                "volume": 5_000_000,
            }
            for ticker, close in closes.items()
            for i, day in enumerate(self.sessions)
            for price in [round(close(i), 4)]
        ]
        with self.lake() as lake:
            lake.migrate()
            lake.upsert_prices(pd.DataFrame(rows))
            lake.upsert_instrument_profile(
                _rows_to_df(
                    [
                        TickerProfile(id=t, name=t, asset_class="equity", currency="USD")
                        for t in closes
                    ]
                )
            )

    def lake(self) -> DuckDBLake:
        return DuckDBLake(self.settings.lake.path)

    def state(self) -> SqliteState:
        return SqliteState(self.settings.state.path)

    def at(self, day: date) -> date:
        """Move the clock to the evening of ``day``."""
        self.now = datetime.combine(day, time(22, 0), UTC)
        return day

    def run(self, day: date) -> Any:
        return self.plans.run(as_of=self.at(day))

    def me(self, via: Via = "session", *, fresh: bool = False) -> Principal:
        return Principal.create(
            user_id=self.owner.user_id,
            kind="human",
            role=Role.TRADER,
            scopes=ROLE_SCOPES[Role.TRADER],
            mfa_fresh=fresh,
            via=via,
        )

    def portfolio(self, name: str) -> str:
        with self.state() as state:
            return PortfolioRepository(state).create(self.owner, name=name).id

    def plan(self, portfolio_id: str, mix: dict[str, float], **over: Any) -> PlanView:
        body = {
            "portfolio_id": portfolio_id,
            "amount": 500.0,
            "currency": "USD",
            "cadence": "monthly",
            "first_date": self.now.date(),
            "target": {"kind": "mix", "weights": mix},
            "acts": "auto",
        } | over
        return self.plans.create(self.me(), PlanCreate.model_validate(body))

    def sql(self, query: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        with self.state() as state:
            return [dict(r) for r in state.sql(query, params or [])]
