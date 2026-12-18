"""What a portfolio does differently with a rule strategy, said before a
person follows it (REQ-FLOW-TEST-3).

A backtest trades a rule strategy with its own stops and sizes. A portfolio
does so only when its construction is ``single_winner``: every other one sizes
the book itself from the strategies' scores
(:mod:`stonks.portfolio.pipeline`). And in ``single_winner`` the best raw
score takes the book, so strategies that score on different scales do not
compete fairly.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from stonks.accounts.book import merge_construction
from stonks.accounts.portfolios import PortfolioRepository
from stonks.accounts.subscriptions import SubscriptionRepository
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError
from stonks.auth.principal import Principal
from stonks.portfolio.settings import ConstructionSettings
from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH

__all__ = ["FollowNotes", "PortfolioNotes", "follow_notes"]


class PortfolioNotes(BaseModel):
    portfolio_id: str
    own_exits_ignored: bool = Field(
        description="The portfolio picks the sizes and ignores the strategy's own stops and sizing."
    )
    scores_differ: bool = Field(
        description="The portfolio gives the money to the best raw score, and the strategy's score "
        "is not on one scale with the other strategies there."
    )


class FollowNotes(BaseModel):
    """One entry per portfolio of yours where following the strategy needs a
    word. Empty when there is nothing to say."""

    portfolios: list[PortfolioNotes]


def follow_notes(context: AppContext, principal: Principal, strategy_id: str) -> FollowNotes:
    with context.state() as state:
        registry = context.registry_on(state)
        handle = next((h for h in registry.list_all() if h.id == strategy_id), None)
        if handle is None:
            raise NotFoundError(f"no strategy with id {strategy_id!r}")
        if not _trades_rules(handle.class_path, handle.params):
            return FollowNotes(portfolios=[])
        others: dict[str, set[str]] = {}
        for sub in SubscriptionRepository(state).list_for_user(principal.scope):
            if sub.portfolio_id and sub.enabled and sub.mode.places_orders:
                others.setdefault(sub.portfolio_id, set()).add(sub.strategy_id)
        base = context.settings.production.construction.as_mapping()
        out = []
        for portfolio in PortfolioRepository(state).list(principal.scope):
            if portfolio.status == "archived":
                continue
            merged = merge_construction(base, portfolio.construction)
            own = ConstructionSettings.from_mapping(merged).is_single_winner
            mixed = own and bool(others.get(portfolio.id, set()) - {strategy_id})
            if not own or mixed:
                out.append(
                    PortfolioNotes(
                        portfolio_id=portfolio.id, own_exits_ignored=not own, scores_differ=mixed
                    )
                )
        return FollowNotes(portfolios=out)


def _trades_rules(class_path: str, params: dict[str, Any]) -> bool:
    """A rule strategy, bare or inside a wrapper. Read from the stored
    params: nothing is loaded."""
    inner: Any = class_path
    while inner and inner != RULE_STRATEGY_CLASS_PATH:
        inner, params = params.get("inner_class_path"), params.get("inner_params") or {}
    return inner == RULE_STRATEGY_CLASS_PATH
