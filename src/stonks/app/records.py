"""The sealed records of a person's portfolios, and publishing one
(docs/requirements/lead.md, Gap 1).

- **Reading** (``data.read``): a record of your own portfolio with its
  progress to a full year, its reports, its outside timestamps and whether
  it is public. Another person's portfolio reads as missing, for an admin
  too.
- **Outside timestamps** (``portfolio.trade``): the owner's own switch.
- **Publishing** (``records.publish``): the portfolio's own owner, signed in
  with a browser and a fresh second factor, after seeing the exact files
  (REQ-LEAD-PUB-1). There is no other way in: no API token, no shell
  command and no admin.
- **Withdrawing** (``portfolio.trade``): the owner, at any time, also while
  publishing is off.
- **Updating** (``operations.run``, the daily ``record_updates`` job): each
  public record is written again once after each month end, whatever its
  result (REQ-LEAD-PUB-7). It makes no record public.
- **Months against the broker** (``portfolio.trade`` to answer): each
  ended month says whether it matches the broker's statement, and the owner
  can say that a deposit there is not this portfolio's money
  (REQ-LEAD-SEAL-7).
- **The install's gate** (``settings.manage``): an admin records the legal
  check and the data vendor's agreement and turns the publish switch
  (REQ-LEAD-PUB-10). It publishes nothing by itself.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts import Role, owned_portfolio
from stonks.accounts.audit import AuditLog
from stonks.accounts.models import NotFound
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.insights import benchmark_closes
from stonks.app.serialize import UtcText
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.insights.benchmark import Closes, benchmark_return
from stonks.logging import get_logger
from stonks.production.live.broker_month import (
    MonthCheck,
    answer_flow,
    can_answer,
    month_marks,
)
from stonks.records import Record, RecordError, get_record, list_entries, list_records
from stonks.records.progress import RecordProgress, market_days, record_progress
from stonks.records.publish import (
    IndexLine,
    index_line_allowed,
    latest_check,
    preview_files,
    publication,
    publish_record,
    publishing_open,
    record_check,
    set_publish_switch,
    switch_blockers,
    switch_on,
    update_published,
    withdraw_record,
)
from stonks.records.publish.publishing import public_address
from stonks.records.reports import record_reports
from stonks.records.settings import RecordsSettings
from stonks.records.timestamps import set_outside_timestamps, timestamp_status
from stonks.store.state import SqliteState

_log = get_logger("stonks.app.records")


class RecordReportView(BaseModel):
    after_sessions: int
    session: date
    decision: Literal["keep", "watch", "stop"]
    #: Why, in one or two sentences.
    reason: str
    result: float | None
    worst_drop: float | None
    expected_low: float | None
    expected_high: float | None
    expected_worst_drop: float | None
    stop_at_drop: float | None
    missing: int
    proof_sessions: int
    proof_needed: int | None
    created_at: UtcText


class RebuiltSessionView(BaseModel):
    session: date
    #: The day it was sealed again after a restore lost it.
    rebuilt_on: date


class RecordProgressView(BaseModel):
    """How far the record is from a full year (REQ-LEAD-PROOF-1)."""

    sessions: int
    sessions_needed: int
    gaps: list[str]
    #: Sessions a restore from a backup lost and that were sealed again.
    rebuilt: list[RebuiltSessionView]
    reconciled: int
    reconciled_pct: float | None
    reconciled_needed_pct: float
    months: int
    months_checked: int
    full: bool


class BrokerItemView(BaseModel):
    """One item of a month that does not match the broker's statement."""

    kind: Literal["fill", "fee", "dividend", "cash_flow"]
    key: str
    ours: float | None
    broker: float | None
    detail: str
    #: A deposit or withdrawal the owner may say is not this portfolio's.
    can_answer: bool


class BrokerMonthView(BaseModel):
    """An ended month of a record against the broker's own statement."""

    #: ``2027-03``.
    month: str
    status: Literal["checked", "differs", "waiting", "no_statement"]
    differences: list[BrokerItemView]


class NotMineBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    key: str = Field(min_length=1, max_length=120)


class RecordUpdatesView(BaseModel):
    """One run of the monthly update of public records."""

    updated: int
    failed: int
    #: Records taken down because their owner is leaving Stonks.
    taken_down: int
    #: Public records already written this month.
    waiting: int
    #: Why nothing was updated, when publishing is off.
    reason: str | None


class RecordTimestampsView(BaseModel):
    on: bool
    newest_seq: int | None
    stamped_seq: int | None
    stamped_at: UtcText | None
    #: The newest entry has waited too long for its timestamp.
    overdue: bool
    last_error: str | None


class PublicationView(BaseModel):
    public: bool
    label: str
    address: str
    #: When it was last published or withdrawn.
    changed_at: UtcText
    #: When its public files were last written.
    updated_at: UtcText


class RecordView(BaseModel):
    id: str
    portfolio_id: str
    name: str
    start_date: date
    declared_on: date
    #: Sealed sessions, paper ones included.
    sessions: int
    #: The sessions after which a report is written, fixed at the start.
    reports_after_sessions: list[int]
    #: The drop at which the trader said they would stop, fixed at the start.
    stop_at_drop: float | None
    progress: RecordProgressView
    #: Each ended month against the broker's statement, newest first.
    broker_months: list[BrokerMonthView]
    reports: list[RecordReportView]
    timestamps: RecordTimestampsView
    #: Null: never published.
    publication: PublicationView | None


class RecordTimestampsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    on: bool


class PublicFileView(BaseModel):
    name: str
    size: int
    sha256: str
    content: str


class PublicFilesView(BaseModel):
    """The exact files that would be public. Nothing is public yet."""

    label: str
    #: Send it back to publish exactly these files.
    files_hash: str
    address: str
    files: list[PublicFileView]
    #: False: no index line, the data vendor's agreement is not on record.
    index_shown: bool


class PublishBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=60)
    files_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class PublishBlockerView(BaseModel):
    code: Literal["legal_check", "outside_timestamps", "host", "address"]
    text: str


class PublishCheckView(BaseModel):
    done_on: date
    passed: bool
    #: Admins only: who gave the answer and where it is kept.
    note: str | None
    recorded_at: UtcText


class PublishingView(BaseModel):
    """Whether this install may publish records (REQ-LEAD-PUB-10)."""

    #: On, and everything it waits for still holds.
    open: bool
    switch_on: bool
    blockers: list[PublishBlockerView]
    legal_check: PublishCheckView | None
    data_agreement: PublishCheckView | None
    index_allowed: bool
    base_url: str


class PublishCheckBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["legal_check", "data_agreement"]
    done_on: date
    passed: bool
    note: str = Field(min_length=1, max_length=500)


class PublishSwitchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    on: bool


class RecordService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    @property
    def _settings(self) -> RecordsSettings:
        return self._ctx.settings.records

    # ---- the owner's records -----------------------------------------------------

    def of_portfolio(self, principal: Principal, portfolio_id: str) -> list[RecordView]:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            try:
                portfolio = owned_portfolio(state, principal.scope, portfolio_id)
            except NotFound as exc:
                raise NotFoundError(str(exc)) from exc
            return [self._view(state, r) for r in list_records(state, portfolio.id)]

    def set_timestamps(self, principal: Principal, record_id: str, on: bool) -> RecordView:
        require(principal, Permission.PORTFOLIO_TRADE)
        with self._ctx.state() as state:
            record = self._owned(state, principal, record_id)
            set_outside_timestamps(state, record.id, on=on, actor=principal.actor)
            return self._view(state, record)

    def files(self, principal: Principal, record_id: str, label: str) -> PublicFilesView:
        """The exact files, built now. Nothing leaves this install."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            record = self._owned(state, principal, record_id)
            try:
                found = preview_files(
                    state, record.id, label, self._settings.publish, index=self._index
                )
            except RecordError as exc:
                raise ValidationError(str(exc)) from exc
            return PublicFilesView(
                label=" ".join(label.split()),
                files_hash=found.files_hash,
                address=public_address(self._settings.publish, record.id),
                files=[
                    PublicFileView(
                        name=f.name,
                        size=len(f.content),
                        sha256=f.sha256,
                        content=f.content.decode("utf-8"),
                    )
                    for f in found.files
                ],
                index_shown=index_line_allowed(state),
            )

    def publish(self, principal: Principal, record_id: str, body: PublishBody) -> RecordView:
        require(principal, Permission.RECORD_PUBLISH)
        with self._ctx.state() as state:
            record = self._owned(state, principal, record_id)
            try:
                # the owner's own, never an admin's: _owned refused all others
                done = publish_record(
                    state,
                    record.id,
                    body.label,
                    files_hash=body.files_hash,
                    actor=principal.actor,
                    settings=self._settings.publish,
                    index=self._index,
                )
            except RecordError as exc:
                raise ConflictError(str(exc)) from exc
            self._audit(state, principal, "record.publish", record.id, files=done.files_hash)
            return self._view(state, record)

    def withdraw(self, principal: Principal, record_id: str) -> RecordView:
        require(principal, Permission.PORTFOLIO_TRADE)
        with self._ctx.state() as state:
            record = self._owned(state, principal, record_id)
            try:
                withdraw_record(
                    state, record.id, actor=principal.actor, settings=self._settings.publish
                )
            except RecordError as exc:
                raise ConflictError(str(exc)) from exc
            self._audit(state, principal, "record.withdraw", record.id)
            return self._view(state, record)

    def not_mine(self, principal: Principal, record_id: str, body: NotMineBody) -> RecordView:
        """The owner says a deposit or withdrawal of the statement is not
        this portfolio's money. Kept for good, and the month is marked
        again."""
        require(principal, Permission.PORTFOLIO_TRADE)
        with self._ctx.state() as state:
            record = self._owned(state, principal, record_id)
            try:
                answer_flow(state, record.portfolio_id, body.month, body.key, actor=principal.actor)
            except ValueError as exc:
                raise ConflictError(str(exc)) from exc
            self._audit(
                state, principal, "record.flow_not_mine", record.id, month=body.month, item=body.key
            )
            return self._view(state, record)

    def update_published(self) -> RecordUpdatesView:
        """The daily job: write each public record again after a month end."""
        with self._ctx.state() as state:
            run = update_published(state, self._settings.publish, index=self._index)
        return RecordUpdatesView(**vars(run))

    # ---- the install's gate --------------------------------------------------------

    def publishing(self, principal: Principal) -> PublishingView:
        require(principal, Permission.READ)
        admin = principal.role is Role.ADMIN
        with self._ctx.state() as state:
            return self._publishing_view(state, admin=admin)

    def add_check(self, principal: Principal, body: PublishCheckBody) -> PublishingView:
        require(principal, Permission.SETTINGS_MANAGE)
        with self._ctx.state() as state:
            try:
                record_check(
                    state,
                    body.kind,
                    done_on=body.done_on,
                    passed=body.passed,
                    note=body.note,
                    actor=principal.actor,
                )
            except RecordError as exc:
                raise ValidationError(str(exc)) from exc
            self._audit(
                state,
                principal,
                f"records.{body.kind}",
                "install",
                done_on=body.done_on.isoformat(),
                passed=body.passed,
            )
            return self._publishing_view(state, admin=True)

    def set_switch(self, principal: Principal, on: bool) -> PublishingView:
        require(principal, Permission.SETTINGS_MANAGE)
        with self._ctx.state() as state:
            try:
                set_publish_switch(
                    state, on=on, actor=principal.actor, settings=self._settings.publish
                )
            except RecordError as exc:
                raise ConflictError(str(exc)) from exc
            self._audit(state, principal, "records.publish_switch", "install", on=on)
            return self._publishing_view(state, admin=True)

    # ---- helpers -------------------------------------------------------------------

    def _owned(self, state: SqliteState, principal: Principal, record_id: str) -> Record:
        """The record, when its portfolio is the caller's own. Missing and
        not yours read the same."""
        try:
            record = get_record(state, record_id)
            owned_portfolio(state, principal.scope, record.portfolio_id)
        except (RecordError, NotFound) as exc:
            raise NotFoundError(f"record {record_id!r} not found") from exc
        return record

    def _audit(
        self, state: SqliteState, principal: Principal, action: str, subject: str, **detail: Any
    ) -> None:
        AuditLog(state).record(principal.actor, action, "record", subject, details=detail or None)

    def _publishing_view(self, state: SqliteState, *, admin: bool) -> PublishingView:
        def check(kind: Literal["legal_check", "data_agreement"]) -> PublishCheckView | None:
            found = latest_check(state, kind)
            return found and PublishCheckView(
                done_on=found.done_on,
                passed=found.passed,
                note=found.note if admin else None,
                recorded_at=found.created_at,
            )

        settings = self._settings.publish
        return PublishingView(
            open=publishing_open(state, settings),
            switch_on=switch_on(state),
            blockers=[
                PublishBlockerView(code=b.code, text=b.text)
                for b in switch_blockers(state, settings)
            ],
            legal_check=check("legal_check"),
            data_agreement=check("data_agreement"),
            index_allowed=index_line_allowed(state),
            base_url=settings.base_url,
        )

    def _view(self, state: SqliteState, record: Record) -> RecordView:
        entries = list_entries(state, record.id)
        stamps = timestamp_status(state, record.id, settings=self._settings.timestamps)
        public = publication(state, record.id)
        rules = record.rules
        return RecordView(
            id=record.id,
            portfolio_id=record.portfolio_id,
            name=record.name,
            start_date=record.start_date,
            declared_on=record.declared_on,
            sessions=sum(1 for e in entries if e.kind == "session"),
            reports_after_sessions=list(rules.get("reports_after_sessions") or []),
            stop_at_drop=(rules.get("quit_rule") or {}).get("stop_at_drop"),
            progress=_progress_view(
                record_progress(state, record, session_days=market_days(record.benchmark))
            ),
            broker_months=[
                _month_view(m)
                for m in month_marks(state, record.portfolio_id)
                if m.month >= f"{record.start_date:%Y-%m}"
            ],
            reports=[RecordReportView(**vars(r)) for r in record_reports(state, record.id)],
            timestamps=RecordTimestampsView(
                **{k: stamps[k] for k in RecordTimestampsView.model_fields}
            ),
            publication=public
            and PublicationView(
                public=public.public,
                label=public.label,
                address=public.address,
                changed_at=public.created_at,
                updated_at=public.updated_at,
            ),
        )

    def _index(self, record: Record, sessions: list[str]) -> IndexLine | None:
        """The comparison index over the record's sessions, in percent. It
        is named as people call it, never by its ticker."""
        if not sessions:
            return None
        days = [date.fromisoformat(s) for s in sessions]
        with self._ctx.lake() as lake:
            closes = benchmark_closes(lake, record.benchmark, days[0], days[-1])
            named = lake.sql("SELECT name FROM instruments WHERE id = ?", [record.benchmark])
        name = named["name"].iloc[0] if len(named) else None
        if not closes or not isinstance(name, str) or not name.strip():
            return None
        return IndexLine(name.strip(), index_returns(closes, days))


def index_returns(closes: Closes, days: Sequence[date]) -> dict[str, float]:
    """The index's return in percent into each session, from the close that
    stood before it. A session with no recent close has none."""
    out: dict[str, float] = {}
    for i, day in enumerate(days):
        found = benchmark_return(closes, days[i - 1] if i else day - timedelta(days=1), day)
        if found is not None:
            out[day.isoformat()] = round(found.value * 100.0, 6)
    return out


def _month_view(m: MonthCheck) -> BrokerMonthView:
    return BrokerMonthView(
        month=m.month,
        status=m.status,
        differences=[
            BrokerItemView(**d.to_dict(), can_answer=can_answer(d)) for d in m.differences
        ],
    )


def _progress_view(p: RecordProgress) -> RecordProgressView:
    return RecordProgressView(
        sessions=p.sessions,
        sessions_needed=p.sessions_needed,
        gaps=list(p.gaps),
        rebuilt=[
            RebuiltSessionView(session=date.fromisoformat(s), rebuilt_on=date.fromisoformat(on))
            for s, on in p.rebuilt
        ],
        reconciled=p.reconciled,
        reconciled_pct=p.reconciled_pct,
        reconciled_needed_pct=p.reconciled_needed_pct,
        months=len(p.months),
        months_checked=len(p.months_checked),
        full=p.full,
    )
