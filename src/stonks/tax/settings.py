"""Estimated tax rates per jurisdiction (roadmap 23.5), ``[tax.rates.*]``.

A rough guide for the pre-trade preview and the running tax owed this
year, never tax advice. Set the rates that apply to you: a short-term and a
long-term rate for each jurisdiction (``us``, ``eu``, ``uk``, ``cy``). The
EU and UK make no short and long split, so both rates default to the same
value. Cyprus exempts gains on listed securities (``stonks.tax.regimes``).

Rates carry the year they apply to (REQ-BOOKS-TAX-19): ``years`` maps a
start year to the rates from that year on, so a past year's estimate uses
that year's rates. ``[tax] sdc_rates`` maps a start year to the Cyprus
Special Defence Contribution rate on dividends of a domiciled person.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from stonks.core.jurisdictions import Jurisdiction
from stonks.tax.regimes import rate_for_year


class YearRates(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    short_term: float = Field(ge=0.0, le=1.0)
    long_term: float = Field(ge=0.0, le=1.0)


class TaxRates(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: Rate on gains held one year or less (and every short sale).
    short_term: float = Field(ge=0.0, le=1.0)
    #: Rate on gains held more than one year.
    long_term: float = Field(ge=0.0, le=1.0)
    #: Rates from a start year on; years before the first start use the
    #: pair above.
    years: dict[int, YearRates] = Field(default_factory=dict)

    def for_year(self, year: int | None) -> TaxRates:
        """The rate pair that applies in ``year`` (no year: the base pair)."""
        starts = [y for y in sorted(self.years) if year is not None and y <= year]
        if not starts:
            return TaxRates(short_term=self.short_term, long_term=self.long_term)
        chosen = self.years[starts[-1]]
        return TaxRates(short_term=chosen.short_term, long_term=chosen.long_term)


class TaxRatesConfig(BaseModel):
    """``[tax.rates]``: one rate pair per jurisdiction."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    us: TaxRates = TaxRates(short_term=0.32, long_term=0.15)
    eu: TaxRates = TaxRates(short_term=0.26, long_term=0.26)
    uk: TaxRates = TaxRates(short_term=0.24, long_term=0.24)
    #: Gains on listed securities are exempt in Cyprus.
    cy: TaxRates = TaxRates(short_term=0.0, long_term=0.0)

    def for_jurisdiction(self, jurisdiction: Jurisdiction, year: int | None = None) -> TaxRates:
        rates: TaxRates = getattr(self, jurisdiction)
        return rates.for_year(year)


#: Cyprus SDC on dividends: 17% up to 2025, 5% from 2026 (2026 tax reform).
DEFAULT_SDC_RATES: dict[int, float] = {2014: 0.17, 2026: 0.05}


#: Cyprus tax on crypto gains: a flat 8% from 2026 (2026 tax reform).
DEFAULT_CRYPTO_RATES: dict[int, float] = {2026: 0.08}


class TaxConfig(BaseModel):
    """``[tax]``: settings of the tax block."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rates: TaxRatesConfig = TaxRatesConfig()
    #: Start year -> Special Defence Contribution rate on dividends of a
    #: Cyprus-domiciled person.
    sdc_rates: dict[int, float] = Field(default_factory=lambda: dict(DEFAULT_SDC_RATES))

    #: Start year -> flat rate on crypto gains where the jurisdiction taxes
    #: them apart (Cyprus). Years before the first start have no such tax.
    crypto_rates: dict[int, float] = Field(default_factory=lambda: dict(DEFAULT_CRYPTO_RATES))

    @field_validator("sdc_rates", "crypto_rates")
    @classmethod
    def _bounded(cls, v: dict[int, float], info: ValidationInfo) -> dict[int, float]:
        if not v:
            raise ValueError(f"{info.field_name} needs at least one year")
        for year, rate in v.items():
            if not 0.0 <= rate <= 1.0:
                raise ValueError(f"the rate of {year} must be between 0 and 1")
        return v

    def sdc_rate(self, year: int) -> float:
        return rate_for_year(self.sdc_rates, year)
