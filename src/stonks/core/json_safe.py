"""Plain JSON types from a result: NaN and infinities become ``None``."""

from __future__ import annotations

import math
from collections.abc import Sequence
from numbers import Integral, Real
from typing import Any, cast


def json_safe(value: Any) -> Any:
    """``value`` with dicts and sequences walked, numpy numbers as Python
    ones and every number that is not finite as ``None``."""
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in cast("dict[Any, Any]", value).items()}
    if isinstance(value, list | tuple):
        return [json_safe(v) for v in cast("Sequence[Any]", value)]
    if isinstance(value, bool):
        return value
    if isinstance(value, Integral):
        return int(value)
    if isinstance(value, Real):
        number = float(value)
        return number if math.isfinite(number) else None
    return value
