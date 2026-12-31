"""The day ranges a long option load is asked for in (REQ-ADV-OPTDATA-3).

A large stock has thousands of contracts a day, so two years of its chains
are millions of rows. A load asks for one window of days at a time and
stores it before it asks for the next: memory holds one window, and a load
that breaks off keeps, and never pays again for, the windows before it.
"""

from __future__ import annotations

from datetime import date, timedelta

#: Calendar days per window: one trading week.
WINDOW_DAYS = 7
#: Days of history a vendor sells. A load without a first day asks for all
#: of it. A source not listed here is asked in one go.
HISTORY_DAYS = {"eodhd": 731}

Window = tuple[date | None, date | None]


def load_windows(
    source_id: str, since: date | None, until: date | None, today: date
) -> list[Window]:
    """``[since, until]`` cut into windows, oldest first. An open end stays
    open, so nothing the vendor holds before or after is left out."""
    end = until or today
    start = since
    if start is None:
        history = HISTORY_DAYS.get(source_id)
        if history is None:
            return [(None, until)]
        start = today - timedelta(days=history)
    if (end - start).days < WINDOW_DAYS:
        return [(since, until)]
    windows: list[Window] = []
    first = start
    while first <= end:
        last = min(first + timedelta(days=WINDOW_DAYS - 1), end)
        windows.append((first, last))
        first = last + timedelta(days=1)
    windows[0] = (since, windows[0][1])
    windows[-1] = (windows[-1][0], until)
    return windows
