"""Pause every alert that is not high urgency (REQ-NOTIF-PREF-10).

A pause is "do not disturb" for a while: alerts still land in the Inbox,
but nothing low or normal urgency goes to push, Telegram, email or the
webhook until it ends. High urgency (a halt, a rejected order, a failure on
real money) still goes, so a pause never hides a problem. The choices are
an hour, eight hours, until the next market open after today, or until the
person resumes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal, get_args
from zoneinfo import ZoneInfo

from stonks.logging import get_logger

_log = get_logger("stonks.notify.pause")

PauseChoice = Literal["1h", "8h", "next_open", "until_resumed"]
PAUSE_CHOICES: tuple[str, ...] = get_args(PauseChoice)

#: "Until I resume" is stored as this instant, far past any real pause.
FOREVER = datetime(9999, 12, 31, tzinfo=UTC)

#: The market whose open "until tomorrow's open" means: the scheduler's.
OPEN_CALENDAR = "XNYS"


def next_open_after_today(now: datetime, calendar: str = OPEN_CALENDAR) -> datetime:
    """The open of the first session after the market's own today. Falls
    back to 24 hours from now when the calendar cannot answer, so a pause
    always ends."""
    from stonks.scheduling.calendar import get_calendar

    try:
        cal = get_calendar(calendar)
        today = now.astimezone(ZoneInfo(cal.time_zone)).date()
        return cal.next_session(today).open.astimezone(UTC)
    except Exception as exc:  # an unknown calendar or a date out of range
        _log.warning("notify.pause.calendar_failed", error_type=type(exc).__name__)
        return now + timedelta(hours=24)


def pause_end(choice: str, now: datetime) -> datetime:
    """When a pause chosen at ``now`` ends (UTC)."""
    if choice == "1h":
        return now + timedelta(hours=1)
    if choice == "8h":
        return now + timedelta(hours=8)
    if choice == "next_open":
        return next_open_after_today(now)
    if choice == "until_resumed":
        return FOREVER
    raise ValueError(f"unknown pause {choice!r}; choose from {list(PAUSE_CHOICES)}")
