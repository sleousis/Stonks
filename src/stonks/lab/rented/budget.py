"""What a rented machine costs, and what the caps still allow
(REQ-LEAD-RENT-2). A started hour counts as a whole one, as providers bill."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

from stonks.lab.rented.provider import MachineOffer
from stonks.lab.rented.settings import RentedMachineSettings


def started_hours(began: datetime, ended: datetime) -> int:
    """Hours billed from ``began`` to ``ended``, at least one."""
    return whole_hours((ended - began) / timedelta(hours=1))


def whole_hours(hours: float) -> int:
    """Hours billed for ``hours`` of use, at least one."""
    return max(1, math.ceil(hours))


def cost_eur(offer_hour_eur: float, hours: int, tax_rate: float) -> float:
    """The price with tax, rounded up to the cent."""
    return math.ceil(round(offer_hour_eur * hours * (1.0 + tax_rate) * 100, 6)) / 100


def affordable_hours(
    offer: MachineOffer, *, month_left_eur: float, settings: RentedMachineSettings
) -> int:
    """The most hours a machine may be reserved for without passing the cap
    of the run, the cap of the month or the longest life. 0 for none."""
    room = min(settings.run_cap_eur, month_left_eur)
    hours = 0
    while (
        hours < settings.max_hours
        and cost_eur(offer.hour_eur, hours + 1, settings.tax_rate) <= room + 1e-9
    ):
        hours += 1
    return hours


def month_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
