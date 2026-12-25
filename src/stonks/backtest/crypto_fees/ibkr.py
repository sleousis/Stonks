"""Coins at Interactive Brokers (IB-COIN in the requirements).

0.18% of the trade value at the first tier, at least USD 1.75 per order and
at most 1% of the trade value. The cap wins over the minimum. The same
rate applies whichever side adds liquidity.
"""

from __future__ import annotations

from datetime import date

from stonks.backtest.crypto_fees.base import ExchangeFees

FEES = (
    ExchangeFees(
        name="ibkr_crypto",
        label="Interactive Brokers crypto",
        maker_bps=18.0,
        taker_bps=18.0,
        minimum=1.75,
        max_fraction=0.01,
        source="https://www.interactivebrokers.ie/en/pricing/commissions-cryptocurrencies.php",
        checked=date(2026, 12, 22),
    ),
)
