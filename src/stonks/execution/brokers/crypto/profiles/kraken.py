"""Kraken spot, the first crypto exchange (decision LEAD6).

Contracts with people in the EU are with Payward Europe Solutions Limited in
Ireland. Its row in ESMA's register of crypto firms names the exchange of
coins for money, the execution of orders and custody. The official API pages
are at https://docs.kraken.com.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, ClassVar, cast

from stonks.connections.base import (
    KeyReading,
    ProviderAuthError,
    ProviderError,
    ProviderUnavailable,
    RateLimit,
)
from stonks.execution.brokers.base import LOOKUP_PLACES, LookupPlace, MarketStatus
from stonks.execution.brokers.crypto.profiles.base import (
    ExchangeProfile,
    KeyInfo,
    Movement,
    OrderFee,
    RegisterEntry,
)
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

#: What ``SystemStatus`` and a pair's ``status`` say. A word Kraken adds
#: later is not in here, so it never counts as open.
SYSTEM_STATES: dict[str, MarketStatus] = {
    "online": "open",
    "maintenance": "maintenance",
    "cancel_only": "cancel_only",
    "post_only": "post_only",
    "limit_only": "limit_only",
}
PAIR_STATES: dict[str, MarketStatus] = {
    "online": "open",
    "cancel_only": "cancel_only",
    "post_only": "post_only",
    "limit_only": "limit_only",
    "reduce_only": "sell_only",
}
#: Kraken's ledger types. A word it adds later is kept as ``other``.
MOVEMENTS: dict[str, Any] = {
    "trade": "trade",
    "deposit": "deposit",
    "withdrawal": "withdrawal",
    "staking": "reward",
    "reward": "reward",
    "dividend": "reward",
    "credit": "reward",
    "spend": "swap",
    "receive": "swap",
    "transfer": "transfer",
}
#: The most ledger pages one read asks for, 50 entries each.
_LEDGER_PAGES = 200


def _ledger(
    client: LibraryClient, since: datetime, kind: str
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Every ledger entry since ``since``, newest first."""
    seen: set[str] = set()
    for _ in range(_LEDGER_PAGES):
        answer = client.read(
            "account history",
            "privatePostLedgers",
            {"type": kind, "start": str(int(since.timestamp())), "ofs": str(len(seen))},
        )
        rows = cast("dict[str, Any]", (answer.get("result") or {}).get("ledger") or {})
        new = {k: r for k, r in rows.items() if k not in seen}
        yield from new.items()
        seen |= set(new)
        count = int(cast("dict[str, Any]", answer.get("result") or {}).get("count") or 0)
        if not new or len(seen) >= count:
            return
    raise ProviderUnavailable("Kraken lists more account history than one read can take")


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
            "SystemStatus",
            "OHLC",
            "Ticker",
            "GetApiKeyInfo",
            "BalanceEx",
            "OpenOrders",
            "ClosedOrders",
            "TradesHistory",
            "Ledgers",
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
                "oflags",
                "validate",
            }
        )
    }
    #: Kraken spot has no test account, and ``validate`` checks an order
    #: without placing it.
    test_account: ClassVar[bool] = False
    check_only: ClassVar[Mapping[str, str]] = {"validate": "true"}
    #: Kraken takes the fee of a sale in the coin unless told otherwise.
    order_extras: ClassVar[Mapping[str, str]] = {"oflags": "fciq"}
    movements_permission: ClassVar[str | None] = "Query ledger entries"
    movements_key: ClassVar[str | None] = "query-ledger"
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

    def market_states(
        self, client: LibraryClient, markets: Sequence[str]
    ) -> dict[str, MarketStatus]:
        """The state of the whole exchange counts first, then each pair's."""
        answer = client.read("exchange status", "publicGetSystemStatus")
        word = str(cast("dict[str, Any]", answer.get("result") or {}).get("status") or "")
        whole = SYSTEM_STATES.get(word, "unread")
        if whole != "open":
            return dict.fromkeys(markets, whole)
        listed = client.markets()
        ids = {str(listed[m]["id"]): m for m in markets if m in listed}
        out: dict[str, MarketStatus] = dict.fromkeys(markets, "unread")
        if ids:
            answer = client.read(
                "market status", "publicGetAssetPairs", {"pair": ",".join(sorted(ids))}
            )
            for pair, row in cast("dict[str, Any]", answer.get("result") or {}).items():
                if pair in ids:
                    out[ids[pair]] = PAIR_STATES.get(str(row.get("status") or ""), "unread")
        return out

    def order_fee(self, client: LibraryClient, order: Mapping[str, Any]) -> OrderFee:
        """Kraken states an order's fee in the quote currency either way.
        Where it took the fee in the coin, only the ledger says how much."""
        info = cast("dict[str, Any]", order.get("info") or {})
        money = float(info.get("fee") or 0.0)
        if "fcib" not in str(info.get("oflags") or "").split(","):
            return OrderFee(money)
        coin = str(order.get("symbol") or "").partition("/")[0]
        average = float(order.get("average") or 0.0)
        filled = float(order.get("filled") or 0.0)
        if filled <= 0 or average <= 0:
            return OrderFee()
        trades = set(cast("list[str]", info.get("trades") or ()))
        since = datetime.fromtimestamp(float(info.get("opentm") or 0.0), UTC)
        try:
            rows = [r for _, r in _ledger(client, since, "trade") if r.get("refid") in trades]
        except ProviderAuthError:
            # the key may not read the ledger: the fee at the fill price
            return OrderFee(money, round(money / average, 10))
        if not trades or {r.get("refid") for r in rows} != trades:
            raise ProviderUnavailable("Kraken has not listed the fee of this order yet")
        units = sum(float(r.get("fee") or 0.0) for r in rows if client.coin(r["asset"]) == coin)
        paid = sum(float(r.get("fee") or 0.0) for r in rows if client.coin(r["asset"]) != coin)
        return OrderFee(paid + units * average, units)

    def find_order(self, client: LibraryClient, ref: str) -> dict[str, Any] | None:
        for method in ("fetch_open_orders", "fetch_closed_orders"):
            params = {"clientOrderId": ref, "trades": "true"}
            for order in client.read("order lookup", method, params=params):
                if order.get("clientOrderId") == ref:
                    return order
        return None

    def movements(self, client: LibraryClient, since: datetime) -> list[Movement]:
        out: list[Movement] = []
        for key, row in _ledger(client, since, "all"):
            kind = MOVEMENTS.get(str(row.get("type") or ""), "other")
            fee = float(row.get("fee") or 0.0)
            if kind == "trade" and fee <= 0:
                continue
            out.append(
                Movement(
                    id=key,
                    group=str(row.get("refid") or key),
                    kind=kind,
                    asset=client.coin(str(row["asset"])),
                    amount=float(row.get("amount") or 0.0) - fee,
                    fee=fee,
                    at=datetime.fromtimestamp(float(row["time"]), UTC),
                )
            )
        return sorted(out, key=lambda m: (m.at, m.id))

    def day_order(self, ends_at: datetime) -> dict[str, str] | None:
        return {"timeInForce": "GTD", "expiretm": str(int(ends_at.timestamp()))}
