"""Crypto exchanges as connections: one provider per exchange profile
(REQ-LEAD-COIN-5).

There is one class here, :class:`CryptoConnection`. Every profile in
``stonks.execution.brokers.crypto.profiles`` becomes a provider with the
profile's name, display name, key fields and limits, so a new exchange needs
no change in this module.

- **Keys.** The person makes a key at the exchange with the rights to read
  and trade and without the right to withdraw. The exchange is asked what
  the key may do before anything is stored, and again before every trading
  session and in the ``exchange_checks`` job.
- **Sync.** Cash in ``[connections.crypto] quote_currency`` and coins with
  their last price. Trades become activities.
- **Trading** is off until ``[connections.crypto] trading = true``. An
  exchange account holds real money, so the stage guard lets buys out only
  at the Real money stages. A key that can withdraw stops every new order,
  and an exchange that left the EU register stops buys.

See ``docs/design/crypto-exchanges.md``.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime, timedelta
from typing import Any, ClassVar, Self

from stonks.connections.base import (
    AccountBalances,
    Activity,
    BrokerConnection,
    Capability,
    CapabilityMissing,
    Credentials,
    ExternalAccount,
    ExternalPosition,
    KeyReading,
    ProviderContext,
    ProviderError,
    mask_number,
)
from stonks.connections.key_checks import order_stop, record_reading
from stonks.connections.registry import register_provider
from stonks.connections.settings import ConnectionsConfig
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.execution.brokers.crypto.account import CryptoAccount
from stonks.execution.brokers.crypto.broker import (
    ORDER_TYPES,
    CryptoBroker,
    crypto_stop_support,
)
from stonks.execution.brokers.crypto.library import LibraryClient
from stonks.execution.brokers.crypto.profiles.base import ExchangeProfile, KeyInfo
from stonks.execution.brokers.crypto.profiles.registry import exchange_profiles
from stonks.execution.brokers.crypto.register import (
    buy_stop,
    check_register,
    is_fresh,
    last_reading,
)
from stonks.execution.brokers.crypto.symbols import ticker_of


class CryptoConnection(BrokerConnection):
    """A person's key at one exchange. :attr:`profile` is set per exchange."""

    auth_flow = "api_key"
    profile: ClassVar[type[ExchangeProfile]]
    capabilities: ClassVar[frozenset[Capability]] = frozenset(
        {
            Capability.READ_BALANCES,
            Capability.READ_POSITIONS,
            Capability.READ_ACTIVITY,
            Capability.TRADE,
        }
    )

    def __init__(self, client: LibraryClient, context: ProviderContext) -> None:
        self._client = client
        self._context = context
        self._config = context.config.crypto
        self._account = CryptoAccount(client, self._config.quote_currency)
        self._info: KeyInfo | None = None
        self._handed_out = False

    @classmethod
    def capabilities_for(cls, config: ConnectionsConfig) -> frozenset[Capability]:
        """Trading only when ``[connections.crypto] trading`` is on."""
        if config.crypto.trading:
            return cls.capabilities
        return cls.capabilities - {Capability.TRADE}

    @classmethod
    def cash_currency(cls, config: ConnectionsConfig) -> str | None:
        return config.crypto.quote_currency

    @classmethod
    def no_trading_reason(cls, config: ConnectionsConfig) -> str:
        return (
            f"trading at {cls.display_name} is off:"
            " an admin sets [connections.crypto] trading = true"
        )

    @classmethod
    def open(cls, credentials: Credentials, context: ProviderContext) -> Self:
        profile = cls.profile()
        client = LibraryClient(
            profile,
            {field: credentials[field].strip() for field in profile.key_fields},
            timeout_seconds=context.config.crypto.timeout_seconds,
            transport=context.transport,
            limiter=context.limiter,
            connection_key=context.connection_id,
        )
        return cls(client, context)

    # ---- reads -----------------------------------------------------------------------

    def read_key(self) -> KeyReading:
        return self._inspect().reading

    def accounts(self) -> list[ExternalAccount]:
        profile = self._client.profile
        ref = self._inspect().account_ref
        if ref is None:
            raise ProviderError(f"{profile.display_name} did not say whose account this key opens")
        return [
            ExternalAccount(
                id=_account_id(profile.name, ref),
                name=profile.display_name,
                currency=self._config.quote_currency,
                institution=profile.entity.legal_name,
                number_mask=mask_number(ref),
            )
        ]

    def balances(self, account_id: str) -> AccountBalances:
        self._check(account_id)
        held = self._account.holdings()
        return AccountBalances(
            currency=self._config.quote_currency,
            cash=held.cash,
            buying_power=held.free_cash,
            total_value=held.cash + self._account.value(held),
        )

    def positions(self, account_id: str) -> list[ExternalPosition]:
        self._check(account_id)
        held = self._account.holdings()
        quote = self._config.quote_currency
        prices = self._account.prices(sorted(held.coins))
        out = [
            ExternalPosition(
                raw_symbol=coin,
                ticker=ticker_of(coin, quote),
                quantity=quantity,
                price=prices.get(coin),
                currency=quote,
            )
            for coin, quantity in sorted(held.coins.items())
        ]
        # another currency or a staked coin: shown by its own name, unpriced
        out += [
            ExternalPosition(raw_symbol=name, quantity=quantity)
            for name, quantity in sorted(held.other.items())
        ]
        return out

    def activities(self, account_id: str, since: date) -> list[Activity]:
        """The account's trades. Deposits, withdrawals and coin fees come
        with REQ-LEAD-COIN-12 and -17."""
        self._check(account_id)
        out: list[Activity] = []
        for trade in self._account.trades(since):
            act = _activity(account_id, trade)
            if act is not None:
                out.append(act)
        return out

    # ---- trading ---------------------------------------------------------------------

    def trader(self, account_id: str) -> CryptoBroker:
        if Capability.TRADE not in self.capabilities_for(self._context.config):
            raise CapabilityMissing(self.no_trading_reason(self._context.config))
        self._check(account_id)
        state = self._context.extra.get("state")
        broker = CryptoBroker(
            self._account, account_id=account_id, state=state, clock=_clock(self._context)
        )
        self._apply_stops(broker, state)
        self._handed_out = True
        return broker

    def close(self) -> None:
        """Release the connection, unless a trader still uses it (the trader
        closes it through ``close_broker``)."""
        if not self._handed_out:
            self._client.close()

    # ---- plumbing --------------------------------------------------------------------

    def _apply_stops(self, broker: CryptoBroker, state: Any) -> None:
        """Hold what the key check and the EU register do not allow
        (REQ-LEAD-COIN-7 to -9). Without the state database nothing can be
        checked, so nothing goes out."""
        profile = self._client.profile
        name = profile.display_name
        if state is None:
            broker.refuse_orders(f"the checks of the {name} key could not be read")
            return
        now = _clock(self._context).now()
        connection_id = self._context.connection_id
        record_reading(state, connection_id, self._inspect().reading, now)
        stop = order_stop(
            state,
            connection_id,
            name,
            now,
            timedelta(hours=self._config.key_check_max_age_hours),
        )
        if stop is not None and stop.every_order:
            broker.refuse_orders(stop.reason)
            return
        if stop is not None:
            broker.refuse_opens(stop.reason)
            return
        if not is_fresh(last_reading(state, profile.name), now, self._config):
            check_register(state, [profile], self._config, now, transport=self._context.transport)
        reason = buy_stop(state, profile, self._config, now)
        if reason is not None:
            broker.refuse_opens(reason)

    def _inspect(self) -> KeyInfo:
        if self._info is None:
            self._info = self._client.profile.inspect_key(self._client)
        return self._info

    def _check(self, account_id: str) -> None:
        """The key opens the account asked for. An exchange that did not say
        whose key it is cannot be checked here: the key itself is sealed to
        this connection."""
        ref = self._inspect().account_ref
        if ref is not None and _account_id(self._client.profile.name, ref) != account_id:
            raise ProviderError("this key opens another account", status=404)


def _account_id(exchange: str, ref: str) -> str:
    """A stable id that does not give the account reference away."""
    return f"{exchange}-{hashlib.sha256(ref.encode()).hexdigest()[:12]}"


def _clock(context: ProviderContext) -> Clock:
    return context.extra.get("clock") or SYSTEM_CLOCK


def _activity(account_id: str, trade: dict[str, Any]) -> Activity | None:
    trade_id, market, stamp = trade.get("id"), trade.get("symbol"), trade.get("timestamp")
    if not trade_id or not market or not stamp:
        return None
    base, _, quote = str(market).partition("/")
    quantity, price = float(trade.get("amount") or 0.0), float(trade.get("price") or 0.0)
    sold = trade.get("side") == "sell"
    cost = float(trade.get("cost") or quantity * price)
    fee = trade.get("fee") or {}
    in_quote = fee.get("currency") == quote and fee.get("cost") is not None
    return Activity(
        provider_activity_id=str(trade_id),
        account_id=account_id,
        kind="trade",
        trade_date=datetime.fromtimestamp(float(stamp) / 1000, UTC).date(),
        raw_symbol=base,
        ticker=ticker_of(base, quote),
        quantity=-quantity if sold else quantity,
        price=price,
        amount=cost if sold else -cost,
        fee=float(fee["cost"]) if in_quote else None,
        currency=quote,
    )


def _provider_for(name: str, profile: type[ExchangeProfile]) -> type[CryptoConnection]:
    return type(
        f"{profile.library_id.capitalize()}Connection",
        (CryptoConnection,),
        {
            "__module__": __name__,
            "__qualname__": f"{name}.CryptoConnection",
            "profile": profile,
            "display_name": profile.display_name,
            "credential_fields": tuple(profile.key_fields),
            "keys_url": profile.keys_url,
            "rate_limit": profile.rate_limit,
            "stop_support": crypto_stop_support(profile),
            "test_account": profile.test_account,
            "checked_orders": ORDER_TYPES if profile.check_only else (),
        },
    )


def register_exchanges() -> None:
    """One provider per checked exchange."""
    for name, profile in exchange_profiles().items():
        register_provider(name)(_provider_for(name, profile))


register_exchanges()
