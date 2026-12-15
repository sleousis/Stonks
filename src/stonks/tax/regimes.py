"""What each jurisdiction's tax rules say beyond the rates
(REQ-BOOKS-TAX-16, -17, -26). Pure. Not tax advice.

A :class:`TaxRegime` names whether gains on listed securities are exempt
(and the rule that says so, shown on screen), and whether dividends carry a
contribution that depends on the person's domicile. A regime is registered
with :func:`register_regime`; one per jurisdiction.

The UK (``uk``) matches shares by rule instead of closing lots
(REQ-BOOKS-TAX-21), so the lot method does not apply there.

Cyprus (``cy``): gains on the disposal of listed securities are exempt from
income tax, so they stay out of the estimate. A Cyprus tax-resident person
who is domiciled there pays the Special Defence Contribution (SDC) on
dividends, at the rate of the dividend's year (``[tax] sdc_rates``); a
non-domiciled person pays none. Which exchanges count as recognised is for
a Cypriot tax adviser to confirm. Crypto is not a listed security: gains on
crypto sold from 2026 are taxed at a flat rate (``[tax] crypto_rates``) in a
total of their own (REQ-BOOKS-TAX-18).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from stonks.core.jurisdictions import JURISDICTIONS, Jurisdiction

__all__ = [
    "DOMICILES",
    "Domicile",
    "LotMatching",
    "TaxRegime",
    "crypto_rate",
    "dividend_contribution",
    "rate_for_year",
    "regime",
    "register_regime",
    "registered_regimes",
]

Domicile = Literal["domiciled", "non_domiciled"]
LotMatching = Literal["lots", "uk_shares"]
DOMICILES: tuple[Domicile, ...] = ("domiciled", "non_domiciled")


@dataclass(frozen=True)
class TaxRegime:
    jurisdiction: Jurisdiction
    #: The jurisdiction's name in plain words, e.g. "United States".
    name: str = ""
    #: What the estimate covers and leaves out, named in every tax file
    #: (REQ-QUAL-COMP-8, REQ-QUAL-I18N-7).
    coverage: str = ""
    #: Gains on listed securities are exempt and left out of the estimate.
    gains_exempt: bool = False
    #: The rule behind the exemption, in plain words, shown on screen.
    exemption: str | None = None
    #: Who should confirm what the estimate cannot know.
    adviser_note: str | None = None
    #: Dividends of a domiciled person carry a contribution (Cyprus SDC).
    dividend_contribution: str | None = None
    #: The rule that taxes crypto apart at a flat rate, in plain words, shown
    #: on screen. The rate per start year is in ``[tax] crypto_rates``.
    crypto_rule: str | None = None
    #: How a sale finds its cost: the lots it closes (``lot_method``), or UK
    #: share matching (:mod:`stonks.tax.uk_shares`).
    lot_matching: LotMatching = "lots"
    #: The matching rule in plain words, shown on screen in place of the lot
    #: method when the jurisdiction leaves no choice.
    matching_rule: str | None = None


_REGIMES: dict[str, TaxRegime] = {}


def register_regime(r: TaxRegime) -> TaxRegime:
    if r.jurisdiction not in JURISDICTIONS:
        raise ValueError(f"unknown jurisdiction {r.jurisdiction!r}")
    if r.jurisdiction in _REGIMES and _REGIMES[r.jurisdiction] != r:
        raise ValueError(f"regime {r.jurisdiction!r} is registered twice")
    _REGIMES[r.jurisdiction] = r
    return r


def regime(jurisdiction: str) -> TaxRegime:
    found = _REGIMES.get(jurisdiction)
    if found is None:
        raise ValueError(f"no tax regime for {jurisdiction!r}")
    return found


def registered_regimes() -> list[TaxRegime]:
    return [_REGIMES[j] for j in JURISDICTIONS if j in _REGIMES]


register_regime(
    TaxRegime(
        "us",
        name="United States",
        coverage=(
            "Federal tax on gains at the short and long term rates in your settings. "
            "State and local tax are not included."
        ),
    )
)
register_regime(
    TaxRegime(
        "eu",
        name="European Union",
        coverage=(
            "One estimate for the whole EU at the rates in your settings. "
            "It does not apply any member state's own rules or allowances."
        ),
    )
)
register_regime(
    TaxRegime(
        "uk",
        name="United Kingdom",
        coverage=(
            "Capital gains at the rate in your settings. The annual exempt amount is not applied."
        ),
        lot_matching="uk_shares",
        matching_rule=(
            "UK share matching: a sale takes the cost of shares bought the same day, then in "
            "the 30 days after it, then the average cost of your section 104 holding."
        ),
    )
)
register_regime(
    TaxRegime(
        "cy",
        name="Cyprus",
        coverage=(
            "Gains on listed securities are exempt. Gains on crypto sold from 2026 are "
            "taxed apart at a flat rate. Dividends of a domiciled person carry "
            "the Special Defence Contribution at the rate of the dividend's year."
        ),
        gains_exempt=True,
        exemption=(
            "Cyprus exempts gains on the disposal of listed securities from income tax, so "
            "they are not in the estimate."
        ),
        adviser_note=(
            "A Cypriot tax adviser should confirm which exchanges count as recognised for "
            "the exemption."
        ),
        crypto_rule=(
            "Cyprus taxes gains on crypto sold from 2026 at a flat rate. A crypto loss only "
            "lowers the crypto gains of the same year."
        ),
        dividend_contribution=(
            "Special Defence Contribution on dividends of a Cyprus-domiciled person; "
            "none for a non-domiciled person."
        ),
    )
)


def rate_for_year(table: Mapping[int, float], year: int) -> float:
    """The rate whose start year is the latest on or before ``year``; the
    earliest rate for a year before every start."""
    if not table:
        raise ValueError("no rates")
    starts = sorted(table)
    chosen = starts[0]
    for start in starts:
        if start <= year:
            chosen = start
    return table[chosen]


def crypto_rate(jurisdiction: str, year: int, crypto_rates: Mapping[int, float]) -> float | None:
    """The flat rate on crypto gains of ``year`` (REQ-BOOKS-TAX-18), or
    ``None`` where crypto is not taxed apart: another jurisdiction, or a
    year before the rule started."""
    if regime(jurisdiction).crypto_rule is None:
        return None
    if not any(start <= year for start in crypto_rates):
        return None
    return rate_for_year(crypto_rates, year)


def dividend_contribution(
    jurisdiction: str, domicile: Domicile, year: int, sdc_rates: Mapping[int, float]
) -> float:
    """The contribution rate on a dividend of ``year``: the SDC rate for a
    Cyprus-domiciled person, else 0."""
    if regime(jurisdiction).dividend_contribution is None or domicile != "domiciled":
        return 0.0
    return rate_for_year(sdc_rates, year)
