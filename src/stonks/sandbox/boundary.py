"""Where Python strategies may be turned on (REQ-STRAT-CODE-10).

The switch ``[api] allow_code_strategies`` counts only where the operating
system can keep a sandbox worker apart from the app: Linux, as in the Docker
image. Anywhere else the switch reads as off, whatever the config, the
environment or a stored console setting says, and turning it on is refused
with :data:`NOT_HERE`.

Every reader of the switch asks :func:`code_strategies_on`, never the setting
itself.
"""

from __future__ import annotations

import sys
from typing import Any

__all__ = ["NOT_HERE", "code_strategies_blocked", "code_strategies_on"]

#: The platform the app runs on. Tests set it.
PLATFORM = sys.platform

NOT_HERE = (
    "Python strategies can be turned on only when Stonks runs on Linux, as in its Docker "
    "image. On this computer they stay off."
)


def code_strategies_blocked() -> str | None:
    """Why Python strategies cannot be turned on here, in plain words, or
    ``None`` when they can."""
    return None if PLATFORM.startswith("linux") else NOT_HERE


def code_strategies_on(settings: Any) -> bool:
    """Whether Python strategies run: the switch is on and this platform
    allows it."""
    return bool(settings.api.allow_code_strategies) and code_strategies_blocked() is None
