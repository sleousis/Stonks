"""TaxService (roadmap 20.5): a portfolio's tax settings, specific-lot
picks, yearly CSV exports of realized gains and dividends, and the open
lots on a day (roadmap 13.12).

Callers resolve ``portfolio_id`` to one the caller owns first
(``PortfolioService.resolve`` in the API, ``owned_portfolio`` in the CLI).
Writes take the caller (a :class:`Principal` from the API, or a bare
:class:`Scope` from the CLI) and write an ``audit_log`` row."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from stonks.accounts import Role, Scope
from stonks.accounts.audit import AuditLog
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, ValidationError
from stonks.app.serialize import UtcDatetime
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
from stonks.core.jurisdictions import Jurisdiction
from stonks.fx import FxRates, RatesUsed, load_fx_rates
from stonks.fx.units import money_units
from stonks.insights.realised import Realised, tax_realised
from stonks.options.live.events import settled_fills
from stonks.store.bars import prices_relation
from stonks.store.state import SqliteState
from stonks.tax import (
    DIVIDEND_COLUMNS,
    GAINS_COLUMNS,
    OPEN_LOT_COLUMNS,
    DividendEvent,
    Matching,
    OpenLot,
    TaxFill,
    TaxSettings,
    TaxSplit,
    dividend_rows,
    file_notes,
    gains_rows,
    open_lot_rows,
    open_lots,
    realized_disposals,
    to_csv,
)
from stonks.tax.export import ESTIMATE_NOTICE, supported_notice
from stonks.tax.pack import Charge, build_pack, fee_rows, interest_rows, pack_files
from stonks.tax.preview import preview_trade, year_tax
from stonks.tax.regimes import Domicile, dividend_contribution, regime

LotMethod = Literal["fifo", "specific"]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
Who = Principal | Scope

_EPS = 1e-9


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
    cost_basis: float
    proceeds: float
    gain: float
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
    fx_first_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts in the base currency; "
        "null when no rate was needed (REQ-BOOKS-X-12).",
    )
    fx_last_day: date | None = Field(default=None, description="The newest one.")
    fx_stale_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts that is more than 7 days "
        "older than the day it converts; null when every rate is fresh (REQ-BOOKS-ST-3).",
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
    unconverted: int = Field(description="Dividends left out for want of an FX rate.")
    note: str | None = Field(default=None, description="The contribution rule, when one applies.")
    fx_first_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts in the base currency; "
        "null when no rate was needed (REQ-BOOKS-X-12).",
    )
    fx_last_day: date | None = Field(default=None, description="The newest one.")
    fx_stale_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts that is more than 7 days "
        "older than the day it converts; null when every rate is fresh (REQ-BOOKS-ST-3).",
    )
    notice: str = Field(
        default=ESTIMATE_NOTICE,
        description="Says this is an estimate, not a tax filing and not tax advice.",
    )


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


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
            merged = current.model_copy(
                update={k: v for k, v in body.model_dump().items() if v is not None}
            )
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
        when = now or datetime.now(UTC)
        ticker = ticker.upper()
        price_day: date | None = None
        if price is None:
            mark = self._marks([ticker], when.date()).get(ticker)
            if mark is None:
                raise ValidationError(f"no close for {ticker} in the lake; give the price")
            price_day, price = mark
        inputs = self._lot_inputs(portfolio_id)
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
        today = datetime.now(UTC).date()
        year = year or today.year
        _check_year(year)
        inputs = self._lot_inputs(portfolio_id)
        fx = RatesUsed(self._fx({f.currency for f in inputs.fills if f.currency}, inputs.base))

        def to_base(amount: float, currency: str | None, day: date) -> float | None:
            return fx.convert(amount, currency or inputs.base, inputs.base, day)

        got = year_tax(
            inputs.fills,
            inputs.settings,
            self._ctx.settings.tax.rates,
            year=year,
            picks=inputs.picks,
            splits=inputs.splits,
            to_base=to_base,
        )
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
            fx_first_day=fx.first,
            fx_last_day=fx.last,
            fx_stale_day=fx.stale,
        )

    # ---- exports ----------------------------------------------------------------------

    def gains_csv(self, portfolio_id: str, year: int) -> str:
        """Realized gains per lot disposed in ``year`` (see ``stonks.tax.lots``)."""
        inputs, rows = self._gains_of(portfolio_id, year)
        notes = file_notes("gains", inputs.settings, inputs.base, rows, period=f"tax year {year}")
        notes += [f"# {n}" for n in _history_note(inputs)]
        return to_csv(GAINS_COLUMNS, rows, notes)

    def gains_list(self, portfolio_id: str, year: int) -> list[dict[str, Any]]:
        """The rows of :meth:`gains_csv`."""
        return self._gains_of(portfolio_id, year)[1]

    def _gains_of(self, portfolio_id: str, year: int) -> tuple[_LotInputs, list[dict[str, Any]]]:
        _check_year(year)
        inputs = self._lot_inputs(portfolio_id)
        return inputs, self._gains_rows(inputs, year)

    def _gains_rows(self, inputs: _LotInputs, year: int) -> list[dict[str, Any]]:
        disposals = realized_disposals(inputs.fills, inputs.settings, inputs.picks, inputs.splits)
        fx = self._fx({f.currency for f in inputs.fills if f.currency}, inputs.base)
        return gains_rows(disposals, year, inputs.base, fx)

    def open_lots_csv(self, portfolio_id: str, as_of: date | None = None) -> str:
        """The lots still open at the end of ``as_of`` (default today, UTC):
        cost basis, days held, holding period, and the value and unrealized
        gain at the latest close on or before that day (roadmap 13.12)."""
        day, inputs, rows = self._open_lots_of(portfolio_id, as_of)
        notes = file_notes(
            "open_lots", inputs.settings, inputs.base, rows, period=f"lots open on {day}"
        )
        notes += [f"# {n}" for n in _history_note(inputs)]
        return to_csv(OPEN_LOT_COLUMNS, rows, notes)

    def open_lots_list(self, portfolio_id: str, as_of: date | None = None) -> list[dict[str, Any]]:
        """The rows of :meth:`open_lots_csv`."""
        return self._open_lots_of(portfolio_id, as_of)[2]

    def _open_lots_of(
        self, portfolio_id: str, as_of: date | None
    ) -> tuple[date, _LotInputs, list[dict[str, Any]]]:
        day = as_of or datetime.now(UTC).date()
        if not date(1900, 1, 1) <= day <= date(2200, 12, 31):
            raise ValidationError("as_of must be between 1900 and 2200")
        inputs = self._lot_inputs(portfolio_id)
        return day, inputs, self._open_lot_rows(inputs, day)

    def _open_lot_rows(self, inputs: _LotInputs, day: date) -> list[dict[str, Any]]:
        lots = open_lots(inputs.fills, day, inputs.settings, inputs.picks, inputs.splits)
        prices = self._marks(sorted({lot.ticker for lot in lots}), day)
        currencies = {lot.currency for lot in lots if lot.currency}
        currencies |= {p.currency for lot in lots for p in lot.cost_parts if p.currency}
        return open_lot_rows(lots, day, inputs.base, self._fx(currencies, inputs.base), prices)

    def pack(self, portfolio_id: str, year: int) -> bytes:
        """The year's tax pack as a ZIP: gains, dividends, open lots at the
        end of the year, fees and interest, with a README
        (REQ-BOOKS-TAX-22). For the year that still runs the open lots are
        today's."""
        _check_year(year)
        today = datetime.now(UTC).date()
        if year > today.year:
            raise ValidationError(f"{year} has not started")
        lots_day = min(date(year, 12, 31), today)
        inputs = self._lot_inputs(portfolio_id)
        view, events = self._dividend_events(portfolio_id, year)
        base = inputs.base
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
        fx = self._fx(
            {c.currency for c in (*events, *fees, *interest) if c.currency},
            base,
        )
        notes = [view.matching_rule] if view.matching_rule else []
        notes += _history_note(inputs)
        if lots_day.month != 12 or lots_day.day != 31:
            notes.append(f"The year still runs: these files go up to {lots_day.isoformat()}.")
        return build_pack(
            pack_files(
                year=year,
                lots_day=lots_day,
                gains=self._gains_rows(inputs, year),
                dividends=dividend_rows(events, year, base, fx),
                lots=self._open_lot_rows(inputs, lots_day),
                fees=fee_rows(fees, year, base, fx),
                interest=interest_rows(interest, year, base, fx),
            ),
            portfolio=portfolio_id,
            year=year,
            base=base,
            settings=inputs.settings,
            notes=notes,
        )

    def open_lots(self, portfolio_id: str, as_of: date) -> list[OpenLot]:
        """The lots still open at the end of ``as_of`` (the planner's tax
        preview, roadmap 23.16). The caller has resolved the portfolio."""
        inputs = self._lot_inputs(portfolio_id)
        return open_lots(inputs.fills, as_of, inputs.settings, inputs.picks, inputs.splits)

    def realised_before_wash(self, portfolio_id: str, start: date, end: date) -> list[Realised]:
        """Realised gains closed in ``[start, end]`` before any wash sale
        adjustment, for the agreement check with the journal
        (REQ-BOOKS-PNL-16). The same fills, splits and fees as the tax files,
        closed oldest lot first: UK share matching and a chosen lot method
        find another cost by law or by choice, which is no error. A sale of
        shares whose cost is unknown has no gain, so it is left out."""
        inputs = self._lot_inputs(portfolio_id)
        plain = TaxSettings(jurisdiction="us", lot_method="fifo", wash_sales=False)
        disposals = realized_disposals(inputs.fills, plain, None, inputs.splits)
        known = [d for d in disposals if d.cost_known]
        return tax_realised(known, start, end, default_currency=inputs.base)

    def trade_currencies(self, tickers: list[str]) -> dict[str, str]:
        """Each ticker's trade currency in its major unit, as fills are
        priced (unknown ones left out)."""
        return self._currencies(tickers)

    def _lot_inputs(self, portfolio_id: str) -> _LotInputs:
        """The portfolio's fills (fees in the trade currency), lot picks,
        splits and tax settings: what the lot replay reads."""
        with self._ctx.state() as state:
            view = _settings_view(state, portfolio_id)
            raw = state.sql(
                "SELECT f.id, f.ticker, f.quantity, f.price, f.fee, f.fee_currency, f.filled_at,"
                " o.side"
                " FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
                " WHERE f.portfolio_id = ? ORDER BY f.filled_at, f.id",
                [portfolio_id],
            )
            pick_rows = state.sql(
                "SELECT sell_fill_id, buy_fill_id, quantity FROM tax_lot_picks"
                " WHERE portfolio_id = ? ORDER BY sell_fill_id, buy_fill_id",
                [portfolio_id],
            )
            split_rows = state.sql(
                "SELECT ticker, ex_date, value FROM corporate_action_ledger"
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
        ]
        currencies = self._currencies(sorted({r["ticker"] for r in raw}))
        fee_fx = self._fx(
            {*currencies.values(), *(r["fee_currency"] for r in raw if r["fee_currency"])},
            view.base_currency,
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
            settings=TaxSettings(
                jurisdiction=view.jurisdiction,
                lot_method=view.lot_method,
                wash_sales=view.wash_sales,
                domicile=view.domicile,
            ),
            fills=fills,
            picks=picks,
            splits=splits,
        )

    def dividends_csv(self, portfolio_id: str, year: int) -> str:
        """Dividends with an ex-date in ``year``, from the corporate action
        ledger: gross = per share x shares held, net = the cash credited,
        withholding = gross - net."""
        view, rows = self._dividends_of(portfolio_id, year)
        settings = TaxSettings(
            jurisdiction=view.jurisdiction,
            lot_method=view.lot_method,
            wash_sales=view.wash_sales,
            domicile=view.domicile,
        )
        notes = file_notes(
            "dividends", settings, view.base_currency, rows, period=f"tax year {year}"
        )
        return to_csv(DIVIDEND_COLUMNS, rows, notes)

    def dividends_list(self, portfolio_id: str, year: int) -> list[dict[str, Any]]:
        """The rows of :meth:`dividends_csv`."""
        return self._dividends_of(portfolio_id, year)[1]

    def _dividends_of(
        self, portfolio_id: str, year: int
    ) -> tuple[TaxSettingsView, list[dict[str, Any]]]:
        _check_year(year)
        view, events = self._dividend_events(portfolio_id, year)
        fx = self._fx({e.currency for e in events if e.currency}, view.base_currency)
        return view, dividend_rows(events, year, view.base_currency, fx)

    def dividend_year(self, portfolio_id: str, year: int | None = None) -> DividendYearView:
        """The year's dividends in the base currency with the contribution
        they owe (REQ-BOOKS-TAX-17): read on every call, so a domicile
        change shows at once."""
        year = year or datetime.now(UTC).year
        _check_year(year)
        view, events = self._dividend_events(portfolio_id, year)
        base = view.base_currency
        fx = RatesUsed(self._fx({e.currency for e in events if e.currency}, base))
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
            unconverted=missing,
            note=rules.dividend_contribution,
            fx_first_day=fx.first,
            fx_last_day=fx.last,
            fx_stale_day=fx.stale,
        )

    def _dividend_events(
        self, portfolio_id: str, year: int
    ) -> tuple[TaxSettingsView, list[DividendEvent]]:
        with self._ctx.state() as state:
            view = _settings_view(state, portfolio_id)
            rows = state.sql(
                "SELECT ticker, ex_date, value, quantity_before, cash_delta"
                " FROM corporate_action_ledger WHERE portfolio_id = ? AND kind = 'dividend'"
                " AND ex_date >= ? AND ex_date <= ? ORDER BY ex_date, ticker",
                [portfolio_id, f"{year}-01-01", f"{year}-12-31"],
            )
            imported = _imported_dividends(state, portfolio_id)
        currencies = self._currencies(sorted({r["ticker"] for r in rows}))
        events = [
            DividendEvent(
                ticker=r["ticker"],
                ex_date=date.fromisoformat(str(r["ex_date"])[:10]),
                per_share=float(r["value"]),
                quantity=float(r["quantity_before"]),
                net=float(r["cash_delta"]),
                currency=currencies.get(r["ticker"]),
            )
            for r in rows
            if abs(float(r["quantity_before"])) > _EPS
        ]
        events.extend(imported)
        return view, events

    # ---- lake reads -----------------------------------------------------------------

    def _currencies(self, tickers: list[str]) -> dict[str, str]:
        """Each ticker's money currency in the major unit (``GBP`` for a
        London quote in pence), the unit Stonks' fills are in. An option
        trades in its underlying's, else in its contract's own."""
        if not tickers:
            return {}
        with self._ctx.lake() as lake:
            return dict(money_units(lake, tickers).currencies)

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

    def _fx(self, currencies: set[str], base: str) -> FxRates:
        if not currencies - {base}:
            return FxRates([])
        with self._ctx.lake() as lake:
            return load_fx_rates(lake, {*currencies, base})


@dataclass(frozen=True)
class _LotInputs:
    base: str
    settings: TaxSettings
    fills: list[TaxFill]
    picks: dict[int, list[tuple[int, float]]]
    splits: list[TaxSplit]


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
        "SELECT f.id, f.ticker, f.quantity, f.filled_at, o.side FROM fills f"
        " JOIN orders o ON o.client_id = f.order_client_id"
        " WHERE f.id = ? AND f.portfolio_id = ?",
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
            f" money ({stage}): demote it to broker_paper to change them"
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
