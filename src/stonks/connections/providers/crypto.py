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
- **Currency.** One per connection, chosen when it is connected (EUR unless
  the trader chose another), kept as its account's currency.
- **Sync.** Cash in that currency and coins with their last price. Trades,
  deposits, withdrawals and rewards become activities (REQ-LEAD-COIN-17).
- **Trading** is off until ``[connections.crypto] trading = true``. An
  exchange account holds real money, so the stage guard lets buys out only
  at the Real money stages. A key that can withdraw stops every new order,
  and an exchange that left the EU register stops buys.

See ``docs/design/crypto-exchanges.md``.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, ClassVar, Self

from stonks.connections.base import (
    COIN_CURRENCY,
    AccountBalances,
    Activity,
    ActivityKind,
    BrokerConnection,
    Capability,
    CapabilityMissing,
    Credentials,
    ExternalAccount,
    ExternalPosition,
    KeyReading,
    ProviderAuthError,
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
from stonks.execution.brokers.crypto.profiles.base import ExchangeProfile, KeyInfo, Movement
from stonks.execution.brokers.crypto.profiles.registry import exchange_profiles
from stonks.execution.brokers.crypto.register import (
    buy_stop,
    check_register,
    is_fresh,
    last_reading,
)
from stonks.execution.brokers.crypto.symbols import ticker_of
from stonks.logging import get_logger

_log = get_logger("stonks.connections.crypto")

_KINDS: dict[str, ActivityKind] = {
    "deposit": "deposit",
    "withdrawal": "withdrawal",
    "reward": "interest",
}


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
        #: ``COIN_CURRENCY`` is what the trader chose for this connection.
        self._quote = str(context.extra.get(COIN_CURRENCY) or self._config.quote_currency)
        self._account = CryptoAccount(client, self._quote)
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
                currency=self._quote,
                institution=profile.entity.legal_name,
                number_mask=mask_number(ref),
            )
        ]

    def balances(self, account_id: str) -> AccountBalances:
        self._check(account_id)
        held = self._account.holdings()
        return AccountBalances(
            currency=self._quote,
            cash=held.cash,
            buying_power=held.free_cash,
            total_value=held.cash + self._account.value(held),
        )

    def positions(self, account_id: str) -> list[ExternalPosition]:
        self._check(account_id)
        held = self._account.holdings()
        quote = self._quote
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
        """The account's trades, and what else moved its cash and coins: a
        deposit, a withdrawal, a reward, a purchase with the exchange's own
        button. A key that may not read the account history leaves those out,
        and the connection page says which permission is missing."""
        self._check(account_id)
        start = datetime.combine(since, time.min, UTC)
        moved = self._movements(start)
        out: list[Activity] = []
        for trade in self._account.trades(since):
            act = _activity(account_id, trade, _coin_fees(moved))
            if act is not None:
                out.append(act)
        return [*out, *self._moved_activities(account_id, moved)]

    def _movements(self, since: datetime) -> list[Movement]:
        profile = self._client.profile
        if profile.movements_missing(self._inspect().reading.permissions):
            return []
        try:
            return profile.movements(self._client, since)
        except ProviderAuthError as exc:
            _log.warning("crypto.movements_refused", exchange=profile.name, error=str(exc))
            return []

    def _moved_activities(self, account_id: str, moved: list[Movement]) -> list[Activity]:
        out: list[Activity] = []
        swaps: dict[str, list[Movement]] = {}
        for m in moved:
            if m.kind == "swap":
                swaps.setdefault(m.group, []).append(m)
            elif m.kind != "trade":
                out.append(self._moved(account_id, m))
        for group in swaps.values():
            out += self._swapped(account_id, group)
        return sorted(out, key=lambda a: (a.trade_date or date.min, a.provider_activity_id))

    def _moved(self, account_id: str, m: Movement) -> Activity:
        """One change of cash or of a coin. A coin's value is its close that
        day. ``amount`` stays empty where the exchange has no such price."""
        kind = _KINDS.get(m.kind, "other")
        ticker = price = quantity = None
        amount: float | None = None
        currency = self._quote
        if m.asset == self._quote:
            amount = m.amount
        elif f"{m.asset}/{self._quote}" in self._client.markets():
            ticker, quantity = ticker_of(m.asset, self._quote), m.amount
            price = self._account.close_on(m.asset, m.at.date())
            amount = m.amount * price if price is not None else None
        else:
            quantity, currency = m.amount, m.asset
        if kind == "other":
            amount = None  # moved inside the exchange: no money came or went
        return Activity(
            provider_activity_id=f"ledger-{m.id}",
            account_id=account_id,
            kind=kind,
            trade_date=m.at.date(),
            raw_symbol=m.asset,
            ticker=ticker,
            quantity=quantity,
            price=price,
            amount=amount,
            currency=currency,
        )

    def _swapped(self, account_id: str, group: list[Movement]) -> list[Activity]:
        """A purchase or sale with the exchange's own button: cash one way,
        a coin the other. Anything else is kept as single changes."""
        cash = [m for m in group if m.asset == self._quote]
        coins = [m for m in group if m.asset != self._quote]
        listed = self._client.markets()
        if len(cash) != 1 or len(coins) != 1 or f"{coins[0].asset}/{self._quote}" not in listed:
            return [self._moved(account_id, m) for m in group]
        coin, money = coins[0], cash[0]
        if coin.amount * money.amount >= 0:
            return [self._moved(account_id, m) for m in group]
        return [
            Activity(
                provider_activity_id=f"ledger-{coin.id}",
                account_id=account_id,
                kind="trade",
                trade_date=coin.at.date(),
                raw_symbol=coin.asset,
                ticker=ticker_of(coin.asset, self._quote),
                quantity=coin.amount,
                price=abs(money.amount / coin.amount),
                amount=money.amount,
                fee=0.0,  # inside the price: the button shows no separate fee
                currency=self._quote,
            )
        ]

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


def _coin_fees(moved: list[Movement]) -> dict[str, tuple[str, float]]:
    """Trade id -> the coin its fee was taken in, and how much."""
    return {m.group: (m.asset, m.fee) for m in moved if m.kind == "trade" and m.fee > 0}


def _activity(
    account_id: str, trade: dict[str, Any], coin_fees: dict[str, tuple[str, float]]
) -> Activity | None:
    """A trade. A fee taken in the coin leaves the holding too, so the
    quantity is what the balance changed by, as in our own ledger."""
    trade_id, market, stamp = trade.get("id"), trade.get("symbol"), trade.get("timestamp")
    if not trade_id or not market or not stamp:
        return None
    base, _, quote = str(market).partition("/")
    quantity, price = float(trade.get("amount") or 0.0), float(trade.get("price") or 0.0)
    sold = trade.get("side") == "sell"
    cost = float(trade.get("cost") or quantity * price)
    fee = trade.get("fee") or {}
    paid = float(fee["cost"]) if fee.get("currency") == quote and fee.get("cost") else None
    taken_in, units = coin_fees.get(str(trade_id), ("", 0.0))
    if taken_in == base:
        paid = units * price
        quantity += units if sold else -units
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
        fee=paid,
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
