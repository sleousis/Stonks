"""What an exchange account holds: cash in its quote currency and coins."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from typing import Any

from stonks.connections.base import ProviderUnavailable
from stonks.execution.brokers.crypto.library import LibraryClient

#: Smaller amounts are dust left by rounding at the exchange.
_DUST = 1e-9


@dataclass(frozen=True)
class Holdings:
    #: The quote currency, orders included.
    cash: float
    #: The part no open order holds.
    free_cash: float
    #: Coin -> quantity, for coins that trade in the quote currency.
    coins: dict[str, float] = field(default_factory=dict[str, float])
    #: Everything else (another currency, a staked coin) by its own name.
    other: dict[str, float] = field(default_factory=dict[str, float])


class CryptoAccount:
    def __init__(self, client: LibraryClient, quote: str) -> None:
        self.client = client
        self.quote = quote

    def holdings(self) -> Holdings:
        balance: Mapping[str, Any] = self.client.read("balance", "fetch_balance")
        total: Mapping[str, Any] = balance.get("total") or {}
        free: Mapping[str, Any] = balance.get("free") or {}
        markets = self.client.markets()
        coins: dict[str, float] = {}
        other: dict[str, float] = {}
        for name, amount in total.items():
            quantity = float(amount or 0.0)
            if name == self.quote or abs(quantity) <= _DUST:
                continue
            (coins if f"{name}/{self.quote}" in markets else other)[name] = quantity
        cash = float(total.get(self.quote) or 0.0)
        return Holdings(
            cash=cash, free_cash=float(free.get(self.quote, cash) or 0.0), coins=coins, other=other
        )

    def tickers(self, markets: Sequence[str]) -> dict[str, Mapping[str, Any]]:
        """The latest prices of ``markets``, by market."""
        if not markets:
            return {}
        found = self.client.read("prices", "fetch_tickers", list(markets))
        return {m: found[m] for m in markets if m in found}

    def prices(self, coins: Sequence[str]) -> dict[str, float]:
        """The last price of each coin in the quote currency."""
        rows = self.tickers([f"{c}/{self.quote}" for c in coins])
        out: dict[str, float] = {}
        for market, row in rows.items():
            last = row.get("last") or row.get("close")
            if last:
                out[market.partition("/")[0]] = float(last)
        return out

    def close_on(self, coin: str, day: date) -> float | None:
        """The coin's close on ``day`` in the quote currency, ``None`` when
        the exchange has none."""
        start = int(datetime.combine(day, time.min, tzinfo=UTC).timestamp() * 1000)
        rows = self.client.read(
            "daily prices", "fetch_ohlcv", f"{coin}/{self.quote}", "1d", since=start, limit=2
        )
        return next((float(r[4]) for r in rows if r[0] == start and r[4]), None)

    def value(self, held: Holdings) -> float:
        """The coins at their last price. A missing price is an error, never
        a zero: a value that is too low looks like a loss."""
        prices = self.prices(sorted(held.coins))
        missing = sorted(set(held.coins) - set(prices))
        if missing:
            raise ProviderUnavailable(f"no price for {', '.join(missing)} right now")
        return sum(q * prices[coin] for coin, q in held.coins.items())

    def trades(self, since: date) -> list[dict[str, Any]]:
        start = datetime.combine(since, time.min, tzinfo=UTC)
        return self.client.read(
            "trade history", "fetch_my_trades", since=int(start.timestamp() * 1000)
        )
