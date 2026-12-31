"""eToro instrument ids to our tickers, and back.

eToro names every instrument by a numeric ``instrumentId`` that never
changes, and advises fetching each id once and keeping the mapping (Find
Instrument ID guide). :class:`InstrumentCatalog` does that in memory for
the process: it asks ``/api/v2/market-data/instruments`` only for ids or
symbols it has not seen. That is the caching the guide asks for, not a copy
of eToro's data (the terms forbid bulk caching).

Only markets Stonks already maps are covered: stocks and ETFs on the
exchanges of ``execution.brokers.symbols`` and crypto against USD.
Currencies, indices and commodities trade only as CFDs at eToro and are
"not covered" (``ticker`` is ``None``, the holding keeps eToro's symbol).
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from stonks.execution.brokers.base import UnsupportedTickerError
from stonks.execution.brokers.etoro._json import integer, obj, rows
from stonks.execution.brokers.etoro.client import EtoroClient
from stonks.execution.brokers.etoro.rules import refuses_the_batch, reset_rules
from stonks.execution.brokers.symbols import to_canonical_ticker
from stonks.logging import get_logger

_log = get_logger("stonks.execution.brokers.etoro")

_BATCH = 100
#: Tickers in one search. Each may have a few spellings and match on several
#: exchanges, and the answer is one page of :data:`_BATCH`.
_TICKER_BATCH = 25

#: eToro instrument types -> our normalized asset types (others: not covered).
_KINDS: dict[str, str] = {"stocks": "equity", "etf": "etf", "crypto": "crypto"}

#: Words in eToro's exchange descriptions -> exchange codes ``symbols`` knows.
_EXCHANGE_WORDS: tuple[tuple[str, str], ...] = (
    ("NASDAQ", "NASDAQ"),
    ("NYSE", "NYSE"),
    ("NEW YORK", "NYSE"),
    ("LONDON", "LSE"),
    ("LSE", "LSE"),
    ("XETRA", "XETRA"),
    ("FRANKFURT", "XETRA"),
    ("TSX VENTURE", "TSXV"),
    ("TORONTO", "TSX"),
    ("TSX", "TSX"),
    ("ASX", "ASX"),
    ("AUSTRALIA", "ASX"),
)

#: Our ticker suffix -> the suffixes eToro's symbols may carry there.
_SYMBOL_SUFFIXES: dict[str, tuple[str, ...]] = {
    "US": ("",),
    "LSE": (".L",),
    "XETRA": (".DE",),
    "TO": (".TO",),
    "V": (".V",),
    "AU": (".AX", ".ASX"),
}


@dataclass(frozen=True)
class EtoroInstrument:
    id: int
    symbol: str
    type: str | None
    exchange: str | None
    name: str | None
    #: Our ticker, or ``None`` when Stonks does not cover it.
    ticker: str | None


def ticker_for(symbol: str, kind: str | None, exchange: str | None) -> str | None:
    """Our ticker for an eToro instrument, or ``None`` when not covered."""
    asset = _KINDS.get((kind or "").strip().lower())
    if asset is None or not symbol:
        return None
    if asset == "crypto":
        return to_canonical_ticker(symbol, asset_type="crypto", currency="USD")
    code = _exchange_code(exchange)
    if code is None:
        return None
    return to_canonical_ticker(symbol, exchange=code, asset_type=asset)


def _exchange_code(description: str | None) -> str | None:
    text = (description or "").strip().upper()
    if not text:
        return None
    for word, code in _EXCHANGE_WORDS:
        if word in text:
            return code
    return None


class InstrumentCatalog:
    """Instrument ids and tickers seen by this process, both ways."""

    def __init__(self, overrides: Mapping[str, int] | None = None) -> None:
        self._overrides = {k.strip().upper(): int(v) for k, v in (overrides or {}).items()}
        self._by_id: dict[int, EtoroInstrument] = {}
        self._by_ticker: dict[str, int] = {}
        self._exchanges: dict[int, str] | None = None
        self._lock = threading.Lock()

    def by_ids(self, client: EtoroClient, ids: Iterable[int]) -> dict[int, EtoroInstrument]:
        wanted = list(dict.fromkeys(int(i) for i in ids))
        with self._lock:
            missing = [i for i in wanted if i not in self._by_id]
        for start in range(0, len(missing), _BATCH):
            chunk = missing[start : start + _BATCH]
            rows = self._search(client, {"instrumentsIds": ",".join(str(i) for i in chunk)})
            found = {inst.id: inst for inst in self._to_instruments(client, rows)}
            with self._lock:
                for iid in chunk:
                    # an id eToro no longer lists stays "not covered"
                    self._keep(found.get(iid) or EtoroInstrument(iid, str(iid), None, None,
                                                                 None, None))  # fmt: skip
        with self._lock:
            return {i: self._by_id[i] for i in wanted}

    def resolve(self, client: EtoroClient, ticker: str) -> EtoroInstrument:
        """The instrument our ``ticker`` trades as, or
        :class:`UnsupportedTickerError`."""
        key = _key(ticker)
        found = self._known(key) or self._ask(client, [key]).get(key)
        if found is not None:
            return found
        if not _symbol_candidates(key):
            raise UnsupportedTickerError(f"{ticker} cannot be traded at eToro through Stonks")
        raise UnsupportedTickerError(f"eToro lists no instrument for {ticker}")

    def resolve_many(
        self, client: EtoroClient, tickers: Iterable[str]
    ) -> dict[str, EtoroInstrument]:
        """The instrument of each of ``tickers``, asked for in batches. One
        eToro does not list, or that cannot be read now, is left out."""
        keys = {t: _key(t) for t in tickers}
        found = {k: inst for k in set(keys.values()) if (inst := self._known(k)) is not None}
        missing = sorted(set(keys.values()) - set(found))
        for start in range(0, len(missing), _TICKER_BATCH):
            found |= self._ask_batch(client, missing[start : start + _TICKER_BATCH])
        return {t: found[k] for t, k in keys.items() if k in found}

    def _known(self, key: str) -> EtoroInstrument | None:
        """What this process has seen of ``key``. A pinned id counts only
        once it was read."""
        with self._lock:
            iid = self._overrides.get(key, self._by_ticker.get(key))
            inst = self._by_id.get(iid) if iid is not None else None
        return replace(inst, ticker=key) if inst is not None else None

    def _ask_batch(self, client: EtoroClient, keys: list[str]) -> dict[str, EtoroInstrument]:
        """:meth:`_ask` that never raises. A batch eToro turns down is asked
        one by one, so one ticker never costs the others theirs."""
        try:
            found = self._ask(client, keys)
        except Exception as exc:
            _log.info("etoro.instruments_unread", tickers=len(keys), error=type(exc).__name__)
            if len(keys) == 1 or not refuses_the_batch(exc):
                return {}
            found = {}
        if len(keys) > 1 and not found:
            for key in keys:
                found |= self._ask_batch(client, [key])
        return found

    def _ask(self, client: EtoroClient, keys: list[str]) -> dict[str, EtoroInstrument]:
        """The instruments of ``keys`` from one search (and one for the
        pinned ids among them)."""
        if pinned := [i for k in keys if (i := self._overrides.get(k)) is not None]:
            self.by_ids(client, pinned)
        symbols = [s for k in keys if k not in self._overrides for s in _symbol_candidates(k)]
        if symbols:
            rows = self._search(client, {"symbols": ",".join(symbols)})
            for inst in self._to_instruments(client, rows):
                with self._lock:
                    self._keep(inst)
        return {k: inst for k in keys if (inst := self._known(k)) is not None}

    # ---- plumbing ------------------------------------------------------------------------

    def _keep(self, inst: EtoroInstrument) -> None:
        self._by_id[inst.id] = inst
        if inst.ticker is not None:
            self._by_ticker.setdefault(inst.ticker, inst.id)

    def _search(self, client: EtoroClient, params: Mapping[str, str]) -> list[dict[str, Any]]:
        from stonks.connections.base import ProviderError

        try:
            data = client.get("instruments", "/api/v2/market-data/instruments",
                              {**params, "pageSize": _BATCH})  # fmt: skip
        except ProviderError as exc:
            if exc.status == 404:  # no instrument matched
                return []
            raise
        return rows(obj(data).get("results"))

    def _to_instruments(
        self, client: EtoroClient, found: list[dict[str, Any]]
    ) -> list[EtoroInstrument]:
        exchanges = self._exchange_names(client) if found else {}
        out: list[EtoroInstrument] = []
        for row in found:
            iid = integer(row.get("instrumentId"))
            if iid < 0:
                continue
            symbol = str(row.get("symbol") or iid)
            kind = row.get("type")
            exchange = exchanges.get(integer(row.get("exchangeId")))
            out.append(
                EtoroInstrument(
                    id=iid,
                    symbol=symbol,
                    type=str(kind) if kind else None,
                    exchange=exchange,
                    name=row.get("displayName"),
                    ticker=ticker_for(symbol, kind, exchange),
                )
            )
        return out

    def _exchange_names(self, client: EtoroClient) -> dict[int, str]:
        with self._lock:
            if self._exchanges is not None:
                return self._exchanges
        data = client.get("exchanges", "/api/v1/market-data/exchanges")
        names = {
            integer(r.get("exchangeID")): str(r.get("exchangeDescription") or "")
            for r in rows(obj(data).get("exchangeInfo"))
        }
        with self._lock:
            self._exchanges = names
        return names


def _key(ticker: str) -> str:
    return ticker.strip().upper()


def _symbol_candidates(ticker: str) -> list[str]:
    """The symbols eToro may list our ``ticker`` under."""
    base, _, suffix = ticker.rpartition(".")
    if not base:
        return []
    if suffix == "CC":
        coin, _, quote = base.partition("-")
        return [coin] if quote == "USD" and coin else []
    endings = _SYMBOL_SUFFIXES.get(suffix)
    if endings is None:
        return []
    variants = [base, base.replace("-", "."), base.replace("-", "")]
    out = [f"{v}{end}" for end in endings for v in variants]
    return list(dict.fromkeys(out))


_CATALOGS: dict[tuple[str, tuple[tuple[str, int], ...]], InstrumentCatalog] = {}
_CATALOGS_LOCK = threading.Lock()


def catalog_for(base_url: str, overrides: Mapping[str, int] | None = None) -> InstrumentCatalog:
    """The one catalog of an API base URL (and overrides) in this process."""
    key = (base_url.rstrip("/"), tuple(sorted((overrides or {}).items())))
    with _CATALOGS_LOCK:
        catalog = _CATALOGS.get(key)
        if catalog is None:
            catalog = _CATALOGS[key] = InstrumentCatalog(overrides)
        return catalog


def reset_catalogs() -> None:
    """Forget every mapping and trading rule (tests)."""
    with _CATALOGS_LOCK:
        _CATALOGS.clear()
    reset_rules()


__all__ = [
    "EtoroInstrument",
    "InstrumentCatalog",
    "catalog_for",
    "reset_catalogs",
    "ticker_for",
]
