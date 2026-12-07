"""Google Calendar push through the official Calendar API v3 (REQ-UNIV-CAL-24).

OAuth 2.0 for web server apps: the browser goes to Google's consent screen,
Google sends it back with a code, and Stonks trades the code for a refresh
token (``access_type=offline``). Each push asks for a fresh access token.
The scopes are the narrowest that do the job: list the calendars the person
can write to, and write events. Stonks never reads other events.

Event ids are the SHA-1 hex of the Stonks event key: hex digits are inside
Google's allowed id alphabet (base32hex), so the same event keeps its id
from push to push and a moved date updates it in place.

Only this module talks to Google; ``httpx2`` stays behind the seam.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any, ClassVar
from urllib.parse import quote, urlencode

import httpx2

from stonks.calendars.push.base import CalendarPushProvider, PushCalendar, PushError, PushEvent
from stonks.calendars.push.settings import CalendarPushSettings, google_client

SCOPES = (
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
    "https://www.googleapis.com/auth/calendar.events",
)


def event_id(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8"), usedforsecurity=False).hexdigest()


class GoogleCalendarProvider(CalendarPushProvider):
    name: ClassVar[str] = "google"
    label: ClassVar[str] = "Google Calendar"

    def __init__(
        self,
        settings: CalendarPushSettings,
        *,
        transport: httpx2.BaseTransport | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self._cfg = settings.google
        self._client = google_client(self._cfg, env)
        self._http = httpx2.Client(transport=transport, timeout=self._cfg.timeout_seconds)

    def configured(self) -> bool:
        return self._client is not None

    def _ids(self) -> tuple[str, str]:
        if self._client is None:
            raise PushError("Google Calendar is not set up on this server")
        return self._client

    # ---- consent ------------------------------------------------------------

    def consent_url(self, *, state: str, redirect_uri: str) -> str:
        client_id, _ = self._ids()
        query = urlencode(
            {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": " ".join(SCOPES),
                "access_type": "offline",
                "prompt": "consent",
                "include_granted_scopes": "true",
                "state": state,
            }
        )
        return f"{self._cfg.auth_url}?{query}"

    def exchange(self, *, code: str, redirect_uri: str) -> str:
        client_id, secret = self._ids()
        body = self._token(
            {
                "code": code,
                "client_id": client_id,
                "client_secret": secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            }
        )
        token = body.get("refresh_token")
        if not isinstance(token, str) or not token:
            raise PushError("Google gave no refresh token; remove Stonks' access and connect again")
        return token

    def _access(self, refresh_token: str) -> str:
        client_id, secret = self._ids()
        body = self._token(
            {
                "refresh_token": refresh_token,
                "client_id": client_id,
                "client_secret": secret,
                "grant_type": "refresh_token",
            }
        )
        token = body.get("access_token")
        if not isinstance(token, str) or not token:
            raise PushError("Google refused the stored access; connect Google Calendar again")
        return token

    def _token(self, form: dict[str, str]) -> dict[str, Any]:
        try:
            response = self._http.post(self._cfg.token_url, data=form)
        except httpx2.HTTPError as exc:
            raise PushError(f"Google could not be reached ({type(exc).__name__})") from None
        if response.status_code != 200:
            raise PushError(
                f"Google refused the sign-in grant (HTTP {response.status_code}); "
                "connect Google Calendar again"
            )
        data = response.json()
        return data if isinstance(data, dict) else {}

    # ---- calendars and events ----------------------------------------------

    def _call(
        self, method: str, path: str, token: str, *, json: Any = None, ok: tuple[int, ...] = ()
    ) -> httpx2.Response:
        try:
            response = self._http.request(
                method,
                f"{self._cfg.api_base_url}{path}",
                headers={"Authorization": f"Bearer {token}"},
                json=json,
            )
        except httpx2.HTTPError as exc:
            raise PushError(
                f"Google Calendar could not be reached ({type(exc).__name__})"
            ) from None
        if response.status_code >= 400 and response.status_code not in ok:
            raise PushError(f"Google Calendar refused a call (HTTP {response.status_code})")
        return response

    def calendars(self, refresh_token: str) -> list[PushCalendar]:
        token = self._access(refresh_token)
        data = self._call("GET", "/users/me/calendarList?minAccessRole=writer", token).json()
        return [
            PushCalendar(
                id=str(item["id"]),
                name=str(item.get("summaryOverride") or item.get("summary") or item["id"]),
                primary=bool(item.get("primary")),
            )
            for item in data.get("items", [])
            if isinstance(item, dict) and item.get("id")
        ]

    def push(
        self,
        refresh_token: str,
        calendar_id: str,
        events: Sequence[PushEvent],
        remove: Sequence[str],
    ) -> int:
        token = self._access(refresh_token)
        base = f"/calendars/{quote(calendar_id, safe='')}/events"
        done = 0
        for event in events:
            eid = event_id(event.key)
            body = {
                "id": eid,
                "summary": event.summary,
                "description": event.description,
                "start": {"date": event.day.isoformat()},
                "end": {"date": (event.day + timedelta(days=1)).isoformat()},
                "transparency": "transparent",
                "status": "confirmed",
                "extendedProperties": {"private": {"stonks": event.key}},
            }
            put = self._call("PUT", f"{base}/{eid}", token, json=body, ok=(404,))
            if put.status_code == 404:
                self._call("POST", base, token, json=body)
            done += 1
        for key in remove:
            self._call("DELETE", f"{base}/{event_id(key)}", token, ok=(404, 410))
            done += 1
        return done

    def revoke(self, refresh_token: str) -> None:
        try:
            self._http.post(self._cfg.revoke_url, data={"token": refresh_token})
        except httpx2.HTTPError:
            return
