"""The next weekly IBKR login an admin sees on Health (REQ-EXEC-OPS-8)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.production.broker_health import (
    REAUTH_AT,
    REAUTH_WEEKDAY,
    REAUTH_ZONE,
    next_weekly_login,
)
from stonks.scheduling.config import SchedulerConfig


def test_it_is_the_time_the_reminder_job_fires():
    [job] = [j for j in SchedulerConfig().jobs if j.name == "ibkr_reauth_reminder"]
    trigger = job.trigger
    assert (trigger.at, trigger.timezone, trigger.weekdays) == (
        REAUTH_AT,
        REAUTH_ZONE,
        [REAUTH_WEEKDAY],
    )


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (datetime(2026, 12, 14, tzinfo=UTC), datetime(2026, 12, 20, 23, tzinfo=UTC)),
        (datetime(2026, 12, 20, 22, 59, tzinfo=UTC), datetime(2026, 12, 20, 23, tzinfo=UTC)),
        (datetime(2026, 12, 20, 23, tzinfo=UTC), datetime(2026, 12, 27, 23, tzinfo=UTC)),
        # summer time in New York: 18:00 is 22:00 UTC
        (datetime(2026, 7, 1, tzinfo=UTC), datetime(2026, 7, 5, 22, tzinfo=UTC)),
    ],
)
def test_next_sunday_evening_in_new_york(now, expected):
    assert next_weekly_login(now) == expected
