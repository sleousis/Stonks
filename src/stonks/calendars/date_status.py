"""Is a report date confirmed by the company, or estimated? (REQ-UNIV-CAL-5)

The earnings calendar's own source may not say. After a refresh,
:func:`update_date_status` asks a second source that does, one ticker at a
time, for the tickers people follow that report soon. It never moves a
date and never guesses:

- ``estimated`` holds for that report whatever day either source expects,
  because the company has not announced one;
- ``confirmed`` counts only when both sources name the same day.

A failure is logged and skipped. After a few in a row the rest wait for
the next refresh, so a source that is down holds the lake for seconds.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from stonks.calendars.settings import CalendarsSettings
from stonks.ingest.calendar_schemas import EarningsDateRow
from stonks.ingest.sources.base import DataSourceError, UnsupportedCapabilityError
from stonks.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from stonks.calendars.store import CalendarStore

__all__ = ["DateStatusReport", "update_date_status"]

_log = get_logger("stonks.calendars.date_status")


@dataclass(frozen=True)
class DateStatusReport:
    asked: int = 0
    marked: int = 0
    failed: int = 0


def update_date_status(
    source: Any,
    store: CalendarStore,
    tickers: Sequence[str],
    start: date,
    end: date,
    settings: CalendarsSettings,
) -> DateStatusReport:
    """Mark the next stored report between ``start`` and ``end`` of each of
    ``tickers`` with what ``source`` knows about its date."""
    soon = store.earnings(start, end, tickers=list(tickers))
    names = list(dict.fromkeys(e.ticker for e in soon))[: settings.date_status_tickers]
    asked = failed = in_a_row = 0
    found: list[EarningsDateRow] = []
    for ticker in names:
        asked += 1
        try:
            row = source.fetch_earnings_date(ticker)
        except UnsupportedCapabilityError:
            return DateStatusReport()
        except DataSourceError as exc:
            failed += 1
            in_a_row += 1
            _log.warning("calendars.date_status_failed", ticker=ticker, error=str(exc))
            if in_a_row >= settings.date_status_failures:
                break
            continue
        in_a_row = 0
        if row is not None and row.date_status is not None:
            found.append(row)
    marked = store.mark_date_status(found, start)
    _log.info("calendars.date_status", asked=asked, marked=marked, failed=failed)
    return DateStatusReport(asked, marked, failed)
