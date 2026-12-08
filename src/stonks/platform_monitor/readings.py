"""What a source returns: one reading per pass."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = ["SourceReading"]


@dataclass(frozen=True)
class SourceReading:
    #: The source key (``host``, ``gpu``, ...).
    source: str
    #: Epoch seconds when the reading was taken.
    measured_at: float
    #: ``False`` when the source could not read at all (``error`` says why).
    ok: bool = True
    #: ``False`` when the thing it reads does not exist here (no GPU, no
    #: bridge configured): its part shows ``off``, not down.
    available: bool = True
    #: Numbers kept in the history, keyed ``<source>.<name>``.
    metrics: dict[str, float] = field(default_factory=dict)
    #: Structured detail for the admin view (JSON-safe, no secrets).
    detail: dict[str, Any] = field(default_factory=dict)
    #: A short, redacted reason for ``ok=False``. Never on the board.
    error: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "measured_at": self.measured_at,
            "ok": self.ok,
            "available": self.available,
            "metrics": dict(self.metrics),
            "detail": self.detail,
            "error": self.error,
        }
