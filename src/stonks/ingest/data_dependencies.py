"""When index membership, fundamentals and calendars last updated, and what
reads them (REQ-DATA-LOSS-7).

Bars show their age on every chart. Index membership, company figures and
calendars go stale in silence: a vendor plan ends, a job stops, and a
strategy keeps trading on last quarter's figures. This module answers three
questions:

- :func:`last_updates`: when each kind of data last arrived, from the
  ``ingest_runs`` ledger (a run that ended ``ok`` or ``partial``) and, for
  index membership, the newest imported index list.
- :func:`kinds_for_strategy`, :func:`kinds_for_metrics`,
  :func:`kinds_for_tables`: which kinds a strategy, a screen or a universe
  reads.
- :func:`stale_kinds` and :func:`updates_for`: which kinds are past the age
  set in ``[production.data_age]``. The tick opens nothing new for a
  strategy that reads a stale kind (its exits go on).

A kind with no recorded update (data loaded by hand, a fresh install) has
no date and is never stale: there is nothing to measure. A lake that cannot
answer gives no dates and never stops a tick.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.app.serialize import UtcDatetime
from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger

_log = get_logger("stonks.ingest.data_dependencies")

DataKind = Literal["index_membership", "fundamentals", "calendars"]
#: Every kind, in the order pages show them.
KINDS: tuple[DataKind, ...] = ("index_membership", "fundamentals", "calendars")

#: The lake tables a strategy declares (``data_tables``) and the kind each
#: comes from.
TABLE_KINDS: dict[str, DataKind] = {
    "income_statement": "fundamentals",
    "balance_sheet": "fundamentals",
    "cash_flow_statement": "fundamentals",
    "shares_outstanding": "fundamentals",
    "market_cap_history": "fundamentals",
    "earnings_calendar": "calendars",
    "dividend_calendar": "calendars",
    "economic_events": "calendars",
}


class DataAgeSettings(BaseModel):
    """``[production.data_age]``: the age in days past which a kind of data
    counts as stale and the strategies that read it open nothing new."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    #: Index lists change a few times a quarter.
    index_membership_days: int = Field(default=45, ge=1)
    #: Company figures change each quarter, a report comes up to 90 days
    #: after the quarter ends.
    fundamentals_days: int = Field(default=120, ge=1)
    #: Earnings and dividend dates move week by week.
    calendars_days: int = Field(default=14, ge=1)

    def max_days(self, kind: DataKind) -> int:
        return int(getattr(self, f"{kind}_days"))


class DataUpdate(BaseModel):
    """When one kind of data a strategy, screen or universe reads last
    arrived, and whether it is past its set age."""

    model_config = ConfigDict(frozen=True)

    kind: DataKind
    #: When the data last arrived, aware UTC (``None``: no record here).
    last_update_at: UtcDatetime | None = None
    #: The age in days past which it counts as stale.
    max_age_days: int
    #: Past ``max_age_days`` with the gate switched on.
    stale: bool = False


def _kind_of_run(kind: str) -> DataKind | None:
    if kind in ("fundamentals", "filed_facts"):
        return "fundamentals"
    if kind.startswith("company:") and "statements" in kind.split(":", 1)[1].split(","):
        return "fundamentals"
    if kind == "calendars":
        return "calendars"
    if kind == "index_components":
        return "index_membership"
    return None


def _aware(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        if value != value:  # NaT / NaN
            return None
    except Exception:  # an odd value compares badly: no date
        return None
    if hasattr(value, "to_pydatetime"):
        value = value.to_pydatetime()
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    return None


def last_updates(lake: Any) -> dict[DataKind, datetime | None]:
    """When each kind last arrived (aware UTC), ``None`` when unknown."""
    found: dict[DataKind, datetime | None] = dict.fromkeys(KINDS, None)

    def newer(kind: DataKind, when: datetime | None) -> None:
        current = found[kind]
        if when is not None and (current is None or when > current):
            found[kind] = when

    try:
        runs = lake.sql(
            "SELECT kind, MAX(finished_at) AS newest FROM ingest_runs"
            " WHERE status IN ('ok', 'partial') AND finished_at IS NOT NULL GROUP BY kind"
        )
        for row in runs.itertuples(index=False):
            kind = _kind_of_run(str(row.kind))
            if kind is not None:
                newer(kind, _aware(row.newest))
        lists = lake.sql("SELECT MAX(as_of) AS newest FROM index_constituent_snapshots")
        if len(lists):
            newer("index_membership", _aware(lists["newest"].iloc[0]))
    except Exception as exc:  # a busy or older lake: no dates, never a stop
        _log.warning("data_dependencies.unreadable", error=str(exc))
        return dict.fromkeys(KINDS, None)
    return found


def stale_kinds(
    updates: Mapping[DataKind, datetime | None], now: datetime, settings: DataAgeSettings
) -> set[DataKind]:
    """The kinds older than their set age. Unknown dates are never stale."""
    if not settings.enabled:
        return set()
    return {
        kind
        for kind, when in updates.items()
        if when is not None and now - when > timedelta(days=settings.max_days(kind))
    }


def updates_for(
    kinds: Iterable[DataKind],
    updates: Mapping[DataKind, datetime | None],
    now: datetime,
    settings: DataAgeSettings,
) -> list[DataUpdate]:
    """One :class:`DataUpdate` per kind, in the order given."""
    stale = stale_kinds(updates, now, settings)
    return [
        DataUpdate(
            kind=kind,
            last_update_at=updates.get(kind),
            max_age_days=settings.max_days(kind),
            stale=kind in stale,
        )
        for kind in kinds
    ]


def describe(
    lake: Any, kinds: Iterable[DataKind], settings: DataAgeSettings, now: datetime | None = None
) -> list[DataUpdate]:
    """:func:`updates_for` read from ``lake`` now. No kinds: no lake read."""
    wanted = tuple(kinds)
    if not wanted:
        return []
    return updates_for(wanted, last_updates(lake), now or SYSTEM_CLOCK.now(), settings)


def kinds_for_tables(tables: Iterable[str]) -> tuple[DataKind, ...]:
    """The kinds these lake tables come from, in :data:`KINDS` order."""
    wanted = {TABLE_KINDS[t] for t in tables if t in TABLE_KINDS}
    return tuple(k for k in KINDS if k in wanted)


def kinds_for_strategy(
    class_path: str, params: Mapping[str, Any], *, index_universe: bool = False
) -> tuple[DataKind, ...]:
    """The kinds a registered strategy reads: those of its declared tables
    (wrappers included), plus index membership when it trades an index
    universe. A user strategy is never imported here (it runs in the
    sandbox), so it reads nothing known."""
    from stonks.lab.manifest import strategy_data_tables
    from stonks.strategies._wrapping import resolve_inner_strategy_class

    tables: tuple[str, ...] = ()
    if not class_path.startswith("stonks_user_strategies."):
        try:
            cls = resolve_inner_strategy_class(class_path)
            tables = strategy_data_tables(cls, params)
        except Exception as exc:  # an unknown class reads nothing known
            _log.info("data_dependencies.strategy_unknown", class_path=class_path, error=str(exc))
    kinds = set(kinds_for_tables(tables))
    if index_universe:
        kinds.add("index_membership")
    return tuple(k for k in KINDS if k in kinds)


def kinds_for_metrics(metric_ids: Iterable[str]) -> tuple[DataKind, ...]:
    """``fundamentals`` when any screen metric is of the fundamental group,
    ``calendars`` when one is of the calendar group."""
    from stonks.screener.registry import metric_for

    groups = set()
    for metric_id in metric_ids:
        try:
            groups.add(metric_for(metric_id).group)
        except KeyError:
            continue
    found: list[DataKind] = []
    if "fundamental" in groups:
        found.append("fundamentals")
    if "calendar" in groups:
        found.append("calendars")
    return tuple(found)


def index_universe_ids(lake: Any) -> set[str]:
    """The stored universes built from an index list."""
    try:
        rows = lake.sql("SELECT id FROM universe_definitions WHERE kind = 'index'")
    except Exception as exc:
        _log.warning("data_dependencies.universes_unreadable", error=str(exc))
        return set()
    return {str(i) for i in rows.id}
