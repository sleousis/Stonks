"""Known ticker changes for index histories, bundled with Stonks.

An index history names a member by the symbol it had then. The vendor
keeps a renamed company's whole history under its new symbol, and a
freed symbol can later name another company. Each row says: before
``effective`` the company traded as ``old``; its history now sits under
``new``. :class:`~stonks.universes.member_keys.BundledSymbolChanges` serves
these rows.

Only changes whose dates are on the public record are listed. Add a row
when a refresh warns about a renamed member. A merger that ended the old
company (Praxair into Linde) is not a rename: the vendor keeps such a
history under a ``_old`` key, which the resolver finds on its own.
"""

from __future__ import annotations

from datetime import date

#: ``(old, new, effective)``: US listings, EODHD keys.
US_SYMBOL_CHANGES: tuple[tuple[str, str, date], ...] = (
    # ACE bought Chubb and took its name and symbol
    ("ACE.US", "CB.US", date(2016, 1, 15)),
    # McGraw Hill Financial became S&P Global
    ("MHFI.US", "SPGI.US", date(2016, 4, 28)),
    # Priceline Group became Booking Holdings
    ("PCLN.US", "BKNG.US", date(2018, 2, 27)),
    # HCP became Healthpeak, then took DOC in the Physicians Realty merger
    ("HCP.US", "PEAK.US", date(2019, 11, 5)),
    ("PEAK.US", "DOC.US", date(2024, 3, 4)),
    # L Brands became Bath & Body Works
    ("LB.US", "BBWI.US", date(2021, 8, 3)),
    # Facebook became Meta Platforms
    ("FB.US", "META.US", date(2022, 6, 9)),
    # Everest Re Group became Everest Group
    ("RE.US", "EG.US", date(2023, 7, 10)),
)
