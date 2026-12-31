"""The retention rule seam and runner (see the package doc)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from stonks.core.discovery import import_once
from stonks.logging import get_logger
from stonks.retention.settings import RetentionSettings

if TYPE_CHECKING:
    from stonks.notify.events import Event
    from stonks.signup.mailer import TransactionalMailer
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

_log = get_logger("stonks.retention")

#: Where a rule's records live: the state file, the lake or files on disk.
Store = Literal["state", "lake", "files"]
STORES: tuple[Store, ...] = ("state", "lake", "files")

#: The actor on every audit row the job writes.
RETENTION_ACTOR = "service:retention"

#: Tables no rule may ever prune: the owner's bars (lake) and their views.
PROTECTED_TABLES = frozenset({"bars", "prices"})


@dataclass
class RetentionContext:
    """What one run of the job works with. A store that is ``None`` is
    skipped (the scheduler's API backend runs the lake rules on the
    server)."""

    settings: RetentionSettings
    now: datetime
    state: SqliteState | None = None
    lake: DuckDBLake | None = None
    #: The folder of the state file: exports and the default ``logs``.
    data_dir: Path | None = None
    #: Count what would go and change nothing.
    dry_run: bool = False
    #: Sends a notification (the router in production).
    publish: Callable[[Event], None] | None = None
    #: Sends account emails, which go out whatever the alert settings say.
    mailer: TransactionalMailer | None = None
    #: The ``[assistant]`` settings, which say how long chats are kept.
    assistant: Any = None

    def naive_now(self) -> datetime:
        """``now`` as naive UTC, how the lake stores timestamps."""
        return self.now.astimezone(UTC).replace(tzinfo=None)

    def iso_now(self) -> str:
        """``now`` as the ISO-8601 UTC text the state file stores."""
        return self.now.astimezone(UTC).isoformat(timespec="seconds")

    def iso_before(self, age: timedelta) -> str:
        """The moment ``age`` ago, in the same form as :meth:`iso_now`."""
        return (self.now - age).astimezone(UTC).isoformat(timespec="seconds")


class RetentionRule(ABC):
    """One kind of record: where it lives, how long it is kept, what
    removes it. ``apply`` returns counts (``pruned``, ``kept``, ...)."""

    id: ClassVar[str]
    store: ClassVar[Store]
    #: The tables (or file patterns) the rule covers.
    tables: ClassVar[tuple[str, ...]]
    #: True when the records are personal data (GDPR Art. 5(1)(e)).
    personal: ClassVar[bool] = False
    #: What removes the records, in words, for the retention table.
    removed_by: ClassVar[str]
    #: Order in the run and the table (lower first).
    order: ClassVar[int] = 50

    @abstractmethod
    def keep(self, settings: RetentionSettings) -> str:
        """How long the records are kept, in words ("10 years")."""

    def keep_in(self, settings: Any) -> str:
        """:meth:`keep` from the full ``Settings``, for a rule whose days are
        set outside ``[retention]``."""
        return self.keep(settings.retention)

    @abstractmethod
    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        """Apply the rule. Only called when the rule's store is open."""


_RULES: dict[str, type[RetentionRule]] = {}


def register_rule[R: type[RetentionRule]](cls: R) -> R:
    if set(cls.tables) & PROTECTED_TABLES:
        raise ValueError(f"retention rule {cls.id!r} may not touch {sorted(PROTECTED_TABLES)}")
    _RULES[cls.id] = cls
    return cls


def _discover() -> None:
    import_once("stonks.retention.rules", skip=())


def retention_rules() -> list[RetentionRule]:
    """Every registered rule, in ``order``."""
    _discover()
    return [cls() for cls in sorted(_RULES.values(), key=lambda c: (c.order, c.id))]


@dataclass(frozen=True)
class RuleOutcome:
    rule: str
    store: Store
    status: Literal["done", "skipped", "failed"]
    counts: dict[str, int] = field(default_factory=dict)
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "store": self.store,
            "status": self.status,
            "counts": dict(self.counts),
            "error": self.error,
        }


@dataclass(frozen=True)
class RetentionReport:
    outcomes: tuple[RuleOutcome, ...]
    dry_run: bool = False

    @property
    def failed(self) -> list[str]:
        return [o.rule for o in self.outcomes if o.status == "failed"]

    def as_dict(self) -> dict[str, Any]:
        return {"dry_run": self.dry_run, "rules": [o.as_dict() for o in self.outcomes]}


def _store_open(ctx: RetentionContext, store: Store) -> bool:
    if store == "state":
        return ctx.state is not None
    if store == "lake":
        return ctx.lake is not None
    return True


def run_retention(ctx: RetentionContext, *, stores: Iterable[Store] = STORES) -> RetentionReport:
    """Run every rule whose store is in ``stores`` and open. A rule that
    raises is reported ``failed`` and the run goes on."""
    wanted = set(stores)
    outcomes: list[RuleOutcome] = []
    for rule in retention_rules():
        if rule.store not in wanted or not _store_open(ctx, rule.store):
            outcomes.append(RuleOutcome(rule.id, rule.store, "skipped"))
            continue
        try:
            counts = rule.apply(ctx)
        except Exception as exc:  # one rule never stops the others
            _log.error("retention.rule_failed", rule=rule.id, error_type=type(exc).__name__)
            outcomes.append(
                RuleOutcome(rule.id, rule.store, "failed", error=f"{type(exc).__name__}: {exc}")
            )
            continue
        _log.info("retention.rule_done", rule=rule.id, dry_run=ctx.dry_run, **counts)
        outcomes.append(RuleOutcome(rule.id, rule.store, "done", counts))
    return RetentionReport(tuple(outcomes), dry_run=ctx.dry_run)


def months_before(moment: datetime, months: int) -> datetime:
    """``moment`` moved back ``months`` calendar months (the day clamped to
    the target month's length)."""
    import calendar

    total = moment.year * 12 + (moment.month - 1) - months
    year, month = divmod(total, 12)
    month += 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)
