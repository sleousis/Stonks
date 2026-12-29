"""What Stonks knows about one crypto exchange.

A profile is the whole of an exchange in Stonks: its legal entity and the
EU register row that was checked, its key fields, the endpoints Stonks may
call there, and how to read what a key may do. The connection, the broker
and the checks are shared, so a new exchange is one module here
(REQ-LEAD-COIN-5).

An exchange with no checked entity cannot be registered, so it cannot be
connected (REQ-LEAD-COIN-7).
"""

from __future__ import annotations

import re
import uuid
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, ClassVar

from stonks.connections.base import KeyReading, RateLimit
from stonks.execution.brokers.base import LookupPlace

if TYPE_CHECKING:
    from stonks.execution.brokers.crypto.library import LibraryClient

#: Our client ids become the exchange's order reference in this namespace,
#: so the same order always carries the same reference.
ORDER_NAMESPACE = uuid.UUID("3f0f7a52-6a0e-4d0c-9d3c-5e8a3a9e2b11")

_LEI = re.compile(r"^[A-Z0-9]{18}[0-9]{2}$")


def valid_lei(lei: str) -> bool:
    """The ISO 17442 check digits of a legal entity identifier."""
    if not _LEI.match(lei):
        return False
    return int("".join(str(int(c, 36)) for c in lei)) % 97 == 1


@dataclass(frozen=True)
class RegisterEntry:
    """The legal entity behind an exchange and its row in the EU register of
    crypto firms, as a person read it on ``checked_on``."""

    legal_name: str
    #: The legal entity identifier: the row is found again by it.
    lei: str
    #: The country whose authority licensed it.
    home_state: str
    authority: str
    authorised_on: date
    #: When this entry was compared with the register.
    checked_on: date

    def problem(self) -> str | None:
        """Why this entry does not count as checked, or ``None``."""
        if not self.legal_name.strip():
            return "it names no legal entity"
        if not valid_lei(self.lei):
            return "its legal entity identifier is not valid"
        if len(self.home_state) != 2 or not self.authority.strip():
            return "it names no licensing authority"
        if self.checked_on < self.authorised_on:
            return "it was checked before the authorisation"
        return None


@dataclass(frozen=True)
class KeyInfo:
    reading: KeyReading
    #: A stable reference of the account behind the key, hashed before it is
    #: stored. ``None`` when the exchange did not answer.
    account_ref: str | None = None


class ExchangeProfile(ABC):
    """One exchange. Every attribute without a default must be set."""

    #: The provider name, set by ``register_exchange``.
    name: ClassVar[str]
    display_name: ClassVar[str]
    #: The exchange's class in the library.
    library_id: ClassVar[str]
    entity: ClassVar[RegisterEntry]
    #: What a person pastes -> the library's credential name.
    key_fields: ClassVar[Mapping[str, str]]
    #: The exchange's own page where keys are made and changed.
    keys_url: ClassVar[str]
    #: Every endpoint Stonks may call. Anything else is refused before it is
    #: signed, so no code path can withdraw or move funds.
    endpoints: ClassVar[frozenset[str]]
    #: The endpoints that place orders -> the fields an order may carry.
    #: Fields outside the list never leave the PC. There is no leverage or
    #: margin field in any list, so an order is always a spot order.
    order_fields: ClassVar[Mapping[str, frozenset[str]]]
    #: Request headers that sign a request. Any other header the library
    #: adds to a signed request is removed.
    signed_headers: ClassVar[frozenset[str]]
    rate_limit: ClassVar[RateLimit]
    #: The exchange's own error codes, picked out of an answer. Only they
    #: are shown, never the rest of the answer.
    error_codes: ClassVar[re.Pattern[str] | None] = None
    #: The exchange can say what a key may do. ``False`` only where it
    #: documents no way to ask: then the trader confirms in writing that
    #: withdrawal is off (REQ-LEAD-COIN-8).
    reports_permissions: ClassVar[bool] = True

    #: The exchange has a test account Stonks can practise in. ``False``:
    #: the practice stage takes the place of ``broker_paper``
    #: (REQ-LEAD-COIN-18).
    test_account: ClassVar[bool] = True
    #: The order fields that make the exchange check an order and place
    #: nothing. Empty: it has no such mode. The endpoint's ``order_fields``
    #: must list them, or no check gets out.
    check_only: ClassVar[Mapping[str, str]] = {}
    #: Where :meth:`find_order` looks at this exchange. A send with no
    #: answer is called never received only when it looked everywhere
    #: (REQ-LEAD-BRK-4), so a profile that says nothing keeps it unknown.
    lookup_covers: ClassVar[frozenset[LookupPlace]] = frozenset()

    @property
    def checks_orders(self) -> bool:
        return bool(self.check_only)

    @abstractmethod
    def inspect_key(self, client: LibraryClient) -> KeyInfo:
        """What the key may do and whose account it opens. A missing answer
        is the ``unanswered`` outcome, never a guess. A key the exchange
        refuses raises ``ProviderAuthError``."""

    def order_ref(self, client_id: str) -> str:
        """The exchange's client reference of our ``client_id``."""
        return str(uuid.uuid5(ORDER_NAMESPACE, client_id))

    def day_order(self, ends_at: datetime) -> dict[str, str] | None:
        """The order fields that end a limit order at ``ends_at``.
        ``None``: the exchange cannot, so Stonks sends it no such order."""
        return None

    def find_order(self, client: LibraryClient, ref: str) -> dict[str, Any] | None:
        """The order that carries ``ref``, working or done, as the library
        shapes it. ``None`` when the exchange has never seen it."""
        for method in ("fetch_open_orders", "fetch_closed_orders"):
            for order in client.read("order lookup", method, params={"clientOrderId": ref}):
                if order.get("clientOrderId") == ref:
                    return order
        return None

    def problem(self) -> str | None:
        """Why this profile cannot be used, or ``None``."""
        entity = self.entity.problem()
        if entity is not None:
            return entity
        if not self.keys_url.startswith("https://"):
            return "it links to no page for its keys"
        if not self.key_fields or not self.endpoints or not self.signed_headers:
            return "it names no key fields, endpoints or signed headers"
        if not set(self.order_fields) <= self.endpoints:
            return "it places orders through an endpoint it does not list"
        if any(not set(self.check_only) <= fields for fields in self.order_fields.values()):
            return "its check-only field is not among its order fields"
        return None
