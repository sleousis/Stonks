"""The seam to an outside timestamp service (REQ-LEAD-SEAL-4).

A :class:`TimestampService` gets a 32-byte SHA-256 digest, the hash of the
newest public entry of a record, and returns the service's receipt as
text. That digest is the only thing that leaves the PC. Services register
with :func:`register_service` and are found in this package's modules, so
a new service is one new module.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

from stonks.core.discovery import import_once, register_into
from stonks.records.settings import OutsideTimestampSettings


class TimestampError(RuntimeError):
    """A timestamp the service could not give. The message is a plain
    sentence shown to the record's owner."""


class TimestampService(ABC):
    """A service Stonks does not control that proves a digest existed at
    a time."""

    name: ClassVar[str]

    @abstractmethod
    def stamp(self, digest: bytes) -> str:
        """Timestamp ``digest`` and return the receipt (base64 text).
        Raises :class:`TimestampError` when the service gives none."""

    @classmethod
    def from_settings(cls, settings: OutsideTimestampSettings) -> TimestampService:
        return cls()


_SERVICES: dict[str, type[TimestampService]] = {}


def register_service(cls: type[TimestampService]) -> type[TimestampService]:
    """Class decorator adding a timestamp service by its ``name``."""
    return register_into(_SERVICES, cls.name, cls, what="timestamp service")


def registered_services() -> list[str]:
    import_once("stonks.records.stamping")
    return sorted(_SERVICES)


def build_service(settings: OutsideTimestampSettings) -> TimestampService:
    """The service ``settings.service`` names, built from the settings."""
    import_once("stonks.records.stamping")
    cls = _SERVICES.get(settings.service)
    if cls is None:
        raise TimestampError(
            f"no timestamp service {settings.service!r}: pick one of {', '.join(sorted(_SERVICES))}"
        )
    return cls.from_settings(settings)


__all__ = [
    "TimestampError",
    "TimestampService",
    "build_service",
    "register_service",
    "registered_services",
]
