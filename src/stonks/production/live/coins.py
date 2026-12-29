"""Which real-money portfolios hold coins (REQ-LEAD-COIN-4).

Coins trade on every day of the year, so the checks that guard a
real-money portfolio holding them run on weekends and holidays as well:
the ``crypto_reconcile`` job reconciles only these portfolios every day at
00:20 UTC, the health job checks their coins' prices against
``[production.health] max_coin_bar_age_days``, and the ``health`` and
``stop_watch`` jobs already run on a fixed grid every day.

A coin is a ticker whose asset class is ``crypto``, or with no class known
the EODHD ``.CC`` suffix (:func:`~stonks.production.tickets.is_crypto_ticker`).
What a portfolio holds comes from its fill ledger, so a coin sold in full
no longer counts.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from stonks.production.live.real_money import real_money_portfolios
from stonks.production.ownership import ledger_positions_at
from stonks.production.tickets import is_crypto_ticker
from stonks.store.state import SqliteState


def live_coin_holdings(
    state: SqliteState,
    settings: Any,
    *,
    now: datetime,
    asset_classes: Mapping[str, str] | None = None,
) -> dict[str, list[str]]:
    """The coins each real-money portfolio holds through Stonks at ``now``,
    sorted, by portfolio id. A portfolio with none is left out."""
    classes = asset_classes or {}
    found: dict[str, list[str]] = {}
    for portfolio_id in real_money_portfolios(state, settings):
        # a coin does not split, and only which ones are held matters here
        held = ledger_positions_at(state, portfolio_id, now, None)
        coins = sorted(t for t in held if is_crypto_ticker(t, classes.get(t)))
        if coins:
            found[portfolio_id] = coins
    return found


def live_coin_tickers(holdings: Mapping[str, list[str]]) -> list[str]:
    """Every coin of :func:`live_coin_holdings`, once, sorted."""
    return sorted({t for coins in holdings.values() for t in coins})
