"""The monthly sampled check of stored history for the service layer
(REQ-LEAD-HIST-13).

:func:`run_configured_sample_check` is what the scheduled ``sample_check``
job runs on every backend: a random sample of stored prices, splits and
dividends against the second price source (``[production.sample_check]
source``, else ``[production.price_check] source``) and a sample of stored
statement values against the SEC's figures as filed. Each run is stored
with both match rates. :class:`SampleCheckService` reads the newest run
and runs one on demand.
"""

from __future__ import annotations

import random
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from stonks.app.context import AppContext
from stonks.app.serialize import UtcDatetime
from stonks.core.clock import SYSTEM_CLOCK
from stonks.production.price_check import DataSourceCloses, SecondSource
from stonks.production.sample_check import (
    latest_sample_check,
    record_sample_check,
    run_sample_check,
    sample_check_due,
)


class SampleHalfView(BaseModel):
    #: ``prices`` or ``statements``.
    kind: str
    sampled: int
    compared: int
    matched: int
    unknown: int
    #: ``null`` when nothing could be compared.
    match_rate: float | None = None
    min_match_rate: float
    passed: bool
    alert: bool
    #: Each miss with the stored and the reference figure.
    misses: list[dict[str, Any]] = []


class SampleCheckView(BaseModel):
    id: int
    ran_at: UtcDatetime
    #: The second price source.
    source: str
    seed: int | None = None
    #: True when a half is under its gate.
    alert: bool
    prices: SampleHalfView
    statements: SampleHalfView


class SampleCheckRunBody(BaseModel):
    #: Run even when the last run is less than ``every_days`` old.
    force: bool = False


class SampleCheckRunView(BaseModel):
    ran: bool
    #: Why nothing ran (``disabled``, ``not_due``).
    reason: str | None = None
    check: SampleCheckView | None = None


def sample_check_view(row: dict[str, Any] | None) -> SampleCheckView | None:
    if row is None:
        return None
    check = row["check"]
    return SampleCheckView(
        id=row["id"],
        ran_at=datetime.fromisoformat(str(row["ran_at"])),
        source=row["source"],
        seed=row["seed"],
        alert=row["alert"],
        prices=SampleHalfView.model_validate(check["prices"]),
        statements=SampleHalfView.model_validate(check["statements"]),
    )


def run_configured_sample_check(
    settings: Any,
    state: Any,
    lake: Any,
    *,
    now: datetime,
    force: bool = False,
    source: SecondSource | None = None,
) -> tuple[SampleCheckView | None, str | None]:
    """``(view, None)`` after a stored run, or ``(None, reason)`` when
    skipped: ``disabled`` while off, ``not_due`` within the month."""
    config = settings.production.sample_check
    if not config.enabled:
        return None, "disabled"
    if not force and not sample_check_due(state, now=now, every_days=config.every_days):
        return None, "not_due"
    if source is None:
        from stonks.ingest.sources.registry import build_source

        source_id = config.source or settings.production.price_check.source
        source = DataSourceCloses(build_source(source_id, settings.sources))
    seed = random.SystemRandom().randrange(2**31)
    check = run_sample_check(
        lake,
        source,
        n_prices=config.prices,
        n_statements=config.statements,
        seed=seed,
        min_price_rate=config.min_price_rate,
        min_statement_rate=config.min_statement_rate,
    )
    record_sample_check(state, check, ran_at=now, seed=seed)
    return sample_check_view(latest_sample_check(state)), None


class SampleCheckService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def latest(self) -> SampleCheckView | None:
        with self._ctx.state() as state:
            return sample_check_view(latest_sample_check(state))

    def run(self, *, force: bool = False, now: datetime | None = None) -> SampleCheckRunView:
        """Run the configured check when due (the scheduled job), or now
        with ``force``. Reads the lake only."""
        at = now or SYSTEM_CLOCK.now()
        with self._ctx.state() as state, self._ctx.lake() as lake:
            view, reason = run_configured_sample_check(
                self._ctx.settings, state, lake, now=at, force=force
            )
        return SampleCheckRunView(ran=view is not None, reason=reason, check=view)
