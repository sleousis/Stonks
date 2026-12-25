"""StarterService — the starter set (complexity audit F19) for transports:
which starters exist and are registered, and installing them On trial.
See :mod:`stonks.starter`."""

from __future__ import annotations

from pydantic import BaseModel, Field

from stonks.accounts import Scope
from stonks.app.context import AppContext
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, allowed, require
from stonks.auth.principal import Principal
from stonks.starter import STARTER_SETS, StarterSetId, install_starters

Who = Principal | Scope


class StarterStrategyView(BaseModel):
    id: str
    title: str
    summary: str
    status: str | None = Field(
        description="Its status when registered (shadow = On trial), null when not installed."
    )


class StarterSetView(BaseModel):
    id: StarterSetId
    title: str
    universe: list[str]


class StarterView(BaseModel):
    #: The set this view reads (``us`` unless asked).
    set: StarterSetId = "us"
    strategies: list[StarterStrategyView]
    universe: list[str] = Field(description="The starter trading universe.")
    installed: bool = Field(description="Every starter is registered (in any status).")
    #: The sets a new install chooses from (REQ-LEAD-START-4).
    sets: list[StarterSetView] = Field(default_factory=list)


class StarterInstallView(BaseModel):
    registered: list[str] = Field(description="Starters put On trial by this call.")
    skipped: list[str] = Field(description="Starters that were already registered.")
    universe: list[str] | None = Field(
        description="The trading universe this call set, or null when it set none."
    )
    next_steps: list[str]


class StarterService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def status(self, principal: Principal, starter_set: StarterSetId = "us") -> StarterView:
        require(principal, Permission.READ)
        chosen = STARTER_SETS[starter_set]
        starters = chosen.starters
        with self._ctx.state() as state:
            rows = state.sql(
                f"SELECT id, status FROM strategies WHERE id IN ({', '.join('?' for _ in starters)})",
                [s.id for s in starters],
            )
        found = {r["id"]: r["status"] for r in rows}
        return StarterView(
            set=chosen.id,
            strategies=[
                StarterStrategyView(
                    id=s.id, title=s.title, summary=s.summary, status=found.get(s.id)
                )
                for s in starters
            ],
            universe=list(chosen.universe),
            installed=len(found) == len(starters),
            sets=[
                StarterSetView(id=st.id, title=st.title, universe=list(st.universe))
                for st in STARTER_SETS.values()
            ],
        )

    def install(self, who: Who, starter_set: StarterSetId = "us") -> StarterInstallView:
        """Register the missing starters On trial (never approved), which any
        trader may do. An admin's install also sets the trading universe when
        none is configured: that is a setting of the whole server, so a
        trader's install leaves it alone. Idempotent."""
        if isinstance(who, Principal):
            require(who, Permission.STRATEGY_TRIAL)
            set_universe = allowed(who, Permission.OPERATIONS_RUN)
        elif who.is_service:
            set_universe = True
        else:
            raise PermissionDenied("sign in to install the starter set")
        actor = who.actor
        with self._ctx.state() as state:
            done = install_starters(
                state,
                self._ctx.registry_on(state),
                actor=actor,
                current_universe=self._ctx.settings.production.universe,
                set_universe=set_universe,
                starter_set=starter_set,
            )
        self._ctx.invalidate_settings()
        steps = []
        if done.universe:
            steps.append(
                "Load about two years of prices for the starter universe, e.g. "
                f"`stonks ingest prices --tickers {','.join(done.universe)} --since <2 years ago>`."
            )
        if done.registered:
            steps.append(
                "The starters run their test books from the next trading run. Approve one on "
                "its strategy page once it passes the go-live check, then follow it."
            )
        if not done.universe and not self._ctx.settings.production.universe:
            steps.append(
                "No trading universe is set for this server yet, so nothing trades. An admin "
                "sets it in System settings."
            )
        return StarterInstallView(
            registered=list(done.registered),
            skipped=list(done.skipped),
            universe=list(done.universe) if done.universe else None,
            next_steps=steps,
        )
