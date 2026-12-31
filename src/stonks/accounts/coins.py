"""What a portfolio chose for its coins: the currency they trade in and the
exchange whose fees they pay (REQ-LEAD-COIN-1, -13).

- **At a connected crypto exchange** both follow the connection. The
  currency was chosen when it was connected (EUR unless the trader chose
  another) and is the account's own. The fees are the exchange's.
- **Any other portfolio** may choose both. With no currency chosen, a paper
  portfolio trades coins in whatever currency they are quoted in here, as
  before. With no exchange chosen its costs use the configured default,
  the highest taker fee among the planned routes.

The ``coin_currency`` risk rule and the exchange's broker hold orders to the
currency. :func:`coin_costs` puts the fees into a cost model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from stonks.accounts.audit import AuditLog
from stonks.accounts.models import AccountsError
from stonks.accounts.scope import Scope, owned_portfolio
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.backtest.costs import CostModelSettings

__all__ = [
    "QUOTE_CURRENCIES",
    "CoinSettings",
    "coin_costs",
    "coin_quote",
    "coin_settings",
    "exchange_of",
    "save_coin_settings",
]

#: What a portfolio may trade coins in. Money only: a stablecoin has no
#: official exchange rate, so a portfolio could not be valued in it.
QUOTE_CURRENCIES: tuple[str, ...] = ("EUR", "USD", "GBP", "CHF")

_COIN = re.compile(r"^[A-Z0-9]+-([A-Z0-9]+)\.CC$")


def coin_quote(ticker: str) -> str | None:
    """``EUR`` for ``BTC-EUR.CC``. ``None`` for anything but a coin."""
    match = _COIN.match(ticker)
    return match.group(1) if match else None


@dataclass(frozen=True)
class CoinSettings:
    #: The only currency coins trade in. ``None``: none was chosen.
    quote_currency: str | None
    #: The route in ``stonks.backtest.crypto_fees``. ``None``: none chosen.
    fee_route: str | None
    #: The connected crypto exchange both come from (its provider name).
    exchange: str | None = None


def exchange_of(state: SqliteState, portfolio_id: str) -> str | None:
    """The crypto exchange the portfolio mirrors an account at."""
    from stonks.execution.brokers.crypto.profiles.registry import exchange_profiles

    rows = state.sql(
        "SELECT c.provider FROM portfolios p JOIN broker_connections c"
        " ON c.id = p.broker_connection_id WHERE p.id = ?",
        [portfolio_id],
    )
    provider = str(rows[0]["provider"]) if rows else None
    return provider if provider in exchange_profiles() else None


def coin_settings(state: SqliteState, portfolio_id: str) -> CoinSettings:
    """What holds for the portfolio's coins now. A state DB from before
    migration 179 has no choices."""
    if not state.sql(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'portfolio_coin_settings'"
    ):
        return CoinSettings(None, None)
    exchange = exchange_of(state, portfolio_id)
    if exchange is not None:
        from stonks.backtest.crypto_fees import exchange_names

        rows = state.sql("SELECT base_currency FROM portfolios WHERE id = ?", [portfolio_id])
        return CoinSettings(
            str(rows[0]["base_currency"]).upper(),
            exchange if exchange in exchange_names() else None,
            exchange,
        )
    rows = state.sql(
        "SELECT quote_currency, fee_route FROM portfolio_coin_settings WHERE portfolio_id = ?",
        [portfolio_id],
    )
    if not rows:
        return CoinSettings(None, None)
    return CoinSettings(rows[0]["quote_currency"], rows[0]["fee_route"])


def save_coin_settings(
    state: SqliteState,
    scope: Scope,
    portfolio_id: str,
    *,
    quote_currency: str | None,
    fee_route: str | None,
    now: datetime,
) -> CoinSettings:
    """Keep the choice of one of the caller's portfolios. Refused for a
    connected exchange, whose own currency and fees hold. Coins already held
    in another currency stay, and can always be sold (P28)."""
    from stonks.backtest.crypto_fees import exchange_names

    owned_portfolio(state, scope, portfolio_id)
    if exchange_of(state, portfolio_id) is not None:
        raise AccountsError("this portfolio trades in its exchange's currency and pays its fees")
    if quote_currency is not None and quote_currency not in QUOTE_CURRENCIES:
        raise AccountsError(f"coins trade in one of {', '.join(QUOTE_CURRENCIES)}")
    if fee_route is not None and fee_route not in exchange_names():
        raise AccountsError(f"unknown exchange {fee_route!r}: choose from {exchange_names()}")
    before = coin_settings(state, portfolio_id)
    with state.transaction():
        state.execute(
            "INSERT INTO portfolio_coin_settings (portfolio_id, quote_currency, fee_route,"
            " updated_by, updated_at) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT (portfolio_id) DO UPDATE SET quote_currency = excluded.quote_currency,"
            " fee_route = excluded.fee_route, updated_by = excluded.updated_by,"
            " updated_at = excluded.updated_at",
            [portfolio_id, quote_currency, fee_route, scope.actor, now.isoformat()],
        )
        AuditLog(state).record(
            scope.actor,
            "portfolio.coin_settings",
            "portfolio",
            portfolio_id,
            portfolio_id=portfolio_id,
            details={
                "quote_currency": {"from": before.quote_currency, "to": quote_currency},
                "fee_route": {"from": before.fee_route, "to": fee_route},
            },
        )
    return coin_settings(state, portfolio_id)


def coin_costs(
    state: SqliteState, portfolio_id: str, costs: CostModelSettings | None
) -> CostModelSettings | None:
    """``costs`` with the fees of the portfolio's exchange for its coins.
    ``None`` (no cost model configured) and a portfolio with no exchange
    keep what they have."""
    if costs is None:
        return None
    route = coin_settings(state, portfolio_id).fee_route
    return costs if route is None else costs.for_crypto_exchange(route, base=costs)
