"""``[calendars.push]`` settings (REQ-UNIV-CAL-24).

The Google OAuth client id is not secret and may sit in TOML or
``STONKS_GOOGLE_CALENDAR_CLIENT_ID``. The client secret lives only in the
environment (``STONKS_GOOGLE_CALENDAR_CLIENT_SECRET``). The push is offered
only when both are set and ``[notify.outbox] public_base_url`` names where
Google sends the person back after consent.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field

CLIENT_ID_ENV = "STONKS_GOOGLE_CALENDAR_CLIENT_ID"
CLIENT_SECRET_ENV = "STONKS_GOOGLE_CALENDAR_CLIENT_SECRET"


class GoogleCalendarConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The OAuth client id of a Google Cloud project with the Calendar API on.
    client_id: str | None = None
    auth_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    token_url: str = "https://oauth2.googleapis.com/token"
    revoke_url: str = "https://oauth2.googleapis.com/revoke"
    api_base_url: str = "https://www.googleapis.com/calendar/v3"
    #: Seconds one call to Google may take (API10: 10 s inside a request).
    timeout_seconds: float = Field(default=10.0, gt=0, le=60)


class CalendarPushSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    google: GoogleCalendarConfig = Field(default_factory=GoogleCalendarConfig)
    #: Minutes a started consent stays valid.
    consent_minutes: float = Field(default=15.0, gt=0, le=120)


def google_client(
    config: GoogleCalendarConfig, env: Mapping[str, str] | None = None
) -> tuple[str, str] | None:
    """``(client_id, client_secret)`` when both are configured, else ``None``."""
    source = os.environ if env is None else env
    client_id = source.get(CLIENT_ID_ENV, "").strip() or (config.client_id or "").strip()
    secret = source.get(CLIENT_SECRET_ENV, "").strip()
    return (client_id, secret) if client_id and secret else None
