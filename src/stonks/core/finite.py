"""Non-finite numbers out of JSON (REQ-API-CORE-15). JSON has no ``NaN``
or ``Infinity`` (RFC 8259), so every JSON the app writes for a client
passes its data through :func:`finite` when a plain dump refuses it."""

from __future__ import annotations

import math
from typing import Any, cast


def finite(value: Any) -> Any:
    """``value`` with every non-finite float, at any depth, as ``None``.
    Tuples become lists, as JSON writes them anyway."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        mapping = cast("dict[Any, Any]", value)
        return {k: finite(v) for k, v in mapping.items()}
    if isinstance(value, (list, tuple)):
        items = cast("list[Any] | tuple[Any, ...]", value)
        return [finite(v) for v in items]
    return value
