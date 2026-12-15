"""Whether the machine runs on mains or on its backup power (REQ-QUAL-PORT-7).

A home PC that trades should survive a short power cut. A UPS connected by
USB shows up in the operating system as a battery, so one reading answers
both questions: is there backup power, and is the machine living on it now.

:data:`PowerReader` is the seam over ``psutil``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class PowerStatus:
    #: A UPS or a battery the system can see.
    backup: bool
    on_mains: bool
    #: Charge left, 0 to 100. ``None`` without a battery.
    percent: int | None = None


#: ``None``: this machine cannot tell.
PowerReader = Callable[[], PowerStatus | None]


def read_power() -> PowerStatus | None:
    import psutil

    reader = getattr(psutil, "sensors_battery", None)
    if reader is None:
        return None
    try:
        battery = reader()
    except Exception:  # a broken driver tells us nothing
        return None
    if battery is None:
        return PowerStatus(backup=False, on_mains=True)
    # ``power_plugged`` is None when the system does not say: no alarm then.
    return PowerStatus(
        backup=True, on_mains=battery.power_plugged is not False, percent=round(battery.percent)
    )
