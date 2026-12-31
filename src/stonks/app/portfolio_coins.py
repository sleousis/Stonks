"""PortfolioCoinsService: what one of your portfolios does with coins.

- **Choices** (REQ-LEAD-COIN-1, -13): the currency its coins trade in and
  the exchange whose fees they pay. A portfolio at a connected exchange
  takes both from the connection.
- **Outside coins** (REQ-LEAD-COIN-17): what the exchange account holds that
  Stonks did not buy. You can hand a coin to the portfolio's strategies, and
  take it back. Until then Stonks never sells it.

Another person's portfolio reads as missing (404), admins included.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts import AccountsError, NotFound, PortfolioRepository
from stonks.accounts.coins import QUOTE_CURRENCIES, coin_quote, coin_settings, save_coin_settings
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.backtest.crypto_fees import exchange_fees, exchange_names
from stonks.production.coin_holdings import CoinHolding, adopt_coin, coin_holdings
from stonks.store.state import SqliteState


class CryptoFeesView(BaseModel):
    """The first-tier fees of one crypto exchange."""

    name: str
    label: str
    maker_bps: float
    taker_bps: float
    #: The smallest fee of an order, in the currency coins trade in (0: none).
    minimum: float
    #: The largest fee as a share of the order's value. It wins over the minimum.
    max_fraction: float | None
    #: The page the figures come from, and the day they were read.
    source: str
    checked: date


def crypto_fee_views() -> list[CryptoFeesView]:
    """Every exchange whose fees Stonks knows, by name."""
    names = CryptoFeesView.model_fields
    return [
        CryptoFeesView(**{k: v for k, v in dict(exchange_fees(n)).items() if k in names})
        for n in exchange_names()
    ]


class CoinHoldingView(BaseModel):
    ticker: str
    #: What the account held at the last sync, in coins.
    quantity: float
    #: The part strategies here may sell: bought by Stonks or handed over.
    managed: float
    #: The part of ``managed`` you handed over and can take back.
    adopted: float
    #: From outside: Stonks never sells it.
    outside: float
    price: float | None
    #: The currency of ``price``.
    currency: str


class PortfolioCoinsView(BaseModel):
    portfolio_id: str
    #: The connected exchange both choices follow. Null: you choose them.
    exchange: str | None
    connection_id: str | None
    #: The only currency its coins trade in. Null: any, as quoted here.
    quote_currency: str | None
    #: The exchange whose fees its coins pay in tests, plans and paper
    #: trading. Null: the highest fee among the exchanges planned.
    fee_exchange: str | None
    quote_currencies: list[str]
    fee_exchanges: list[CryptoFeesView]
    holdings: list[CoinHoldingView]
    #: When the holdings were read. Null: never, or a paper portfolio.
    holdings_at: UtcDatetime | None


class PortfolioCoinsUpdate(BaseModel):
    """Replaces both choices of a portfolio with no connected exchange."""

    model_config = ConfigDict(extra="forbid")

    quote_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    fee_exchange: str | None = Field(default=None, max_length=32)


class CoinHandover(BaseModel):
    """Hand an outside coin to the strategies (``adopt``), or take it back
    (``release``)."""

    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(min_length=1, max_length=64)
    quantity: float = Field(gt=0, allow_inf_nan=False)
    action: Literal["adopt", "release"]


class PortfolioCoinsService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def view(self, principal: Principal, portfolio_id: str) -> PortfolioCoinsView:
        require(principal, Permission.READ)
        with self._ctx.state() as state, _errors():
            PortfolioRepository(state).get(principal.scope, portfolio_id)
            return _view(state, portfolio_id)

    def update(
        self, principal: Principal, portfolio_id: str, body: PortfolioCoinsUpdate
    ) -> PortfolioCoinsView:
        with self._ctx.state() as state, _errors():
            _manage(state, principal, portfolio_id)
            save_coin_settings(
                state,
                principal.scope,
                portfolio_id,
                quote_currency=body.quote_currency,
                fee_route=body.fee_exchange,
                now=datetime.now(UTC),
            )
            return _view(state, portfolio_id)

    def hand_over(
        self, principal: Principal, portfolio_id: str, body: CoinHandover
    ) -> PortfolioCoinsView:
        with self._ctx.state() as state, _errors():
            _manage(state, principal, portfolio_id)
            adopt_coin(
                state,
                principal.scope,
                portfolio_id,
                body.ticker,
                body.quantity,
                datetime.now(UTC),
                release=body.action == "release",
            )
            return _view(state, portfolio_id)


def _manage(state: SqliteState, principal: Principal, portfolio_id: str) -> None:
    require(principal, Permission.PAPER_MANAGE)
    if PortfolioRepository(state).get(principal.scope, portfolio_id).kind == "broker":
        require(principal, Permission.PORTFOLIO_MANAGE)


def _view(state: SqliteState, portfolio_id: str) -> PortfolioCoinsView:
    chosen = coin_settings(state, portfolio_id)
    row = state.sql(
        "SELECT broker_connection_id, (SELECT taken_at FROM portfolio_snapshots s"
        "  WHERE s.portfolio_id = p.id AND s.source = 'sync'"
        "  ORDER BY s.as_of DESC, s.id DESC LIMIT 1) AS seen"
        " FROM portfolios p WHERE p.id = ?",
        [portfolio_id],
    )[0]
    at_exchange = chosen.exchange is not None
    held = coin_holdings(state, portfolio_id, datetime.now(UTC)) if at_exchange else []
    return PortfolioCoinsView(
        portfolio_id=portfolio_id,
        exchange=_display_name(chosen.exchange),
        connection_id=row["broker_connection_id"] if at_exchange else None,
        quote_currency=chosen.quote_currency,
        fee_exchange=chosen.fee_route,
        quote_currencies=list(QUOTE_CURRENCIES),
        fee_exchanges=crypto_fee_views(),
        holdings=[_holding(h) for h in held],
        holdings_at=row["seen"] if at_exchange else None,
    )


def _holding(h: CoinHolding) -> CoinHoldingView:
    return CoinHoldingView(
        ticker=h.ticker,
        quantity=h.quantity,
        managed=h.managed,
        adopted=h.adopted,
        outside=h.outside,
        price=h.price,
        currency=coin_quote(h.ticker) or "",
    )


def _display_name(exchange: str | None) -> str | None:
    if exchange is None:
        return None
    from stonks.execution.brokers.crypto.profiles.registry import exchange_profiles

    return exchange_profiles()[exchange].display_name


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except NotFound as exc:
        raise NotFoundError(str(exc)) from None
    except AccountsError as exc:
        raise ConflictError(str(exc)) from None
