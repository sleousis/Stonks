"""French financial transaction tax on shares of large French companies.

The law taxes what a person bought less what they sold of a share in one day.
A test charges each buy, which costs more only when both fall on one day.
"""

from datetime import date

from stonks.backtest.market_taxes.base import KindExemption, MarketTax, SizeExemption, TaxRate

_SCOPE = "https://bofip.impots.gouv.fr/bofip/7570-PGP.html/identifiant%3DBOI-TCA-FIN-10-10-20151221"
_START = date(2012, 8, 1)

TAX = MarketTax(
    country="FR",
    name="france_transaction_tax",
    label="French transaction tax",
    home_markets=("PA",),
    rates=(
        TaxRate(
            since=_START,
            bps=20.0,
            source="https://bofip.impots.gouv.fr/bofip/7575-PGP.html"
            "/identifiant%3DBOI-TCA-FIN-10-30-20120912",
        ),
        TaxRate(
            since=date(2017, 1, 1),
            bps=30.0,
            source="https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI000033890430/2017-01-01",
        ),
        TaxRate(
            since=date(2025, 4, 1),
            bps=40.0,
            source="https://bofip.impots.gouv.fr/bofip/14605-PGP.html/ACTU-2025-00034",
        ),
    ),
    kinds=tuple(KindExemption(kind=k, since=_START, source=_SCOPE) for k in ("etf", "fund")),
    size=SizeExemption(
        below_eur=1e9,
        measured="december_first",
        since=_START,
        spares_new_listings=True,
        source="https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI000053543343",
    ),
    receipts_since=date(2012, 12, 1),
)
