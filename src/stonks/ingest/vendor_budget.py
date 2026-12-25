"""The global vendor budget for on-demand fetches (REQ-QUAL-OPEN-20,
REQ-UNIV-OPEN-4, REQ-DATA-ENS-9; Owner S6).

A family install has one data key and no per-person quotas. Fetches a
person starts (a universe or lab ensure) draw from the vendor's one daily
allowance, and stop short of a reserve the daily tick and the backfill keep:

    room = daily limit - reserve - used today

The vendor's own count (``DataSource.fetch_usage``, free to read) is the
source of truth, so calls by the backfill, the tick and other processes on
the same key count too. An ensure names the calls it will cost
(:func:`estimate_calls`) and is refused with a plain reason only when they
do not fit. When the vendor cannot say how much was used, nothing is
refused (P49: never stall on a missing reading).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date, timedelta

from stonks.core.interval import Interval
from stonks.ingest.ensure_settings import EodhdCallCosts, VendorBudgetSettings
from stonks.ingest.sources.base import ApiUsage
from stonks.logging import get_logger

__all__ = ["VendorBudget", "VendorBudgetExhausted", "estimate_calls"]

_log = get_logger("stonks.ingest.vendor_budget")

#: Vendor units per request when no costs are given: 1 for end-of-day bars,
#: 5 for intraday (the measured EODHD costs in CLAUDE.md).
_DEFAULT_COSTS = EodhdCallCosts()
#: A daily range longer than this counts one request more, for the ticker's
#: splits (``ingest/share_volume.py``). Most long histories hold a split or a
#: large dividend and few recent ones do, so a short range counts once.
_LONG_RANGE = timedelta(days=366)


def estimate_calls(
    gaps: Mapping[str, Sequence[tuple[date, date]]],
    interval: Interval,
    costs: EodhdCallCosts | None = None,
) -> int:
    """Vendor units an ensure of ``gaps`` (missing ranges per ticker) costs:
    one request per range, and one more for the splits of a long daily one.
    An upper bound when bulk days answer some."""
    table = costs or _DEFAULT_COSTS
    ranges = [r for held in gaps.values() for r in held]
    if interval.is_intraday:
        return len(ranges) * table.intraday
    long = sum(end - start > _LONG_RANGE for start, end in ranges)
    return (len(ranges) + long) * table.other


class VendorBudgetExhausted(Exception):
    """An on-demand fetch would reach into the reserve. ``needed`` and
    ``room`` are vendor units."""

    def __init__(self, needed: int, room: int) -> None:
        super().__init__(
            f"this fetch needs about {needed} data calls and only {max(room, 0)} are left"
            " today for fetches people start; the rest is kept for the daily trading run"
            " and the backfill. Try a smaller window or fewer tickers, or try again after"
            " midnight UTC"
        )
        self.needed = needed
        self.room = room


class VendorBudget:
    """Reads the vendor's count of today's calls and decides whether an
    on-demand fetch fits."""

    def __init__(
        self, usage: Callable[[], ApiUsage | None], settings: VendorBudgetSettings
    ) -> None:
        self._usage = usage
        self._settings = settings

    def _read(self) -> ApiUsage | None:
        try:
            return self._usage()
        except Exception as exc:  # P49: an unreadable count never blocks
            _log.warning("vendor_budget.usage_unreadable", error_type=type(exc).__name__)
            return None

    def room(self) -> int | None:
        """Vendor units left today for on-demand fetches (``None``: unknown)."""
        usage = self._read()
        if usage is None:
            return None
        limit = usage.daily_limit or self._settings.daily_limit
        if not limit:
            return None
        s = self._settings
        reserve = (
            s.reserve_calls if s.reserve_calls is not None else int(limit * s.reserve_fraction)
        )
        return limit - reserve - usage.used_today

    def check(self, needed: int) -> None:
        """Raise :class:`VendorBudgetExhausted` when ``needed`` units do not
        fit in today's room."""
        if not self._settings.enabled or needed <= 0:
            return
        room = self.room()
        if room is not None and needed > room:
            _log.info("vendor_budget.refused", needed=needed, room=room)
            raise VendorBudgetExhausted(needed, room)
