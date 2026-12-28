"""Kraken spot, the first planned exchange (KR-FEE in the requirements)."""

from __future__ import annotations

from datetime import date

from stonks.backtest.crypto_fees.base import ExchangeFees

FEES = (
    ExchangeFees(
        name="kraken",
        label="Kraken spot",
        maker_bps=40.0,
        taker_bps=80.0,
        source="https://www.kraken.com/pro/fees",
        checked=date(2026, 12, 22),
    ),
)
