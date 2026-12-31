"""Permanent instrument ids (lake migration 031, REQ-DATA-UNI-7).

The lake's tables key on the vendor's ticker of today. A ticker is a name:
a company can change it, and another company can take it. ``instrument_ids``
gives the instrument behind each key an id that never changes. Every table
with a ticker joins to it on that ticker.

How an id stays with its company:

- **A ticker change** (a ``symbol_changes`` row or the curated seed) moves
  the id from the old key to the new one, when the old key has held it
  since before the change. The old key gets a new id for its next owner. A
  key first stored after the change already names today's company, so
  nothing moves.
- **A reused ticker.** The vendor moves the old company to
  ``<symbol>_old``. When that key carries the ISIN the plain key had, and
  the plain key now carries another, the id moves to the ``_old`` key.
- **An id given twice.** When a new key got an id of its own before anyone
  recorded the change, the company keeps its first id and the second one
  still finds it (``instrument_id_changes.same_instrument``).

An ISIN change alone never moves an id: a reverse split or a new domicile
changes the ISIN of the same company. ``universes/instruments.py`` builds on
this to find the id behind a ticker on a past day.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime

import duckdb
import pandas as pd

from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.store.duck import registered

_log = get_logger("stonks.store.instrument_ids")

_OLD = re.compile(r"^(?P<symbol>.+)_old\d*$", re.IGNORECASE)
#: The vendor's keys for the old holders of a freed symbol.
_OLD_SUFFIXES = ("_old", "_old1", "_old2", "_old3")
#: A retired id is followed through at most this many merges.
_MAX_HOPS = 10


@dataclass(frozen=True)
class KeyChange:
    """Until ``effective`` the instrument sat under ``old``, then under
    ``new``. ``valid_from``: the day it took ``old`` (``None``: always)."""

    old: str
    new: str
    effective: date
    valid_from: date | None = None


@dataclass(frozen=True)
class _Held:
    ticker: str
    instrument_id: str
    isin: str | None
    held_since: date


def new_id() -> str:
    return f"ins_{uuid.uuid4().hex}"


def _now() -> datetime:
    return SYSTEM_CLOCK.now().replace(tzinfo=None)


# ---- reads -----------------------------------------------------------------------------


def ids_of(con: duckdb.DuckDBPyConnection, tickers: Iterable[str]) -> dict[str, str]:
    """``{ticker: instrument id}`` for the keys that have one."""
    rows = con.execute(
        "SELECT ticker, instrument_id FROM instrument_ids WHERE ticker = ANY(?)",
        [list(dict.fromkeys(tickers))],
    ).fetchall()
    return {str(t): str(i) for t, i in rows}


def tickers_of(con: duckdb.DuckDBPyConnection, ids: Iterable[str]) -> dict[str, str]:
    """``{instrument id: its ticker today}``. An id that was merged into
    another finds that one's ticker. An id whose company left is absent."""
    wanted = {i: i for i in ids}
    out: dict[str, str] = {}
    for _ in range(_MAX_HOPS):
        if not wanted:
            break
        now_ids = [list(set(wanted.values()))]
        live = {
            str(i): str(t)
            for i, t in con.execute(
                "SELECT instrument_id, ticker FROM instrument_ids WHERE instrument_id = ANY(?)",
                now_ids,
            ).fetchall()
        }
        merged = {
            str(old): str(new)
            for old, new in con.execute(
                "SELECT old_id, new_id FROM instrument_id_changes"
                " WHERE same_instrument AND old_id = ANY(?) ORDER BY known_at",
                now_ids,
            ).fetchall()
        }
        out.update({asked: live[i] for asked, i in wanted.items() if i in live})
        wanted = {
            asked: merged[i] for asked, i in wanted.items() if asked not in out and i in merged
        }
    return out


def _held(con: duckdb.DuckDBPyConnection, tickers: Iterable[str]) -> dict[str, _Held]:
    """The rows of ``tickers`` by ticker in lower case: a recorded change may
    spell a key in another case."""
    rows = con.execute(
        "SELECT ticker, instrument_id, isin, held_since FROM instrument_ids"
        " WHERE lower(ticker) = ANY(?)",
        [sorted({t.lower() for t in tickers})],
    ).fetchall()
    return {str(t).lower(): _Held(str(t), str(i), isin, since) for t, i, isin, since in rows}


# ---- writes ----------------------------------------------------------------------------


def assign(con: duckdb.DuckDBPyConnection, tickers: Iterable[str]) -> int:
    """Give every one of ``tickers`` without an id a new one, and note the
    ISIN of those that had none. Returns how many ids were given."""
    wanted = list(dict.fromkeys(tickers))
    if not wanted:
        return 0
    known = ids_of(con, wanted)
    fresh = [t for t in wanted if t not in known]
    if fresh:
        frame = pd.DataFrame({"ticker": fresh, "instrument_id": [new_id() for _ in fresh]})
        now = _now()
        with registered(con, "_instrument_ids_in", frame):
            con.execute(
                "INSERT INTO instrument_ids (ticker, instrument_id, isin, held_since, assigned_at)"
                " SELECT n.ticker, n.instrument_id, i.isin, ?, ? FROM _instrument_ids_in n"
                " LEFT JOIN instruments i ON i.id = n.ticker ON CONFLICT (ticker) DO NOTHING",
                [now.date(), now],
            )
    if known:
        con.execute(
            "UPDATE instrument_ids SET isin = i.isin FROM instruments i"
            " WHERE i.id = instrument_ids.ticker AND instrument_ids.ticker = ANY(?)"
            " AND instrument_ids.isin IS NULL AND i.isin IS NOT NULL",
            [list(known)],
        )
    return len(fresh)


def _take(
    con: duckdb.DuckDBPyConnection,
    ticker: str,
    instrument_id: str,
    *,
    before: _Held | None,
    isin: str | None,
    effective: date,
    reason: str,
    same: bool,
) -> None:
    """Key ``ticker`` names ``instrument_id`` from ``effective`` on."""
    now = _now()
    if before is None:
        con.execute(
            "INSERT INTO instrument_ids (ticker, instrument_id, isin, held_since, assigned_at)"
            " VALUES (?, ?, ?, ?, ?)",
            [ticker, instrument_id, isin, effective, now],
        )
    else:
        con.execute(
            "UPDATE instrument_ids SET instrument_id = ?, isin = ?, held_since = ?, assigned_at = ?"
            " WHERE ticker = ?",
            [instrument_id, isin, effective, now, ticker],
        )
    con.execute(
        "INSERT INTO instrument_id_changes"
        " (ticker, old_id, new_id, reason, effective, same_instrument, known_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            ticker,
            None if before is None else before.instrument_id,
            instrument_id,
            reason,
            effective,
            same,
            now,
        ],
    )


def _free(con: duckdb.DuckDBPyConnection, held: _Held, effective: date, reason: str) -> None:
    """Give a freed key a new id, for the instrument that uses it next."""
    row = con.execute("SELECT isin FROM instruments WHERE id = ?", [held.ticker]).fetchone()
    isin = row[0] if row else None
    _take(
        con,
        held.ticker,
        new_id(),
        before=held,
        isin=None if isin == held.isin else isin,
        effective=effective,
        reason=reason,
        same=False,
    )


def apply_changes(
    con: duckdb.DuckDBPyConnection, changes: Iterable[KeyChange], *, today: date
) -> list[KeyChange]:
    """Move the id of each changed ticker to its new key. Changes of one day
    are read together, so two companies can swap keys. A change already
    applied, one still to come, and one from before the lake knew the key
    move nothing. Returns the changes that moved an id. The caller owns the
    transaction."""
    due: dict[date, list[KeyChange]] = {}
    for change in changes:
        if change.effective <= today and change.old.lower() != change.new.lower():
            due.setdefault(change.effective, []).append(change)
    if not due:
        return []
    keys = [k for group in due.values() for c in group for k in (c.old, c.new)]
    before = _held(con, keys)
    applied: list[KeyChange] = []
    for effective in sorted(due):
        moves: dict[str, KeyChange] = {}
        for change in due[effective]:
            holder = before.get(change.old.lower())
            if holder is None or holder.held_since >= effective:
                continue
            if change.valid_from is not None and holder.held_since < change.valid_from:
                continue  # the key named someone else when the id was given
            clash = moves.setdefault(change.new.lower(), change)
            if clash.old.lower() != change.old.lower():
                _log.warning(
                    "instrument_ids.change_clash", new=change.new, old=[clash.old, change.old]
                )
        if not moves:
            continue
        for new_key, change in moves.items():
            company = before[change.old.lower()]
            target = before.get(new_key)
            _take(
                con,
                target.ticker if target else change.new,
                company.instrument_id,
                before=target,
                isin=company.isin,
                effective=effective,
                reason=f"ticker change from {change.old}",
                # an id given on or after the change is a second id of this company
                same=target is not None and target.held_since >= effective,
            )
        for old_key, new in {c.old.lower(): c.new for c in moves.values()}.items():
            if old_key not in moves:
                _free(con, before[old_key], effective, f"ticker moved to {new}")
        applied += moves.values()
        before = _held(con, keys)
    if applied:
        _log.info("instrument_ids.moved", changes=[f"{c.old}>{c.new}" for c in applied])
    return applied


def split_reused(con: duckdb.DuckDBPyConnection, tickers: Iterable[str], *, today: date) -> int:
    """Move the id of a company the vendor moved to an ``_old`` key, when
    the ISINs prove it: the ``_old`` key carries the ISIN the plain key's id
    was given with, and the plain key now carries another. Returns how many
    moved. The caller owns the transaction."""
    families: dict[str, list[str]] = {}
    for ticker in tickers:
        symbol, dot, exchange = ticker.rpartition(".")
        if not dot:
            symbol, exchange = ticker, ""
        match = _OLD.match(symbol)
        plain = match["symbol"] if match else symbol
        olds = families.setdefault(
            f"{plain}{dot}{exchange}", [f"{plain}{s}{dot}{exchange}" for s in _OLD_SUFFIXES]
        )
        if match and ticker not in olds:
            olds.append(ticker)
    old_keys = _with_current_isin(con, [k for olds in families.values() for k in olds])
    if not old_keys:
        return 0
    plains = _with_current_isin(con, list(families))
    moved = 0
    for plain, olds in families.items():
        if plain not in plains:
            continue
        held, isin_now = plains[plain]
        if held.isin is None or isin_now is None or isin_now == held.isin:
            continue
        key = next((k for k in olds if k in old_keys and old_keys[k][1] == held.isin), None)
        if key is None:
            continue
        _take(
            con,
            key,
            held.instrument_id,
            before=old_keys[key][0],
            isin=held.isin,
            effective=today,
            reason=f"ticker {plain} reused",
            same=True,
        )
        _free(con, held, today, f"ticker reused, the old company is {key}")
        moved += 1
    return moved


def _with_current_isin(
    con: duckdb.DuckDBPyConnection, tickers: list[str]
) -> dict[str, tuple[_Held, str | None]]:
    """Each stored key's id row and the ISIN its profile carries now."""
    rows = con.execute(
        "SELECT n.ticker, n.instrument_id, n.isin, n.held_since, i.isin FROM instrument_ids n"
        " JOIN instruments i ON i.id = n.ticker WHERE n.ticker = ANY(?)",
        [tickers],
    ).fetchall()
    return {str(t): (_Held(str(t), str(i), isin, since), now) for t, i, isin, since, now in rows}
