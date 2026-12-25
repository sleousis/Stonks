"""Country names to ISO 3166-1 alpha-2 codes, and the country an ISIN names."""

from __future__ import annotations

import re

#: English country names as vendors write them, lower case.
COUNTRY_CODES: dict[str, str] = {
    "united states": "US", "usa": "US", "canada": "CA", "mexico": "MX", "brazil": "BR",
    "united kingdom": "GB", "uk": "GB", "ireland": "IE", "germany": "DE", "france": "FR",
    "netherlands": "NL", "switzerland": "CH", "italy": "IT", "spain": "ES", "sweden": "SE",
    "norway": "NO", "denmark": "DK", "finland": "FI", "belgium": "BE", "austria": "AT",
    "portugal": "PT", "luxembourg": "LU", "japan": "JP", "china": "CN", "hong kong": "HK",
    "taiwan": "TW", "south korea": "KR", "korea": "KR", "india": "IN", "singapore": "SG",
    "australia": "AU", "new zealand": "NZ", "israel": "IL", "south africa": "ZA",
    "bermuda": "BM", "jersey": "JE", "cayman islands": "KY", "uruguay": "UY",
}  # fmt: skip

_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
#: ISIN prefixes that name no country: the clearing houses' (XS and its
#: neighbours), the EU's own, and the codes ISO keeps for private use.
_NO_COUNTRY = re.compile(r"^(X[A-Z]|E[UZ]|Q[M-Z]|AA|ZZ)")


def country_code(raw: object) -> str | None:
    """The alpha-2 code of a two-letter code or a known country name."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if len(text) == 2 and text.isascii() and text.isalpha():
        return text.upper()
    return COUNTRY_CODES.get(text.lower())


def isin_country(isin: object) -> str | None:
    """The country that gave out ``isin``, or ``None`` when it names none."""
    text = isin.strip().upper() if isinstance(isin, str) else ""
    if not _ISIN.match(text) or _NO_COUNTRY.match(text):
        return None
    return text[:2]


def payer_country(
    *,
    isin: object = None,
    country_iso: object = None,
    security_type: object = None,
    address_country: object = None,
) -> str | None:
    """The country a security's dividends are paid from, where the tax is
    withheld. An ISIN names the issuer's country. A depositary receipt's
    does not (it names the bank's), so only the company's address counts
    there. ``None`` when nothing says: never guessed."""
    if isinstance(security_type, str) and security_type.lower() == "adr":
        return country_code(address_country)
    return isin_country(isin) or country_code(country_iso) or country_code(address_country)
