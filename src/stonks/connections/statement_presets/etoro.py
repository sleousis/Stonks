"""eToro account statement, Account Activity sheet in CSV (REQ-BOOKS-IMP-12).

eToro's account statement downloads as a workbook. Its Account Activity
sheet, saved as CSV, lists every cash and position event with these
columns: ``Date, Type, Details, Amount, Units, Realized Equity Change,
Realized Equity, Balance, Position ID, Asset type, NWA``. Dates are day
first (``31/12/2025 14:05:00``), and the account is in US dollars.

What becomes an activity:

- **Open Position**: a buy of ``Units`` at ``Amount / Units``, the amount
  paid out.
- **Position closed**: a sell of ``Units`` at ``Amount / Units``, the amount
  paid back.
- **Deposit**, **Withdraw Request**, **Dividend**, **Interest Payment**,
  and the fees (overnight, rollover, withdrawal and similar).

An instrument is eToro's symbol (``AAPL`` from ``AAPL/USD``); eToro gives no
ISIN, so it maps to a ticker only by hand and is otherwise listed as not
covered. The sheet does not say whether a position was a short or a CFD: it
reads every opening as a buy.
"""

from __future__ import annotations

import csv
import hashlib
import io
from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime

from stonks.connections.base import Activity
from stonks.connections.statement_csv import MAX_ROWS, ParsedRow, StatementError
from stonks.connections.statement_presets.base import (
    InstrumentResolver,
    PresetParse,
    StatementPreset,
)
from stonks.connections.statement_presets.registry import register_preset

_REQUIRED = ("Date", "Type", "Details", "Amount", "Units", "Position ID")
_FEES = ("fee", "sdrt", "rollover")
_IGNORED = ("canceled", "cancelled", "adjustment", "profit/loss of trade")


class _Skip(Exception):
    pass


def _number(text: str) -> float | None:
    cleaned = text.strip().replace(",", "")
    if not cleaned or cleaned == "-":
        return None
    try:
        return float(cleaned)
    except ValueError:
        raise _Skip(f"{text!r} is not a number") from None


def _day(text: str) -> date:
    value = text.strip()[:10]
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise _Skip(f"date {text!r} is not an eToro date (day/month/year)")


def _digest(parts: Sequence[object], seen: Counter[str]) -> str:
    key = "|".join(str(p) for p in parts)
    seen[key] += 1
    return hashlib.sha256(f"{key}|{seen[key]}".encode()).hexdigest()[:24]


@register_preset
class EtoroAccountActivity(StatementPreset):
    id = "etoro_account_activity"
    broker = "eToro"
    label = "Account statement (Account Activity)"
    kind = "activities"
    how_to_export = (
        "On eToro open Settings, then Account, and choose Account statement. Pick the dates, "
        "download the statement, open its Account Activity sheet and save it as CSV."
    )

    def detect(self, headers: Sequence[str]) -> str | None:
        found = {h.strip() for h in headers}
        return "en" if all(c in found for c in _REQUIRED) else None

    def parse(self, text: str, resolver: InstrumentResolver) -> PresetParse:
        reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
        headers = [h.strip() for h in (reader.fieldnames or [])]
        if self.detect(headers) is None:
            raise StatementError("these are not the headers of an eToro Account Activity sheet")
        out = PresetParse(preset=self.id, kind="activities", locale="en")
        seen: Counter[str] = Counter()
        for n, raw in enumerate(reader, start=2):
            if n - 1 > MAX_ROWS:
                raise StatementError(f"a statement may hold at most {MAX_ROWS} rows")
            cells = {k.strip(): (v or "").strip() for k, v in raw.items() if k}
            if not any(cells.values()):
                continue
            try:
                activity = _activity(cells, seen)
            except _Skip as skip:
                out.rows.append(ParsedRow(n, None, str(skip)))
                continue
            if activity.raw_symbol and activity.ticker is None and activity.kind == "trade":
                out.unmapped[activity.raw_symbol] = cells.get("Details", "")
            out.rows.append(ParsedRow(n, activity))
        out.notes.append(
            "eToro accounts are in US dollars. Instruments come by eToro's symbol, with no "
            "ISIN, and every opening reads as a buy: the sheet does not say short or CFD."
        )
        return out


def _activity(cells: dict[str, str], seen: Counter[str]) -> Activity:
    kind_text = cells.get("Type", "").strip()
    kind_key = kind_text.lower()
    if any(word in kind_key for word in _IGNORED):
        raise _Skip(f"{kind_text} lines are left out")
    day = _day(cells.get("Date", ""))
    details = cells.get("Details", "")
    symbol = details.split("/")[0].strip().upper() if "/" in details else ""
    amount = _number(cells.get("Amount", ""))
    units = _number(cells.get("Units", ""))
    position = cells.get("Position ID", "")
    if amount is None:
        raise _Skip("no amount")
    quantity: float | None = None
    price: float | None = None
    if kind_key == "open position":
        if not units:
            raise _Skip("an opening needs units")
        kind, quantity, price, amount = "trade", units, abs(amount) / units, -abs(amount)
    elif kind_key == "position closed":
        if not units:
            raise _Skip("a close needs units")
        kind, quantity, price, amount = "trade", -units, abs(amount) / units, abs(amount)
    elif kind_key == "deposit":
        kind = "deposit"
    elif kind_key.startswith("withdraw request"):
        kind = "withdrawal"
    elif kind_key == "dividend":
        kind = "dividend"
    elif kind_key.startswith("interest"):
        kind = "interest"
    elif any(word in kind_key for word in _FEES):
        kind = "fee"
    else:
        raise _Skip(f"{kind_text or 'this line'} is not read")
    digest = _digest(
        (kind_key, cells.get("Date"), position, symbol, units, cells.get("Amount")), seen
    )
    return Activity(
        provider_activity_id=f"etoro:{kind}:{digest}",
        account_id="csv",
        kind=kind,  # type: ignore[arg-type]
        trade_date=day,
        raw_symbol=symbol or None,
        ticker=None,
        quantity=quantity,
        price=price,
        amount=amount,
        fee=None,
        currency="USD",
        description=f"{kind_text} {details}".strip()
        + (f" (position {position})" if position else ""),
    )
