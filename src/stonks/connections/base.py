"""The ``BrokerConnection`` seam: a user's read (later trade) link to a broker
or aggregator. Types here are ours; adapters translate vendor JSON into them
and vendor types never cross this module.

Two auth flows:

- ``api_key``: the user pastes keys (Alpaca). :meth:`BrokerConnection.open`
  takes them as :class:`Credentials`.
- ``portal``: the provider hosts the login (SnapTrade). The adapter also
  implements :class:`PortalFlow`: register a provider-side user, build the
  connection-portal URL, and later remove the user again.

See ``docs/design/accounts-and-modes.md`` section 6.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Self

from stonks.core.finite import finite_number
from stonks.ingest.redact import redact_secrets

if TYPE_CHECKING:  # pragma: no cover
    from stonks.connections.ratelimit import RateLimiter
    from stonks.connections.settings import ConnectionsConfig
    from stonks.core.protocols import Broker
    from stonks.execution.brokers.base import StopSupport


class Capability(StrEnum):
    READ_BALANCES = "read_balances"
    READ_POSITIONS = "read_positions"
    READ_ORDERS = "read_orders"
    READ_ACTIVITY = "read_activity"
    TRADE = "trade"
    SHORT = "short"
    OPTIONS = "options"

    @property
    def is_read(self) -> bool:
        return self.value.startswith("read_")


AuthFlow = Literal["api_key", "portal"]
ActivityKind = Literal[
    "trade", "dividend", "interest", "fee", "deposit", "withdrawal", "split", "other"
]
ACTIVITY_KINDS: frozenset[str] = frozenset(
    {"trade", "dividend", "interest", "fee", "deposit", "withdrawal", "split", "other"}
)


# ---- errors -----------------------------------------------------------------


class ConnectionsError(RuntimeError):
    """Base for broker-connection failures. Messages are safe to show and to
    log: they never contain credentials."""


class ProviderDisabled(ConnectionsError):
    """The provider is unknown or not in ``[connections].enabled_providers``."""


class ProviderNotConfigured(ConnectionsError):
    """The provider is enabled but its app-level settings are missing."""


class CapabilityMissing(ConnectionsError):
    """The provider doesn't offer what was asked (e.g. trading)."""


class ConnectionInUse(ConnectionsError):
    """The connection can't be removed yet: a portfolio that trades through
    it has working orders, waiting tickets or a live stage above
    ``sim_paper`` (REQ-EXEC-CONN-11). The message names each portfolio and
    the steps to take first."""


class KeyRefused(ConnectionsError):
    """The key can do more than Stonks accepts, or what it can do could not
    be read (REQ-LEAD-COIN-8). The message names what to change and where.
    Nothing is stored for a refused key."""


class ProviderError(ConnectionsError):
    """A provider call failed. ``retryable`` failures move the next sync
    (network, 5xx); non-retryable ones need attention."""

    retryable: bool = False

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class ProviderUnavailable(ProviderError):
    retryable = True


class ProviderAuthError(ProviderError):
    """Credentials were refused or revoked: the user has to reconnect."""


class UnknownGateway(ProviderError):
    """The connection names a gateway this install does not have."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status=404)


class KeyCannotTrade(ProviderError):
    """The connection's key works but may only read: trading needs a key
    with that permission."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status=403)


class RateLimited(ProviderError):
    """The provider (or our own limiter) said slow down."""

    retryable = True

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message, status=429)
        self.retry_after = retry_after


def readable(value: object, what: str) -> float | None:
    """A figure a sync cannot do without (cash, a holding's quantity), as a
    finite number. ``None`` only when the provider left it out. One that is
    there and cannot be read fails the read: it must not pass for zero."""
    number = finite_number(value)
    if number is None and value not in (None, ""):
        raise ProviderError(f"the provider sent {what} that is not a number")
    return number


# ---- credentials -------------------------------------------------------------


class Credentials:
    """String fields a provider needs (API keys, aggregator user secrets).
    Never printed: ``repr`` lists field names only. Only the sync worker and
    the connect flow open them."""

    __slots__ = ("_fields",)

    def __init__(self, fields: Mapping[str, str]) -> None:
        clean: dict[str, str] = {}
        for name, value in fields.items():
            if not isinstance(name, str) or not isinstance(value, str):
                raise ConnectionsError("credential fields must be strings")
            clean[name] = value
        self._fields = clean

    def __getitem__(self, name: str) -> str:
        try:
            return self._fields[name]
        except KeyError:
            raise ConnectionsError(f"credential field {name!r} is missing") from None

    def get(self, name: str, default: str | None = None) -> str | None:
        return self._fields.get(name, default)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._fields))

    def secret_values(self) -> list[str]:
        """Every value long enough to be a secret, for scrubbing error text."""
        return [v for v in self._fields.values() if len(v) >= 6]

    def redact(self, text: str) -> str:
        return redact_secrets(text, self.secret_values())

    def to_bytes(self) -> bytes:
        return json.dumps(self._fields, sort_keys=True).encode()

    @classmethod
    def from_bytes(cls, raw: bytes) -> Credentials:
        data = json.loads(raw.decode())
        if not isinstance(data, dict):
            raise ConnectionsError("stored credentials are malformed")
        return cls(data)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Credentials) and other._fields == self._fields

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f"Credentials(fields={list(self.names())!r})"


# ---- value types ---------------------------------------------------------------


#: The key in ``ProviderContext.extra`` of the currency a crypto exchange
#: connection trades coins in (REQ-LEAD-COIN-13).
COIN_CURRENCY = "coin_currency"


@dataclass(frozen=True)
class RateLimit:
    """Token buckets per provider: one shared by every connection of the app,
    one per connection."""

    per_minute: int
    per_connection_per_minute: int

    def __post_init__(self) -> None:
        if self.per_minute <= 0 or self.per_connection_per_minute <= 0:
            raise ValueError("rate limits must be positive")


@dataclass(frozen=True)
class ExternalAccount:
    id: str
    name: str
    currency: str = "USD"
    institution: str | None = None
    number_mask: str | None = None  # last 4 characters only, never the full number


@dataclass(frozen=True)
class AccountBalances:
    currency: str
    cash: float
    buying_power: float | None = None
    total_value: float | None = None  # provider's own total, when it reports one


@dataclass(frozen=True)
class ExternalPosition:
    """A holding as the provider reports it. ``ticker`` is our canonical
    ticker, or ``None`` when the symbol doesn't map ("not covered"); such
    holdings are kept with their raw symbol, never dropped."""

    raw_symbol: str
    quantity: float
    ticker: str | None = None
    price: float | None = None
    market_value: float | None = None
    currency: str | None = None
    description: str | None = None
    #: Cash in another currency than the account's own (:meth:`cash_in`),
    #: not an instrument that could not be recognised.
    is_cash: bool = False

    @classmethod
    def cash_in(cls, currency: str, amount: float) -> ExternalPosition:
        """Cash the account holds in ``currency`` beside its own, as a
        holding worth 1 a unit. Whoever adds it up converts it like any
        holding, or names the rate that is missing."""
        return cls(
            raw_symbol=f"{currency} cash",
            quantity=amount,
            price=1.0,
            market_value=amount,
            currency=currency,
            description=f"Cash in {currency}",
            is_cash=True,
        )

    @property
    def value(self) -> float | None:
        if self.market_value is not None:
            return self.market_value
        if self.price is not None:
            return self.price * self.quantity
        return None


@dataclass(frozen=True)
class Activity:
    provider_activity_id: str
    account_id: str
    kind: ActivityKind
    trade_date: date | None
    raw_symbol: str | None = None
    ticker: str | None = None
    quantity: float | None = None
    price: float | None = None
    amount: float | None = None
    fee: float | None = None
    currency: str | None = None
    settle_date: date | None = None
    description: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in ACTIVITY_KINDS:
            raise ValueError(f"unknown activity kind {self.kind!r}")
        if not self.provider_activity_id:
            raise ValueError("activities need the provider's id (for idempotent upserts)")


#: What asking for a key's permissions gave: ``ok`` (it cannot move money
#: out), ``withdraw`` (it can), ``unanswered`` (no answer), ``undocumented``
#: (the provider documents no way to ask).
KeyOutcome = Literal["ok", "withdraw", "unanswered", "undocumented"]


@dataclass(frozen=True)
class KeyReading:
    """What a key may do at the provider, as the provider reports it."""

    outcome: KeyOutcome
    #: Every permission the key holds, in the provider's own short names.
    permissions: tuple[str, ...] = ()
    #: The permissions to remove, as the provider's page calls them.
    remove: tuple[str, ...] = ()


@dataclass
class ProviderContext:
    """What an adapter gets besides credentials: app-level config, the
    shared rate limiter, the connection id it acts for, and an optional
    vendor transport (tests inject a mock here; nothing else does)."""

    config: ConnectionsConfig
    connection_id: str = ""
    limiter: RateLimiter | None = None
    transport: Any = None
    sleep: Callable[[float], None] | None = None
    extra: dict[str, Any] = field(default_factory=dict)


# ---- the seam -------------------------------------------------------------------


@dataclass(frozen=True)
class OwnPlan:
    """The broker's own recurring plan, which a person sets up at the broker
    (REQ-LEAD-BUY-9). It buys parts of a share the broker's API does not
    sell. Stonks never sends an order for it."""

    #: The smallest amount per instrument and date, in ``currency``.
    min_amount: float
    currency: str
    #: Which clients may use it, as the broker says.
    clients_of: str


class BrokerConnection(ABC):
    provider: ClassVar[str]
    display_name: ClassVar[str]
    auth_flow: ClassVar[AuthFlow]
    capabilities: ClassVar[frozenset[Capability]]
    rate_limit: ClassVar[RateLimit]
    #: For ``api_key`` flows: the fields a user supplies.
    credential_fields: ClassVar[tuple[str, ...]] = ()
    #: The provider offers paper (simulated money) accounts.
    has_paper: ClassVar[bool] = False
    #: Trading needs a gateway on the server (IBKR's IB Gateway).
    needs_gateway: ClassVar[bool] = False
    #: The provider's page where keys are made and changed, when its keys
    #: are checked for the right to withdraw (crypto exchanges).
    keys_url: ClassVar[str | None] = None
    #: Whether a protective stop can wait at this broker: the word of the
    #: ``Broker`` that :meth:`trader` returns (REQ-EXEC-DOWN-10). Every
    #: provider with :attr:`Capability.TRADE` sets it, so the going-live
    #: check can ask without opening the account.
    stop_support: ClassVar[StopSupport | None] = None
    #: The broker's own recurring plan, when it buys parts of a share that
    #: its API does not sell (REQ-LEAD-BUY-9).
    own_plan: ClassVar[OwnPlan | None] = None
    #: The broker's API sells whole shares only, so only the person can sell
    #: a part below one share, at the broker (REQ-LEAD-BUY-10).
    whole_shares_only: ClassVar[bool] = False

    #: The broker has a paper or test account. ``False`` only at an exchange
    #: that has none: the practice stage then takes the place of
    #: ``broker_paper`` (REQ-EXEC-STAGE-1, owner decision LEAD24).
    test_account: ClassVar[bool] = True
    #: The order types the exchange can check without placing them, each of
    #: which has to pass before real money there. Empty: it has no such mode.
    checked_orders: ClassVar[tuple[str, ...]] = ()

    @classmethod
    @abstractmethod
    def open(cls, credentials: Credentials, context: ProviderContext) -> Self:
        """An adapter bound to one connection's credentials."""

    @classmethod  # noqa: B027 - optional hook, not abstract
    def check_configured(cls, config: ConnectionsConfig) -> None:
        """Raise :class:`ProviderNotConfigured` when app-level settings are
        missing. API-key providers need none."""

    @classmethod  # noqa: B027 - optional hook, not abstract
    def check_access(
        cls, credentials: Credentials, config: ConnectionsConfig, user_id: str | None
    ) -> None:
        """Raise :class:`ProviderError` when ``user_id`` may not use what the
        credentials name (another person's gateway). Called before every
        connect, sync and trade."""

    @classmethod
    def capabilities_for(cls, config: ConnectionsConfig) -> frozenset[Capability]:
        """What the provider offers under ``config``: its
        :attr:`capabilities`, less any an app setting turns off (eToro's
        trading is off until ``[connections.etoro] trading`` is on)."""
        return cls.capabilities

    @classmethod
    def cash_currency(cls, config: ConnectionsConfig) -> str | None:
        """The one currency its accounts trade in for Stonks, when it has
        one (a crypto exchange). ``None``: the account says."""
        return None

    @classmethod
    def no_trading_reason(cls, config: ConnectionsConfig) -> str:
        """Why it places no orders under ``config``, when trading is not
        among :meth:`capabilities_for`."""
        return f"{cls.display_name} does not place orders here"

    @classmethod
    def supports(cls, capability: Capability) -> bool:
        return capability in cls.capabilities

    @classmethod
    def require(cls, capability: Capability) -> None:
        if capability not in cls.capabilities:
            raise CapabilityMissing(f"{cls.provider} does not offer {capability.value}")

    def read_key(self) -> KeyReading | None:
        """What this connection's key may do. ``None``: the provider's keys
        are not checked (a broker whose API cannot move money out). Never
        raises for a missing answer: that is the ``unanswered`` outcome."""
        return None

    @abstractmethod
    def accounts(self) -> list[ExternalAccount]: ...

    @abstractmethod
    def balances(self, account_id: str) -> AccountBalances: ...

    @abstractmethod
    def positions(self, account_id: str) -> list[ExternalPosition]: ...

    def orders(self, account_id: str, since: datetime) -> list[Any]:
        self.require(Capability.READ_ORDERS)
        raise NotImplementedError  # pragma: no cover

    def activities(self, account_id: str, since: date) -> list[Activity]:
        self.require(Capability.READ_ACTIVITY)
        raise NotImplementedError  # pragma: no cover

    def trader(self, account_id: str) -> Broker:
        """A ``Broker`` placing orders in this account; only with
        :attr:`Capability.TRADE` (step S6 wires it into the tick)."""
        self.require(Capability.TRADE)
        raise NotImplementedError  # pragma: no cover

    def close(self) -> None:  # noqa: B027 - optional hook
        """Release network resources."""


class PortalFlow(ABC):
    """Hosted-login providers (OAuth or an aggregator's connection portal)."""

    @classmethod
    @abstractmethod
    def register_user(cls, context: ProviderContext, external_user_id: str) -> Credentials:
        """Create the provider-side user; returns the credentials to seal."""

    @classmethod
    @abstractmethod
    def portal_url(
        cls,
        context: ProviderContext,
        external_user_id: str,
        credentials: Credentials,
        redirect_uri: str,
    ) -> str:
        """A one-time URL where the user logs into their broker (read-only)."""

    @classmethod
    @abstractmethod
    def unregister_user(
        cls, context: ProviderContext, external_user_id: str, credentials: Credentials
    ) -> None:
        """Remove the provider-side user and every authorization it holds."""


def mask_number(number: str | None) -> str | None:
    """Last four characters of an account number, never more."""
    if not number:
        return None
    tail = str(number).strip()[-4:]
    return f"…{tail}" if tail else None


def first_str(values: Iterable[Any]) -> str | None:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None
