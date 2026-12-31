"""IBKR Activity Statement in CSV (REQ-BOOKS-IMP-12).

The Activity Statement holds history from before a broker connection
existed. Its CSV is one file of many sections. Every line starts with the
section's name and ``Header`` (the section's column names, which can change
inside a section), ``Data``, ``SubTotal`` or ``Total``::

    Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,Date/Time,...
    Trades,Data,Order,Stocks,USD,AAPL,"2025-01-02, 10:30:00",10,180.5,...

What becomes an activity:

- **Trades** of stocks and ETFs (``Order`` lines): quantity (sells
  negative), the trade price, the commission as the fee, and the cash
  effect (proceeds plus commission) as the amount, in the trade currency.
  Forex conversions and other asset classes (options, futures) are left out
  with the reason.
- **Deposits & Withdrawals**, **Dividends**, **Withholding Tax** (as a
  negative dividend line, so the tax export reads it as withholding),
  **Fees** and **Interest**.

Instruments come by ISIN from the ``Financial Instrument Information``
section, with the listing exchange and the trade currency, and map to our
tickers through the lake. A row a broker sync already brought is matched by
what it says (``stonks.connections.activity_match``) and not doubled.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from stonks.connections.base import Activity
from stonks.connections.statement_csv import MAX_ROWS, ParsedRow, StatementError
from stonks.connections.statement_presets.base import (
    InstrumentResolver,
    Listing,
    PresetParse,
    StatementPreset,
)
from stonks.connections.statement_presets.registry import register_preset
from stonks.execution.brokers.ibkr.contracts import suffix_for_exchange

_FIRST = ["Statement", "Header", "Field Name", "Field Value"]
_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_DESCRIBED = re.compile(r"^\s*([A-Z0-9.\- ]+?)\s*\(([A-Z]{2}[A-Z0-9]{9}[0-9])\)")
_EQUITY = {"Stocks", "ETFs", "Equities"}


class _Skip(Exception):
    pass


Read = dict[str, object]


@dataclass(frozen=True)
class _Instrument:
    isin: str
    suffix: str | None


Reader = Callable[[dict[str, str], dict[str, _Instrument]], Read]


def _number(text: str) -> float | None:
    cleaned = text.strip().replace(",", "")
    if not cleaned or cleaned == "--":
        return None
    try:
        return float(cleaned)
    except ValueError:
        raise _Skip(f"{text!r} is not a number") from None


def _day(text: str) -> date:
    value = text.strip()[:10]
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise _Skip(f"date {text!r} is not an IBKR date (year-month-day)") from None


def _digest(parts: Sequence[object], seen: Counter[str]) -> str:
    key = "|".join(str(p) for p in parts)
    seen[key] += 1
    return hashlib.sha256(f"{key}|{seen[key]}".encode()).hexdigest()[:24]


def _lines(text: str) -> list[list[str]]:
    body = text.lstrip("﻿")
    rows = list(csv.reader(io.StringIO(body)))
    if len(rows) > MAX_ROWS:
        raise StatementError(f"a statement may hold at most {MAX_ROWS} rows")
    return rows


@register_preset
class IbkrActivityStatement(StatementPreset):
    id = "ibkr_activity"
    broker = "Interactive Brokers"
    label = "Activity Statement"
    kind = "activities"
    how_to_export = (
        "In the IBKR Portal open Performance & Reports, then Statements. Run the Activity "
        "statement for the dates you need, choose CSV as the format and download it."
    )

    def detect(self, headers: Sequence[str]) -> str | None:
        return "en" if [h.strip() for h in headers[:4]] == _FIRST else None

    def parse(self, text: str, resolver: InstrumentResolver) -> PresetParse:
        lines = _lines(text)
        if not lines or [c.strip() for c in lines[0][:4]] != _FIRST:
            raise StatementError("this is not an IBKR Activity Statement in CSV")
        instruments = _instruments(lines)
        reads: list[tuple[int, Read | None, str | None]] = []
        headers: dict[str, list[str]] = {}
        # some statements also list the executions of each order
        orders = any(_is_order(row) for row in lines)
        for n, row in enumerate(lines, start=1):
            if len(row) < 2:
                continue
            section, what = row[0].strip(), row[1].strip()
            if what == "Header":
                headers[section] = [c.strip() for c in row[2:]]
                continue
            if what != "Data" or section not in _READERS:
                continue
            cells = dict(zip(headers.get(section, []), (c.strip() for c in row[2:]), strict=False))
            if cells.get("Currency", "").startswith("Total"):
                continue
            if orders and section == "Trades" and cells.get("DataDiscriminator") == "Trade":
                reads.append((n, None, "an execution repeats a part of its order"))
                continue
            try:
                read = _READERS[section](cells, instruments)
            except _Skip as skip:
                reads.append((n, None, str(skip)))
                continue
            if read is not None:
                reads.append((n, read, None))
        if not reads:
            raise StatementError("the statement has no trades, cash moves or dividends to read")
        listings = {
            li for _, r, _ in reads if r is not None and isinstance(li := r.get("listing"), Listing)
        }
        tickers = resolver.resolve(sorted(listings, key=lambda li: (li.isin, str(li.suffix))))
        out = PresetParse(preset=self.id, kind="activities", locale="en")
        seen: Counter[str] = Counter()
        for n, read, reason in reads:
            if read is None:
                out.rows.append(ParsedRow(n, None, reason))
                continue
            listing = read.get("listing")
            ticker = tickers.get(listing) if isinstance(listing, Listing) else None
            if ticker is None and isinstance(listing, Listing):
                out.unmapped[listing.isin] = str(read["name"])
            out.rows.append(ParsedRow(n, _activity(read, ticker, seen)))
        out.notes.append(
            "Trades are in their own currency: the fee is IBKR's commission and the amount "
            "the cash the trade moved. Forex conversions and options are left out."
        )
        return out


def _is_order(row: list[str]) -> bool:
    return [c.strip() for c in row[:3]] == ["Trades", "Data", "Order"]


def _instruments(lines: list[list[str]]) -> dict[str, _Instrument]:
    out: dict[str, _Instrument] = {}
    header: list[str] = []
    for row in lines:
        if len(row) < 2 or row[0].strip() != "Financial Instrument Information":
            continue
        if row[1].strip() == "Header":
            header = [c.strip() for c in row[2:]]
            continue
        cells = dict(zip(header, (c.strip() for c in row[2:]), strict=False))
        isin = cells.get("Security ID", "").upper()
        if cells.get("Symbol") and _ISIN.match(isin):
            exch = cells.get("Listing Exch")
            out[cells["Symbol"]] = _Instrument(isin, suffix_for_exchange(exch))
    return out


def _listing(symbol: str, currency: str, instruments: dict[str, _Instrument]) -> Listing | None:
    found = instruments.get(symbol)
    return Listing(found.isin, found.suffix, currency or None) if found else None


def _trade(cells: dict[str, str], instruments: dict[str, _Instrument]) -> Read:
    category = cells.get("Asset Category", "")
    if category == "Forex":
        raise _Skip("a forex conversion is not a trade of a holding")
    if category not in _EQUITY:
        raise _Skip(f"{category or 'this asset class'} trades are not read yet")
    if cells.get("DataDiscriminator", "Order") not in ("Order", "Trade", "ClosedLot"):
        raise _Skip("not a trade line")
    if cells.get("DataDiscriminator") == "ClosedLot":
        raise _Skip("a closed lot repeats its trade")
    quantity = _number(cells.get("Quantity", ""))
    price = _number(cells.get("T. Price", ""))
    if not quantity or price is None:
        raise _Skip("a trade needs a quantity and a price")
    symbol, currency = cells.get("Symbol", ""), cells.get("Currency", "")
    proceeds = _number(cells.get("Proceeds", "")) or 0.0
    commission = _number(cells.get("Comm/Fee", "") or cells.get("Comm in EUR", "")) or 0.0
    listing = _listing(symbol, currency, instruments)
    return {
        "kind": "trade",
        "day": _day(cells.get("Date/Time", "")),
        "symbol": symbol,
        "name": symbol,
        "listing": listing,
        "quantity": quantity,
        "price": price,
        "fee": abs(commission),
        "amount": proceeds + commission,
        "currency": currency,
        "description": f"{symbol} {cells.get('Code', '')}".strip(),
        "time": cells.get("Date/Time", ""),
    }


def _cash(kind_of: str) -> Reader:
    def read(cells: dict[str, str], instruments: dict[str, _Instrument]) -> Read:
        amount = _number(cells.get("Amount", ""))
        if amount is None:
            raise _Skip("no amount")
        day_text = cells.get("Settle Date") or cells.get("Date", "")
        description = cells.get("Description", "")
        kind: str = kind_of
        if kind_of == "deposit":
            kind = "deposit" if amount > 0 else "withdrawal"
        symbol, listing, name = "", None, ""
        match = _DESCRIBED.match(description)
        if match and kind in ("dividend",):
            symbol, isin = match.group(1).strip(), match.group(2)
            found = instruments.get(symbol)
            listing = Listing(isin, found.suffix if found else None, cells.get("Currency") or None)
            name = symbol
        return {
            "kind": kind,
            "day": _day(day_text),
            "symbol": symbol,
            "name": name,
            "listing": listing,
            "quantity": None,
            "price": None,
            "fee": None,
            "amount": amount,
            "currency": cells.get("Currency", ""),
            "description": description,
            "time": day_text,
        }

    return read


_READERS: dict[str, Reader] = {
    "Trades": _trade,
    "Deposits & Withdrawals": _cash("deposit"),
    "Dividends": _cash("dividend"),
    "Withholding Tax": _cash("dividend"),
    "Fees": _cash("fee"),
    "Interest": _cash("interest"),
}


def _activity(read: Read, ticker: str | None, seen: Counter[str]) -> Activity:
    listing = read.get("listing")
    raw = listing.isin if isinstance(listing, Listing) else (str(read["symbol"]) or None)
    kind = str(read["kind"])
    digest = _digest(
        (kind, read["time"], raw, read["quantity"], read["price"], read["amount"],
         read["description"]),
        seen,
    )  # fmt: skip
    day = read["day"]
    assert isinstance(day, date)
    return Activity(
        provider_activity_id=f"ibkr:{kind}:{digest}",
        account_id="csv",
        kind=kind,  # type: ignore[arg-type]
        trade_date=day,
        raw_symbol=raw,
        ticker=ticker,
        quantity=read["quantity"],  # type: ignore[arg-type]
        price=read["price"],  # type: ignore[arg-type]
        amount=read["amount"],  # type: ignore[arg-type]
        fee=read["fee"],  # type: ignore[arg-type]
        currency=str(read["currency"]) or None,
        description=str(read["description"]) or None,
    )
