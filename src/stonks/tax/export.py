"""Tax exports as CSV: realized gains per lot and dividends with
withholding (roadmap 20.5), and the open lots on a day (roadmap 13.12), in
the trade currency and the base currency.

Base amounts: the cost at the purchase day's FX rate, the proceeds at the
sale day's rate (for a short the sale opens the lot and the purchase
covers it), dividends at the ex-date's rate, and an open lot's
market value at the report day's rate. An amount whose
currency has no stored rate, or an open lot with no price, is left empty
(never guessed) and the row's ``gap`` cell says what is missing
(REQ-BOOKS-TAX-23). A row converted at an old rate names that rate's day in
``stale_rate`` (REQ-BOOKS-FX-9).

Every file opens with note rows whose one cell starts with ``#``: that it
is an estimate and not a filing, the rules it used, the jurisdictions
Stonks supports, and how many rows have a missing amount
(REQ-BOOKS-TAX-12, REQ-QUAL-COMP-8, REQ-QUAL-I18N-7). Text cells are
escaped against spreadsheet formulas (REQ-BOOKS-TAX-25)."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from stonks.core.csv_cells import escape_formula
from stonks.fx import MAX_RATE_AGE_DAYS, FxRates, is_stale
from stonks.tax.lots import Convert, Disposal, OpenLot, TaxSettings
from stonks.tax.regimes import regime, registered_regimes

#: The first note of every tax file and the ``notice`` of every tax view.
ESTIMATE_NOTICE = (
    "Stonks tax estimate: an aid for you or your adviser. It is not a tax filing "
    "and not tax advice."
)

TaxFileKind = Literal["gains", "dividends", "open_lots", "fees", "interest"]

GAINS_COLUMNS = (
    "ticker",
    "lot_kind",
    "quantity",
    "acquired",
    "disposed",
    "holding_period",
    "currency",
    "proceeds",
    "cost_basis",
    "wash_sale_disallowed",
    "gain",
    "base_currency",
    "proceeds_base",
    "cost_basis_base",
    "wash_sale_disallowed_base",
    "gain_base",
    "open_fill_id",
    "close_fill_id",
    "proceeds_fx_date",
    "cost_fx_date",
    "matching",
    "gap",
    "asset_class",
    "stale_rate",
)

DIVIDEND_COLUMNS = (
    "ticker",
    "ex_date",
    "quantity",
    "per_share",
    "currency",
    "gross",
    "withholding",
    "net",
    "base_currency",
    "gross_base",
    "withholding_base",
    "net_base",
    "fx_date",
    "gap",
    "source_country",
    "stale_rate",
)


OPEN_LOT_COLUMNS = (
    "ticker",
    "lot_kind",
    "quantity",
    "acquired",
    "days_held",
    "holding_period",
    "long_term_on",
    "currency",
    "cost_per_share",
    "cost_basis",
    "wash_sale_adjustment",
    "price",
    "market_value",
    "unrealized_gain",
    "base_currency",
    "cost_basis_base",
    "market_value_base",
    "unrealized_gain_base",
    "open_fill_id",
    "price_date",
    "cost_fx_date",
    "value_fx_date",
    "matching",
    "gap",
    "stale_rate",
)


@dataclass(frozen=True)
class DividendEvent:
    ticker: str
    ex_date: date
    per_share: float
    quantity: float
    #: Cash credited after withholding.
    net: float
    currency: str | None
    #: ISO alpha-2 code of the country that withheld the tax, when known.
    country: str | None = None

    @property
    def gross(self) -> float:
        return self.per_share * self.quantity

    @property
    def withholding(self) -> float:
        return self.gross - self.net


def _money(value: float | None) -> str:
    # + 0.0 turns a rounded -0.0 into 0.0
    return "" if value is None else f"{round(value, 2) + 0.0:.2f}"


def _rate_day(fx: FxRates, ccy: str, base: str, day: date) -> str:
    """The day of the exchange rate used, empty when none was (REQ-BOOKS-X-12)."""
    used = fx.rate_day(ccy, base, day)
    return used.isoformat() if used else ""


def _qty(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".")


#: The gap cell of a row whose cost is unknown.
COST_UNKNOWN = (
    "cost unknown: these shares came from a holdings export and no purchase trade of them "
    "is imported"
)


def gains_rows(
    disposals: Iterable[Disposal],
    year: int,
    base: str,
    fx: FxRates,
    asset_classes: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """One row per disposal realized in ``year``, oldest first. A pooled cost
    is converted at many days, so its ``cost_fx_date`` stays empty.
    ``asset_classes`` names each known ticker's class."""

    def to_base(amount: float, currency: str | None, day: date) -> float | None:
        return fx.convert(amount, currency or base, base, day)

    rows: list[dict[str, Any]] = []
    for d in disposals:
        if d.disposed.year != year:
            continue
        ccy = d.currency or base
        proceeds_base = fx.convert(d.proceeds, ccy, base, d.sale_day)
        cost_base = d.cost_in_base(to_base)
        pooled = d.matching == "section_104"
        wash_base = fx.convert(d.wash_sale_disallowed, ccy, base, d.disposed)
        gain_base = (
            None
            if proceeds_base is None or cost_base is None or wash_base is None
            else proceeds_base - cost_base + wash_base
        )
        cost_needs = [(p.currency or base, p.day) for p in d.cost_parts] or [(ccy, d.purchase_day)]
        needs = [*cost_needs, (ccy, d.sale_day), (ccy, d.disposed)]
        no_cost = d.mixed_currencies or not d.cost_known
        if not d.cost_known:
            # no cost was converted, so only the sale side can be at an old rate
            needs = [(ccy, d.sale_day), (ccy, d.disposed)]
        gap = fx_gap(fx, base, *needs) if d.cost_known else COST_UNKNOWN
        rows.append(
            {
                "ticker": d.ticker,
                "lot_kind": d.kind,
                "quantity": _qty(d.quantity),
                # a section 104 holding has no one purchase day
                "acquired": "" if pooled else d.acquired.isoformat(),
                "disposed": d.disposed.isoformat(),
                # UK share matching has no holding period
                # shares of unknown cost were bought on an unknown day
                "holding_period": (
                    d.holding_period if d.matching == "lot" and d.cost_known else ""
                ),
                "currency": ccy,
                "proceeds": _money(d.proceeds),
                "cost_basis": _money(None if no_cost else d.cost_basis),
                "wash_sale_disallowed": _money(d.wash_sale_disallowed),
                "gain": _money(None if no_cost else d.gain),
                "base_currency": base,
                "proceeds_base": _money(proceeds_base),
                "cost_basis_base": _money(cost_base),
                "wash_sale_disallowed_base": _money(wash_base),
                "gain_base": _money(gain_base),
                "open_fill_id": "" if pooled else d.open_fill_id,
                "close_fill_id": d.close_fill_id,
                "proceeds_fx_date": _rate_day(fx, ccy, base, d.sale_day),
                "cost_fx_date": (
                    "" if pooled or no_cost else _rate_day(fx, ccy, base, d.purchase_day)
                ),
                "matching": d.matching,
                "gap": gap,
                "asset_class": (asset_classes or {}).get(d.ticker, ""),
                "stale_rate": stale_rate(fx, base, *needs),
            }
        )
    return rows


def open_lot_rows(
    lots: Iterable[OpenLot],
    as_of: date,
    base: str,
    fx: FxRates,
    prices: Mapping[str, tuple[date, float]] | None = None,
) -> list[dict[str, Any]]:
    """One row per open lot. A short lot's basis is its sale proceeds and
    its unrealized gain is the proceeds less today's cost to cover. Price
    columns stay empty for a ticker with no close (its day and value) in
    ``prices``."""

    def to_base(amount: float, currency: str | None, day: date) -> float | None:
        return fx.convert(amount, currency or base, base, day)

    rows: list[dict[str, Any]] = []
    for lot in lots:
        ccy = lot.currency or base
        price_day, price = (prices or {}).get(lot.ticker, (None, None))
        value = None if price is None else price * lot.quantity
        gain = None
        # an unknown cost hides the same cells a cost in many currencies does
        mixed = lot.mixed_currencies or not lot.cost_known
        pooled = lot.matching == "section_104"
        if value is not None and not mixed:
            gain = value - lot.cost_basis if lot.kind == "long" else lot.cost_basis - value
        # a long's cost is paid at the purchase; a short's proceeds come in then too
        cost_base = lot.cost_in_base(to_base)
        value_base = None if value is None else fx.convert(value, ccy, base, as_of)
        gain_base = None
        if cost_base is not None and value_base is not None:
            gain_base = value_base - cost_base if lot.kind == "long" else cost_base - value_base
        starts = lot.long_term_on()
        needs = [(p.currency or base, p.day) for p in lot.cost_parts] or [(ccy, lot.acquired)]
        if not lot.cost_known:
            needs = []
        if price is None:
            gap = f"no price on or before {as_of.isoformat()}"
        else:
            needs.append((ccy, as_of))
            gap = fx_gap(fx, base, *needs)
        if not lot.cost_known:
            gap = COST_UNKNOWN
        rows.append(
            {
                "ticker": lot.ticker,
                "lot_kind": lot.kind,
                "quantity": _qty(lot.quantity),
                "acquired": "" if pooled else lot.acquired.isoformat(),
                "days_held": "" if pooled else lot.days_held(as_of),
                "holding_period": (
                    "" if pooled or not lot.cost_known else lot.holding_period(as_of)
                ),
                "long_term_on": starts.isoformat() if starts else "",
                "currency": ccy,
                "cost_per_share": (
                    f"{lot.cost_basis / lot.quantity:.6f}" if lot.quantity and not mixed else ""
                ),
                "cost_basis": _money(None if mixed else lot.cost_basis),
                "wash_sale_adjustment": _money(lot.wash_sale_adjustment),
                "price": "" if price is None else f"{price:.6f}",
                "market_value": _money(value),
                "unrealized_gain": _money(gain),
                "base_currency": base,
                "cost_basis_base": _money(cost_base),
                "market_value_base": _money(value_base),
                "unrealized_gain_base": _money(gain_base),
                "open_fill_id": "" if pooled else lot.open_fill_id,
                "matching": lot.matching,
                "price_date": price_day.isoformat() if price_day else "",
                "cost_fx_date": ("" if pooled or mixed else _rate_day(fx, ccy, base, lot.acquired)),
                "value_fx_date": "" if value is None else _rate_day(fx, ccy, base, as_of),
                "gap": gap,
                "stale_rate": stale_rate(fx, base, *needs),
            }
        )
    return rows


def dividend_rows(
    events: Iterable[DividendEvent], year: int, base: str, fx: FxRates
) -> list[dict[str, Any]]:
    """One row per dividend with its ex-date in ``year``, oldest first."""
    rows: list[dict[str, Any]] = []
    for e in sorted(events, key=lambda x: (x.ex_date, x.ticker)):
        if e.ex_date.year != year:
            continue
        ccy = e.currency or base

        def conv(amount: float, ccy: str = ccy, day: date = e.ex_date) -> float | None:
            return fx.convert(amount, ccy, base, day)

        rows.append(
            {
                "ticker": e.ticker,
                "ex_date": e.ex_date.isoformat(),
                "quantity": _qty(e.quantity),
                "per_share": f"{e.per_share:.6f}".rstrip("0").rstrip("."),
                "currency": ccy,
                "gross": _money(e.gross),
                "withholding": _money(e.withholding),
                "net": _money(e.net),
                "base_currency": base,
                "gross_base": _money(conv(e.gross)),
                "withholding_base": _money(conv(e.withholding)),
                "net_base": _money(conv(e.net)),
                "fx_date": _rate_day(fx, ccy, base, e.ex_date),
                "gap": fx_gap(fx, base, (ccy, e.ex_date)),
                "source_country": e.country or "",
                "stale_rate": stale_rate(fx, base, (ccy, e.ex_date)),
            }
        )
    return rows


@dataclass(frozen=True)
class CountryWithholding:
    """A year's dividends from one source country, in the base currency
    (REQ-BOOKS-TAX-20)."""

    #: ISO alpha-2 code, ``None`` for dividends whose country is not known.
    country: str | None
    gross: float
    withholding: float
    dividends: int
    #: Dividends left out for want of an FX rate.
    unconverted: int


def withholding_by_country(
    events: Iterable[DividendEvent], year: int, base: str, convert: Convert
) -> list[CountryWithholding]:
    """What each source country withheld in ``year``, by code, the unknown
    country last. ``convert`` gives an amount in ``base``."""
    sums: dict[str | None, list[float]] = {}
    for e in events:
        if e.ex_date.year != year:
            continue
        row = sums.setdefault(e.country, [0.0, 0.0, 0, 0])
        gross = convert(e.gross, e.currency or base, e.ex_date)
        held = convert(e.withholding, e.currency or base, e.ex_date)
        if gross is None or held is None:
            row[3] += 1
            continue
        row[0] += gross
        row[1] += held
        row[2] += 1
    return [
        CountryWithholding(country, g, w, int(n), int(missing))
        for country, (g, w, n, missing) in sorted(
            sums.items(), key=lambda kv: (kv[0] is None, kv[0] or "")
        )
    ]


def withholding_note(countries: Sequence[CountryWithholding], base: str) -> str | None:
    """The note row with each country's withholding, or ``None`` without
    dividends."""
    if not countries:
        return None
    parts = [
        f"{c.country or 'country not known'} {c.withholding:.2f}"
        + (f" ({c.unconverted} left out, no FX rate)" if c.unconverted else "")
        for c in countries
    ]
    return (
        f"# Tax withheld by source country, in {base}: {', '.join(parts)}. "
        "A tax treaty may let you claim some of it back or as a credit."
    )


def fx_gap(fx: FxRates, base: str, *needs: tuple[str, date]) -> str:
    """What a row misses: the first currency and day with no rate to ``base``."""
    for ccy, day in needs:
        if fx.convert(1.0, ccy, base, day) is None:
            return f"no FX rate from {ccy} to {base} on {day.isoformat()}"
    return ""


def stale_rate(fx: FxRates, base: str, *needs: tuple[str, date]) -> str:
    """The oldest rate past its limit behind a row: its currency and day."""
    old = [
        (used, ccy)
        for ccy, day in needs
        if (used := fx.rate_day(ccy, base, day)) is not None and is_stale(used, day)
    ]
    if not old:
        return ""
    used, ccy = min(old)
    return f"{ccy} to {base} rate of {used.isoformat()}"


def supported_notice() -> str:
    """The jurisdictions Stonks estimates for, and a plain word that the
    rest are not supported (REQ-QUAL-I18N-7)."""
    names = ", ".join(f"{r.name} ({r.jurisdiction})" for r in registered_regimes())
    return f"Supported jurisdictions: {names}. Any other jurisdiction is not supported."


#: REQ-ADV-OPTLIVE-19.
_PREMIUM_RULE = " The premium of an assigned or exercised option is in the price of its shares."

_KIND_RULE: dict[TaxFileKind, str] = {
    "gains": (
        "Each lot sold. Costs at the FX rate of the purchase day and proceeds at the rate of the sale day."
        + _PREMIUM_RULE
    ),
    "dividends": (
        "Each dividend by ex-date. Gross is per share times shares held, net is the cash "
        "credited and withholding is gross less net, at the FX rate of the ex-date."
    ),
    "open_lots": (
        "Each lot still open, valued at the latest close on or before the day and the FX "
        "rate of that day. Costs at the FX rate of the purchase day." + _PREMIUM_RULE
    ),
    "fees": (
        "Each fee paid, at the FX rate of its day. A trade's commission is already in the "
        "gains file (in_gains)."
    ),
    "interest": "Interest received (above 0) and paid (below 0), at the FX rate of its day.",
}


def file_notes(
    kind: TaxFileKind,
    settings: TaxSettings,
    base: str,
    rows: Sequence[Mapping[str, Any]],
    *,
    period: str,
    extra: Sequence[str] = (),
) -> list[str]:
    """The note rows on top of a tax file: estimate, rules, supported
    jurisdictions, the count of rows with a missing amount, the count at an
    old rate when there are any, then ``extra`` (each starts with ``#``)."""
    rules = regime(settings.jurisdiction)
    lots = (
        "specific lots you picked" if settings.lot_method == "specific" else "oldest first (FIFO)"
    )
    parts = [f"Rules: {rules.name} ({rules.jurisdiction}), {period}, base currency {base}."]
    if kind not in ("fees", "interest"):
        parts.append(rules.matching_rule or f"Lots: {lots}.")
    if settings.jurisdiction == "us":
        parts.append(f"US wash sales {'on' if settings.wash_sales else 'off'}.")
    parts.append(_KIND_RULE[kind])
    if kind == "gains" and rules.lot_matching == "lots":
        parts.append("Short term when held one year or less, long term after that.")
    parts.append(rules.coverage)
    if rules.exemption and kind in ("gains", "open_lots"):
        parts.append(rules.exemption)
    if rules.crypto_rule and kind == "gains":
        parts.append(rules.crypto_rule)
    if rules.dividend_contribution and kind == "dividends":
        domicile = "domiciled" if settings.domicile == "domiciled" else "non-domiciled"
        parts.append(f"Owner: {domicile}. {rules.dividend_contribution}")
    if rules.adviser_note:
        parts.append(rules.adviser_note)
    missing = sum(1 for r in rows if r.get("gap"))
    count = f"{missing} row has" if missing == 1 else f"{missing} rows have"
    old = sum(1 for r in rows if r.get("stale_rate"))
    stale = [
        f"# {f'{old} row uses' if old == 1 else f'{old} rows use'} an FX rate more than "
        f"{MAX_RATE_AGE_DAYS} business days older than the day it converts. The stale_rate "
        "column names its date."
    ]
    return [
        f"# {ESTIMATE_NOTICE}",
        "# " + " ".join(parts),
        f"# {supported_notice()}",
        f"# {count} a missing amount (no price, no FX rate on a needed day, or a cost"
        " no imported trade gives). Those cells are empty and the gap column says why. Amounts are never guessed.",
        *(stale if old else []),
        *extra,
    ]


def to_csv(
    columns: Sequence[str], rows: Iterable[dict[str, Any]], notes: Sequence[str] = ()
) -> str:
    """A CSV document (``\\n`` line ends): the ``notes`` rows, one cell each,
    then a header row and the rows. Text a spreadsheet would run as a
    formula is escaped (REQ-API-LIST-10). A note starts with ``#``, which no
    spreadsheet runs."""
    buf = io.StringIO()
    for note in notes:
        if not note.startswith("#"):
            raise ValueError("a tax file note starts with '#'")
        csv.writer(buf, lineterminator="\n").writerow([note])
    writer = csv.DictWriter(buf, fieldnames=list(columns), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: escape_formula(v) for k, v in row.items()})
    return buf.getvalue()
