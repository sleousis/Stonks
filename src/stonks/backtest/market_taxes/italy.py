"""Italian financial transaction tax on shares of larger Italian companies.

The rates are those of a trade on a regulated market. A trade outside one pays
twice as much. As in France, the law taxes the day's buys less its sells.

A bill to raise the market rate again from 2027-01-01 was before parliament on
2026-12-29. Add a rate here once it is law.
"""

from datetime import date

from stonks.backtest.market_taxes.base import KindExemption, MarketTax, SizeExemption, TaxRate

_DECREE = (
    "https://www.agenziaentrate.gov.it/portale/documents/20143/254575"
    "/Decreto+ministero+Finanze+21+febbraio+2013_decreto_2013.pdf"
    "/9019c5e6-0e5e-fd1e-6477-53f38a98054c"
)
_AGENCY = (
    "https://www.agenziaentrate.gov.it/portale/schede/pagamenti"
    "/imposta-sulle-transazioni-finanziarie/infogen-imposta-transazioni-finanziarie"
)
_START = date(2013, 3, 1)

TAX = MarketTax(
    country="IT",
    name="italy_transaction_tax",
    label="Italian transaction tax",
    home_markets=("MI",),
    rates=(
        TaxRate(since=_START, bps=12.0, source=_DECREE),
        TaxRate(since=date(2014, 1, 1), bps=10.0, source=_DECREE),
        TaxRate(since=date(2026, 1, 1), bps=20.0, source=_AGENCY),
    ),
    kinds=tuple(KindExemption(kind=k, since=_START, source=_DECREE) for k in ("etf", "fund")),
    size=SizeExemption(
        below_eur=5e8,
        measured="november_average",
        since=_START,
        spares_new_listings=True,
        source=_DECREE,
    ),
    receipts_since=_START,
)
