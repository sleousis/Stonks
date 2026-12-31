"""TaxService (roadmap 20.5): a portfolio's tax settings, specific-lot
picks, yearly CSV exports of realized gains and dividends, and the open
lots on a day (roadmap 13.12).

A closed year's files keep the exchange rates and corporate actions they
were first made with until the year is rebuilt (:mod:`stonks.app.tax_files`).

Callers resolve ``portfolio_id`` to one the caller owns first
(``PortfolioService.resolve`` in the API, ``owned_portfolio`` in the CLI).
Writes take the caller (a :class:`Principal` from the API, or a bare
:class:`Scope` from the CLI) and write an ``audit_log`` row."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from stonks.accounts import Role, Scope
from stonks.accounts.audit import AuditLog
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.pagination import Page
from stonks.app.serialize import UtcDatetime
from stonks.app.tax_files import (
    TaxFileView,
    TaxYearDataView,
    actions_of_year,
    data_notes,
    fix_year,
    keep_file,
    kept_file,
    kept_files,
    known_times,
    utc_stamp,
    year_closed,
)
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.connections.activity_match import matched_import_ids
from stonks.connections.outside_trades import (
    ACTIVITY_ID_BASE,
    OutsideTrade,
    opening_holdings,
    outside_trades,
)
from stonks.core.clock import SYSTEM_CLOCK, iso_now
from stonks.core.countries import isin_country, payer_country
from stonks.core.jurisdictions import Jurisdiction
from stonks.fx import FxRates, RatesUsed, load_fx_rates
from stonks.fx.units import money_units
from stonks.insights.realised import Realised, tax_realised
from stonks.options.live.events import settled_fills
from stonks.production.live.practice import own_fills
from stonks.store.bars import prices_relation
from stonks.store.fills import AS_TRADED
from stonks.store.state import SqliteState
from stonks.tax import (
    DividendEvent,
    Matching,
    OpenLot,
    TaxFill,
    TaxSettings,
    TaxSplit,
    dividend_rows,
    gains_rows,
    open_lot_rows,
    open_lots,
    realized_disposals,
)
from stonks.tax.changes import SaleResult, changed_sales, sale_results
from stonks.tax.export import (
    ESTIMATE_NOTICE,
    supported_notice,
    withholding_by_country,
    withholding_note,
)
from stonks.tax.lots import Convert
from stonks.tax.pack import (
    Charge,
    PackFile,
    build_pack,
    dividends_file,
    fee_rows,
    fees_file,
    gains_file,
    interest_file,
    interest_rows,
    open_lots_file,
)
from stonks.tax.preview import YearTax, preview_trade, year_tax
from stonks.tax.regimes import Domicile, dividend_contribution, regime

LotMethod = Literal["fifo", "specific"]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
Who = Principal | Scope

_EPS = 1e-9
#: EODHD-style suffix of a crypto pair, for one the lake has no row of.
_CRYPTO_SUFFIX = ".CC"
#: Sales a settings change lists; the rest are only counted.
CHANGED_SALES_SHOWN = 100
#: The files of a year, in the order of the pack.
YearFile = Literal["gains", "dividends", "open_lots", "fees", "interest"]
YEAR_FILES: tuple[YearFile, ...] = ("gains", "dividends", "open_lots", "fees", "interest")


class TaxSettingsView(BaseModel):
    portfolio_id: str
    base_currency: str = Field(description="Reporting currency of values, P&L and exports.")
    jurisdiction: Jurisdiction = Field(
        description="us applies wash sales when switched on; uk matches shares by the HMRC"
        " rules; cy (Cyprus) exempts gains on listed securities."
    )
    lot_method: LotMethod = Field(
        description="fifo, or specific: your picks first, then FIFO for the rest."
    )
    wash_sales: bool = Field(description="US wash sale adjustment (us jurisdiction only).")
    domicile: Domicile = Field(
        default="non_domiciled",
        description="cy only: domiciled owners pay the Special Defence Contribution on"
        " dividends, non-domiciled owners do not.",
    )
    updated_at: UtcDatetime | None = None
    locked: bool = Field(
        default=False,
        description=(
            "True while the portfolio trades real money: the base currency and jurisdiction"
            " are the live account profile's too and cannot change."
        ),
    )
    exemption: str | None = Field(
        default=None, description="The rule that exempts gains in this jurisdiction, if any."
    )
    adviser_note: str | None = Field(
        default=None, description="What an adviser should confirm that the estimate cannot."
    )
    matching_rule: str | None = Field(
        default=None,
        description="How sales find their cost where the jurisdiction decides it (uk share"
        " matching). The lot method then has no effect.",
    )
    coverage: str = Field(
        default="", description="What the estimate covers and leaves out in this jurisdiction."
    )
    supported: str = Field(
        default_factory=supported_notice,
        description="The jurisdictions Stonks estimates for. Any other is not supported.",
    )
    notice: str = Field(
        default=ESTIMATE_NOTICE,
        description="Says this is an estimate, not a tax filing and not tax advice.",
    )


class TaxSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_currency: Currency | None = None
    jurisdiction: Jurisdiction | None = None
    lot_method: LotMethod | None = None
    wash_sales: bool | None = None
    domicile: Domicile | None = None


class LotPick(BaseModel):
    model_config = ConfigDict(extra="forbid")

    buy_fill_id: int
    quantity: float = Field(gt=0)


class LotPicksUpdate(BaseModel):
    """The lots one sell fill closes. An empty list clears the picks."""

    model_config = ConfigDict(extra="forbid")

    sell_fill_id: int
    picks: list[LotPick] = Field(default_factory=list, max_length=500)


class LotPickView(BaseModel):
    sell_fill_id: int
    buy_fill_id: int
    ticker: str
    quantity: float


class TaxRatesView(BaseModel):
    short_term: float = Field(description="Rate on gains held one year or less.")
    long_term: float = Field(description="Rate on gains held more than one year.")


class PreviewLotView(BaseModel):
    open_fill_id: int = Field(description="The fill that opened the lot.")
    kind: Literal["long", "short"]
    quantity: float
    acquired: date
    holding_period: Literal["short", "long"]
    cost_basis: float = Field(description="In the `currency` of the preview.")
    proceeds: float = Field(description="In the `currency` of the preview.")
    gain: float = Field(description="In the `currency` of the preview.")
    wash_sale_disallowed: float
    matching: Matching = Field(
        default="lot",
        description="lot, or the uk rule that matched the shares. A section_104 holding has no"
        " one purchase day: acquired is its oldest.",
    )


class TaxPreviewView(BaseModel):
    """What a trade would realise now, before it is placed. An estimate at
    your configured rates, not tax advice."""

    portfolio_id: str
    ticker: str
    side: Literal["buy", "sell"]
    quantity: float
    price: float = Field(description="The price used: yours, else the latest close.")
    price_as_of: date | None = Field(
        default=None,
        description="The day of the close used as the price; null when the price is yours "
        "(REQ-BOOKS-X-12).",
    )
    currency: str = Field(description="The trade's currency; every amount is in it.")
    jurisdiction: Jurisdiction
    lot_method: LotMethod
    lots: list[PreviewLotView] = Field(description="The lots the trade closes, in order.")
    proceeds: float
    realized_gain: float
    short_term_gain: float
    long_term_gain: float
    wash_sale_disallowed: float
    estimated_tax: float = Field(description="Tax on this trade's own gains (0 on a loss).")
    after_tax_proceeds: float
    year_tax_change: float = Field(
        description="How much the trade changes this year's estimated tax (negative lowers it)."
    )
    wash_sale_warning: str | None = None
    rates: TaxRatesView
    exempt: bool = Field(default=False, description="The jurisdiction exempts these gains.")
    notice: str = Field(
        default=ESTIMATE_NOTICE,
        description="Says this is an estimate, not a tax filing and not tax advice.",
    )


class TaxYearView(BaseModel):
    """Gains realised this year and the estimated tax on them, in the base
    currency. Short and long term losses offset gains first."""

    portfolio_id: str
    year: int
    base_currency: str
    jurisdiction: Jurisdiction
    short_term_gain: float
    long_term_gain: float
    wash_sale_disallowed: float
    estimated_tax: float
    disposals: int
    unconverted: int = Field(description="Disposals left out for want of an FX rate.")
    cost_unknown: int = Field(
        default=0,
        description="Disposals left out because their cost is unknown: the shares came from a "
        "holdings export and no purchase trade of them is imported.",
    )
    rates: TaxRatesView = Field(description="The rates of this year (rates carry their year).")
    exempt: bool = Field(
        default=False, description="The jurisdiction exempts these gains: the estimate is 0."
    )
    exemption: str | None = Field(default=None, description="The rule behind the exemption.")
    adviser_note: str | None = None
    crypto_rate: float | None = Field(
        default=None,
        description="The flat rate on gains from crypto sold this year, where the jurisdiction "
        "taxes crypto apart (cy from 2026). Null where it does not.",
    )
    crypto_gain: float = Field(
        default=0.0,
        description="Gains less losses on crypto sold this year. In none of the figures above, "
        "0 while crypto_rate is null.",
    )
    crypto_tax: float = Field(
        default=0.0, description="The estimated tax on crypto_gain, apart from estimated_tax."
    )
    crypto_disposals: int = 0
    crypto_rule: str | None = Field(default=None, description="The rule behind crypto_rate.")
    data_known_at: UtcDatetime | None = Field(
        default=None,
        description="A closed year uses the exchange rates and corporate actions known then, "
        "like its files. Null: the newest.",
    )
    fx_first_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts in the base currency; "
        "null when no rate was needed (REQ-BOOKS-X-12).",
    )
    fx_last_day: date | None = Field(default=None, description="The newest one.")
    fx_stale_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts that is more than 5 business "
        "days older than the day it converts; null when every rate is fresh (REQ-BOOKS-ST-3).",
    )
    notice: str = Field(
        default=ESTIMATE_NOTICE,
        description="Says this is an estimate, not a tax filing and not tax advice.",
    )


class DividendLineView(BaseModel):
    ticker: str
    ex_date: date
    currency: str
    gross: float
    withholding: float
    net: float
    gross_base: float | None = Field(description="Null when no FX rate converts it.")
    contribution: float | None = Field(
        description="Special Defence Contribution in the base currency (cy, domiciled)."
    )
    source_country: str | None = Field(
        default=None,
        description="ISO code of the country that withheld the tax; null when it is not known.",
    )


class CountryWithholdingView(BaseModel):
    """The year's dividends from one source country, in the base currency."""

    country: str | None = Field(description="ISO code; null when the country is not known.")
    gross: float
    withholding: float = Field(description="Tax withheld there. A treaty may give a credit.")
    dividends: int
    unconverted: int = Field(description="Dividends left out for want of an FX rate.")


class DividendYearView(BaseModel):
    """Dividends with an ex-date in ``year`` and what they owe beyond the
    withholding, in the base currency. Under cy a domiciled owner pays the
    Special Defence Contribution at the rate of the dividend's year; a
    non-domiciled owner pays none. An estimate, not tax advice."""

    portfolio_id: str
    year: int
    base_currency: str
    jurisdiction: Jurisdiction
    domicile: Domicile
    contribution_rate: float = Field(description="The SDC rate of this year (0 when none).")
    gross: float
    withholding: float
    net: float
    contribution: float
    dividends: list[DividendLineView]
    countries: list[CountryWithholdingView] = Field(
        default_factory=list[CountryWithholdingView],
        description="The tax withheld per source country, the unknown country last.",
    )
    unconverted: int = Field(description="Dividends left out for want of an FX rate.")
    data_known_at: UtcDatetime | None = Field(
        default=None,
        description="A closed year uses the exchange rates and corporate actions known then, "
        "like its files. Null: the newest.",
    )
    note: str | None = Field(default=None, description="The contribution rule, when one applies.")
    fx_first_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts in the base currency; "
        "null when no rate was needed (REQ-BOOKS-X-12).",
    )
    fx_last_day: date | None = Field(default=None, description="The newest one.")
    fx_stale_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts that is more than 5 business "
        "days older than the day it converts; null when every rate is fresh (REQ-BOOKS-ST-3).",
    )
    notice: str = Field(
        default=ESTIMATE_NOTICE,
        description="Says this is an estimate, not a tax filing and not tax advice.",
    )


class TaxSaleFigures(BaseModel):
    """One ticker's sales of a day under one set of settings."""

    currency: str = Field(description="The base currency of these figures.")
    gain: float | None = Field(
        description="In the base currency; null when no FX rate is stored or the cost of the"
        " shares is unknown."
    )
    long_term_gain: float | None
    wash_sale_disallowed: float | None


class TaxSaleChangeView(BaseModel):
    ticker: str
    day: date
    quantity: float
    before: TaxSaleFigures
    after: TaxSaleFigures


class TaxYearChangeView(BaseModel):
    year: int
    before_tax: float = Field(description="The year's estimated tax as set now, crypto included.")
    after_tax: float
    sales: int = Field(description="How many of the year's sales the change computes anew.")


class TaxSettingsChangeView(BaseModel):
    """What a change of the tax settings does to past sales, before it is
    saved. Nothing is written."""

    portfolio_id: str
    before_currency: str = Field(description="The base currency of every before figure.")
    after_currency: str
    changed: int = Field(description="Past sales computed anew, one per ticker and day.")
    sales: list[TaxSaleChangeView] = Field(
        description=f"The newest {CHANGED_SALES_SHOWN} of them, newest first."
    )
    years: list[TaxYearChangeView] = Field(
        description="Each year with sales whose sales or estimated tax change, newest first."
    )


def _now() -> str:
    return iso_now(SYSTEM_CLOCK)


def _actor(who: Who) -> str:
    return who.actor


def _check_write(who: Who) -> None:
    if isinstance(who, Principal):
        require(who, Permission.PORTFOLIO_MANAGE)
    elif not (who.is_service or Role(who.role).can_trade):
        # the shell acting as a person (--user) gets that person's rights
        raise PermissionDenied("changing tax settings needs a role that can trade")


class TaxService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    # ---- settings ------------------------------------------------------------------

    def settings(self, portfolio_id: str) -> TaxSettingsView:
        with self._ctx.state() as state:
            return _settings_view(state, portfolio_id)

    def update_settings(
        self, who: Who, portfolio_id: str, body: TaxSettingsUpdate, *, ip: str | None = None
    ) -> TaxSettingsView:
        _check_write(who)
        with self._ctx.state() as state, state.transaction():
            asked = body.model_dump(exclude_none=True)
            current = _settings_view(state, portfolio_id)
            merged = current.model_copy(update=asked)
            _refuse_locked_change(state, portfolio_id, current, merged)
            now = _now()
            state.execute(
                "INSERT INTO portfolio_tax_settings (portfolio_id, jurisdiction, lot_method,"
                " wash_sales, domicile, updated_at, updated_by) VALUES (?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (portfolio_id) DO UPDATE SET jurisdiction = excluded.jurisdiction,"
                " lot_method = excluded.lot_method, wash_sales = excluded.wash_sales,"
                " domicile = excluded.domicile,"
                " updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                [
                    portfolio_id,
                    merged.jurisdiction,
                    merged.lot_method,
                    int(merged.wash_sales),
                    merged.domicile,
                    now,
                    _actor(who),
                ],
            )
            if merged.base_currency != current.base_currency:
                state.execute(
                    "UPDATE portfolios SET base_currency = ? WHERE id = ?",
                    [merged.base_currency, portfolio_id],
                )
            AuditLog(state).record(
                _actor(who),
                "tax_settings.update",
                "portfolio",
                portfolio_id,
                portfolio_id=portfolio_id,
                # The fields asked for, as they were and as they are now.
                details={
                    "old": current.model_dump(include=set(asked)),
                    "new": merged.model_dump(include=set(asked)),
                },
                ip=ip,
            )
            return _settings_view(state, portfolio_id)

    def preview_settings(
        self, who: Who, portfolio_id: str, body: TaxSettingsUpdate
    ) -> TaxSettingsChangeView:
        """The past sales and yearly estimates ``body`` would compute anew
        (REQ-BOOKS-TAX-24). Refused like the change itself, writes nothing."""
        _check_write(who)
        now = SYSTEM_CLOCK.now()
        with self._ctx.state() as state:
            current = _settings_view(state, portfolio_id)
            merged = current.model_copy(update=body.model_dump(exclude_none=True))
            _refuse_locked_change(state, portfolio_id, current, merged)
        sides = (current, merged)
        newest = [self._lot_inputs(portfolio_id, now, view=v) for v in sides]
        years = {
            d.disposed.year
            for inputs in newest
            for d in realized_disposals(inputs.fills, inputs.settings, inputs.picks, inputs.splits)
        }
        sales: list[TaxSaleChangeView] = []
        totals: list[TaxYearChangeView] = []
        for year in sorted(years, reverse=True):
            known_at, _ = self._data_time(portfolio_id, year, now)
            inputs = (
                newest
                if known_at == now
                else [self._lot_inputs(portfolio_id, known_at, view=v) for v in sides]
            )
            (old, old_tax), (new, new_tax) = (self._year_sales(i, year, known_at) for i in inputs)
            changes = changed_sales(
                old, new, same_currency=current.base_currency == merged.base_currency
            )
            sales.extend(
                TaxSaleChangeView(
                    ticker=c.ticker,
                    day=c.day,
                    quantity=c.quantity,
                    before=_sale_figures(c.before, current.base_currency),
                    after=_sale_figures(c.after, merged.base_currency),
                )
                for c in changes
            )
            if changes or abs(old_tax - new_tax) >= 0.005:
                totals.append(
                    TaxYearChangeView(
                        year=year, before_tax=old_tax, after_tax=new_tax, sales=len(changes)
                    )
                )
        return TaxSettingsChangeView(
            portfolio_id=portfolio_id,
            before_currency=current.base_currency,
            after_currency=merged.base_currency,
            changed=len(sales),
            sales=sales[:CHANGED_SALES_SHOWN],
            years=totals,
        )

    def _year_sales(
        self, inputs: _LotInputs, year: int, known_at: datetime
    ) -> tuple[dict[tuple[str, date], SaleResult], float]:
        """The year's sales and its estimated tax, crypto included."""
        fx = self._fx({f.currency for f in inputs.fills if f.currency}, inputs.base, known_at)

        def to_base(amount: float, currency: str | None, day: date) -> float | None:
            return fx.convert(amount, currency or inputs.base, inputs.base, day)

        disposals = [
            d
            for d in realized_disposals(inputs.fills, inputs.settings, inputs.picks, inputs.splits)
            if d.disposed.year == year
        ]
        got = self._year_tax(inputs, year, to_base)
        return sale_results(disposals, to_base), got.estimated_tax + got.crypto_tax

    def _year_tax(self, inputs: _LotInputs, year: int, to_base: Convert) -> YearTax:
        return year_tax(
            inputs.fills,
            inputs.settings,
            self._ctx.settings.tax.rates,
            year=year,
            picks=inputs.picks,
            splits=inputs.splits,
            to_base=to_base,
            crypto=inputs.crypto,
            crypto_rates=self._ctx.settings.tax.crypto_rates,
        )

    # ---- specific lots ---------------------------------------------------------------

    def picks(self, portfolio_id: str, sell_fill_id: int | None = None) -> list[LotPickView]:
        sql = (
            "SELECT p.sell_fill_id, p.buy_fill_id, p.quantity, f.ticker FROM tax_lot_picks p"
            " JOIN fills f ON f.id = p.sell_fill_id WHERE p.portfolio_id = ?"
        )
        params: list[object] = [portfolio_id]
        if sell_fill_id is not None:
            sql += " AND p.sell_fill_id = ?"
            params.append(sell_fill_id)
        with self._ctx.state() as state:
            rows = state.sql(sql + " ORDER BY p.sell_fill_id, p.buy_fill_id", params)
        return [
            LotPickView(
                sell_fill_id=r["sell_fill_id"],
                buy_fill_id=r["buy_fill_id"],
                ticker=r["ticker"],
                quantity=float(r["quantity"]),
            )
            for r in rows
        ]

    def set_picks(
        self, who: Who, portfolio_id: str, body: LotPicksUpdate, *, ip: str | None = None
    ) -> list[LotPickView]:
        """Replace the lots one sell fill closes. Every fill must be this
        portfolio's; the buys must be the same ticker, filled before the
        sell, and the quantities fit the sell and each buy."""
        _check_write(who)
        with self._ctx.state() as state, state.transaction():
            sell = _fill(state, portfolio_id, body.sell_fill_id)
            if sell is None or sell["side"] != "sell":
                raise ValidationError(f"fill {body.sell_fill_id} is not a sell of this portfolio")
            total = 0.0
            seen: set[int] = set()
            for pick in body.picks:
                if pick.buy_fill_id in seen:
                    raise ValidationError(f"buy fill {pick.buy_fill_id} is picked twice")
                seen.add(pick.buy_fill_id)
                buy = _fill(state, portfolio_id, pick.buy_fill_id)
                if buy is None or buy["side"] != "buy":
                    raise ValidationError(f"fill {pick.buy_fill_id} is not a buy of this portfolio")
                if buy["ticker"] != sell["ticker"]:
                    raise ValidationError(f"fill {pick.buy_fill_id} is another ticker")
                if (buy["filled_at"], buy["id"]) >= (sell["filled_at"], sell["id"]):
                    raise ValidationError(f"fill {pick.buy_fill_id} was not filled before the sell")
                if pick.quantity > float(buy["quantity"]) + _EPS:
                    raise ValidationError(f"more than fill {pick.buy_fill_id} bought")
                total += pick.quantity
            if total > float(sell["quantity"]) + _EPS:
                raise ValidationError("the picks add up to more than the sell")
            before = state.sql(
                "SELECT buy_fill_id, quantity FROM tax_lot_picks WHERE sell_fill_id = ?"
                " ORDER BY buy_fill_id",
                [body.sell_fill_id],
            )
            state.execute("DELETE FROM tax_lot_picks WHERE sell_fill_id = ?", [body.sell_fill_id])
            now = _now()
            for pick in body.picks:
                state.execute(
                    "INSERT INTO tax_lot_picks (portfolio_id, sell_fill_id, buy_fill_id,"
                    " quantity, created_at, created_by) VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        portfolio_id,
                        body.sell_fill_id,
                        pick.buy_fill_id,
                        pick.quantity,
                        now,
                        _actor(who),
                    ],
                )
            AuditLog(state).record(
                _actor(who),
                "tax_lot_picks.set",
                "fill",
                str(body.sell_fill_id),
                portfolio_id=portfolio_id,
                details={
                    "old": [dict(r) for r in before],
                    "new": [p.model_dump() for p in body.picks],
                },
                ip=ip,
            )
        return self.picks(portfolio_id, body.sell_fill_id)

    # ---- estimates (roadmap 23.5) ---------------------------------------------------

    def preview(
        self,
        portfolio_id: str,
        *,
        ticker: str,
        side: Literal["buy", "sell"],
        quantity: float,
        price: float | None = None,
        now: datetime | None = None,
    ) -> TaxPreviewView:
        """The lots a trade would close under the portfolio's lot method,
        its realised gain, holding periods, estimated tax and after-tax
        proceeds, and a US wash sale warning. Nothing is placed."""
        if not quantity > 0:
            raise ValidationError("quantity must be above zero")
        when = now or SYSTEM_CLOCK.now()
        ticker = ticker.upper()
        price_day: date | None = None
        if price is None:
            mark = self._marks([ticker], when.date()).get(ticker)
            if mark is None:
                raise ValidationError(f"no close for {ticker} in the lake; give the price")
            price_day, price = mark
        inputs = self._lot_inputs(portfolio_id, SYSTEM_CLOCK.now())
        currency = self._currencies([ticker]).get(ticker) or inputs.base
        got = preview_trade(
            inputs.fills,
            inputs.settings,
            self._ctx.settings.tax.rates,
            ticker=ticker,
            side=side,
            quantity=quantity,
            price=price * _multiplier(ticker),
            when=when,
            currency=currency,
            past_picks=inputs.picks,
            splits=inputs.splits,
            crypto=inputs.crypto | _crypto(self._asset_classes([ticker])),
            crypto_rates=self._ctx.settings.tax.crypto_rates,
        )
        if any(not lot.cost_known for lot in got.lots):
            raise ValidationError(
                f"the cost of these {ticker} shares is unknown: they came from a holdings export"
                " and no purchase trade of them is imported, so no gain can be worked out"
            )
        return TaxPreviewView(
            portfolio_id=portfolio_id,
            ticker=ticker,
            side=side,
            quantity=quantity,
            price=price,
            price_as_of=price_day,
            currency=currency,
            jurisdiction=inputs.settings.jurisdiction,
            lot_method=inputs.settings.lot_method,
            lots=[
                PreviewLotView(
                    open_fill_id=lot.open_fill_id,
                    kind=lot.kind,  # type: ignore[arg-type]
                    quantity=lot.quantity,
                    acquired=lot.acquired,
                    holding_period=lot.holding_period,
                    cost_basis=lot.cost_basis,
                    proceeds=lot.proceeds,
                    gain=lot.gain,
                    wash_sale_disallowed=lot.wash_sale_disallowed,
                    matching=lot.matching,
                )
                for lot in got.lots
            ],
            proceeds=got.proceeds,
            realized_gain=got.realized_gain,
            short_term_gain=got.short_term_gain,
            long_term_gain=got.long_term_gain,
            wash_sale_disallowed=got.wash_sale_disallowed,
            estimated_tax=got.estimated_tax,
            after_tax_proceeds=got.after_tax_proceeds,
            year_tax_change=got.year_tax_change,
            wash_sale_warning=got.wash_sale_warning,
            rates=TaxRatesView(short_term=got.rates.short_term, long_term=got.rates.long_term),
            exempt=got.exempt,
        )

    def year(self, portfolio_id: str, year: int | None = None) -> TaxYearView:
        """The gains realised in ``year`` (default this year, up to today)
        and the estimated tax on them, in the base currency."""
        now = SYSTEM_CLOCK.now()
        year = year or now.year
        _check_year(year)
        known_at, fixed = self._data_time(portfolio_id, year, now)
        inputs = self._lot_inputs(portfolio_id, known_at)
        fx = RatesUsed(
            self._fx({f.currency for f in inputs.fills if f.currency}, inputs.base, known_at)
        )

        def to_base(amount: float, currency: str | None, day: date) -> float | None:
            return fx.convert(amount, currency or inputs.base, inputs.base, day)

        got = self._year_tax(inputs, year, to_base)
        rules = regime(inputs.settings.jurisdiction)
        return TaxYearView(
            portfolio_id=portfolio_id,
            year=year,
            base_currency=inputs.base,
            jurisdiction=inputs.settings.jurisdiction,
            short_term_gain=got.short_term_gain,
            long_term_gain=got.long_term_gain,
            wash_sale_disallowed=got.wash_sale_disallowed,
            estimated_tax=got.estimated_tax,
            disposals=got.disposals,
            unconverted=got.unconverted,
            cost_unknown=got.cost_unknown,
            rates=TaxRatesView(short_term=got.rates.short_term, long_term=got.rates.long_term),
            exempt=got.exempt,
            exemption=rules.exemption if got.exempt else None,
            adviser_note=rules.adviser_note,
            crypto_rate=got.crypto_rate,
            crypto_gain=got.crypto_gain,
            crypto_tax=got.crypto_tax,
            crypto_disposals=got.crypto_disposals,
            crypto_rule=rules.crypto_rule if got.crypto_rate is not None else None,
            data_known_at=fixed,
            fx_first_day=fx.first,
            fx_last_day=fx.last,
            fx_stale_day=fx.stale,
        )

    # ---- exports ----------------------------------------------------------------------

    def gains_csv(self, portfolio_id: str, year: int, *, who: Who | None = None) -> str:
        """Realized gains per lot disposed in ``year`` (see ``stonks.tax.lots``)."""
        return self._make_year(portfolio_id, year, ("gains",), who).texts[0]

    def gains_list(self, portfolio_id: str, year: int) -> list[dict[str, Any]]:
        """The rows of :meth:`gains_csv`, read from the same data. No file is kept."""
        _check_year(year)
        known_at, _ = self._data_time(portfolio_id, year, SYSTEM_CLOCK.now())
        inputs = self._lot_inputs(portfolio_id, known_at)
        return self._gains(inputs, year, known_at, [])[0]

    def dividends_csv(self, portfolio_id: str, year: int, *, who: Who | None = None) -> str:
        """Dividends with an ex-date in ``year``, from the corporate action
        ledger: gross = per share x shares held, net = the cash credited,
        withholding = gross - net, with the country that withheld it."""
        return self._make_year(portfolio_id, year, ("dividends",), who).texts[0]

    def open_lots_csv(
        self, portfolio_id: str, as_of: date | None = None, *, who: Who | None = None
    ) -> str:
        """The lots still open at the end of ``as_of`` (default today, UTC):
        cost basis, days held, holding period, and the value and unrealized
        gain at the latest close on or before that day (roadmap 13.12). A day
        of a closed year uses the data that year's files use, once fixed."""
        now = SYSTEM_CLOCK.now()
        day = as_of or now.date()
        if not date(1900, 1, 1) <= day <= date(2200, 12, 31):
            raise ValidationError("as_of must be between 1900 and 2200")
        known_at, fixed = self._data_time(portfolio_id, day.year, now)
        with self._ctx.state() as state:
            view = _settings_view(state, portfolio_id)
            notes = _data_notes(state, portfolio_id, day.year, fixed)
        inputs = self._lot_inputs(portfolio_id, known_at, view=view)
        notes += _note_rows(_history_note(inputs))
        file = open_lots_file(day, self._open_lot_rows(inputs, day, known_at), notes)
        text = file.text(inputs.settings, inputs.base)
        with self._ctx.state() as state, state.transaction():
            keep_file(
                state,
                portfolio_id,
                day.year,
                file,
                text,
                settings=_kept_settings(view),
                made_at=now,
                data_known_at=known_at,
                actor=_maker(who),
            )
        return text

    def open_lots_list(self, portfolio_id: str, as_of: date | None = None) -> list[dict[str, Any]]:
        """The rows of :meth:`open_lots_csv`, read from the same data. No file is kept."""
        now = SYSTEM_CLOCK.now()
        day = as_of or now.date()
        if not date(1900, 1, 1) <= day <= date(2200, 12, 31):
            raise ValidationError("as_of must be between 1900 and 2200")
        known_at, _ = self._data_time(portfolio_id, day.year, now)
        inputs = self._lot_inputs(portfolio_id, known_at)
        return self._open_lot_rows(inputs, day, known_at)

    def pack(self, portfolio_id: str, year: int, *, who: Who | None = None) -> bytes:
        """The year's tax pack as a ZIP: gains, dividends, open lots at the
        end of the year, fees and interest, with a README
        (REQ-BOOKS-TAX-22). For the year that still runs the open lots are
        today's."""
        _check_year(year)
        today = SYSTEM_CLOCK.now().date()
        if year > today.year:
            raise ValidationError(f"{year} has not started")
        made = self._make_year(portfolio_id, year, YEAR_FILES, who)
        view = made.view
        notes = [view.matching_rule] if view.matching_rule else []
        notes.extend(made.history)
        if year == today.year and (today.month, today.day) != (12, 31):
            notes.append(f"The year still runs: these files go up to {today.isoformat()}.")
        notes.extend(n.removeprefix("# ") for n in made.notes)
        return build_pack(
            made.files,
            portfolio=portfolio_id,
            year=year,
            base=view.base_currency,
            settings=_tax_settings(view),
            notes=notes,
        )

    def _make_year(
        self, portfolio_id: str, year: int, kinds: Sequence[YearFile], who: Who | None
    ) -> _Made:
        """The year's files, kept as made. The first of a closed year fixes
        the rates and corporate actions all of them use."""
        _check_year(year)
        now = SYSTEM_CLOCK.now()
        closed = year_closed(year, now.date())
        known_at, fixed = self._data_time(portfolio_id, year, now)
        while True:
            used = (fixed or now) if closed else None
            with self._ctx.state() as state:
                view = _settings_view(state, portfolio_id)
                notes = _data_notes(state, portfolio_id, year, used)
            files, history = self._files(portfolio_id, year, kinds, view, known_at, notes)
            texts = [f.text(_tax_settings(view), view.base_currency) for f in files]
            with self._ctx.state() as state, state.transaction():
                times = known_times(state, portfolio_id, year) if closed else []
                if not times or times[-1] == known_at:
                    if closed and not times:
                        fix_year(state, portfolio_id, year, known_at, _maker(who))
                    for file, text in zip(files, texts, strict=True):
                        keep_file(
                            state,
                            portfolio_id,
                            year,
                            file,
                            text,
                            settings=_kept_settings(view),
                            made_at=now,
                            data_known_at=known_at,
                            actor=_maker(who),
                        )
                    return _Made(view=view, files=files, texts=texts, notes=notes, history=history)
                # another file fixed or rebuilt the year meanwhile: use its data
                known_at = fixed = times[-1]

    def _files(
        self,
        portfolio_id: str,
        year: int,
        kinds: Sequence[YearFile],
        view: TaxSettingsView,
        known_at: datetime,
        notes: Sequence[str],
    ) -> tuple[list[PackFile], list[str]]:
        """The files, and the warning on sales with no purchase on record."""
        base = view.base_currency
        out: list[PackFile] = []
        inputs = (
            self._lot_inputs(portfolio_id, known_at, view=view)
            if {"gains", "open_lots", "fees"} & set(kinds)
            else None
        )
        history = _history_note(inputs) if inputs is not None else []
        lot_notes = [*notes, *_note_rows(history)]
        if inputs is not None and "gains" in kinds:
            out.append(gains_file(year, *self._gains(inputs, year, known_at, lot_notes)))
        if "dividends" in kinds:
            events = self._dividend_events(portfolio_id, year, known_at)
            fx = self._fx({e.currency for e in events if e.currency}, base, known_at)

            def to_base(amount: float, currency: str | None, day: date) -> float | None:
                return fx.convert(amount, currency or base, base, day)

            held = withholding_note(withholding_by_country(events, year, base, to_base), base)
            rows = dividend_rows(events, year, base, fx)
            out.append(dividends_file(year, rows, [*([held] if held else []), *notes]))
        if inputs is not None and "open_lots" in kinds:
            day = min(date(year, 12, 31), SYSTEM_CLOCK.now().date())
            out.append(open_lots_file(day, self._open_lot_rows(inputs, day, known_at), lot_notes))
        if inputs is not None and {"fees", "interest"} & set(kinds):
            with self._ctx.state() as state:
                fees, interest = _charges(state, portfolio_id, base)
            fees = [
                *(
                    Charge(f.day, "trade", f.fee, f.currency, f.ticker, "commission")
                    for f in inputs.fills
                    if f.fee > _EPS
                ),
                *fees,
            ]
            charged = {c.currency for c in (*fees, *interest) if c.currency}
            rates = self._fx(charged, base, known_at)
            if "fees" in kinds:
                out.append(fees_file(year, fee_rows(fees, year, base, rates), notes))
            if "interest" in kinds:
                out.append(interest_file(year, interest_rows(interest, year, base, rates), notes))
        return out, history

    def _gains(
        self, inputs: _LotInputs, year: int, known_at: datetime, notes: Sequence[str]
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """The gains file's rows and note rows."""
        disposals = realized_disposals(inputs.fills, inputs.settings, inputs.picks, inputs.splits)
        fx = self._fx({f.currency for f in inputs.fills if f.currency}, inputs.base, known_at)
        rows = gains_rows(disposals, year, inputs.base, fx, inputs.asset_classes)
        got = self._year_tax(
            inputs, year, lambda a, c, d: fx.convert(a, c or inputs.base, inputs.base, d)
        )
        extra = list(notes)
        if got.crypto_rate is not None and got.crypto_disposals:
            extra.insert(
                0,
                f"# Crypto sold in {year}, taxed apart at {got.crypto_rate:.1%}: gain "
                f"{got.crypto_gain:.2f} {inputs.base}, estimated tax {got.crypto_tax:.2f} "
                f"{inputs.base}. These rows have asset_class crypto.",
            )
        return rows, extra

    def _open_lot_rows(
        self, inputs: _LotInputs, day: date, known_at: datetime
    ) -> list[dict[str, Any]]:
        lots = open_lots(inputs.fills, day, inputs.settings, inputs.picks, inputs.splits)
        prices = self._marks(sorted({lot.ticker for lot in lots}), day)
        currencies = {lot.currency for lot in lots if lot.currency}
        currencies |= {p.currency for lot in lots for p in lot.cost_parts if p.currency}
        fx = self._fx(currencies, inputs.base, known_at)
        return open_lot_rows(lots, day, inputs.base, fx, prices)

    # ---- what a closed year's files use (REQ-BOOKS-INT-4, REQ-BOOKS-AUD-3) -----------

    def _data_time(
        self, portfolio_id: str, year: int, now: datetime
    ) -> tuple[datetime, datetime | None]:
        """``(known_at, fixed)``: the exchange rates and corporate actions
        ``year`` reads are those known at ``known_at``. ``fixed`` is when its
        files fixed them, ``None`` while they use the newest."""
        if not year_closed(year, now.date()):
            return now, None
        with self._ctx.state() as state:
            times = known_times(state, portfolio_id, year)
        return (times[-1], times[-1]) if times else (now, None)

    def year_data(self, portfolio_id: str, year: int) -> TaxYearDataView:
        """Which data the year's files use, and the corporate actions that
        came later."""
        _check_year(year)
        _, fixed = self._data_time(portfolio_id, year, SYSTEM_CLOCK.now())
        with self._ctx.state() as state:
            later = actions_of_year(state, portfolio_id, year, after=fixed) if fixed else []
        return TaxYearDataView(
            portfolio_id=portfolio_id,
            year=year,
            closed=year_closed(year),
            data_known_at=fixed,
            new_actions=later,
        )

    def rebuild_year(
        self, who: Who, portfolio_id: str, year: int, *, ip: str | None = None
    ) -> TaxYearDataView:
        """From now on the closed year's files use the exchange rates and
        corporate actions known now, and name the actions that are new. The
        earlier files stay in :meth:`files`. Audited."""
        _check_write(who)
        _check_year(year)
        now = SYSTEM_CLOCK.now()
        if not year_closed(year, now.date()):
            raise ConflictError(f"{year} is not over: its files always use the newest data")
        with self._ctx.state() as state, state.transaction():
            times = known_times(state, portfolio_id, year)
            if not times:
                raise ConflictError(
                    f"no tax file of {year} was made yet: the first one uses the newest data"
                )
            added = actions_of_year(state, portfolio_id, year, after=times[-1], until=now)
            fix_year(state, portfolio_id, year, now, _actor(who))
            AuditLog(state).record(
                _actor(who),
                "tax_year.rebuild",
                "portfolio",
                portfolio_id,
                portfolio_id=portfolio_id,
                details={
                    "old": {"year": year, "data_known_at": _minute(times[-1])},
                    "new": {
                        "year": year,
                        "data_known_at": _minute(now),
                        "corporate_actions": [a.words() for a in added],
                    },
                },
                ip=ip,
            )
        return self.year_data(portfolio_id, year)

    def files(
        self, portfolio_id: str, year: int | None = None, *, limit: int = 50, offset: int = 0
    ) -> Page[TaxFileView]:
        """The tax files made so far, newest first."""
        with self._ctx.state() as state:
            items, total = kept_files(state, portfolio_id, year, limit=limit, offset=offset)
        return Page[TaxFileView](items=items, total=total, limit=limit, offset=offset)

    def file(self, portfolio_id: str, file_id: int) -> tuple[str, str]:
        """``(name, content)`` of an earlier file, byte for byte as made."""
        with self._ctx.state() as state:
            found = kept_file(state, portfolio_id, file_id)
        if found is None:
            raise NotFoundError(f"no tax file {file_id} in this portfolio")
        return found

    def open_lots(self, portfolio_id: str, as_of: date) -> list[OpenLot]:
        """The lots still open at the end of ``as_of`` (the planner's tax
        preview, roadmap 23.16). The caller has resolved the portfolio."""
        inputs = self._lot_inputs(portfolio_id, SYSTEM_CLOCK.now())
        return open_lots(inputs.fills, as_of, inputs.settings, inputs.picks, inputs.splits)

    def realised_before_wash(self, portfolio_id: str, start: date, end: date) -> list[Realised]:
        """Realised gains closed in ``[start, end]`` before any wash sale
        adjustment, for the agreement check with the journal
        (REQ-BOOKS-PNL-16). The same fills, splits and fees as the tax files,
        closed oldest lot first: UK share matching and a chosen lot method
        find another cost by law or by choice, which is no error. A sale of
        shares whose cost is unknown has no gain, so it is left out."""
        inputs = self._lot_inputs(portfolio_id, SYSTEM_CLOCK.now())
        plain = TaxSettings(jurisdiction="us", lot_method="fifo", wash_sales=False)
        disposals = realized_disposals(inputs.fills, plain, None, inputs.splits)
        known = [d for d in disposals if d.cost_known]
        return tax_realised(known, start, end, default_currency=inputs.base)

    def trade_currencies(self, tickers: list[str]) -> dict[str, str]:
        """Each ticker's trade currency in its major unit, as fills are
        priced (unknown ones left out)."""
        return self._currencies(tickers)

    def _lot_inputs(
        self, portfolio_id: str, known_at: datetime, *, view: TaxSettingsView | None = None
    ) -> _LotInputs:
        """The portfolio's fills (fees in the trade currency), lot picks,
        splits and tax settings: what the lot replay reads. The splits and
        exchange rates are those known at ``known_at``. ``view`` stands in
        for the stored settings."""
        with self._ctx.state() as state:
            view = view or _settings_view(state, portfolio_id)
            raw = state.sql(
                f"SELECT f.id, f.ticker, {AS_TRADED}, f.fee, f.fee_currency, f.filled_at,"
                " o.side"
                " FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
                f" WHERE f.portfolio_id = ?{own_fills(state, portfolio_id)}"
                " ORDER BY f.filled_at, f.id",
                [portfolio_id],
            )
            pick_rows = state.sql(
                "SELECT sell_fill_id, buy_fill_id, quantity FROM tax_lot_picks"
                " WHERE portfolio_id = ? ORDER BY sell_fill_id, buy_fill_id",
                [portfolio_id],
            )
            split_rows = state.sql(
                "SELECT ticker, ex_date, value, applied_at FROM corporate_action_ledger"
                " WHERE portfolio_id = ? AND kind = 'split' ORDER BY ex_date, ticker",
                [portfolio_id],
            )
            outside = outside_trades(state, portfolio_id)
            settled = settled_fills(state, portfolio_id)
            opening = opening_holdings(state, portfolio_id, outside)
        splits = [
            TaxSplit(
                ticker=r["ticker"],
                ex_date=date.fromisoformat(str(r["ex_date"])[:10]),
                ratio=float(r["value"]),
            )
            for r in split_rows
            if _known(r["applied_at"], known_at)
        ]
        currencies = self._currencies(sorted({r["ticker"] for r in raw}))
        fee_fx = self._fx(
            {*currencies.values(), *(r["fee_currency"] for r in raw if r["fee_currency"])},
            view.base_currency,
            known_at,
        )

        def fee_of(r: Any) -> float:
            """The fee in the trade's currency (a broker may report the
            commission in another one, ``fills.fee_currency``)."""
            fee = float(r["fee"] or 0.0)
            source = r["fee_currency"]
            target = currencies.get(r["ticker"]) or view.base_currency
            if not fee or not source or source.upper() == target.upper():
                return fee
            day = _utc(r["filled_at"]).date()
            converted = fee_fx.convert(fee, source.upper(), target.upper(), day)
            if converted is None:
                raise ValidationError(
                    f"no FX rate from {source} to {target} on or before {day} for the "
                    f"commission of fill {r['id']}; ingest the rate (stonks ingest fx)"
                )
            return converted

        fills = [
            TaxFill(
                id=int(r["id"]),
                ticker=r["ticker"],
                side=r["side"],
                quantity=float(r["quantity"]),
                # an option fill's price is per share of the deliverable:
                # the lot counts it per contract
                price=float(r["price"]) * _multiplier(r["ticker"]),
                fee=fee_of(r),
                filled_at=_utc(r["filled_at"]),
                currency=currencies.get(r["ticker"]),
                # the premium of an assigned or exercised option goes into
                # the shares it delivered (REQ-ADV-OPTLIVE-19)
                settles_into=settled.get(int(r["id"])),
            )
            for r in raw
        ]
        fills.extend(_outside_fill(t) for t in outside)
        # shares a holdings export lists that no trade explains: held, at an
        # unknown cost (never the export's price, which is not what they cost)
        fills.extend(
            TaxFill(
                id=h.ledger_id,
                ticker=h.symbol,
                side="buy",
                quantity=h.quantity,
                price=0.0,
                fee=0.0,
                filled_at=h.opened_at,
                currency=h.currency,
                cost_known=False,
            )
            for h in opening
        )
        picks: dict[int, list[tuple[int, float]]] = {}
        for r in pick_rows:
            picks.setdefault(int(r["sell_fill_id"]), []).append(
                (int(r["buy_fill_id"]), float(r["quantity"]))
            )
        return _LotInputs(
            base=view.base_currency,
            settings=_tax_settings(view),
            fills=fills,
            picks=picks,
            splits=splits,
            asset_classes=self._asset_classes(sorted({f.ticker for f in fills})),
        )

    def dividends_list(self, portfolio_id: str, year: int) -> list[dict[str, Any]]:
        """The rows of :meth:`dividends_csv`, read from the same data. No file is kept."""
        _check_year(year)
        known_at, _ = self._data_time(portfolio_id, year, SYSTEM_CLOCK.now())
        base = self.settings(portfolio_id).base_currency
        events = self._dividend_events(portfolio_id, year, known_at)
        fx = self._fx({e.currency for e in events if e.currency}, base, known_at)
        return dividend_rows(events, year, base, fx)

    def dividend_year(self, portfolio_id: str, year: int | None = None) -> DividendYearView:
        """The year's dividends in the base currency with the contribution
        they owe (REQ-BOOKS-TAX-17): read on every call, so a domicile
        change shows at once."""
        now = SYSTEM_CLOCK.now()
        year = year or now.year
        _check_year(year)
        known_at, fixed = self._data_time(portfolio_id, year, now)
        view = self.settings(portfolio_id)
        events = self._dividend_events(portfolio_id, year, known_at)
        base = view.base_currency
        fx = RatesUsed(self._fx({e.currency for e in events if e.currency}, base, known_at))
        rate = dividend_contribution(
            view.jurisdiction, view.domicile, year, self._ctx.settings.tax.sdc_rates
        )
        lines: list[DividendLineView] = []
        gross = withholding = net = contribution = 0.0
        missing = 0
        for e in sorted(events, key=lambda x: (x.ex_date, x.ticker)):
            if e.ex_date.year != year:
                continue
            ccy = e.currency or base
            g = fx.convert(e.gross, ccy, base, e.ex_date)
            w = fx.convert(e.withholding, ccy, base, e.ex_date)
            n = fx.convert(e.net, ccy, base, e.ex_date)
            c = None if g is None else g * rate
            lines.append(
                DividendLineView(
                    ticker=e.ticker,
                    ex_date=e.ex_date,
                    currency=ccy,
                    gross=e.gross,
                    withholding=e.withholding,
                    net=e.net,
                    gross_base=g,
                    contribution=c,
                    source_country=e.country,
                )
            )
            if g is None or w is None or n is None or c is None:
                missing += 1
                continue
            gross, withholding, net, contribution = (
                gross + g,
                withholding + w,
                net + n,
                contribution + c,
            )
        rules = regime(view.jurisdiction)
        return DividendYearView(
            portfolio_id=portfolio_id,
            year=year,
            base_currency=base,
            jurisdiction=view.jurisdiction,
            domicile=view.domicile,
            contribution_rate=rate,
            gross=gross,
            withholding=withholding,
            net=net,
            contribution=contribution,
            dividends=lines,
            countries=[
                CountryWithholdingView(
                    country=c.country,
                    gross=c.gross,
                    withholding=c.withholding,
                    dividends=c.dividends,
                    unconverted=c.unconverted,
                )
                for c in withholding_by_country(
                    events, year, base, lambda a, c, d: fx.convert(a, c or base, base, d)
                )
            ],
            unconverted=missing,
            data_known_at=fixed,
            note=rules.dividend_contribution,
            fx_first_day=fx.first,
            fx_last_day=fx.last,
            fx_stale_day=fx.stale,
        )

    def _dividend_events(
        self, portfolio_id: str, year: int, known_at: datetime
    ) -> list[DividendEvent]:
        """The year's dividends that had reached the portfolio by ``known_at``,
        and those of its imports, each with its source country."""
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT ticker, ex_date, value, quantity_before, cash_delta, applied_at"
                " FROM corporate_action_ledger WHERE portfolio_id = ? AND kind = 'dividend'"
                " AND ex_date >= ? AND ex_date <= ? ORDER BY ex_date, ticker",
                [portfolio_id, f"{year}-01-01", f"{year}-12-31"],
            )
            revised = state.sql(
                "SELECT ticker, ex_date, quantity_before, cash_delta, replaced_at"
                " FROM corporate_action_revisions WHERE portfolio_id = ? AND kind = 'dividend'"
                " AND ex_date >= ? AND ex_date <= ? ORDER BY id DESC",
                [portfolio_id, f"{year}-01-01", f"{year}-12-31"],
            )
            imported = _imported_dividends(state, portfolio_id)
        # what a row said at known_at, the oldest it was replaced with since
        then = {
            (r["ticker"], r["ex_date"]): (r["quantity_before"], r["cash_delta"])
            for r in revised
            if not _known(r["replaced_at"], known_at)
        }
        paid = [
            (r, *then.get((r["ticker"], r["ex_date"]), (r["quantity_before"], r["cash_delta"])))
            for r in rows
        ]
        currencies = self._currencies(sorted({r["ticker"] for r in rows}))
        events = [
            DividendEvent(
                ticker=r["ticker"],
                ex_date=date.fromisoformat(str(r["ex_date"])[:10]),
                per_share=float(r["value"]),
                quantity=float(quantity),
                net=float(net),
                currency=currencies.get(r["ticker"]),
            )
            for r, quantity, net in paid
            if abs(float(quantity)) > _EPS and _known(r["applied_at"], known_at)
        ]
        events.extend(imported)
        countries = self._payer_countries(sorted({e.ticker for e in events}))
        return [replace(e, country=countries.get(e.ticker)) for e in events]

    # ---- lake reads -----------------------------------------------------------------

    def _currencies(self, tickers: list[str]) -> dict[str, str]:
        """Each ticker's money currency in the major unit (``GBP`` for a
        London quote in pence), the unit Stonks' fills are in. An option
        trades in its underlying's, else in its contract's own."""
        if not tickers:
            return {}
        with self._ctx.lake() as lake:
            return dict(money_units(lake, tickers).currencies)

    def _asset_classes(self, tickers: list[str]) -> dict[str, str]:
        """Each known ticker's asset class. A crypto pair is known by its
        suffix too, so an imported one counts."""
        if not tickers:
            return {}
        with self._ctx.lake() as lake:
            df = lake.sql(
                "SELECT id, asset_class FROM instruments"
                " WHERE id = ANY(?) AND asset_class IS NOT NULL",
                [tickers],
            )
        known = {t: "crypto" for t in tickers if t.upper().endswith(_CRYPTO_SUFFIX)}
        return known | {str(i): str(c) for i, c in zip(df["id"], df["asset_class"], strict=True)}

    def _payer_countries(self, tickers: list[str]) -> dict[str, str | None]:
        """The country each ticker's dividends are paid from. An imported
        instrument with no ticker goes by its ISIN."""
        if not tickers:
            return {}
        with self._ctx.lake() as lake:
            df = lake.sql(
                "SELECT id, isin, country_iso, security_type, address_country FROM instruments"
                " WHERE id = ANY(?)",
                [tickers],
            )
        found: dict[str, str | None] = {t: isin_country(t) for t in tickers}
        for r in df.to_dict("records"):
            found[str(r["id"])] = payer_country(
                isin=r["isin"],
                country_iso=r["country_iso"],
                security_type=r["security_type"],
                address_country=r["address_country"],
            )
        return found

    def _marks(self, tickers: list[str], day: date) -> dict[str, tuple[date, float]]:
        """The latest daily close on or before ``day`` per ticker, with its
        day, in the major unit like the lots it values."""
        if not tickers:
            return {}
        with self._ctx.lake() as lake:
            df = lake.sql(
                "SELECT ticker, max(date) AS day, arg_max(close, date) AS close"
                f" FROM {prices_relation(lake, tickers)}"
                " WHERE ticker = ANY(?) AND date <= ? AND close IS NOT NULL GROUP BY ticker",
                [tickers, day],
            )
            units = money_units(lake, tickers)
        return {
            str(r["ticker"]): (
                pd.to_datetime(str(r["day"])).date(),
                units.price(str(r["ticker"]), float(r["close"])),
            )
            for r in df.to_dict("records")
        }

    def _fx(self, currencies: set[str], base: str, known_at: datetime) -> FxRates:
        if not currencies - {base}:
            return FxRates([])
        with self._ctx.lake() as lake:
            return load_fx_rates(lake, {*currencies, base}, known_at=known_at)


@dataclass(frozen=True)
class _LotInputs:
    base: str
    settings: TaxSettings
    fills: list[TaxFill]
    picks: dict[int, list[tuple[int, float]]]
    splits: list[TaxSplit]
    asset_classes: dict[str, str]

    @property
    def crypto(self) -> frozenset[str]:
        return _crypto(self.asset_classes)


@dataclass(frozen=True)
class _Made:
    """Files just made and kept, with the settings and data notes in them."""

    view: TaxSettingsView
    files: list[PackFile]
    texts: list[str]
    notes: list[str]
    #: The warning on sales with no purchase on record (:func:`_history_note`).
    history: list[str]


def _crypto(asset_classes: dict[str, str]) -> frozenset[str]:
    return frozenset(t for t, c in asset_classes.items() if c == "crypto")


def _known(applied_at: object, known_at: datetime) -> bool:
    """Whether a corporate action had reached the portfolio by ``known_at``.
    One with no readable time always counts."""
    applied = utc_stamp(applied_at)
    return applied is None or applied <= known_at


def _data_notes(
    state: SqliteState, portfolio_id: str, year: int, known_at: datetime | None
) -> list[str]:
    """The note rows on the data a year's file uses (``known_at``: when it
    was fixed, ``None`` while it is the newest)."""
    times = known_times(state, portfolio_id, year) if known_at else []
    rebuilt = len(times) > 1
    added = (
        actions_of_year(state, portfolio_id, year, after=times[0], until=known_at)
        if rebuilt
        else []
    )
    return data_notes(known_at, rebuilt=rebuilt, added=added)


def _tax_settings(view: TaxSettingsView) -> TaxSettings:
    return TaxSettings(
        jurisdiction=view.jurisdiction,
        lot_method=view.lot_method,
        wash_sales=view.wash_sales,
        domicile=view.domicile,
    )


def _kept_settings(view: TaxSettingsView) -> dict[str, Any]:
    """The settings a kept file records."""
    return view.model_dump(
        include={"base_currency", "jurisdiction", "lot_method", "wash_sales", "domicile"}
    )


def _sale_figures(r: SaleResult, currency: str) -> TaxSaleFigures:
    return TaxSaleFigures(
        currency=currency,
        gain=r.gain,
        long_term_gain=r.long_term_gain,
        wash_sale_disallowed=r.wash_sale_disallowed,
    )


def _maker(who: Who | None) -> str:
    return _actor(who) if who is not None else "service:system"


def _minute(t: datetime) -> str:
    return f"{t.astimezone(UTC):%Y-%m-%d %H:%M} UTC"


def _imported(state: SqliteState, portfolio_id: str, kind: str) -> list[Any]:
    """Activities a CSV statement import added to this portfolio."""
    return state.sql(
        "SELECT a.id, a.ticker, a.raw_symbol, a.quantity, a.price, a.amount, a.fee,"
        " a.currency, a.trade_date, a.description FROM broker_activities a"
        " JOIN broker_connections c ON c.id = a.connection_id"
        " WHERE a.portfolio_id = ? AND c.provider = 'csv' AND a.kind = ?"
        " AND a.trade_date IS NOT NULL ORDER BY a.trade_date, a.id",
        [portfolio_id, kind],
    )


def _outside_fill(trade: OutsideTrade) -> TaxFill:
    """A synced or imported trade as a lot fill. Price and fee are in the
    currency its source named (a DEGIRO trade's account currency) in its
    major unit, so a row in pence meets closes in pounds. The instrument
    is its ticker, or its ISIN when no ticker maps."""
    return TaxFill(
        id=trade.ledger_id,
        ticker=trade.symbol,
        side=trade.side,
        quantity=trade.quantity,
        price=trade.price * _multiplier(trade.symbol),
        fee=trade.fee,
        filled_at=trade.traded_at,
        currency=trade.currency,
    )


def _history_note(inputs: _LotInputs) -> list[str]:
    """A warning naming the tickers where a broker's or an import's sale sold
    more than the trades on record held. A broker sync often starts after
    the purchase, and the replay then reads that sale as a short sale."""
    due: dict[str, list[TaxSplit]] = {}
    for split in sorted(inputs.splits, key=lambda s: s.ex_date):
        due.setdefault(split.ticker, []).append(split)
    held: dict[str, float] = {}
    short: set[str] = set()
    for f in sorted(inputs.fills, key=lambda f: (f.filled_at, f.id)):
        waiting = due.get(f.ticker, [])
        while waiting and waiting[0].ex_date <= f.day:
            held[f.ticker] = held.get(f.ticker, 0.0) * waiting.pop(0).ratio
        signed = f.quantity if f.side == "buy" else -f.quantity
        held[f.ticker] = held.get(f.ticker, 0.0) + signed
        if f.id >= ACTIVITY_ID_BASE and f.side == "sell" and held[f.ticker] < -_EPS:
            short.add(f.ticker)
    if not short:
        return []
    return [
        f"{', '.join(sorted(short))}: your broker or an import reports more sold than bought here, "
        "so the sale counts as a short sale. If you bought earlier, import the older statements."
    ]


def _note_rows(notes: Sequence[str]) -> list[str]:
    """``notes`` as the note rows at the end of a file."""
    return [f"# {n}" for n in notes]


def _imported_dividends(state: SqliteState, portfolio_id: str) -> list[DividendEvent]:
    """Imported dividends per instrument, day and currency: the gross is
    what was paid, the withholding the dividend tax lines (negative
    amounts) of the same day. The shares held come from the imported
    trades; unknown, the event counts one unit at the whole gross."""
    held: dict[str, list[tuple[date, float]]] = {}
    for t in _imported(state, portfolio_id, "trade"):
        symbol = t["ticker"] or t["raw_symbol"]
        if symbol:
            held.setdefault(str(symbol), []).append(
                (date.fromisoformat(str(t["trade_date"])[:10]), float(t["quantity"] or 0.0))
            )
    grouped: dict[tuple[str, date, str | None], list[float]] = {}
    for r in _imported(state, portfolio_id, "dividend"):
        symbol = r["ticker"] or r["raw_symbol"]
        if not symbol or r["amount"] is None:
            continue
        key = (str(symbol), date.fromisoformat(str(r["trade_date"])[:10]), r["currency"])
        grouped.setdefault(key, []).append(float(r["amount"]))
    events: list[DividendEvent] = []
    for (symbol, day, currency), amounts in sorted(grouped.items(), key=lambda kv: kv[0][:2]):
        gross = sum(a for a in amounts if a > 0)
        if gross <= _EPS:
            continue
        shares = sum(q for d, q in held.get(symbol, []) if d <= day)
        quantity = shares if shares > _EPS else 1.0
        events.append(
            DividendEvent(
                ticker=symbol,
                ex_date=day,
                per_share=gross / quantity,
                quantity=quantity,
                net=sum(amounts),
                currency=currency,
            )
        )
    return events


def _charges(state: SqliteState, portfolio_id: str, base: str) -> tuple[list[Charge], list[Charge]]:
    """``(fees, interest)`` that no fill carries: the fee and interest lines
    of broker syncs and imports (a line both brought counts once), and what
    a simulated book was charged for shorts and negative cash. A charge
    takes cash out, so a fee turns positive and interest keeps its sign."""
    fees: list[Charge] = []
    interest: list[Charge] = []
    doubled = matched_import_ids(state, portfolio_id)
    for r in state.sql(
        "SELECT a.id, a.kind, a.trade_date, a.ticker, a.raw_symbol, a.amount, a.description,"
        " COALESCE(a.currency, acct.currency) AS currency FROM broker_activities a"
        " LEFT JOIN broker_accounts acct ON acct.connection_id = a.connection_id"
        " AND acct.external_account_id = a.external_account_id"
        " WHERE a.portfolio_id = ? AND a.kind IN ('fee', 'interest')"
        " AND a.amount IS NOT NULL AND a.trade_date IS NOT NULL ORDER BY a.trade_date, a.id",
        [portfolio_id],
    ):
        if int(r["id"]) in doubled:
            continue
        is_fee = r["kind"] == "fee"
        charge = Charge(
            day=date.fromisoformat(str(r["trade_date"])[:10]),
            source="broker",
            amount=-float(r["amount"]) if is_fee else float(r["amount"]),
            currency=r["currency"],
            ticker=r["ticker"] or r["raw_symbol"],
            description=r["description"],
        )
        (fees if is_fee else interest).append(charge)
    for r in state.sql(
        "SELECT as_of, ticker, kind, amount FROM financing_charges WHERE portfolio_id = ?"
        " ORDER BY as_of, id",
        [portfolio_id],
    ):
        day, amount = date.fromisoformat(str(r["as_of"])[:10]), float(r["amount"])
        if r["kind"] == "borrow_fee":
            fees.append(Charge(day, "financing", -amount, base, r["ticker"], "borrow fee"))
        else:
            interest.append(
                Charge(day, "financing", amount, base, None, "interest on negative cash")
            )
    return fees, interest


def _check_year(year: int) -> None:
    if not 1900 <= year <= 2200:
        raise ValidationError("year must be between 1900 and 2200")


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _fill(state: SqliteState, portfolio_id: str, fill_id: int) -> Any:
    rows = state.sql(
        f"SELECT f.id, f.ticker, {AS_TRADED}, f.filled_at, o.side FROM fills f"
        " JOIN orders o ON o.client_id = f.order_client_id"
        f" WHERE f.id = ? AND f.portfolio_id = ?{own_fills(state, portfolio_id)}",
        [fill_id, portfolio_id],
    )
    return rows[0] if rows else None


def _refuse_locked_change(
    state: SqliteState, portfolio_id: str, current: TaxSettingsView, merged: TaxSettingsView
) -> None:
    """The jurisdiction and base currency are the live account profile's
    too (migration 040), so they are locked while the portfolio trades real
    money, like the profile."""
    from stonks.production.live.stages import get_stage, trades_real_money

    changed = (merged.jurisdiction, merged.base_currency) != (
        current.jurisdiction,
        current.base_currency,
    )
    stage = get_stage(state, portfolio_id)
    if changed and trades_real_money(stage):
        raise ConflictError(
            "the jurisdiction and base currency are locked while the portfolio trades real"
            f" money ({stage}): demote it to a lower stage to change them"
        )


def _is_locked(state: SqliteState, portfolio_id: str) -> bool:
    """Whether the portfolio's stage trades real money (see ``_refuse_locked_change``)."""
    from stonks.production.live.stages import get_stage, trades_real_money

    return trades_real_money(get_stage(state, portfolio_id))


def _settings_view(state: SqliteState, portfolio_id: str) -> TaxSettingsView:
    base = state.sql("SELECT base_currency FROM portfolios WHERE id = ?", [portfolio_id])
    row = state.sql(
        "SELECT jurisdiction, lot_method, wash_sales, domicile, updated_at"
        " FROM portfolio_tax_settings"
        " WHERE portfolio_id = ?",
        [portfolio_id],
    )
    currency = str(base[0]["base_currency"]).upper() if base else "USD"
    locked = _is_locked(state, portfolio_id)
    if not row:
        return TaxSettingsView(
            portfolio_id=portfolio_id,
            base_currency=currency,
            jurisdiction="us",
            lot_method="fifo",
            wash_sales=True,
            locked=locked,
            matching_rule=regime("us").matching_rule,
            coverage=regime("us").coverage,
        )
    r = row[0]
    rules = regime(r["jurisdiction"])
    return TaxSettingsView(
        portfolio_id=portfolio_id,
        base_currency=currency,
        jurisdiction=r["jurisdiction"],
        lot_method=r["lot_method"],
        wash_sales=bool(r["wash_sales"]),
        domicile=r["domicile"],
        updated_at=datetime.fromisoformat(r["updated_at"]),
        locked=locked,
        exemption=rules.exemption,
        adviser_note=rules.adviser_note,
        matching_rule=rules.matching_rule,
        coverage=rules.coverage,
    )


def _multiplier(ticker: str) -> float:
    """Money per unit of price for one unit held: an option contract's
    multiplier, 1 for anything else."""
    from stonks.core.instruments import InstrumentBook

    return InstrumentBook().multiplier(ticker)
