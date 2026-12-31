"""The tickers people follow, which the daily ingest adds to the production
universe.

A stock bought by hand, one from an imported statement, one a regular
investing plan buys, one on a watchlist and one with a price alert may all
be outside ``[production].universe``. Without a daily close its value
freezes, its exit is refused as stale, a plan buys it at an old price and
its alert never fires, so the scheduled price ingest covers them too.

Reads the state database only, so it works the same on every scheduler
backend, next to the running app.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import date
from pathlib import Path

from stonks.calendars.tracking import held_by_portfolio, held_tickers
from stonks.core.options import is_option_id, parse_contract_id
from stonks.logging import get_logger
from stonks.price_alerts.evaluate import load_rules, price_rules
from stonks.store.state import SqliteState

_log = get_logger("stonks.scheduling.followed")

#: Most tickers one run adds for price alerts and watchlists. A watchlist
#: may hold a whole index, and the tick waits for the price ingest.
MAX_WATCHED = 1_000


def _priced(tickers: Iterable[str]) -> list[str]:
    """The tickers with daily bars, each once: a held option counts as its
    underlying, any other contract id has no bars of its own."""
    out: list[str] = []
    for ticker in tickers:
        if is_option_id(ticker):
            out.append(parse_contract_id(ticker).underlying)
        elif ticker and ":" not in ticker:
            out.append(ticker)
    return list(dict.fromkeys(out))


def held(state: SqliteState) -> list[str]:
    """Every ticker held in a portfolio that is not archived."""
    books = state.sql("SELECT id FROM portfolios WHERE status != 'archived' ORDER BY id")
    return _priced(held_tickers(state, [r["id"] for r in books]))


def planned(state: SqliteState) -> list[str]:
    """Every ticker of a fixed mix a regular investing plan buys, of people
    with an active account."""
    rows = state.sql(
        "SELECT p.terms_json FROM invest_plans p JOIN users u ON u.id = p.owner_id"
        " WHERE p.status = 'active' AND u.status = 'active' ORDER BY p.created_at, p.id"
    )
    targets = [json.loads(r["terms_json"]).get("target") or {} for r in rows]
    return _priced(t for target in targets for t in target.get("weights") or {})


def tickers_at_stake(state_path: str | Path) -> set[str] | None:
    """The tickers whose shares Stonks counts itself, so a split it misses
    goes wrong: held in a simulated portfolio or a model book, bought by
    Stonks in a broker account, or on an order that still works. What else a
    broker account or an imported statement holds arrives in new shares by
    itself. ``None`` when that cannot be read, which must not pass for
    "nothing is held"."""
    from stonks.execution.reconcile import NON_TERMINAL_STATUSES
    from stonks.production.shadow import held_in_latest, shadow_held_tickers

    if not Path(state_path).exists():
        return None
    marks = ",".join("?" for _ in NON_TERMINAL_STATUSES)
    try:
        with SqliteState(state_path) as state:
            kinds = {
                r["id"]: r["kind"]
                for r in state.sql("SELECT id, kind FROM portfolios WHERE status != 'archived'")
            }
            traded = {
                (r["portfolio_id"], r["ticker"])
                for r in state.sql("SELECT DISTINCT portfolio_id, ticker FROM fills")
            }
            waiting = state.sql(
                f"SELECT DISTINCT ticker FROM orders WHERE status IN ({marks})",
                list(NON_TERMINAL_STATUSES),
            )
            return set(
                _priced(
                    [
                        *(
                            ticker
                            for book, tickers in held_by_portfolio(state, list(kinds)).items()
                            for ticker in tickers
                            if kinds[book] != "broker" or (book, ticker) in traded
                        ),
                        *(r["ticker"] for r in waiting),
                        *shadow_held_tickers(state),
                        *held_in_latest(
                            state, "model_version_snapshots", ("strategy_id", "version")
                        ),
                    ]
                )
            )
    except Exception as exc:
        _log.warning("ingest.holdings_unreadable", error=f"{type(exc).__name__}: {exc}")
        return None


def watched(state: SqliteState, as_of: date) -> list[str]:
    """Tickers with a price alert, then tickers on a watchlist, of people
    with an active account. Short lists come first, so one whole index never
    pushes out the few names somebody else follows."""
    alerts = sorted(price_rules(load_rules(state, as_of)), key=lambda r: len(r.tickers))
    lists = state.sql(
        "SELECT w.tickers_json FROM watchlists w JOIN users u ON u.id = w.owner_id"
        " WHERE u.status = 'active'"
        " ORDER BY json_array_length(w.tickers_json), w.created_at, w.id"
    )
    found = [t for rule in alerts for t in rule.tickers]
    found += [t for r in lists for t in json.loads(r["tickers_json"] or "[]")]
    return _priced(found)


def with_followed(
    universe: list[str], state_path: str | Path, as_of: date, *, limit: int, max_watched: int = 0
) -> list[str]:
    """``universe``, then every held ticker and every one a plan buys, then
    at most ``max_watched`` tickers from alerts and watchlists. What is added
    never takes the list past ``limit``, the most tickers one ingest accepts.
    A state database that cannot be read leaves the universe as it is: the
    ingest still runs."""
    if not Path(state_path).exists():
        return universe
    try:
        with SqliteState(state_path) as state:
            owned = list(dict.fromkeys([*held(state), *planned(state)]))
            others = watched(state, as_of) if max_watched > 0 else []
    except Exception as exc:
        _log.warning("ingest.followed_unreadable", error=f"{type(exc).__name__}: {exc}")
        return universe
    known = set(universe)
    owned = [t for t in owned if t not in known]
    known.update(owned)
    others = [t for t in others if t not in known]
    added = (owned + others[:max_watched])[: max(0, limit - len(universe))]
    left_out = len(owned) + len(others) - len(added)
    if left_out:
        _log.warning("ingest.followed_capped", added=len(added), left_out=left_out)
    return universe + added
