"""UK Stamp Duty Reserve Tax on shares bought electronically.

Not told apart by the lake: shares on a growth market such as AIM are exempt
(https://www.gov.uk/hmrc-internal-manuals/stamp-taxes-shares-manual/stsm041270),
so name them in ``[backtest.costs.market_taxes] exempt``.
"""

from datetime import date

from stonks.backtest.market_taxes.base import (
    KindExemption,
    ListingExemption,
    MarketTax,
    TaxRate,
    VenueExemption,
)

TAX = MarketTax(
    country="GB",
    name="uk_stamp_duty",
    label="UK stamp duty",
    home_markets=("LSE",),
    rates=(
        TaxRate(
            since=date(1996, 7, 1),
            bps=50.0,
            source="https://www.legislation.gov.uk/ukpga/1996/8/section/194",
        ),
    ),
    kinds=(
        KindExemption(
            kind="etf",
            since=date(2014, 4, 28),
            source="https://www.legislation.gov.uk/uksi/2014/911/made",
        ),
    ),
    listing=ListingExemption(
        since=date(2025, 11, 27),
        years=3,
        source="https://www.gov.uk/hmrc-internal-manuals/stamp-taxes-shares-manual/stsm042600",
    ),
    # Shares held in a clearance service have paid the entry charge, and later
    # transfers inside it pay nothing.
    venues=VenueExemption(
        markets=("US",),
        source="https://www.gov.uk/hmrc-internal-manuals/stamp-taxes-shares-manual/stsm052010",
    ),
)
