"""``[records]`` settings: outside timestamps of sealed records
(REQ-LEAD-SEAL-4, decision LEAD12) and where a published record goes
(REQ-LEAD-PUB-3)."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: Public OpenTimestamps calendars, run by people other than Stonks.
DEFAULT_CALENDARS = [
    "https://a.pool.opentimestamps.org",
    "https://b.pool.opentimestamps.org",
    "https://a.pool.eternitywall.com",
]


class OutsideTimestampSettings(BaseModel):
    """How the ``record_timestamps`` job stamps the newest public entry of
    each record whose owner turned outside timestamps on. Nothing is sent
    for a record with the switch off, and the switch is off for every new
    record."""

    model_config = ConfigDict(extra="forbid")

    #: A registered timestamp service (``stonks.records.stamping``).
    service: str = "opentimestamps"
    #: The calendars the ``opentimestamps`` service tries, in order.
    calendars: list[str] = Field(default_factory=lambda: list(DEFAULT_CALENDARS), min_length=1)
    timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    #: Minutes to wait after a failed try before the next one.
    retry_minutes: int = Field(default=60, ge=1, le=24 * 60)
    #: The newest entry is overdue when it has no stamp this many hours
    #: after it was sealed.
    due_hours: int = Field(default=24, ge=1, le=24 * 7)


#: Free hosts whose addresses start with the account's name.
ACCOUNT_NAMED_HOSTS = ("github.io", "gitlab.io", "codeberg.page", "bitbucket.io", "sr.ht")


class PublishSettings(BaseModel):
    """Where the public files of a record go (REQ-LEAD-PUB-3). These only
    name the place. Publishing itself stays off until the install's owner
    turns the switch on (``stonks.records.publish.gate``)."""

    model_config = ConfigDict(extra="forbid")

    #: A registered public host (``stonks.records.publish.hosts``).
    host: str = "folder"
    #: The ``folder`` host writes here. A static web host apart from
    #: Stonks serves this folder. Empty: publishing is not set up.
    folder: str = ""
    #: The public address the folder is served at, ``https://...``.
    base_url: str = ""

    @field_validator("base_url")
    @classmethod
    def _neutral_address(cls, value: str) -> str:
        """HTTPS, a public host name, nothing that names an account."""
        value = value.strip().rstrip("/")
        if not value:
            return ""
        parts = urlsplit(value)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or not host:
            raise ValueError("the public address must start with https://")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("the public address must be plain: no name, password, ? or #")
        if any(host == h or host.endswith("." + h) for h in ACCOUNT_NAMED_HOSTS):
            raise ValueError(
                f"an address on {host} carries the account's name: use your own domain"
            )
        if host == "localhost" or host.endswith((".local", ".lan", ".internal", ".ts.net")):
            raise ValueError("the public address must be a host apart from Stonks")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if "." not in host:
                raise ValueError("the public address must be a full host name") from None
        else:
            if not address.is_global:
                raise ValueError("the public address must be a host apart from Stonks")
        return value


class RecordsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamps: OutsideTimestampSettings = Field(default_factory=OutsideTimestampSettings)
    publish: PublishSettings = Field(default_factory=PublishSettings)
