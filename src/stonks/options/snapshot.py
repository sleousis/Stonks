"""Which underlyings the daily option chain snapshot covers (owner decision
ADV3, REQ-ADV-OPTDATA-8).

Option chain history is collected forward only (ADV2): the
``options_chain_snapshot`` job stores the end-of-day chains once per
trading day after the close. It covers every underlying that is held in
an active portfolio (the underlying of a held option too) or listed on a
watchlist. Only US listings: the options source serves US chains.

The job writes the lake through the ingest pipeline's run row
(``ingest_runs`` kind ``options``), with the underlyings that loaded and
the ones that failed. A failed underlying is logged and skipped.
"""

from __future__ import annotations

import json

from stonks.calendars.tracking import held_tickers
from stonks.core.options import is_option_id, parse_contract_id
from stonks.store.state import SqliteState

#: Listings the options source has chains for.
OPTION_MARKETS: tuple[str, ...] = (".US",)


def snapshot_underlyings(state: SqliteState) -> list[str]:
    """Held and watched underlyings and those of the running options
    strategies (REQ-LEAD-OPT-1), sorted, each once."""
    from stonks.options.live.strategies import running_underlyings

    rows = state.sql(
        "SELECT p.id FROM portfolios p LEFT JOIN users u ON u.id = p.owner_id"
        " WHERE p.status = 'active' AND (u.status IS NULL OR u.status = 'active')"
        " ORDER BY p.id"
    )
    found = list(held_tickers(state, [r["id"] for r in rows]))
    watch = state.sql(
        "SELECT w.tickers_json FROM watchlists w JOIN users u ON u.id = w.owner_id"
        " WHERE u.status = 'active'"
    )
    for r in watch:
        found += json.loads(r["tickers_json"] or "[]")
    out: set[str] = running_underlyings(state)
    for ticker in found:
        if not ticker:
            continue
        underlying = parse_contract_id(ticker).underlying if is_option_id(ticker) else ticker
        if underlying.upper().endswith(OPTION_MARKETS):
            out.add(underlying.upper())
    return sorted(out)
