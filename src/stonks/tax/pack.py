"""The yearly tax pack (REQ-BOOKS-TAX-22): one ZIP with the year's gains,
dividends, open lots, fees and interest, and a README that says what is in
it. Pure: rows in, bytes out. Not tax advice.

Fees and interest come from charges the caller collected. A fee is positive
when you paid it. Interest is positive when you received it. A charge whose
currency has no stored rate has an empty base amount (never guessed), its
``gap`` cell says why, and the README counts such rows per file. Each CSV
opens with the same note rows as the single tax files.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from stonks.fx import FxRates
from stonks.tax.export import (
    COST_UNKNOWN,
    DIVIDEND_COLUMNS,
    ESTIMATE_NOTICE,
    GAINS_COLUMNS,
    OPEN_LOT_COLUMNS,
    TaxFileKind,
    file_notes,
    fx_gap,
    supported_notice,
    to_csv,
)
from stonks.tax.lots import TaxSettings

__all__ = [
    "FEE_COLUMNS",
    "INTEREST_COLUMNS",
    "Charge",
    "PackFile",
    "build_pack",
    "fee_rows",
    "interest_rows",
    "pack_files",
]

#: trade: the commission of a fill. broker: a fee line of a sync or an
#: import. financing: what the simulated book was charged.
ChargeSource = Literal["trade", "broker", "financing"]

FEE_COLUMNS = (
    "day",
    "source",
    "ticker",
    "description",
    "currency",
    "amount",
    "base_currency",
    "amount_base",
    "in_gains",
    "gap",
)

INTEREST_COLUMNS = (
    "day",
    "source",
    "description",
    "currency",
    "amount",
    "base_currency",
    "amount_base",
    "gap",
)

#: Any fixed time: the same rows make the same file.
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


@dataclass(frozen=True)
class Charge:
    """A fee or an interest line of one day."""

    day: date
    source: ChargeSource
    amount: float
    currency: str | None
    ticker: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class PackFile:
    name: str
    about: str
    columns: Sequence[str]
    rows: Sequence[Mapping[str, Any]]
    #: The column that is empty when a row has no FX rate.
    base_column: str
    kind: TaxFileKind
    #: What the rows cover, for the notes on top of the file.
    period: str

    @property
    def unconverted(self) -> int:
        return sum(
            1 for r in self.rows if r[self.base_column] == "" and r.get("gap") != COST_UNKNOWN
        )

    @property
    def cost_unknown(self) -> list[str]:
        """The tickers of rows whose cost is unknown, once each."""
        return sorted({str(r["ticker"]) for r in self.rows if r.get("gap") == COST_UNKNOWN})


def fee_rows(charges: Iterable[Charge], year: int, base: str, fx: FxRates) -> list[dict[str, Any]]:
    """One row per fee of ``year``, oldest first. ``in_gains`` is ``yes``
    for a trade's commission: the gains file already counts it."""
    return [
        {
            "day": c.day.isoformat(),
            "source": c.source,
            "ticker": c.ticker or "",
            "description": c.description or "",
            **_amounts(c, base, fx),
            "in_gains": "yes" if c.source == "trade" else "no",
        }
        for c in _of_year(charges, year)
    ]


def interest_rows(
    charges: Iterable[Charge], year: int, base: str, fx: FxRates
) -> list[dict[str, Any]]:
    """One row per interest line of ``year``, oldest first."""
    return [
        {
            "day": c.day.isoformat(),
            "source": c.source,
            "description": c.description or "",
            **_amounts(c, base, fx),
        }
        for c in _of_year(charges, year)
    ]


def pack_files(
    *,
    year: int,
    lots_day: date,
    gains: Sequence[Mapping[str, Any]],
    dividends: Sequence[Mapping[str, Any]],
    lots: Sequence[Mapping[str, Any]],
    fees: Sequence[Mapping[str, Any]],
    interest: Sequence[Mapping[str, Any]],
) -> list[PackFile]:
    return [
        PackFile(
            f"gains-{year}.csv",
            "what each sale made or lost",
            GAINS_COLUMNS,
            gains,
            "gain_base",
            "gains",
            f"tax year {year}",
        ),
        PackFile(
            f"dividends-{year}.csv",
            "dividends with the tax withheld",
            DIVIDEND_COLUMNS,
            dividends,
            "net_base",
            "dividends",
            f"tax year {year}",
        ),
        PackFile(
            f"open-lots-{lots_day.isoformat()}.csv",
            f"what was still held at the end of {lots_day.isoformat()}",
            OPEN_LOT_COLUMNS,
            lots,
            "cost_basis_base",
            "open_lots",
            f"lots open on {lots_day.isoformat()}",
        ),
        PackFile(
            f"fees-{year}.csv",
            "fees paid. A trade's commission is already in the gains file (in_gains)",
            FEE_COLUMNS,
            fees,
            "amount_base",
            "fees",
            f"tax year {year}",
        ),
        PackFile(
            f"interest-{year}.csv",
            "interest received (above 0) and paid (below 0)",
            INTEREST_COLUMNS,
            interest,
            "amount_base",
            "interest",
            f"tax year {year}",
        ),
    ]


def build_pack(
    files: Sequence[PackFile],
    *,
    portfolio: str,
    year: int,
    base: str,
    settings: TaxSettings,
    notes: Sequence[str] = (),
) -> bytes:
    """The ZIP: a README first, then one CSV per file, empty ones with
    their header."""
    lines = [
        f"Tax pack {year}",
        "",
        ESTIMATE_NOTICE,
        supported_notice(),
        "",
        f"Portfolio: {portfolio}",
        f"Year: {year}, 1 January to 31 December",
        f"Base currency: {base}",
        f"Jurisdiction: {settings.jurisdiction}",
        *notes,
        "",
        "Files:",
    ]
    for f in files:
        count = len(f.rows)
        line = f"- {f.name}: {f.about}. {count} {'row' if count == 1 else 'rows'}"
        if f.unconverted:
            line += f", {f.unconverted} with no {base} amount because no exchange rate is stored"
        if unknown := f.cost_unknown:
            line += (
                f", and an unknown cost for {', '.join(unknown)}: these shares came from a"
                " holdings export and no purchase trade of them is imported"
            )
        lines.append(line + ".")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        _write(z, "README.txt", "\n".join(lines) + "\n")
        for f in files:
            top = file_notes(f.kind, settings, base, f.rows, period=f.period)
            _write(z, f.name, to_csv(f.columns, [dict(r) for r in f.rows], top))
    return buf.getvalue()


def _write(z: zipfile.ZipFile, name: str, text: str) -> None:
    info = zipfile.ZipInfo(name, date_time=_ZIP_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    z.writestr(info, text.encode("utf-8"))


def _of_year(charges: Iterable[Charge], year: int) -> list[Charge]:
    return sorted(
        (c for c in charges if c.day.year == year), key=lambda c: (c.day, c.source, c.ticker or "")
    )


def _amounts(c: Charge, base: str, fx: FxRates) -> dict[str, str]:
    currency = c.currency or base
    converted = fx.convert(c.amount, currency, base, c.day)
    return {
        "currency": currency,
        "amount": f"{c.amount:.2f}",
        "base_currency": base,
        "amount_base": "" if converted is None else f"{converted:.2f}",
        "gap": fx_gap(fx, base, (currency, c.day)),
    }
