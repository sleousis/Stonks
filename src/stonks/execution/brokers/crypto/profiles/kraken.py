"""Kraken spot, the first crypto exchange (decision LEAD6).

Contracts with people in the EU are with Payward Europe Solutions Limited in
Ireland. Its row in ESMA's register of crypto firms names the exchange of
coins for money, the execution of orders and custody. The official API pages
are at https://docs.kraken.com.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, ClassVar, cast

from stonks.connections.base import KeyReading, ProviderAuthError, ProviderError, RateLimit
from stonks.execution.brokers.base import LOOKUP_PLACES, LookupPlace
from stonks.execution.brokers.crypto.profiles.base import ExchangeProfile, KeyInfo, RegisterEntry
from stonks.execution.brokers.crypto.profiles.registry import register_exchange

if TYPE_CHECKING:
    from stonks.execution.brokers.crypto.library import LibraryClient

#: Permissions that move money out, or prepare it, in the words of Kraken's
#: key page. ``GetApiKeyInfo`` lists the short names.
MOVES_MONEY_OUT: dict[str, str] = {
    "withdraw-funds": "Funds permissions: Withdraw",
    "add-withdraw-address": "Add withdrawal addresses",
    "update-withdraw-address": "Update withdrawal addresses",
}


@register_exchange("kraken")
class KrakenProfile(ExchangeProfile):
    display_name: ClassVar[str] = "Kraken"
    library_id: ClassVar[str] = "kraken"
    entity: ClassVar[RegisterEntry] = RegisterEntry(
        legal_name="Payward Europe Solutions Limited",
        lei="254900641D8KNHUZYX24",
        home_state="IE",
        authority="Central Bank of Ireland (CBI)",
        authorised_on=date(2025, 6, 25),
        checked_on=date(2026, 12, 25),
    )
    key_fields: ClassVar[Mapping[str, str]] = {"api_key": "apiKey", "private_key": "secret"}
    keys_url: ClassVar[str] = "https://www.kraken.com/u/security/api"
    endpoints: ClassVar[frozenset[str]] = frozenset(
        {
            "Assets",
            "AssetPairs",
            "Ticker",
            "GetApiKeyInfo",
            "BalanceEx",
            "OpenOrders",
            "ClosedOrders",
            "TradesHistory",
            "AddOrder",
            "CancelOrder",
        }
    )
    order_fields: ClassVar[Mapping[str, frozenset[str]]] = {
        "AddOrder": frozenset(
            {
                "pair",
                "type",
                "ordertype",
                "volume",
                "price",
                "cl_ord_id",
                "timeinforce",
                "expiretm",
                "validate",
            }
        )
    }
    #: Kraken spot has no test account, and ``validate`` checks an order
    #: without placing it.
    test_account: ClassVar[bool] = False
    check_only: ClassVar[Mapping[str, str]] = {"validate": "true"}
    #: ``OpenOrders`` and ``ClosedOrders`` both take our reference, and an
    #: order that filled is in one of them with what it filled.
    lookup_covers: ClassVar[frozenset[LookupPlace]] = frozenset(LOOKUP_PLACES)
    signed_headers: ClassVar[frozenset[str]] = frozenset({"API-Key", "API-Sign"})
    #: A starter account may hold 15 calls and wins one back every 3 seconds.
    rate_limit: ClassVar[RateLimit] = RateLimit(per_minute=600, per_connection_per_minute=15)
    error_codes: ClassVar[re.Pattern[str] | None] = re.compile(
        r"E[A-Z][A-Za-z]+:[A-Za-z][A-Za-z0-9 _]{1,60}"
    )

    def inspect_key(self, client: LibraryClient) -> KeyInfo:
        """``GetApiKeyInfo`` needs no permission of its own, so every key can
        answer it."""
        try:
            answer = client.read("key check", "privatePostGetApiKeyInfo")
        except ProviderAuthError:
            raise  # the key itself is wrong: say that instead
        except ProviderError:
            return KeyInfo(KeyReading("unanswered"))
        info = cast("dict[str, Any]", answer.get("result") or {})
        ref = str(info.get("iban") or info.get("api_key") or "").replace(" ", "") or None
        listed = info.get("permissions")
        if not isinstance(listed, list) or not listed:
            return KeyInfo(KeyReading("unanswered"), ref)
        names = tuple(sorted(str(p) for p in cast("list[object]", listed)))
        remove = tuple(MOVES_MONEY_OUT[p] for p in names if p in MOVES_MONEY_OUT)
        # a permission Kraken adds later that names a withdrawal counts too
        remove += tuple(p for p in names if "withdraw" in p and p not in MOVES_MONEY_OUT)
        return KeyInfo(KeyReading("withdraw" if remove else "ok", names, remove), ref)

    def day_order(self, ends_at: datetime) -> dict[str, str] | None:
        return {"timeInForce": "GTD", "expiretm": str(int(ends_at.timestamp()))}
