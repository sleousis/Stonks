"""Which exchange rates the portfolios need (REQ-BOOKS-FX-6).

A portfolio converts what it holds into its base currency, through a direct
pair, the inverse pair or a cross through USD. So one pair against USD per
currency is enough: :func:`needed_conversions` finds the currencies,
:func:`pairs_to_load` names the pairs the daily job fetches, and
:func:`missing_conversions` says what still has no fresh rate, for the
health report.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Any

from stonks.calendars.tracking import held_tickers
from stonks.fx.rates import CROSS, FxRates, load_fx_rates, normalize_currency
from stonks.fx.units import instrument_currencies
from stonks.fx.used import is_stale
from stonks.store.state import SqliteState

#: A ticker traded in the last this-many days still needs its rates: the day
#: a holding is sold is converted too.
TRADED_DAYS = 31
#: How many days before the newest stored rate a daily load starts, so a
#: revision of the last days is seen.
OVERLAP_DAYS = 10
#: Currencies markets quote before the dollar (EURUSD, not USDEUR).
_QUOTED_FIRST = frozenset({"EUR", "GBP", "AUD", "NZD"})

Pair = tuple[str, str]


def needed_conversions(state: SqliteState, lake: Any, *, today: date) -> list[Pair]:
    """``(currency, base currency)`` of every holding and recent trade in a
    portfolio that is not archived, sorted, each once. A ticker with no
    known currency counts as in the base currency, as everywhere."""
    books = state.sql(
        "SELECT id, upper(COALESCE(base_currency, 'USD')) AS base FROM portfolios"
        " WHERE status != 'archived' ORDER BY id"
    )
    since = (today - timedelta(days=TRADED_DAYS)).isoformat()
    tickers: dict[str, set[str]] = {r["id"]: set(held_tickers(state, [r["id"]])) for r in books}
    for r in state.sql(
        "SELECT DISTINCT portfolio_id, ticker FROM fills WHERE filled_at >= ?", [since]
    ):
        if r["portfolio_id"] in tickers:
            tickers[r["portfolio_id"]].add(str(r["ticker"]))
    currencies = instrument_currencies(lake, {t for held in tickers.values() for t in held})
    found: set[Pair] = set()
    for r in books:
        base = normalize_currency(r["base"])[0]
        for ticker in tickers[r["id"]]:
            currency = currencies.get(ticker, base)
            if currency != base:
                found.add((currency, base))
    return sorted(found)


def pairs_to_load(lake: Any, conversions: Iterable[Pair]) -> dict[Pair, date | None]:
    """The pairs that give every conversion, each with the first day to
    fetch (``None``: no rate is stored yet, so its whole history). A pair
    already stored keeps its direction, a new one is named the way markets
    quote it."""
    codes = sorted({c for pair in conversions for c in pair} - {CROSS})
    if not codes:
        return {}
    stored = lake.sql(
        "SELECT base_currency AS b, quote_currency AS q, max(observation_date) AS last"
        " FROM fx_rates WHERE (base_currency = ANY(?) AND quote_currency = ?)"
        " OR (quote_currency = ANY(?) AND base_currency = ?) GROUP BY ALL",
        [codes, CROSS, codes, CROSS],
    )
    newest: dict[str, tuple[date, Pair]] = {}
    for r in stored.to_dict("records"):
        pair = (str(r["b"]), str(r["q"]))
        last = r["last"].date() if isinstance(r["last"], datetime) else r["last"]
        code = pair[0] if pair[1] == CROSS else pair[1]
        if code not in newest or last > newest[code][0]:
            newest[code] = (last, pair)
    out: dict[Pair, date | None] = {}
    for code in codes:
        if code in newest:
            last, pair = newest[code]
            out[pair] = last - timedelta(days=OVERLAP_DAYS)
        else:
            out[(code, CROSS) if code in _QUOTED_FIRST else (CROSS, code)] = None
    return out


def missing_conversions(
    lake: Any, conversions: Iterable[Pair], *, today: date
) -> list[tuple[str, str, date | None]]:
    """``(currency, base, newest rate day)`` of each conversion with no rate
    (``None``) or only a stale one on ``today``."""
    wanted = list(conversions)
    if not wanted:
        return []
    fx: FxRates = load_fx_rates(lake, {c for pair in wanted for c in pair}, end=today)
    out: list[tuple[str, str, date | None]] = []
    for source, target in wanted:
        day = fx.rate_day(source, target, today)
        if day is None or is_stale(day, today):
            out.append((source, target, day))
    return out
