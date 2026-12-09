"""Tax jurisdictions: one closed set for the tax block, the account rules
and every view that names one (REQ-BOOKS-TAX-16).

``cy`` (Cyprus) is an EU member with its own tax rules: the tax block
treats it as its own jurisdiction, while the account rules (PRIIPs key
information documents, short disclosure) apply the EU rules to it.
"""

from __future__ import annotations

from typing import Literal, get_args

Jurisdiction = Literal["us", "eu", "uk", "cy"]
#: The account rules' regions: every jurisdiction maps onto one.
RulesRegion = Literal["us", "eu", "uk"]

JURISDICTIONS: tuple[Jurisdiction, ...] = get_args(Jurisdiction)

_REGION: dict[str, RulesRegion] = {"us": "us", "eu": "eu", "uk": "uk", "cy": "eu"}


def rules_region(jurisdiction: str) -> RulesRegion:
    """The account rules' region for ``jurisdiction`` (Cyprus is EU)."""
    try:
        return _REGION[jurisdiction]
    except KeyError:
        raise ValueError(f"unknown jurisdiction {jurisdiction!r}") from None
