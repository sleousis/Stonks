"""OpenTimestamps calendars as the outside timestamp service.

A calendar takes a raw SHA-256 digest at ``POST /digest`` and answers with
a pending timestamp that it later anchors in the Bitcoin chain. The
calendars are run by other people, so Stonks cannot backdate what they
answer. Only the 32 bytes of the digest are sent: no cookie, no account,
no other field.
"""

from __future__ import annotations

import base64

import httpx2

from stonks.records.settings import OutsideTimestampSettings
from stonks.records.stamping import TimestampError, TimestampService, register_service

_HEADERS = {
    "Accept": "application/vnd.opentimestamps.v1",
    "Content-Type": "application/octet-stream",
    "User-Agent": "stonks-record-seal",
}


@register_service
class OpenTimestampsService(TimestampService):
    name = "opentimestamps"

    def __init__(
        self,
        calendars: list[str],
        timeout_seconds: float,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        if not calendars:
            raise TimestampError("no OpenTimestamps calendar is set")
        self._calendars = [c.rstrip("/") for c in calendars]
        self._timeout = timeout_seconds
        self._transport = transport

    @classmethod
    def from_settings(cls, settings: OutsideTimestampSettings) -> OpenTimestampsService:
        return cls(calendars=settings.calendars, timeout_seconds=settings.timeout_seconds)

    def stamp(self, digest: bytes) -> str:
        if len(digest) != 32:
            raise TimestampError("only a SHA-256 digest of 32 bytes is ever sent")
        problems: list[str] = []
        with httpx2.Client(timeout=self._timeout, transport=self._transport) as client:
            for calendar in self._calendars:
                try:
                    response = client.post(f"{calendar}/digest", content=digest, headers=_HEADERS)
                except httpx2.HTTPError as exc:
                    problems.append(f"{calendar} did not answer ({type(exc).__name__})")
                    continue
                if response.status_code == 200 and response.content:
                    return base64.b64encode(response.content).decode("ascii")
                problems.append(f"{calendar} answered {response.status_code}")
        raise TimestampError("no calendar gave a timestamp: " + ", ".join(problems))
