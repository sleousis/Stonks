"""The sandbox wire format.

Every message is an 8-byte big-endian length and a body. The server sends
pickles (the worker trusts the server); the worker sends only JSON, so the
server never unpickles anything user code made. JSON values carry a few
tagged types: ``{"$date": iso}``, ``{"$datetime": iso}``,
``{"$interval": code}`` and ``{"$float": "nan" | "inf" | "-inf"}``.
"""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Mapping
from datetime import date, datetime
from typing import IO, Any

__all__ = ["MessageTooLarge", "decode", "encode", "read_frame", "write_frame"]

_HEADER = struct.Struct(">Q")


class MessageTooLarge(ValueError):
    """A frame longer than the reader allows."""


def write_frame(stream: IO[bytes], body: bytes) -> None:
    stream.write(_HEADER.pack(len(body)) + body)
    stream.flush()


def read_frame(stream: IO[bytes], max_bytes: int) -> bytes | None:
    """The next frame's body, ``None`` at end of stream."""
    header = _read_exact(stream, _HEADER.size)
    if header is None:
        return None
    (size,) = _HEADER.unpack(header)
    if size > max_bytes:
        raise MessageTooLarge(f"message of {size} bytes is over the {max_bytes} byte limit")
    body = _read_exact(stream, size)
    if body is None:
        raise EOFError("stream ended inside a message")
    return body


def _read_exact(stream: IO[bytes], size: int) -> bytes | None:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        chunk = stream.read(remaining)
        if not chunk:
            if not chunks and remaining == size:
                return None
            raise EOFError("stream ended inside a message")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def encode(value: Any) -> bytes:
    """JSON bytes for ``value`` with the tagged types above."""
    return json.dumps(_tag(value), allow_nan=False, separators=(",", ":")).encode("utf-8")


def decode(body: bytes) -> Any:
    """The value :func:`encode` wrote. Rejects anything but plain JSON."""
    return _untag(json.loads(body.decode("utf-8")))


def _tag(value: Any) -> Any:
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        return {"$float": "nan" if math.isnan(value) else ("inf" if value > 0 else "-inf")}
    if isinstance(value, datetime):
        return {"$datetime": value.isoformat()}
    if isinstance(value, date):
        return {"$date": value.isoformat()}
    if isinstance(value, Mapping):
        return {str(k): _tag(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_tag(v) for v in value]
    code = getattr(value, "code", None)
    if isinstance(code, str) and type(value).__name__ == "Interval":
        return {"$interval": code}
    item = getattr(value, "item", None)  # numpy scalars
    if callable(item):
        return _tag(item())
    raise TypeError(f"cannot send a {type(value).__name__} over the sandbox wire")


def _untag(value: Any) -> Any:
    if isinstance(value, list):
        return [_untag(v) for v in value]
    if isinstance(value, dict):
        if len(value) == 1:
            ((key, raw),) = value.items()
            if key == "$date" and isinstance(raw, str):
                return date.fromisoformat(raw)
            if key == "$datetime" and isinstance(raw, str):
                return datetime.fromisoformat(raw)
            if key == "$float" and raw in ("nan", "inf", "-inf"):
                return float(raw)
            if key == "$interval" and isinstance(raw, str):
                from stonks.core.interval import Interval

                return Interval.parse(raw)
        return {k: _untag(v) for k, v in value.items()}
    return value
