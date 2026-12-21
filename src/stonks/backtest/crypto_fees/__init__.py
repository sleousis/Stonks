"""Crypto route fees for backtests and paper books (REQ-LEAD-COIN-1).

A registry: each public module of this package defines ``FEES``, a tuple of
:class:`~stonks.backtest.crypto_fees.base.ExchangeFees`. A new route is one
new module, and no list is edited. The ``crypto_exchange`` commission
schedule (:mod:`stonks.backtest.commissions`) charges the chosen route's
fees. With no route chosen it charges :func:`highest_planned_taker_bps`,
because a low guess makes a losing idea look good (P18).

This is cost data only. It opens no connection and places no order.
"""

from __future__ import annotations

import threading

from stonks.backtest.crypto_fees.base import ExchangeFees
from stonks.core.discovery import DuplicatePluginError, public_modules

__all__ = [
    "ExchangeFees",
    "exchange_fees",
    "exchange_names",
    "highest_planned_taker_bps",
]

_lock = threading.Lock()
_registry: dict[str, ExchangeFees] | None = None


def _load() -> dict[str, ExchangeFees]:
    global _registry
    if _registry is not None:
        return _registry
    with _lock:
        if _registry is None:
            found: dict[str, ExchangeFees] = {}
            for module in public_modules(__name__):
                for fees in getattr(module, "FEES", ()):
                    if fees.name in found:
                        raise DuplicatePluginError(
                            f"crypto route {fees.name!r} is defined twice ({module.__name__})"
                        )
                    found[fees.name] = fees
            _registry = found
    return _registry


def exchange_names() -> list[str]:
    """Every known route, sorted."""
    return sorted(_load())


def exchange_fees(name: str) -> ExchangeFees:
    """The fees of route ``name``. Raises ``KeyError`` for an unknown one."""
    try:
        return _load()[name]
    except KeyError:
        raise KeyError(f"unknown crypto route {name!r}; choose from {exchange_names()}") from None


def highest_planned_taker_bps() -> float:
    """The highest first-tier taker fee among the planned routes, in bps."""
    return max(f.taker_bps for f in _load().values() if f.planned)
