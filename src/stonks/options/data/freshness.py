"""How old a stored chain is (REQ-ADV-OPTDATA-14).

Every chain view states the day its quotes are from. A chain is stale when
that day is more than ``STALE_AFTER_TRADING_DAYS`` US trading days before
today: the sessions after the chain's day up to and including today are
counted on the exchange calendar (weekdays when the calendar cannot say).
"""

from __future__ import annotations

from datetime import date, timedelta
from zoneinfo import ZoneInfo

import numpy as np

from stonks.core.clock import SYSTEM_CLOCK
from stonks.scheduling.calendar import US_CALENDAR, get_calendar

#: Trading days a chain may be old and still be shown as current.
STALE_AFTER_TRADING_DAYS = 3
_NEW_YORK = ZoneInfo("America/New_York")


def market_today() -> date:
    """Today on the US option market's own clock."""
    return SYSTEM_CLOCK.now().astimezone(_NEW_YORK).date()


def trading_days_since(day: date, today: date) -> int:
    """US sessions after ``day`` up to and including ``today``."""
    if today <= day:
        return 0
    try:
        return len(get_calendar(US_CALENDAR).sessions(day + timedelta(days=1), today))
    except ValueError:  # outside the calendar's range, or no calendar
        return int(np.busday_count(day + timedelta(days=1), today + timedelta(days=1)))


def is_stale(day: date, today: date) -> bool:
    return trading_days_since(day, today) > STALE_AFTER_TRADING_DAYS
