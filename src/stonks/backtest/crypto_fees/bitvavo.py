"""Bitvavo's published fees (BV-FEE in the requirements), to compare costs in
a backtest. Stonks does not connect to Bitvavo (LEAD26).

Its euro and USDC markets have separate fee schedules, so each is a route.
"""

from __future__ import annotations

from datetime import date

from stonks.backtest.crypto_fees.base import ExchangeFees

_SOURCE = "https://bitvavo.com/en/fees"
_CHECKED = date(2026, 12, 22)

FEES = (
    ExchangeFees(
        name="bitvavo_eur",
        label="Bitvavo, euro markets",
        maker_bps=15.0,
        taker_bps=25.0,
        source=_SOURCE,
        checked=_CHECKED,
    ),
    ExchangeFees(
        name="bitvavo_usdc",
        label="Bitvavo, USDC markets",
        maker_bps=5.0,
        taker_bps=5.0,
        source=_SOURCE,
        checked=_CHECKED,
    ),
)
