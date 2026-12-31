"""TogetherService (REQ-BOOKS-TOG-1 to -14): which holdings move together,
which carry the risk, and what a basket would change before buying it.

One read for a portfolio (a synced broker account too), a watchlist or a
typed list. It loads the money, the daily closes, the exchange rate of each
day and the funds' lists, and :mod:`stonks.insights.together` does the sums.

- Today's holdings are measured over past days. Nothing is a forecast.
- Every return covers the same days, in one currency.
- A name without enough history has no figure and a reason, and a basket
  with such a name has no "after" at all: a risk nobody can measure must not
  look like none.
- It reads only. No order is placed, prepared or suggested.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal, Self, cast

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, ValidationError
from stonks.app.insights import InsightsService
from stonks.app.portfolio import DEFAULT_CURRENCY, PortfolioService
from stonks.app.watchlists import WatchlistService
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.funds import FundSnapshot, load_fund_snapshots
from stonks.fx import FxRates, load_fx_rates, normalize_currency
from stonks.fx.units import quote_units
from stonks.fx.valuation import closes_in_base
from stonks.insights.book import Book
from stonks.insights.together import (
    GRID_NAMES,
    LISTED_PAIRS,
    CompanyRisk,
    HoldingRisk,
    MoveGroup,
    PairLikeness,
    RiskSplit,
    WholeRisk,
    alike_order,
    companies_by_money,
    company_risk,
    days_per_year,
    likeness_table,
    move_groups,
    pairs_of,
    same_companies,
    split_risk,
)
from stonks.portfolio.returns import (
    MIN_SHARED_DAYS,
    LeftOutReason,
    SharedReturns,
    adjusted_closes,
    daily_returns,
    shared_returns,
)
from stonks.production.pnl import stale_as_of

#: Most names of a watchlist or a typed list. A longer list says it was cut.
MAX_NAMES = 200
#: Most lines of a basket.
MAX_BASKET = 25
#: Companies inside funds that get prices of their own, the largest first.
MAX_COMPANIES = 80
#: Closing times this far apart make two markets look less alike by the day.
CLOSE_GAP = timedelta(hours=3)

Period = Literal["3m", "6m", "1y", "3y", "5y"]
PERIOD_DAYS: dict[str, int] = {"3m": 91, "6m": 182, "1y": 365, "3y": 1096, "5y": 1826}

Source = Literal["portfolio", "watchlist", "list"]
NoFigureReason = LeftOutReason | Literal["no_ticker", "no_rate", "no_value"]

_TICKER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-_^=]{0,39}$")


def _ticker(raw: str) -> str:
    text = raw.strip().upper()
    if not _TICKER.match(text):
        raise ValueError(f"{raw!r} is not an instrument id")
    return text


# ---- the question --------------------------------------------------------------------

#: An amount in another currency is refused, never read as the answer's.
AmountCurrency = Annotated[
    str | None,
    Field(
        pattern=r"^[A-Za-z]{3}$",
        description="Currency of amount. It has to be the answer's own, which is the default.",
    ),
]


class ListedName(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(max_length=64, description="Instrument id, for example AAPL.US")
    amount: float | None = Field(
        default=None,
        gt=0,
        le=1e13,
        description="Money in it, in the answer's currency. Leave it out of every name to count "
        "the same money in each.",
    )
    currency: AmountCurrency = None

    _clean = field_validator("ticker")(_ticker)


class BasketLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(max_length=64, description="Instrument id, for example AAPL.US")
    amount: float = Field(
        gt=0, le=1e13, description="Money to put in, in the portfolio's currency."
    )
    currency: AmountCurrency = None

    _clean = field_validator("ticker")(_ticker)


class TogetherRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Source = Field(
        default="portfolio",
        description="portfolio (one of yours), watchlist (one of yours) or list (names below).",
    )
    portfolio_id: str | None = Field(
        default=None, max_length=64, description="Default: your own book."
    )
    watchlist_id: str | None = Field(default=None, max_length=64)
    names: list[ListedName] = Field(default_factory=list, max_length=MAX_NAMES)
    currency: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z]{3}$",
        description="Currency of a list or a watchlist. Default: the one its names share, else "
        "your own portfolio's. A portfolio always uses its own.",
    )
    period: Period = Field(default="1y", description="How far back, ending on as_of.")
    start: date | None = Field(default=None, description="First day, instead of a period.")
    as_of: date | None = Field(
        default=None,
        description="Last day of prices, and the fund lists known on it. Default today. The "
        "holdings are always the latest ones.",
    )
    basket: list[BasketLine] = Field(
        default_factory=list,
        max_length=MAX_BASKET,
        description="With a portfolio: names you think of buying. Nothing is ordered.",
    )
    pairs: bool = Field(
        default=True,
        description="Every pair of the largest names, for a grid. False sends only the most and "
        "the least alike.",
    )

    @model_validator(mode="after")
    def _whole(self) -> Self:
        if self.source == "watchlist" and not self.watchlist_id:
            raise ValueError("name the watchlist (watchlist_id)")
        if self.source == "list" and not self.names:
            raise ValueError("give at least one name")
        if self.source != "list" and self.names:
            raise ValueError("names go with source 'list'")
        if self.basket and self.source != "portfolio":
            raise ValueError("a basket is tried on a portfolio")
        given = [n.amount is not None for n in self.names]
        if any(given) and not all(given):
            raise ValueError("give an amount for every name, or for none")
        for rows in (self.names, self.basket):
            tickers = [r.ticker for r in rows]
            if len(set(tickers)) != len(tickers):
                raise ValueError("a name appears twice")
        return self


# ---- the answer ----------------------------------------------------------------------


class NoFigureView(BaseModel):
    """A name with no figures, and why."""

    ticker: str = Field(description="The ticker, or the broker's symbol.")
    reason: NoFigureReason = Field(
        description="no_prices: none stored. short_history: under needed days. starts_late: "
        "its first price is past the middle of the period. stopped: its last price is over ten "
        "days behind the others. few_shared_days: it trades on other days. no_rate: no exchange "
        "rate to the currency, or on too few of the days. no_ticker: Stonks knows no ticker for it. no_value: no price to "
        "value it with."
    )
    money_share: float | None = Field(default=None, description="Its part of the money, if known.")
    days: int = Field(default=0, description="Daily returns it has in the period.")
    needed: int = Field(default=MIN_SHARED_DAYS, description="Fewest daily returns that count.")
    first_day: date | None = None
    last_day: date | None = None
    currency: str | None = Field(default=None, description="The currency with no rate.")


class FundListView(BaseModel):
    """A held fund that was split into what it holds."""

    fund: str
    as_of: date = Field(description="The day its list describes.")
    stale: bool = Field(description="The list is more than 120 days old.")
    listed: float = Field(description="Share of the fund its list explains.")
    measured: float = Field(description="Share of the fund in companies with prices here.")


class BasketRow(BaseModel):
    ticker: str
    amount: float | None = Field(description="Money the basket adds to it, null for the rest.")
    currency: str = Field(description="Currency of amount.")
    held: bool = Field(description="The portfolio already holds it.")
    money_before: float | None
    money_after: float | None
    risk_before: float | None
    risk_after: float
    closest: str | None = Field(
        default=None, description="For a basket name: the holding you have that moves most like it."
    )
    closest_alike: float | None = None
    same_companies: float | None = Field(
        default=None,
        description="How much of the basket name and its closest holding is the same companies, "
        "by the funds' stored lists. Null when no list is stored.",
    )
    in_funds: float | None = Field(
        default=None,
        description="For a basket name: the part of everything, before the basket, that is "
        "already in it through funds you hold. Null when no stored list has it.",
    )
    through: list[str] = Field(default_factory=list, description="The funds behind in_funds.")


class BasketView(BaseModel):
    """The portfolio with and without the basket, over the same days."""

    currency: str = Field(description="Currency of every amount here: the portfolio's.")
    cost: float
    cash_after: float
    new_money: float = Field(description="The part of the cost the portfolio's cash cannot pay.")
    before: WholeRisk
    after: WholeRisk | None = Field(
        description="Null when a basket name has no figures: see unmeasured."
    )
    rows: list[BasketRow]
    unmeasured: list[str] = Field(description="Basket names with no figures (see left_out).")


class TogetherView(BaseModel):
    source: Source
    portfolio_id: str | None = None
    watchlist_id: str | None = None
    title: str | None = Field(default=None, description="The watchlist's name.")
    currency: str
    total_value: float | None = Field(description="Everything, cash included. Null for a list.")
    cash: float | None
    equal_money: bool = Field(description="The same money is counted in each name.")
    as_of: date = Field(description="Last day that may be read.")
    start: date = Field(description="First day asked for.")
    first_day: date | None = Field(description="First close behind the figures.")
    last_day: date | None = Field(description="Last close behind the figures.")
    shared_days: int = Field(description="Daily returns every name has.")
    needed_days: int = MIN_SHARED_DAYS
    limited_by: list[str] = Field(
        description="Names whose first price, or first exchange rate, makes the days start late."
    )
    stale_day: date | None = Field(
        description="last_day when it is older than one trading day, null when it is fresh."
    )
    names_left: int = Field(description="Names past the limit that were not read.")
    whole: WholeRisk
    holdings: list[HoldingRisk] = Field(description="The largest risk share first.")
    left_out: list[NoFigureView]
    groups: list[MoveGroup]
    order: list[str] = Field(description="Names of the grid, those that move alike side by side.")
    pairs: list[PairLikeness] = Field(description="Every pair of the names in order.")
    closest: list[PairLikeness]
    farthest: list[PairLikeness] = Field(description="The least alike pairs, the lowest first.")
    companies: list[CompanyRisk] = Field(
        description="The same risk with funds split into companies. Empty without a fund list."
    )
    funds: list[FundListView]
    funds_without_list: list[str]
    converted: list[str] = Field(description="Currencies converted with the rate of each day.")
    currency_assumed: list[str] = Field(
        description="Names with no stored currency. Their prices count as the answer's currency."
    )
    different_hours: bool = Field(
        description="Some of these markets close hours apart, so by the day they look less alike "
        "than they are."
    )
    basket: BasketView | None = None

    @computed_field(description="The last price day behind the figures (REQ-API-CORE-18).")
    @property
    def data_as_of(self) -> date | None:
        return self.last_day


# ---- the service ---------------------------------------------------------------------


@dataclass
class _Asked:
    """What the question is about, before the lake is opened."""

    book: Book | None = None
    portfolio_id: str | None = None
    watchlist_id: str | None = None
    title: str | None = None
    #: Names of a list or watchlist, with the money in each when given.
    amounts: dict[str, float | None] = field(default_factory=dict)
    currency: str | None = None
    own_currency: str = DEFAULT_CURRENCY


@dataclass
class _Money:
    """What is held, before any price history is read."""

    currency: str
    cash: float = 0.0
    values: dict[str, float] = field(default_factory=dict)
    #: Holdings with no figures from the start, with their value if known.
    out: list[tuple[NoFigureView, float | None]] = field(default_factory=list)
    #: Currencies the portfolio knows, for a name the lake has none for.
    currencies: dict[str, str] = field(default_factory=dict)
    portfolio_id: str | None = None
    watchlist_id: str | None = None
    title: str | None = None
    equal: bool = False
    names_left: int = 0

    @property
    def total(self) -> float:
        return self.cash + sum(self.values.values()) + sum(v or 0.0 for _, v in self.out)

    def split_off(self, gone: Iterable[str]) -> tuple[float, float]:
        """``(net, gross)`` money in the names of ``gone`` and in the
        holdings that never had a figure."""
        parts = [v or 0.0 for _, v in self.out] + [self.values.get(t, 0.0) for t in gone]
        return sum(parts), sum(abs(p) for p in parts)


@dataclass(frozen=True)
class _Prices:
    shared: SharedReturns
    #: Closes of the companies inside funds, in the currency, on the shared days.
    inside: pd.DataFrame
    #: Names no rate converts, with their currency.
    missing_rates: dict[str, str]
    #: Names left out of ``shared`` only because too few days have a rate.
    short_rates: dict[str, str]
    converted: list[str]
    #: Names with figures and no known currency.
    assumed: list[str]
    per_year: float


@dataclass(frozen=True)
class _Meta:
    names: dict[str, str | None]
    asset_classes: dict[str, str | None]
    plain_funds: set[str]


class TogetherService:
    def __init__(
        self, context: AppContext, portfolio: PortfolioService, insights: InsightsService
    ) -> None:
        self._ctx = context
        self._portfolio = portfolio
        self._insights = insights

    def read(self, principal: Principal, request: TogetherRequest) -> TogetherView:
        """The whole answer for ``request``. Another person's portfolio or
        watchlist reads as missing."""
        require(principal, Permission.READ)
        today = SYSTEM_CLOCK.now().astimezone(UTC).date()
        as_of = request.as_of or today
        start = request.start or as_of - timedelta(days=PERIOD_DAYS[request.period])
        if as_of > today:
            raise ValidationError("the last day cannot be in the future")
        if start >= as_of:
            raise ValidationError("the first day must come before the last one")
        asked = self._asked(principal, request)
        with self._ctx.lake() as lake:
            money = _value(asked, lake)
            _check_currencies([*request.names, *request.basket], money.currency)
            bought = {line.ticker: line.amount for line in request.basket}
            tickers = sorted({*money.values, *bought})
            meta = _meta(lake, tickers)
            funds = load_fund_snapshots(lake, tickers, as_of)
            after = {t: money.values.get(t, 0.0) + bought.get(t, 0.0) for t in tickers}
            prices = self._prices(lake, after, funds, money, start, as_of)
            company_names = _names(lake, prices.inside.columns)
        return self._view(
            request, money, bought, funds, prices, meta, company_names, start, as_of, today
        )

    # ---- loading ---------------------------------------------------------------------

    def _asked(self, principal: Principal, request: TogetherRequest) -> _Asked:
        """What the question is about, from the caller's own data only."""
        if request.source == "portfolio":
            pid = self._portfolio.resolve(principal, request.portfolio_id)
            return _Asked(book=self._insights.book(pid), portfolio_id=pid)
        asked = _Asked(currency=request.currency, own_currency=self._own_currency(principal))
        if request.source == "watchlist":
            assert request.watchlist_id is not None
            found = WatchlistService(self._ctx).get(principal, request.watchlist_id)
            asked.watchlist_id, asked.title = found.id, found.name
            asked.amounts = dict.fromkeys(found.tickers)
        else:
            asked.amounts = {n.ticker: n.amount for n in request.names}
        return asked

    def _own_currency(self, principal: Principal) -> str:
        """The base currency of the caller's own portfolio."""
        try:
            pid = self._portfolio.resolve(principal)
        except NotFoundError:
            return DEFAULT_CURRENCY
        with self._ctx.state() as state:
            rows = state.sql("SELECT base_currency FROM portfolios WHERE id = ?", [pid])
        return (rows[0]["base_currency"] if rows else None) or DEFAULT_CURRENCY

    def _prices(
        self,
        lake: Any,
        values: Mapping[str, float],
        funds: Mapping[str, FundSnapshot],
        money: _Money,
        start: date,
        as_of: date,
    ) -> _Prices:
        """Returns of the names over their shared days, then of the largest
        companies inside the funds over the same days."""
        currency = money.currency
        inside = companies_by_money(values, funds)
        largest = sorted(inside, key=lambda t: (-abs(inside[t]), t))[:MAX_COMPANIES]
        units = money.currencies | quote_units(lake, [*values, *largest])
        foreign = {c for c in units.values() if normalize_currency(c)[0] != currency}
        fx = load_fx_rates(lake, foreign | {currency}, end=as_of) if foreign else FxRates([])
        raw = adjusted_closes(lake, values, start, as_of)
        closes, missing = closes_in_base(raw, units, currency, fx)
        no_rate = {t: units[t] for t in closes.columns if units.get(t) in missing}
        shared = shared_returns(
            closes.drop(columns=list(no_rate)), asked=[t for t in values if t not in no_rate]
        )
        short = _short_of_rates(shared, raw, units, currency)
        converted = {normalize_currency(units[t])[0] for t in shared.returns.columns if t in units}
        if shared.returns.empty:
            return _Prices(shared, pd.DataFrame(), no_rate, short, [], [], 252.0)
        assert shared.first_day is not None
        begins = cast(pd.Timestamp, pd.Timestamp(shared.first_day))
        days = shared.returns.index.insert(0, begins)
        others = [t for t in largest if t not in shared.returns.columns]
        within = adjusted_closes(lake, others, shared.first_day, as_of)
        if not within.empty:
            within, _ = closes_in_base(within.reindex(days), units, currency, fx)
            within = daily_returns(within.where(within > 0).dropna(axis=1))
        held = cast(
            pd.DataFrame, shared.returns[[t for t in largest if t in shared.returns.columns]]
        )
        return _Prices(
            shared=shared,
            inside=pd.concat([held, within], axis=1) if not within.empty else held,
            missing_rates=no_rate,
            short_rates=short,
            converted=sorted(converted - {currency}),
            assumed=sorted(str(t) for t in shared.returns.columns if t not in units),
            per_year=days_per_year(shared.returns, begins),
        )

    # ---- putting it together ---------------------------------------------------------

    def _view(
        self,
        request: TogetherRequest,
        money: _Money,
        bought: Mapping[str, float],
        funds: Mapping[str, FundSnapshot],
        prices: _Prices,
        meta: _Meta,
        company_names: Mapping[str, str | None],
        start: date,
        as_of: date,
        today: date,
    ) -> TogetherView:
        shared = prices.shared
        if money.equal:
            # the same money in each name that has figures
            money.values = {t: 1.0 for t in money.values if t in shared.returns.columns}
        total = money.total
        out = _left_out(money, bought, prices, total)
        blind_net, blind_gross = money.split_off({*prices.missing_rates, *shared.left_out})
        held = [t for t in shared.returns.columns if money.values.get(t)]
        returns = cast(pd.DataFrame, shared.returns[held])
        split = split_risk(
            returns,
            money.values,
            total=total - blind_net,
            per_year=prices.per_year,
            unmeasured=blind_gross,
        )
        table = likeness_table(returns)
        days = len(shared.returns)
        top = sorted(table.columns, key=lambda t: (-abs(split.shares[t]), t))[:GRID_NAMES]
        order = alike_order(table.loc[top, top])
        near = {t: _nearest(table, t, table.columns) for t in held}
        held_funds = {f: s for f, s in funds.items() if f in held}
        return TogetherView(
            source=request.source,
            portfolio_id=money.portfolio_id,
            watchlist_id=money.watchlist_id,
            title=money.title,
            currency=money.currency,
            total_value=None if money.portfolio_id is None and money.equal else total,
            cash=money.cash if money.portfolio_id else None,
            equal_money=money.equal,
            as_of=as_of,
            start=start,
            first_day=shared.first_day,
            last_day=shared.last_day,
            shared_days=days,
            limited_by=list(shared.limited_by),
            stale_day=shared.last_day
            if shared.last_day and as_of == today and stale_as_of(shared.last_day, today, held)
            else None,
            names_left=money.names_left,
            whole=split.whole,
            holdings=[
                HoldingRisk(
                    ticker=t,
                    name=meta.names.get(t),
                    value=None if money.equal else money.values[t],
                    currency=money.currency,
                    money_share=_part(money.values[t], total),
                    risk_share=split.shares[t],
                    yearly_swing=split.swings[t],
                    closest=pair[0] if (pair := near[t]) else None,
                    closest_alike=pair[1] if pair else None,
                )
                for t in sorted(held, key=lambda t: (-split.shares[t], t))
            ],
            left_out=out,
            groups=move_groups(table, money.values, total, split.shares),
            order=order,
            pairs=pairs_of(table.loc[order, order], days, funds) if request.pairs else [],
            closest=pairs_of(table, days, funds, take=LISTED_PAIRS),
            farthest=pairs_of(table, days, funds, take=LISTED_PAIRS, least=True),
            companies=company_risk(
                returns,
                money.values,
                held_funds,
                prices.inside,
                total=total,
                names={**company_names, **meta.names},
            )
            if held_funds
            else [],
            funds=[
                FundListView(
                    fund=f,
                    as_of=s.as_of,
                    stale=s.is_stale(as_of),
                    listed=s.covered,
                    measured=sum(w for k, w in s.shares().items() if k in prices.inside.columns),
                )
                for f, s in sorted(held_funds.items())
            ],
            funds_without_list=sorted(t for t in held if t in meta.plain_funds and t not in funds),
            converted=prices.converted,
            currency_assumed=[t for t in prices.assumed if t in held],
            different_hours=_different_hours(held, meta.asset_classes, shared.last_day),
            basket=_basket(money, bought, prices, split, out, funds) if bought else None,
        )


def _value(asked: _Asked, lake: Any) -> _Money:
    if asked.book is not None:
        money = _book_money(asked.book)
        money.portfolio_id = asked.portfolio_id
        return money
    tickers = list(asked.amounts)[:MAX_NAMES]
    equal = all(a is None for a in asked.amounts.values())
    return _Money(
        currency=(asked.currency or _shared_currency(lake, tickers) or asked.own_currency).upper(),
        values={t: 1.0 if equal else float(asked.amounts[t] or 0.0) for t in tickers},
        watchlist_id=asked.watchlist_id,
        title=asked.title,
        equal=equal,
        names_left=max(len(asked.amounts) - MAX_NAMES, 0),
    )


def _check_currencies(rows: Iterable[ListedName | BasketLine], currency: str) -> None:
    for row in rows:
        if row.currency and row.currency.upper() != currency:
            raise ValidationError(
                f"the amount for {row.ticker} is in {row.currency.upper()}, "
                f"and this answer counts in {currency}"
            )


def _shared_currency(lake: Any, tickers: list[str]) -> str | None:
    """The one currency every name trades in, if there is one."""
    found = {normalize_currency(c)[0] for c in quote_units(lake, tickers).values()}
    return found.pop() if len(found) == 1 else None


def _book_money(book: Book) -> _Money:
    """Each holding's money in the portfolio's currency (the book has it at
    the latest rate), the ones that cannot be counted apart with their reason."""
    money = _Money(currency=book.base_currency, cash=book.cash)
    unconverted = set(book.unconverted)
    for h in book.holdings:
        value = h.market_value
        if h in unconverted:
            gone = NoFigureView(ticker=h.symbol, reason="no_rate", currency=h.currency)
            money.out.append((gone, None))
        elif value is None:
            money.out.append((NoFigureView(ticker=h.symbol, reason="no_value"), None))
        elif h.ticker is None:
            money.out.append((NoFigureView(ticker=h.symbol, reason="no_ticker"), value))
        else:
            money.values[h.ticker] = money.values.get(h.ticker, 0.0) + value
            if h.currency:
                money.currencies[h.ticker] = h.currency
    return money


def _short_of_rates(
    shared: SharedReturns, raw: pd.DataFrame, units: Mapping[str, str], currency: str
) -> dict[str, str]:
    """The names of ``shared.left_out`` that would have figures in their own
    currency: their prices are there and the exchange rates are not."""
    codes = {t: normalize_currency(units[t])[0] for t in shared.left_out if t in units}
    foreign = {t: c for t, c in codes.items() if c != currency and t in raw.columns}
    if not foreign:
        return {}
    unconverted = shared_returns(raw).left_out
    return {t: c for t, c in foreign.items() if t not in unconverted}


def _basket(
    money: _Money,
    bought: Mapping[str, float],
    prices: _Prices,
    before: RiskSplit,
    out: Iterable[NoFigureView],
    funds: Mapping[str, FundSnapshot],
) -> BasketView:
    """The portfolio with the basket next to the one without it. Cash pays
    first, and what it cannot pay counts as new money. Each basket name also
    says how much of it the funds you hold already own."""
    returns = prices.shared.returns
    cost = sum(bought.values())
    new_money = max(cost - max(money.cash, 0.0), 0.0)
    total, total_after = money.total, money.total + new_money
    gone = {o.ticker for o in out}
    view = BasketView(
        currency=money.currency,
        cost=cost,
        cash_after=money.cash - cost + new_money,
        new_money=new_money,
        before=before.whole,
        after=None,
        rows=[],
        unmeasured=sorted(t for t in bought if t in gone),
    )
    if view.unmeasured:
        return view
    held = {t: v for t, v in money.values.items() if t not in gone}
    values = {t: held.get(t, 0.0) + bought.get(t, 0.0) for t in {*held, *bought}}
    blind_net, blind_gross = money.split_off(gone)
    after = split_risk(
        returns,
        values,
        total=total_after - blind_net,
        per_year=prices.per_year,
        unmeasured=blind_gross,
    )
    table = likeness_table(returns)
    lists = {f: s.shares() for f, s in funds.items() if money.values.get(f)}
    rows = []
    for t in sorted(after.shares, key=lambda t: (t not in bought, -after.shares[t], t)):
        near = (
            _nearest(table, t, [h for h in table.columns if held.get(h)]) if t in bought else None
        )
        through = sorted(f for f, owns in lists.items() if owns.get(t)) if t in bought else []
        inside = sum(money.values[f] * lists[f][t] for f in through)
        rows.append(
            BasketRow(
                ticker=t,
                amount=bought.get(t),
                currency=money.currency,
                held=t in held,
                money_before=_part(held.get(t, 0.0), total),
                money_after=_part(values[t], total_after),
                risk_before=before.shares.get(t),
                risk_after=after.shares[t],
                closest=near[0] if near else None,
                closest_alike=near[1] if near else None,
                same_companies=same_companies(t, near[0], funds) if near else None,
                in_funds=_part(inside, total) if through else None,
                through=through,
            )
        )
    return view.model_copy(update={"after": after.whole, "rows": rows})


def _left_out(
    money: _Money, bought: Mapping[str, float], prices: _Prices, total: float
) -> list[NoFigureView]:
    """Every name without figures, the most money first."""

    def share(ticker: str) -> float | None:
        value = money.values.get(ticker)
        return _part(value, total) if value else None

    rows = [
        gone.model_copy(update={"money_share": None if v is None else _part(v, total)})
        for gone, v in money.out
    ]
    rows += [
        NoFigureView(
            ticker=t, reason="no_rate", currency=normalize_currency(c)[0], money_share=share(t)
        )
        for t, c in prices.missing_rates.items()
    ]
    rows += [
        NoFigureView(
            ticker=t,
            reason="no_rate" if t in prices.short_rates else o.reason,
            currency=prices.short_rates.get(t),
            days=o.days,
            needed=o.needed,
            first_day=o.first_day,
            last_day=o.last_day,
            money_share=share(t),
        )
        for t, o in prices.shared.left_out.items()
    ]
    known = {*money.values, *bought}
    return sorted(rows, key=lambda r: (r.ticker not in known, -abs(r.money_share or 0.0), r.ticker))


def _nearest(table: pd.DataFrame, ticker: str, others: Iterable[Any]) -> tuple[str, float] | None:
    """The name among ``others`` that moves most like ``ticker``."""
    if ticker not in table.columns:
        return None
    row = table.loc[ticker, [o for o in others if o != ticker]]
    return (str(row.idxmax()), float(row.max())) if len(row) else None


def _different_hours(
    tickers: Iterable[str], asset_classes: Mapping[str, str | None], day: date | None
) -> bool:
    """Whether the markets of ``tickers`` closed hours apart on ``day``."""
    from stonks.scheduling.calendar import (
        CalendarRangeError,
        UnknownCalendarError,
        calendar_for_ticker,
    )

    closes: set[datetime] = set()
    for ticker in tickers if day else ():
        try:
            session = calendar_for_ticker(ticker, asset_classes.get(ticker)).session(day)  # type: ignore[arg-type]
        except (UnknownCalendarError, CalendarRangeError):
            continue
        if session is not None:
            closes.add(session.close)
    return bool(closes) and max(closes) - min(closes) >= CLOSE_GAP


def _meta(lake: Any, tickers: list[str]) -> _Meta:
    df = (
        lake.sql(
            "SELECT id, name, asset_class, security_type FROM instruments WHERE id = ANY(?)",
            [tickers],
        )
        if tickers
        else pd.DataFrame()
    )
    rows = df.to_dict("records")
    return _Meta(
        names={str(r["id"]): _text(r["name"]) for r in rows},
        asset_classes={str(r["id"]): _text(r["asset_class"]) for r in rows},
        plain_funds={str(r["id"]) for r in rows if _text(r["security_type"]) in ("etf", "fund")},
    )


def _names(lake: Any, tickers: Iterable[Any]) -> dict[str, str | None]:
    return _meta(lake, [str(t) for t in tickers]).names


def _part(value: float, total: float) -> float | None:
    return value / total if total > 0 else None


def _text(value: Any) -> str | None:
    return None if value is None or (isinstance(value, float) and pd.isna(value)) else str(value)
