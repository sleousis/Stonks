"""BuyableService: may you buy this with real money? (REQ-LEAD-COST-5)

One shared check for every place a person picks an instrument or a
strategy: a plan, a follow and the strategy library. It asks the account
rules that judge the instrument alone (your restricted list, the key
information document an EU or UK account needs, :mod:`stonks.accounts.rules.buyable`),
the same rules an order meets later, and names up to :data:`MAX_NAMES`
instruments with the reason.

What a caller does with the answer depends on the money: a real-money plan
is refused, and on paper the answer only informs. The rules need to know
where your account is, so a portfolio with no account profile answers
``checked = false`` and says what to fill in. With no portfolio named, the
oldest of your portfolios that has a profile is asked.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

from pydantic import BaseModel, Field

from stonks.accounts import NotFound, owned_portfolio
from stonks.accounts.rules.buyable import Unbuyable, strategy_choices, unbuyable
from stonks.accounts.rules.profiles import get_profile
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, ValidationError
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK, today
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.app.buyable")

#: How many instruments an answer names.
MAX_NAMES = 5
#: How many tickers one question may list.
MAX_TICKERS = 50

NO_PROFILE = (
    "say where your account is first (its country and type, on the portfolio's Go live tab),"
    " and Stonks can check what you may buy"
)


class UnbuyableName(BaseModel):
    ticker: str
    reason: str = Field(description="Why your account may not buy it.")


class BuyableView(BaseModel):
    """Whether your account may buy the instruments with real money."""

    checked: bool = Field(description="False: Stonks does not know enough about your account.")
    not_checked: str | None = Field(default=None, description="What to fill in, or why not.")
    portfolio_id: str | None = Field(default=None, description="The portfolio that was asked.")
    jurisdiction: str | None = None
    buyable: bool | None = Field(default=None, description="True when every instrument is.")
    asked: int = Field(default=0, description="How many instruments were checked.")
    blocked: int = Field(default=0, description="How many your account may not buy.")
    names: list[UnbuyableName] = Field(
        default_factory=list, description="Up to 5 of them, each with its reason."
    )


def blocked_tickers(
    state: SqliteState, lake: Any, portfolio_id: str, tickers: Sequence[str], today: date
) -> list[Unbuyable] | None:
    """The ``tickers`` the portfolio's account may not buy, or ``None``
    without an account profile."""
    from stonks.accounts.rules import AccountRuleInputs
    from stonks.accounts.rules.inputs import kid_flags, restricted_tickers
    from stonks.production.live.context import instrument_facts

    profile = get_profile(state, portfolio_id)
    if profile is None:
        return None
    names = sorted(set(tickers))
    inputs = AccountRuleInputs(
        profile=profile,
        as_of=today,
        instruments=instrument_facts(lake, names),
        restricted=restricted_tickers(state, portfolio_id),
        kid_available=kid_flags(state, profile.jurisdiction),
    )
    return unbuyable(inputs, names)


def refusal(blocked: Sequence[Unbuyable]) -> str:
    """One sentence naming up to five instruments and their reasons."""
    named = ", ".join(f"{b.ticker}: {b.reason}" for b in blocked[:MAX_NAMES])
    more = f" and {len(blocked) - MAX_NAMES} more" if len(blocked) > MAX_NAMES else ""
    return f"your account may not buy {named}{more}"


class BuyableService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def check(
        self,
        principal: Principal,
        *,
        tickers: Sequence[str] = (),
        strategy_id: str | None = None,
        portfolio_id: str | None = None,
    ) -> BuyableView:
        """The answer for a list of tickers, or for every instrument a
        strategy can choose."""
        require(principal, Permission.READ)
        names = [t.strip().upper() for t in tickers if t.strip()]
        if bool(names) == (strategy_id is not None):
            raise ValidationError("name the tickers or one strategy")
        if len(names) > MAX_TICKERS:
            raise ValidationError(f"at most {MAX_TICKERS} tickers in one question")
        with self._ctx.state() as state:
            asked = self._portfolio(state, principal, portfolio_id)
            if asked is None:
                return BuyableView(checked=False, not_checked=NO_PROFILE, portfolio_id=portfolio_id)
            return self.view(state, asked, names or self.choices(state, strategy_id or ""))

    def view(self, state: SqliteState, portfolio_id: str, tickers: Sequence[str]) -> BuyableView:
        """The answer for a portfolio the caller already checked."""
        profile = get_profile(state, portfolio_id)
        if profile is None:
            return BuyableView(checked=False, not_checked=NO_PROFILE, portfolio_id=portfolio_id)
        view = BuyableView(
            checked=False, portfolio_id=portfolio_id, jurisdiction=profile.jurisdiction
        )
        try:
            blocked = self.blocked(state, portfolio_id, tickers) or []
        except Exception as exc:  # a busy lake is said, never read as "may buy"
            _log.warning("buyable.unreadable", error=type(exc).__name__)
            return view.model_copy(
                update={"not_checked": "the instrument data could not be read, try again"}
            )
        return view.model_copy(
            update={
                "checked": True,
                "buyable": not blocked,
                "asked": len(set(tickers)),
                "blocked": len(blocked),
                "names": [
                    UnbuyableName(ticker=b.ticker, reason=b.reason) for b in blocked[:MAX_NAMES]
                ],
            }
        )

    def blocked(
        self, state: SqliteState, portfolio_id: str, tickers: Sequence[str]
    ) -> list[Unbuyable] | None:
        with self._ctx.lake() as lake:
            return blocked_tickers(state, lake, portfolio_id, tickers, today(SYSTEM_CLOCK))

    def choices(self, state: SqliteState, strategy_id: str) -> list[str]:
        """Every instrument the strategy can choose."""
        from stonks.production.own_lists import own_universe
        from stonks.production.universe import EmptyUniverseError, production_tickers

        handles = {h.id: h for h in self._ctx.registry_on(state).list_all()}
        handle = handles.get(strategy_id)
        if handle is None:
            raise NotFoundError(f"strategy {strategy_id!r} not found")
        # a strategy may choose from a stored universe of its own (FLOW20)
        own = own_universe(handle.class_path, handle.params)
        with self._ctx.lake() as lake:
            try:
                universe = production_tickers(
                    lake, own or self._ctx.settings.production.universe, today(SYSTEM_CLOCK)
                )
            except EmptyUniverseError:
                universe = []
        return universe if own else strategy_choices(handle.params, universe)

    @staticmethod
    def _portfolio(
        state: SqliteState, principal: Principal, portfolio_id: str | None
    ) -> str | None:
        """The portfolio to ask: the named one, else the person's oldest
        with an account profile."""
        if portfolio_id is not None:
            try:
                return owned_portfolio(state, principal.scope, portfolio_id).id
            except NotFound as exc:
                raise NotFoundError(str(exc)) from None
        rows = state.sql(
            "SELECT id FROM portfolios WHERE owner_id = ? AND status = 'active'"
            " AND paper_of IS NULL ORDER BY created_at, id",
            [principal.user_id],
        )
        return next((r["id"] for r in rows if get_profile(state, r["id"]) is not None), None)
