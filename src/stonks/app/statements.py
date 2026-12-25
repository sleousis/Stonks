"""StatementService: the statement audit's flags (BL-36) for the transports.

``stonks audit statements`` (and every ``stonks ingest fundamentals``)
writes ``statement_flags``; this reads them. Readers of statements can skip
flagged periods with ``DuckDBLake.get_statements_as_of(..., exclude_flagged=True)``.

Everyone reads the flags. An admin marks one as reviewed with a reason
(REQ-DATA-QUAL-17), and it leaves the list until its figures change. A
review says somebody looked: the period stays flagged for the lab's checks
and for readers that skip flagged periods.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, Field

from stonks.accounts import AuditLog
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError
from stonks.app.pagination import Page
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal


class StatementFlagView(BaseModel):
    ticker: str
    period_end: date
    #: ``A`` (annual) or ``Q`` (quarterly).
    frequency: str
    #: e.g. ``balance_identity``, ``net_income_mismatch``.
    check_id: str
    severity: Literal["error", "warning"]
    #: What failed, with the figures.
    detail: str
    flagged_at: UtcDatetime
    #: When an admin looked at it, and why it can wait. Null: not reviewed,
    #: or its figures changed since.
    reviewed_at: UtcDatetime | None = None
    review_reason: str | None = None


class StatementFlagReviewRequest(BaseModel):
    """One flag by its key, and why it needs nothing more."""

    ticker: str = Field(min_length=1, max_length=32)
    period_end: date
    frequency: str = Field(min_length=1, max_length=8)
    check_id: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=3, max_length=500, pattern=r"\S")


def _view(row: dict[str, Any]) -> StatementFlagView:
    reviewed = row.get("reviewed_at")
    seen = reviewed is not None and not pd.isna(reviewed)
    return StatementFlagView(
        ticker=row["ticker"],
        period_end=row["period_end"],
        frequency=row["frequency"],
        check_id=row["check_id"],
        severity=row["severity"],
        detail=row["detail"],
        flagged_at=row["flagged_at"],
        reviewed_at=reviewed if seen else None,
        review_reason=row["review_reason"] if seen else None,
    )


class StatementService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def flags(
        self,
        *,
        ticker: str | None = None,
        severity: str | None = None,
        include_reviewed: bool = False,
        limit: int,
        offset: int,
    ) -> Page[StatementFlagView]:
        """Flags ordered by ticker, period and check; newest audit per
        ticker. Reviewed ones only with ``include_reviewed``."""
        with self._ctx.lake() as lake:
            df, total = lake.statement_flags_page(
                ticker=ticker,
                severity=severity,
                include_reviewed=include_reviewed,
                limit=limit,
                offset=offset,
            )
        items = [_view(r) for r in df.to_dict("records")]
        return Page(items=items, total=total, limit=limit, offset=offset)

    def review(
        self,
        principal: Principal,
        request: StatementFlagReviewRequest,
        *,
        ip: str | None = None,
    ) -> StatementFlagView:
        """Mark one flag as reviewed (admins only, with a reason), audited
        as ``statement_flag.reviewed``."""
        require(principal, Permission.OPERATIONS_RUN)
        reason = request.reason.strip()
        key = (request.ticker, request.period_end, request.frequency, request.check_id)
        with self._ctx.lake() as lake:
            try:
                row = lake.review_statement_flag(*key, by=principal.actor, reason=reason)
            except KeyError:
                raise NotFoundError("no such statement flag") from None
        with self._ctx.state() as state:
            AuditLog(state).record(
                principal.actor,
                "statement_flag.reviewed",
                "statement_flag",
                "|".join(str(part) for part in key),
                details={"detail": row["detail"], "severity": row["severity"], "reason": reason},
                ip=ip,
            )
        return _view(row)
