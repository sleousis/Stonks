"""Irish stamp duty on shares of Irish companies.

Not told apart by the lake: shares on Euronext Growth Dublin were exempt from
2017-06-05 to 2025-12-31, so name them in ``[backtest.costs.market_taxes]
exempt`` for a test over those years. The exemption of companies worth less
than 1 billion euros also needs a notice to Revenue, which publishes the list.
A small company is taken to have given it.
"""

from datetime import date

from stonks.backtest.market_taxes.base import (
    KindExemption,
    MarketTax,
    SizeExemption,
    TaxRate,
    VenueExemption,
)

_MANUAL = "https://www.revenue.ie/en/tax-professionals/tdm/stamp-duty/stamp-duty-manual"
_PART_7 = f"{_MANUAL}/part-07-exemptions-and-reliefs-from-stamp-duty"
_ACT = date(1999, 12, 15)

TAX = MarketTax(
    country="IE",
    name="ireland_stamp_duty",
    label="Irish stamp duty",
    home_markets=("IR",),
    rates=(
        TaxRate(
            since=_ACT,
            bps=100.0,
            source="https://www.irishstatutebook.ie/eli/1999/act/31/enacted/en/print",
        ),
    ),
    kinds=tuple(
        KindExemption(kind=kind, since=_ACT, source=f"{_PART_7}/part-07.pdf")
        for kind in ("etf", "fund")
    ),
    size=SizeExemption(
        below_eur=1e9,
        measured="december_first",
        since=date(2026, 1, 1),
        until=date(2030, 12, 31),
        spares_new_listings=False,
        source=f"{_PART_7}/section-86B-market-capitalisation.pdf",
    ),
    venues=VenueExemption(
        markets=("US", "TO", "V"),
        source=f"{_MANUAL}/part-06-special-provisions-relating-to-uncertificated-securities"
        "/part-06.pdf",
    ),
)
