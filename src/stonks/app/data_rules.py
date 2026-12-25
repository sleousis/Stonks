"""Retention runs and quarantined bars for admins (REQ-QUAL-PRIV-2,
REQ-DATA-QUAL-12, REQ-DATA-QUAL-16).

- :class:`RetentionService` runs the retention rules on the server's own
  stores (the scheduler's ``retention`` job reaches it through
  ``POST /api/ops/retention``) and lists the retention table.
- :class:`QuarantineService` lists quarantined bars and releases one into
  the bar store. Only an admin may release, with a reason, and the release
  is written to the audit log (Owner DATA3).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, Field

from stonks.accounts import AuditLog
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.pagination import Page
from stonks.app.price_currency import Priced, quoted_currencies
from stonks.app.reasons import PersonReason, person_reason
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK, today
from stonks.ingest.quality_config import QuarantineReason
from stonks.retention import retention_rules

#: Who to ask when a lab run is blocked by quarantined bars.
RELEASE_HINT = (
    "an admin can release a quarantined bar after checking it"
    " (Data quality, or `stonks data quarantine release`)"
)

RETENTION_ACTION = "data.retention_run"


# ---- retention --------------------------------------------------------------------


class RetentionRequest(BaseModel):
    #: Count what would go and change nothing.
    dry_run: bool = False
    reason: PersonReason = None


class RetentionRuleView(BaseModel):
    rule: str
    store: Literal["state", "lake", "files"]
    status: Literal["done", "skipped", "failed"]
    counts: dict[str, int] = Field(default_factory=dict)
    error: str | None = None


class RetentionRunView(BaseModel):
    dry_run: bool
    enabled: bool
    rules: list[RetentionRuleView]


class RetentionTableRow(BaseModel):
    rule: str
    store: Literal["state", "lake", "files"]
    tables: list[str]
    personal: bool
    keep: str
    removed_by: str


class RetentionService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def table(self, principal: Principal) -> list[RetentionTableRow]:
        """The retention table with the current settings (docs/retention.md)."""
        require(principal, Permission.SETTINGS_READ)
        return retention_table(self._ctx.settings)

    def run(self, principal: Principal | None, request: RetentionRequest) -> RetentionRunView:
        """Apply every rule now (admins; the scheduler passes ``None``
        through the admin-only route)."""
        from stonks.retention.job import run_retention_job

        if principal is not None:
            require(principal, Permission.OPERATIONS_RUN)
        settings = self._ctx.settings
        if not settings.retention.enabled and not request.dry_run:
            return RetentionRunView(dry_run=False, enabled=False, rules=[])
        reason = None
        if principal is not None and not request.dry_run:
            reason = person_reason(principal, request.reason)
        with self._ctx.lake() as lake:
            report = run_retention_job(settings, lake=lake, dry_run=request.dry_run)
        if principal is not None and not report.dry_run:
            # Rows went away: who asked and why (REQ-QUAL-LIFT-2).
            details = retention_details(report)
            with self._ctx.state() as state:
                AuditLog(state).record(
                    principal.actor,
                    RETENTION_ACTION,
                    "retention",
                    details={**details, **({"reason": reason} if reason else {})},
                )
        return RetentionRunView(
            dry_run=report.dry_run,
            enabled=settings.retention.enabled,
            rules=[RetentionRuleView(**o.as_dict()) for o in report.outcomes],
        )


def retention_details(report: Any) -> dict[str, Any]:
    """What a run removed, for its audit row: the counts per rule."""
    return {"rules": {o.rule: dict(o.counts) for o in report.outcomes if o.status == "done"}}


def retention_table(settings: Any) -> list[RetentionTableRow]:
    return [
        RetentionTableRow(
            rule=r.id,
            store=r.store,
            tables=list(r.tables),
            personal=r.personal,
            keep=r.keep_in(settings),
            removed_by=r.removed_by,
        )
        for r in retention_rules()
    ]


# ---- quarantine ---------------------------------------------------------------------


class QuarantinedBarView(Priced):
    id: int
    run_id: int | None
    ticker: str
    timestamp: UtcDatetime
    interval: str
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    adj_close: float | None
    volume: int | None
    reasons: list[str]
    source: str | None
    quarantined_at: UtcDatetime
    released_at: UtcDatetime | None = None
    released_by: str | None = None
    release_reason: str | None = None


class QuarantineReleaseRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


def _none(value: Any) -> Any:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        return value
    return value


def _datetime(value: Any) -> datetime:
    """A stored timestamp as a ``datetime`` (never ``NaT``)."""
    out = pd.Timestamp(value).to_pydatetime()
    if not isinstance(out, datetime):
        raise ValueError(f"not a timestamp: {value!r}")
    return out


def _view(row: dict[str, Any]) -> QuarantinedBarView:
    clean = {k: _none(v) for k, v in row.items()}
    run_id, volume = clean.get("run_id"), clean.get("volume")
    return QuarantinedBarView(
        id=int(clean["id"]),
        run_id=None if run_id is None else int(run_id),
        ticker=str(clean["ticker"]),
        timestamp=_datetime(clean["timestamp"]),
        interval=str(clean["interval"]),
        open=clean.get("open"),
        high=clean.get("high"),
        low=clean.get("low"),
        close=clean.get("close"),
        adj_close=clean.get("adj_close"),
        volume=None if volume is None else int(volume),
        reasons=[r for r in str(clean.get("reasons") or "").split(",") if r],
        source=clean.get("source"),
        quarantined_at=_datetime(clean["quarantined_at"]),
        released_at=(None if clean.get("released_at") is None else _datetime(clean["released_at"])),
        released_by=clean.get("released_by"),
        release_reason=clean.get("release_reason"),
    )


class QualityDayView(BaseModel):
    """What the price checks found on one day (UTC)."""

    day: date
    #: Prices kept out of the store that day.
    set_aside: int = 0
    #: The same by reason. One price can have several.
    reasons: dict[str, int] = Field(default_factory=dict)
    #: Warnings about a whole series that day: the prices were kept.
    warnings: int = 0
    warning_codes: dict[str, int] = Field(default_factory=dict)


class QuarantineService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def list(
        self,
        principal: Principal,
        *,
        ticker: str | None = None,
        include_released: bool = False,
        start: date | None = None,
        end: date | None = None,
        reason: QuarantineReason | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Page[QuarantinedBarView]:
        """One page, newest first. ``start`` and ``end`` are days of the bar
        itself, both included (REQ-DATA-QUAL-11)."""
        require(principal, Permission.READ)
        if start is not None and end is not None and start > end:
            raise ValidationError("the first day must not be after the last day")
        wanted: dict[str, Any] = {
            "ticker": ticker,
            "include_released": include_released,
            "start": start,
            "end": end,
            "reason": reason,
        }
        with self._ctx.lake() as lake:
            frame = lake.quarantined_bars(**wanted, limit=limit, offset=offset)
            total = lake.count_quarantined_bars(**wanted)
        return Page[QuarantinedBarView](
            items=_quoted(self._ctx, [_view(r) for r in frame.to_dict("records")]),
            total=total,
            limit=limit,
            offset=offset,
        )

    def days(self, principal: Principal, *, days: int = 30) -> list[QualityDayView]:
        """Prices set aside and series warnings per day over the last
        ``days`` days, newest first, days with neither left out
        (REQ-DATA-QUAL-15)."""
        require(principal, Permission.READ)
        since = today(SYSTEM_CLOCK) - timedelta(days=days - 1)
        with self._ctx.lake() as lake:
            frame = lake.quality_days(since)
        out: dict[date, QualityDayView] = {}
        for row in frame.to_dict("records"):
            view = out.setdefault(row["day"], QualityDayView(day=row["day"]))
            code, n = _none(row["code"]), int(row["n"])
            if row["kind"] == "warning":
                view.warnings += n
                view.warning_codes[str(code)] = n
            elif code is None:
                view.set_aside = n
            else:
                view.reasons[str(code)] = n
        return [v for v in out.values() if v.set_aside or v.warnings]

    def release(
        self,
        principal: Principal,
        bar_id: int,
        request: QuarantineReleaseRequest,
        *,
        ip: str | None = None,
    ) -> QuarantinedBarView:
        """Release one quarantined bar into the bar store (admins only,
        Owner DATA3), audited as ``quarantine.released``."""
        require(principal, Permission.OPERATIONS_RUN)
        return release_quarantined(
            self._ctx, principal.actor, bar_id, request.reason.strip(), ip=ip
        )


def release_quarantined(
    ctx: AppContext, actor: str, bar_id: int, reason: str, *, ip: str | None = None
) -> QuarantinedBarView:
    """Release and audit (shared by the API and the admin shell)."""
    with ctx.lake() as lake:
        try:
            row = lake.release_quarantined_bar(bar_id, by=actor, reason=reason)
        except KeyError:
            raise NotFoundError(f"no quarantined bar {bar_id}") from None
        except ValueError as exc:
            raise ConflictError(str(exc)) from None
    with ctx.state() as state:
        AuditLog(state).record(
            actor,
            "quarantine.released",
            "quarantined_bar",
            str(bar_id),
            details={
                "ticker": row["ticker"],
                "timestamp": str(row["timestamp"]),
                "interval": row["interval"],
                "reasons": row["reasons"],
                "reason": reason,
            },
            ip=ip,
        )
    return _quoted(ctx, [_view(row)])[0]


def _quoted(ctx: AppContext, views: list[QuarantinedBarView]) -> list[QuarantinedBarView]:
    """Name what the bars are priced in: the lake's own quote unit."""
    units = quoted_currencies(ctx, (v.ticker for v in views))
    for view in views:
        view.currency = units.get(view.ticker)
    return views
