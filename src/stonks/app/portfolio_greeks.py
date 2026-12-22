"""PortfolioGreeksService: the summed option Greeks of one portfolio
(REQ-ADV-OPTRISK-5, design ``docs/design/options.md`` section 5).

The book is the latest snapshot (the portfolio page's). Each option is
priced with our own model at the implied vol of its latest stored quote,
the underlying's latest close, Treasury rates and known dividends. Shares
count as dollar delta, so a covered call shows what is left of the stock's
risk. Figures are in the base currency and add up over the underlyings:

- dollar delta: the value of the stock position the book moves like;
- dollar gamma: how much the dollar delta changes on a 1% rise;
- vega: the gain when implied vol rises by one point;
- theta: the gain (usually a loss) from one more calendar day.

A position with no price, no quote, no usable vol or no FX rate is listed
in ``unknown`` and left out of the sums. It is never guessed.

Callers resolve ``portfolio_id`` to one the caller owns first."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from stonks.app.book_stamp import BookStamped
from stonks.app.context import AppContext
from stonks.app.option_marks import option_marks
from stonks.app.portfolio import PortfolioService, PositionView
from stonks.core.options import OptionContract, is_option_id, parse_contract_id
from stonks.fx import FxRates, load_fx_rates
from stonks.options.analytics import analyze, risk_view
from stonks.options.dividends import KnownDividendForecast
from stonks.options.market import PricingMarket, pricing_note
from stonks.options.rates import TreasuryRateCurve
from stonks.options.risk import PortfolioGreeks, position_greeks
from stonks.options.store import OptionStore

if TYPE_CHECKING:
    from stonks.store.lake import DuckDBLake


class GreeksFigures(BaseModel):
    """Money in the portfolio's base currency."""

    dollar_delta: float = Field(
        description="The stock position the book moves like: shares at their value, options by "
        "delta times multiplier times spot."
    )
    dollar_gamma: float = Field(
        description="How much dollar_delta changes when the underlying rises 1%."
    )
    vega: float = Field(description="Gain when implied vol rises by one point.")
    theta: float = Field(description="Gain from one more calendar day (usually negative).")


class UnderlyingGreeksView(GreeksFigures):
    underlying: str
    shares: float = Field(description="Shares held (negative: short).")
    option_positions: int = Field(description="Option positions on it, priced or not.")


class PortfolioGreeksView(BookStamped, GreeksFigures):
    portfolio_id: str
    base_currency: str
    as_of: date | None = Field(description="The day the figures are priced on. Null: empty book.")
    option_positions: int = Field(description="Option positions in the book, priced or not.")
    oldest_quote: date | None = Field(
        description="The oldest option quote the figures rest on. Null without options."
    )
    by_underlying: list[UnderlyingGreeksView] = Field(
        description="The same figures per underlying, largest dollar delta first. They sum to "
        "the portfolio's."
    )
    unknown: list[str] = Field(
        description="Positions left out: no price, no quote, no usable vol or no FX rate."
    )
    pricing_note: str | None = Field(
        default=None,
        description="One line when the options are priced at the flat fallback rate because "
        "no recent Treasury yields are stored (REQ-ADV-OPTPRICE-11).",
    )


@dataclass(frozen=True)
class _Quoted:
    """What the latest quotes say about the held contracts."""

    contracts: Mapping[str, OptionContract]
    ivs: Mapping[str, float]
    spots: Mapping[str, float]
    days: Mapping[str, date]


class PortfolioGreeksService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context
        self._portfolios = PortfolioService(context)

    def get(self, portfolio_id: str) -> PortfolioGreeksView:
        book = self._portfolios.current(portfolio_id)
        base = book.base_currency or self._portfolios.base_currency(portfolio_id)
        held = [p for p in book.positions if abs(p.quantity) > 1e-12]
        options = [p.ticker for p in held if is_option_id(p.ticker)]
        contracts = {cid: parse_contract_id(cid) for cid in options}
        underlyings = sorted({c.underlying for c in contracts.values()})
        closes = self._portfolios.latest_closes(underlyings)
        days = [p.price_date for p in held if p.price_date and p.ticker not in contracts]
        days += [day for _, day in closes.values()]

        quoted = _Quoted(contracts, {}, {}, {})
        market = PricingMarket()
        currencies: dict[str, str] = {p.ticker: p.currency for p in held if p.currency}
        fx = FxRates([])
        with self._ctx.lake() as lake:
            if options:
                market = PricingMarket(
                    TreasuryRateCurve.from_lake(lake),
                    KnownDividendForecast.from_lake(lake, underlyings),
                )
                quoted = _quotes(lake, contracts, closes, market)
                days += quoted.days.values()
                currencies = {
                    **{cid: c.currency.upper() for cid, c in quoted.contracts.items()},
                    **currencies,
                }
            if any(c != base for c in currencies.values()):
                fx = load_fx_rates(lake, {*currencies.values(), base})
        as_of = max(days) if days else (datetime.now(UTC).date() if held else None)

        spots = {
            **quoted.spots,
            **{t: price for t, (price, _) in closes.items()},
            **{
                p.ticker: p.price for p in held if p.price is not None and p.ticker not in contracts
            },
        }
        view = risk_view(
            as_of or datetime.now(UTC).date(),
            {},
            spots,
            contracts=quoted.contracts,
            ivs=quoted.ivs,
            market=market,
        )
        sums: dict[str, PortfolioGreeks] = {}
        unknown: list[str] = []
        for p in held:
            greeks = position_greeks(p.ticker, p.quantity, view)
            rate = fx.rate(currencies.get(p.ticker, base), base, view.as_of)
            if greeks is None or rate is None:
                unknown.append(p.ticker)
                continue
            key = _underlying(p.ticker)
            sums[key] = sums.get(key, PortfolioGreeks()) + _scaled(greeks, rate)
        total = sum(sums.values(), PortfolioGreeks())
        return PortfolioGreeksView(
            portfolio_id=portfolio_id,
            base_currency=base,
            as_of=as_of,
            mode=book.mode,
            live=book.live,
            option_positions=len(options),
            oldest_quote=min(quoted.days.values(), default=None),
            by_underlying=_by_underlying(sums, held),
            unknown=sorted(unknown),
            pricing_note=pricing_note(market, as_of) if options else None,
            **_figures(total),
        )


def _underlying(ticker: str) -> str:
    return parse_contract_id(ticker).underlying if is_option_id(ticker) else ticker


def _figures(g: PortfolioGreeks) -> dict[str, float]:
    return {
        "dollar_delta": g.dollar_delta,
        "dollar_gamma": g.dollar_gamma,
        "vega": g.vega,
        "theta": g.theta,
    }


def _scaled(g: PortfolioGreeks, rate: float) -> PortfolioGreeks:
    """The money figures in another currency (shares stay shares)."""
    return PortfolioGreeks(
        delta_shares=g.delta_shares,
        dollar_delta=g.dollar_delta * rate,
        dollar_gamma=g.dollar_gamma * rate,
        vega=g.vega * rate,
        theta=g.theta * rate,
    )


def _by_underlying(
    sums: Mapping[str, PortfolioGreeks], held: Iterable[PositionView]
) -> list[UnderlyingGreeksView]:
    shares: dict[str, float] = {}
    options: dict[str, int] = {}
    for p in held:
        if is_option_id(p.ticker):
            options[_underlying(p.ticker)] = options.get(_underlying(p.ticker), 0) + 1
        else:
            shares[p.ticker] = p.quantity
    rows = [
        UnderlyingGreeksView(
            underlying=name,
            shares=shares.get(name, 0.0),
            option_positions=options.get(name, 0),
            **_figures(g),
        )
        for name, g in sums.items()
    ]
    return sorted(rows, key=lambda r: (-abs(r.dollar_delta), r.underlying))


def _quotes(
    lake: DuckDBLake,
    contracts: Mapping[str, OptionContract],
    closes: Mapping[str, tuple[float, date]],
    market: PricingMarket,
) -> _Quoted:
    """The vol of each held contract on its latest quote day, from that
    day's own underlying price, and the contract's stored terms."""
    store = OptionStore(lake)
    days = {cid: day for cid, (_, day) in option_marks(lake, sorted(contracts)).items()}
    known = {**contracts, **store.contracts(sorted(contracts))}
    ivs: dict[str, float] = {}
    spots: dict[str, float] = {}
    for underlying, day in sorted({(contracts[cid].underlying, d) for cid, d in days.items()}):
        for quote in store.quotes(underlying, day, day):
            cid = quote.contract_id
            if days.get(cid) != day:
                continue
            close, close_day = closes.get(underlying, (None, None))
            # a close of another day would give a wrong implied vol
            spot = quote.underlying_price or (close if close_day == day else None)
            iv = analyze(quote, spot, market=market).iv
            if iv is not None:
                ivs[cid] = iv
            if quote.underlying_price:
                spots[underlying] = quote.underlying_price
    return _Quoted(known, ivs, spots, {cid: days[cid] for cid in ivs})
