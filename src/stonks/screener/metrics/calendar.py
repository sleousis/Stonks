"""Days to the next calendar event (REQ-UNIV-SCR-8), so a screen can ask for
names that report earnings, or go ex-dividend, within N days: a filter with
a maximum of N.

The dates are the ones Stonks had seen on the screen date (P12,
:attr:`~stonks.screener.data.ScreenData.days_to_earnings`). A date before
the calendars were first stored is not known, so a screen on an older day
has no value here rather than one learned later.
"""

from __future__ import annotations

from stonks.screener.data import ScreenData
from stonks.screener.metrics.base import ScreenMetric


class DaysToEarnings(ScreenMetric):
    id = "days_to_earnings"
    label = "Days to earnings"
    group = "calendar"
    unit = "days"
    description = (
        "Calendar days to the next earnings report known on the date. 0 is that day."
        " At most 7 keeps names that report within a week."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.days_to_earnings


class DaysToExDividend(ScreenMetric):
    id = "days_to_ex_dividend"
    label = "Days to ex-dividend"
    group = "calendar"
    unit = "days"
    description = (
        "Calendar days to the next ex-dividend date known on the date. 0 is that day."
        " At most 7 keeps names that go ex-dividend within a week."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.days_to_ex_dividend
