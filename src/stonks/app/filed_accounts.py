"""FiledAccountsService: a company's quarters, last twelve months and basic
ratios from its own SEC filings (REQ-LEAD-HIST-12).

The figures come from :func:`stonks.store.filed_accounts.filed_accounts`,
read through the same point-in-time view a strategy reads. Asked for a past
day, the answer holds what was filed by then (P12). Nothing of the data
provider is in it, and every figure names its filing. An answer with nothing
in it says why.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from stonks.app.context import AppContext
from stonks.app.errors import FieldError, NotFoundError
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.production.filing_review import filing_url
from stonks.store.filed_accounts import AccountFiling, AccountPeriod, TrailingYear, filed_accounts
from stonks.store.pit import PointInTimeLake
from stonks.store.statement_sources import us_listed

DEFAULT_QUARTERS = 8
MAX_QUARTERS = 40
DEFAULT_YEARS = 5
MAX_YEARS = 20
#: No figure is older. A half-typed year (0002) is refused, not computed on.
FIRST_DAY = date(1900, 1, 1)


class CompanyFiling(BaseModel):
    accession_number: str
    form: str
    filing_date: date
    #: The filing on the SEC's site.
    url: str


class CompanyFiledAccounts(BaseModel):
    ticker: str
    #: The day the answer is for.
    as_of: date
    #: Why there is nothing in it, or null.
    missing: Literal["not_us_listed", "not_stored", "not_known_then"] | None = None
    #: One plain sentence on what is missing.
    note: str | None = None
    #: The one currency of every amount.
    currency: str | None = None
    #: The last twelve months known on that day, null when they cannot be
    #: worked out without a guess.
    trailing_year: TrailingYear | None = None
    #: Newest first.
    quarters: list[AccountPeriod] = []
    years: list[AccountPeriod] = []
    #: The filings the figures name, newest first.
    filings: list[CompanyFiling] = []


def _utcnow() -> datetime:
    return datetime.now(UTC)


class FiledAccountsService:
    def __init__(self, context: AppContext, *, clock: Callable[[], datetime] = _utcnow) -> None:
        self._ctx = context
        self._clock = clock

    def read(
        self,
        principal: Principal,
        ticker: str,
        *,
        quarters: int = DEFAULT_QUARTERS,
        years: int = DEFAULT_YEARS,
        as_of: date | None = None,
    ) -> CompanyFiledAccounts:
        """The accounts of ``ticker`` as filed, known on ``as_of``."""
        require(principal, Permission.READ)
        today = self._clock().date()
        if as_of is not None and as_of > today:
            raise FieldError("as_of", "in_future", "Pick today or a day before it.")
        if as_of is not None and as_of < FIRST_DAY:
            raise FieldError("as_of", "too_early", "Pick a day from 1900 on.")
        day = as_of or today
        out = CompanyFiledAccounts(ticker=ticker, as_of=day)
        with self._ctx.lake() as lake:
            if lake.sql("SELECT 1 FROM instruments WHERE id = ?", [ticker]).empty:
                raise NotFoundError(f"no instrument {ticker!r}")
            if not us_listed(ticker):
                out.missing = "not_us_listed"
                out.note = (
                    f"{ticker} is not listed in the US, so Stonks reads no SEC filings of it."
                )
                return out
            stored = lake.get_filed_facts([ticker])
            # today everything stored is known, also what was filed today
            view = PointInTimeLake(lake, day if day < today else today + timedelta(days=1))
            known = view.get_filed_facts([ticker])
        if stored.empty:
            out.missing = "not_stored"
            out.note = f"Stonks holds no figures {ticker} filed with the SEC."
            return out
        if known.empty:
            out.missing = "not_known_then"
            out.note = f"{ticker} had filed no figures by {day}. Stonks holds later ones."
            return out
        found = filed_accounts(known, quarters=quarters, years=years)
        out.currency = found.currency
        out.trailing_year = found.trailing_year
        out.quarters, out.years = found.quarters, found.years
        out.filings = [_filing(f) for f in found.filings]
        return out


def _filing(filing: AccountFiling) -> CompanyFiling:
    return CompanyFiling(
        accession_number=filing.accession_number,
        form=filing.form,
        filing_date=filing.filing_date,
        url=filing_url(filing.issuer_cik, filing.accession_number),
    )
