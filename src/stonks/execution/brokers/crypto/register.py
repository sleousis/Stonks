"""The EU register of crypto firms, and what it means for new buys
(REQ-LEAD-COIN-7).

ESMA publishes the firms licensed under MiCA as one file. Each exchange
profile names its row by the legal entity identifier. When the entity is no
longer there, or its row has an end date, new buys at that exchange stop
and sells stay open.

An exchange must stop taking buys within a day of leaving, so a buy needs a
reading of the register that is at most a day old. When the register cannot
be read for longer, buys wait and sells go out.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, Literal, cast

import requests

from stonks.execution.brokers.crypto.profiles.base import ExchangeProfile
from stonks.execution.brokers.crypto.settings import CryptoConfig
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.execution.brokers.crypto.register")

RegisterOutcome = Literal["listed", "left", "unread"]
#: The register is about 200 KB. A larger answer is not the register.
_MAX_BYTES = 20_000_000
#: Fewer firms than this is a broken or cut file, never a mass exit.
_MIN_FIRMS = 50
_LEI, _END = "ae_lei", "ac_authorisationEndDate"


class RegisterUnread(RuntimeError):
    """The register could not be read, or is not the file we know."""


@dataclass(frozen=True)
class Register:
    #: Legal entity identifier -> the day its licence ends, if any is set
    #: on every row it has.
    ends: dict[str, date | None]
    updated: date | None = None

    def lists(self, lei: str, on: date) -> bool:
        if lei not in self.ends:
            return False
        end = self.ends[lei]
        return end is None or end > on


@dataclass(frozen=True)
class RegisterCheck:
    outcome: RegisterOutcome
    checked_at: datetime
    register_date: date | None = None


def parse_register(raw: bytes, *, updated: date | None = None) -> Register:
    """The register from its CSV. Refused when the columns or the number of
    firms do not look like the register."""
    text = raw.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    if not {_LEI, _END} <= set(reader.fieldnames or ()):
        raise RegisterUnread("the file has no legal entity or end date column")
    ends: dict[str, date | None] = {}
    for row in reader:
        lei = (row.get(_LEI) or "").strip().upper()
        if not lei:
            continue
        end = _day(row.get(_END))
        known = ends.get(lei, date.min)
        # a firm with several rows is licensed while one of them is open
        ends[lei] = None if end is None or known is None else max(end, known)
    if len(ends) < _MIN_FIRMS:
        raise RegisterUnread(f"the file lists only {len(ends)} firms")
    return Register(ends, updated)


def fetch_register(config: CryptoConfig, transport: Any = None) -> Register:
    """Read the register from ESMA. ``transport`` is a ``requests`` adapter
    that answers in place of the network (tests)."""
    with requests.Session() as session:
        if transport is not None:
            session.mount("https://", transport)
        try:
            answer = session.get(
                config.register_url,
                timeout=config.register_timeout_seconds,
                headers={"User-Agent": "Mozilla/5.0 (register reader)", "Accept": "text/csv"},
            )
        except requests.RequestException as exc:
            raise RegisterUnread(f"no answer ({type(exc).__name__})") from None
        if answer.status_code != 200:
            raise RegisterUnread(f"HTTP {answer.status_code}")
        if len(answer.content) > _MAX_BYTES:
            raise RegisterUnread("the file is far larger than the register")
        return parse_register(
            answer.content, updated=_http_day(answer.headers.get("Last-Modified"))
        )


def check_register(
    state: SqliteState,
    profiles: Sequence[ExchangeProfile],
    config: CryptoConfig,
    now: datetime,
    *,
    transport: Any = None,
) -> dict[str, RegisterOutcome]:
    """Read the register once and keep one row per exchange."""
    register: Register | None = None
    problem: str | None = None
    try:
        register = fetch_register(config, transport)
    except RegisterUnread as exc:
        problem = str(exc)
        _log.warning("crypto.register_unread", error=problem)
    out: dict[str, RegisterOutcome] = {}
    for profile in profiles:
        outcome: RegisterOutcome = "unread"
        if register is not None:
            outcome = "listed" if register.lists(profile.entity.lei, now.date()) else "left"
        out[profile.name] = outcome
        state.execute(
            "INSERT INTO exchange_register_checks (exchange, lei, checked_at, outcome,"
            " register_date, detail) VALUES (?, ?, ?, ?, ?, ?)",
            [
                profile.name,
                profile.entity.lei,
                now.astimezone(UTC).isoformat(timespec="seconds"),
                outcome,
                register.updated.isoformat() if register and register.updated else None,
                problem,
            ],
        )
    return out


def last_reading(
    state: SqliteState, exchange: str, *, outcomes: Iterable[RegisterOutcome] = ("listed", "left")
) -> RegisterCheck | None:
    """The newest reading that says whether ``exchange`` is listed."""
    wanted = list(outcomes)
    marks = ", ".join("?" for _ in wanted)
    rows = state.sql(
        "SELECT outcome, checked_at, register_date FROM exchange_register_checks"
        f" WHERE exchange = ? AND outcome IN ({marks}) ORDER BY id DESC LIMIT 1",
        [exchange, *wanted],
    )
    if not rows:
        return None
    row = rows[0]
    day = row["register_date"]
    return RegisterCheck(
        outcome=cast("RegisterOutcome", row["outcome"]),
        checked_at=datetime.fromisoformat(row["checked_at"]),
        register_date=date.fromisoformat(day) if day else None,
    )


def is_fresh(check: RegisterCheck | None, now: datetime, config: CryptoConfig) -> bool:
    return check is not None and now - check.checked_at <= timedelta(
        hours=config.register_max_age_hours
    )


def buy_stop(
    state: SqliteState, profile: ExchangeProfile, config: CryptoConfig, now: datetime
) -> str | None:
    """Why new buys at the exchange are stopped, or ``None``."""
    check = last_reading(state, profile.name)
    name, legal = profile.display_name, profile.entity.legal_name
    if check is not None and check.outcome == "left":
        return (
            f"{legal}, the company behind {name}, is no longer in the EU register of crypto"
            " firms, so Stonks sends no new buys there. Sells still go out"
        )
    if not is_fresh(check, now, config):
        return (
            f"the EU register of crypto firms could not be read for a day, so Stonks cannot"
            f" tell whether {name} is still licensed and sends no new buys there. Sells still"
            " go out"
        )
    return None


def _day(value: str | None) -> date | None:
    """``dd/mm/yyyy``. An end date nobody can read counts as passed."""
    text = (value or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%d/%m/%Y").date()
    except ValueError:
        return date.min


def _http_day(value: str | None) -> date | None:
    try:
        return parsedate_to_datetime(value).date() if value else None
    except (TypeError, ValueError):
        return None
