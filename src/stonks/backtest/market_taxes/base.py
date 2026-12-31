"""What a market tax on share trades is: dated rates, a side, exemptions.

Every rate and exemption carries the official page it was read from. A
figure with no official source is left out, so a gap in the table is a gap
in what we know, never a guess.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

TaxedSide = Literal["buy", "sell"]

#: Why a charge rests on an assumption. ``company_unknown``: nothing says
#: where the company is based, so nothing was charged. ``size_unknown``: the
#: tax spares small companies and this one's value is not known, so it was
#: charged. ``kind_unknown``: nothing says it is a share, so it was charged.
TaxGap = Literal["company_unknown", "size_unknown", "kind_unknown"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class TaxRate(_Frozen):
    """The rate in force from ``since`` until the next one."""

    since: date
    bps: float = Field(ge=0.0)
    source: str = Field(pattern=r"^https://")


class KindExemption(_Frozen):
    """Securities of one ``security_type`` that pay nothing from ``since``."""

    kind: str
    since: date
    source: str = Field(pattern=r"^https://")


class SizeExemption(_Frozen):
    """Companies worth less than ``below_eur`` pay nothing.

    The value is taken once a year, for the trades of the next year: at the
    close on 1 December, or as the average of November."""

    below_eur: float = Field(gt=0.0)
    measured: Literal["december_first", "november_average"]
    since: date
    #: The last day it holds, or ``None`` while it has no end.
    until: date | None = None
    #: A company listed after the measuring day counts as small until the next.
    spares_new_listings: bool
    source: str = Field(pattern=r"^https://")


class ListingExemption(_Frozen):
    """A company first listed on or after ``since`` pays nothing for ``years``."""

    since: date
    years: int = Field(gt=0)
    source: str = Field(pattern=r"^https://")


class VenueExemption(_Frozen):
    """Trades on these markets (ticker suffixes) pay nothing."""

    markets: tuple[str, ...]
    source: str = Field(pattern=r"^https://")


class TaxFacts(_Frozen):
    """What the lake knows about one instrument that decides its tax."""

    #: Alpha-2 code of the company's country, ``None`` when nothing says.
    company_country: str | None = None
    #: ``security_type`` as the lake has it, ``None`` when unknown.
    kind: str | None = None
    listed_on: date | None = None
    #: The company's value in euros that decides each year's trades.
    values_eur: dict[int, float] = Field(default_factory=dict)


class MarketTax(_Frozen):
    """One country's tax on trades in its companies' shares."""

    #: Alpha-2 code of the companies it covers, and the registry's key.
    country: str = Field(pattern=r"^[A-Z]{2}$")
    name: str = Field(min_length=1)
    label: str = Field(min_length=1)
    #: Its home markets by ticker suffix. A name there with no known country is
    #: listed as a gap, not passed over in silence.
    home_markets: tuple[str, ...] = ()
    side: TaxedSide = "buy"
    #: Oldest first.
    rates: tuple[TaxRate, ...] = Field(min_length=1)
    kinds: tuple[KindExemption, ...] = ()
    size: SizeExemption | None = None
    listing: ListingExemption | None = None
    venues: VenueExemption | None = None
    #: The day depositary receipts came into scope, ``None`` when they never did.
    receipts_since: date | None = None

    @field_validator("rates")
    @classmethod
    def _ascending(cls, rates: tuple[TaxRate, ...]) -> tuple[TaxRate, ...]:
        days = [r.since for r in rates]
        if days != sorted(set(days)):
            raise ValueError("rates must be in date order, one per day")
        return rates

    def rate_on(self, day: date | None) -> TaxRate | None:
        """The rate in force on ``day`` (``None``: the newest)."""
        if day is None:
            return self.rates[-1]
        return next((r for r in reversed(self.rates) if r.since <= day), None)

    def bps(self, side: str, market: str, facts: TaxFacts, day: date | None) -> float:
        """The rate a trade pays, 0 when it is exempt."""
        rate = self.rate_on(day)
        if side != self.side or rate is None:
            return 0.0
        on = day if day is not None else date.max
        if self.venues is not None and market in self.venues.markets:
            return 0.0
        if facts.kind == "adr" and (self.receipts_since is None or on < self.receipts_since):
            return 0.0
        if any(k.kind == facts.kind and k.since <= on for k in self.kinds):
            return 0.0
        if self._newly_listed(facts, on) or self._small(facts, day):
            return 0.0
        return rate.bps

    def gap(self, facts: TaxFacts, day: date | None) -> TaxGap | None:
        """The assumption a charge on ``day`` rests on."""
        if facts.kind is None or facts.kind == "other":
            return "kind_unknown"
        if self._size_applies(day) and self._value(facts, day) is None:
            return "size_unknown"
        return None

    def _newly_listed(self, facts: TaxFacts, on: date) -> bool:
        rule, listed = self.listing, facts.listed_on
        if rule is None or listed is None or listed < rule.since:
            return False
        return (on.year - rule.years, on.month, on.day) < (listed.year, listed.month, listed.day)

    def _size_applies(self, day: date | None) -> bool:
        rule = self.size
        if rule is None:
            return False
        if day is None:
            return rule.until is None
        return rule.since <= day and (rule.until is None or day <= rule.until)

    def _value(self, facts: TaxFacts, day: date | None) -> float | None:
        assert self.size is not None
        if day is None:
            years = sorted(facts.values_eur)
            return facts.values_eur[years[-1]] if years else None
        listed = facts.listed_on
        if (
            self.size.spares_new_listings
            and listed is not None
            and listed > date(day.year - 1, 12, 1)
        ):
            return 0.0
        return facts.values_eur.get(day.year)

    def _small(self, facts: TaxFacts, day: date | None) -> bool:
        if not self._size_applies(day):
            return False
        assert self.size is not None
        value = self._value(facts, day)
        return value is not None and value < self.size.below_eur
