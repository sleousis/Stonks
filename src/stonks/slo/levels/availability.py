"""The API answers during market hours."""

from __future__ import annotations

from datetime import datetime, timedelta

from stonks.scheduling.calendar import CalendarRangeError, get_calendar
from stonks.slo.base import ServiceLevel, SloContext, Tally
from stonks.slo.store import SLOT, SloStore

_SLOT_SECONDS = SLOT.total_seconds()


class ApiAvailability(ServiceLevel):
    """Minutes of the market session in which the API answered the probe
    (:mod:`stonks.slo.probe`). A stretch with no reading is down: the app,
    or the whole machine, was off."""

    key = "api_availability"
    name = "App available in market hours"
    unit = "minutes"
    order = 30

    def objective(self, ctx: SloContext) -> float:
        return ctx.config.availability_objective

    def promise(self, ctx: SloContext) -> str:
        return "The app answers while the market is open."

    def off(self, ctx: SloContext) -> bool:
        return not ctx.config.enabled or not ctx.settings.scheduler.enabled

    def _slots(self, ctx: SloContext, start: datetime, end: datetime) -> list[datetime]:
        """Whole slots of market hours between ``start`` and ``end``."""
        day = timedelta(days=1)
        try:
            sessions = get_calendar(ctx.config.calendar).sessions(
                (start - day).date(), (end + day).date()
            )
        except CalendarRangeError:
            return []
        out = []
        for s in sessions:
            slot = s.open
            while slot < s.close:
                if slot >= start and slot + SLOT <= end:
                    out.append(slot)
                slot += SLOT
        return out

    def measure(self, ctx: SloContext, start: datetime, end: datetime) -> Tally:
        store = SloStore(ctx.state)
        first = store.first()
        if first is None:
            return Tally()
        slots = self._slots(ctx, max(start, first), min(end, ctx.now))
        readings = store.between(start, end)
        # One reading fewer than the pace allows: the loop drifts a little.
        pace = int(_SLOT_SECONDS // ctx.settings.scheduler.watchdog_seconds)
        needed = max(1, pace - 1)
        minutes = _SLOT_SECONDS / 60
        good = 0.0
        for slot in slots:
            ok, failed = readings.get(slot, (0, 0))
            good += minutes * min(1.0, ok / max(ok + failed, needed))
        return Tally(good, minutes * len(slots))

    def ahead(self, ctx: SloContext, end: datetime) -> float:
        return len(self._slots(ctx, ctx.now, end)) * _SLOT_SECONDS / 60
