"""What a portfolio does differently with a strategy that picks its own sizes,
said before a person follows it (REQ-FLOW-TEST-3).

A backtest trades a rule strategy, a fixed mix or a market switch with its own
stops and sizes. A portfolio
does so only when its construction is ``single_winner``: every other one sizes
the book itself from the strategies' scores
(:mod:`stonks.portfolio.pipeline`). And in ``single_winner`` the best raw
score takes the book, so strategies that score on different scales do not
compete fairly.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

from pydantic import BaseModel, Field

from stonks.accounts.book import merge_construction
from stonks.accounts.portfolios import PortfolioRepository
from stonks.accounts.subscriptions import SubscriptionRepository
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError
from stonks.app.studio_flow import Text, off_names
from stonks.auth.principal import Principal
from stonks.portfolio.settings import ConstructionSettings
from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH, asks_to_short

__all__ = ["FollowNotes", "PortfolioNotes", "follow_notes", "has_own_sizes"]

_SHIPPED = "stonks.strategies.examples."


class PortfolioNotes(BaseModel):
    portfolio_id: str
    own_exits_ignored: bool = Field(
        description="The portfolio picks the sizes and ignores the strategy's own stops and sizing."
    )
    scores_differ: bool = Field(
        description="The portfolio gives the money to the best raw score, and the strategy's score "
        "is not on one scale with the other strategies there."
    )
    own_sizes_ignored: bool = Field(
        default=False,
        description="The strategy works out its own sizes, and the portfolio uses equal parts "
        "because it does not follow this strategy alone.",
    )
    shorts_not_allowed: bool = Field(
        default=False,
        description="The strategy also sells short, and the portfolio does not allow it.",
    )


class FollowNotes(BaseModel):
    """One entry per portfolio of yours where following the strategy needs a
    word. Empty when there is nothing to say."""

    portfolios: list[PortfolioNotes]
    off: list[Text] = Field(
        default_factory=list,
        description="Each stop, gate or other step its author switched off before the trial.",
    )


def follow_notes(context: AppContext, principal: Principal, strategy_id: str) -> FollowNotes:
    with context.state() as state:
        registry = context.registry_on(state)
        handle = next((h for h in registry.list_all() if h.id == strategy_id), None)
        if handle is None:
            raise NotFoundError(f"no strategy with id {strategy_id!r}")
        if not has_own_sizes(handle.class_path, handle.params):
            return FollowNotes(portfolios=[])
        off = off_names(_switched_off(handle.class_path, handle.params))
        others: dict[str, set[str]] = {}
        for sub in SubscriptionRepository(state).list_for_user(principal.scope):
            if sub.portfolio_id and sub.enabled and sub.mode.places_orders:
                others.setdefault(sub.portfolio_id, set()).add(sub.strategy_id)
        sizes, shorts = _rule_facts(handle.class_path, handle.params)
        base = context.settings.production.construction.as_mapping()
        out = []
        for portfolio in PortfolioRepository(state).list(principal.scope):
            if portfolio.status == "archived":
                continue
            merged = merge_construction(base, portfolio.construction)
            own = ConstructionSettings.from_mapping(merged).is_single_winner
            mixed = own and bool(others.get(portfolio.id, set()) - {strategy_id})
            no_shorts = shorts and not portfolio.allow_short
            if not own or mixed or no_shorts:
                out.append(
                    PortfolioNotes(
                        portfolio_id=portfolio.id,
                        own_exits_ignored=not own,
                        scores_differ=mixed,
                        own_sizes_ignored=(sizes or shorts) and mixed,
                        shorts_not_allowed=no_shorts,
                    )
                )
        return FollowNotes(portfolios=out, off=off)


def _switched_off(class_path: str, params: dict[str, Any]) -> list[str]:
    """The kinds of block that were off when the rules went on trial, bare or
    inside a wrapper (REQ-FLOW-WIRE-6)."""
    inner: Any = class_path
    while inner:
        if inner == RULE_STRATEGY_CLASS_PATH:
            spec = params.get("spec")
            return [str(k) for k in (spec.get("off") or [])] if isinstance(spec, dict) else []
        inner, params = params.get("inner_class_path"), params.get("inner_params") or {}
    return []


def _rule_facts(class_path: str, params: dict[str, Any]) -> tuple[bool, bool]:
    """Whether the rules work out a size per name, and whether they may short."""
    inner: Any = class_path
    while inner:
        if inner == RULE_STRATEGY_CLASS_PATH:
            spec = params.get("spec")
            own = isinstance(spec, dict) and (spec.get("sizing") or {}).get("own") is not None
            return own, asks_to_short(params)
        inner, params = params.get("inner_class_path"), params.get("inner_params") or {}
    return False, False


def has_own_sizes(class_path: str, params: dict[str, Any]) -> bool:
    """A rule strategy, or a shipped strategy that says ``sizes_itself``, bare
    or inside a wrapper. Only shipped strategies are loaded, never a person's
    own Python."""
    inner: Any = class_path
    while inner:
        if inner == RULE_STRATEGY_CLASS_PATH or _shipped_says_so(inner):
            return True
        inner, params = params.get("inner_class_path"), params.get("inner_params") or {}
    return False


def _shipped_says_so(class_path: Any) -> bool:
    if not isinstance(class_path, str) or not class_path.startswith(_SHIPPED):
        return False
    module, _, name = class_path.partition(":")
    try:
        cls = getattr(import_module(module), name, None)
    except ImportError:  # a strategy that is no longer shipped
        return False
    return bool(getattr(cls, "sizes_itself", False))
