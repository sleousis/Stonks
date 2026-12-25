"""Turn service results into JSON-safe primitives."""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    SerializerFunctionWrapHandler,
    WrapSerializer,
)


def finite(value: float | None) -> float | None:
    """``None`` for NaN / +-inf, which JSON cannot represent."""
    if value is None:
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _finite_or_passthrough(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value  # let the field's own validation judge it
    return finite(value)


#: A response-model float that is ``null`` when non-finite (NaN, +-inf), so
#: strict JSON (``allow_nan=False``) never fails and the schema says so.
FiniteFloat = Annotated[float | None, BeforeValidator(_finite_or_passthrough)]


# No return type on these two: Pydantic would read it as the JSON schema,
# and the schema must stay the field's own (date-time).
def _utc_datetime(value: Any, handler: SerializerFunctionWrapHandler):
    if isinstance(value, datetime) and value.tzinfo is None:
        value = value.replace(tzinfo=UTC)  # the system keeps naive times in UTC
    return handler(value)


def utc_text(value: str) -> str:
    """An ISO date-time text with its UTC offset. A naive time (the system
    keeps them in UTC, SQLite's ``CURRENT_TIMESTAMP`` too) gets ``+00:00``.
    A date alone and text that is not a time come back unchanged."""
    text = value.strip()
    if len(text) <= 10:
        return value  # a date, or not a time at all
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return value
    if parsed.tzinfo is not None:
        return value
    return parsed.replace(tzinfo=UTC).isoformat()


def _utc_text(value: Any, handler: SerializerFunctionWrapHandler):
    return handler(utc_text(value) if isinstance(value, str) else value)


#: A response-model time that is written with its UTC offset (REQ-API-CORE-13).
#: A naive value is UTC by the system's convention. Only the JSON output
#: changes: the Python value stays as given, and the schema stays date-time.
UtcDatetime = Annotated[datetime, WrapSerializer(_utc_datetime, when_used="json")]

#: A response-model time kept as text (a stored SQLite value): written with
#: its UTC offset like :data:`UtcDatetime` (REQ-API-CORE-13).
UtcText = Annotated[str, WrapSerializer(_utc_text, when_used="json")]


def as_utc(value: datetime) -> datetime:
    """``value`` with an offset: a naive time is read as UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


#: A request time (body field or query parameter). A naive value is read as
#: UTC, so a service never compares a naive time with an aware one
#: (REQ-API-CORE-13).
UtcInput = Annotated[datetime, AfterValidator(as_utc)]


def to_jsonable(value: Any) -> Any:
    """Recursively convert models / dataclasses / dates into JSON primitives.

    Non-finite floats become ``None`` so the result always round-trips
    through ``json.dumps(..., allow_nan=False)``.
    """
    if isinstance(value, BaseModel):
        return to_jsonable(value.model_dump(mode="python"))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        # Not ``asdict``: it copies every field, which a read-only mapping refuses.
        return {f.name: to_jsonable(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Mapping):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_jsonable(v) for v in value]
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return finite(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat() if value == value else None  # pandas' NaT
    if isinstance(value, Path):
        return value.as_posix()
    item = getattr(value, "item", None)
    if callable(item):  # numpy scalars
        return to_jsonable(item())
    return str(value)
