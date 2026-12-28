"""Generic JSON webhook notifier.

POSTs ``{"level", "title", "message", "fields", "text"}`` to a URL. ``text``
is a one-line rendering so chat tools that only read a text field (Slack
incoming webhooks, Mattermost, ...) show something useful unmodified.

The URL is treated as a secret (chat webhooks embed their token in the
path): it is never logged, never shown in ``repr``, and scrubbed from error
messages (``requests`` puts the full URL in its exception text).

A person's own webhook (the ``webhook`` channel) gets the documented,
versioned body of :func:`notification_body` (REQ-NOTIF-MAIL-6,
``docs/notifications-webhook.md``): ``schema``, ``schema_version`` and the
domain fields ``category``, ``level``, ``title``, ``body``, ``deep_link``.

With a signing secret (a person's own webhook, REQ-NOTIF-MAIL-5) the body
is sent as exact bytes with ``X-Stonks-Signature-256: sha256=<hex>``, the
HMAC-SHA256 of those bytes keyed by the secret, the way GitHub signs its
webhooks. The receiver recomputes it over the raw body and compares in
constant time.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlsplit

import requests

from stonks.logging import get_logger
from stonks.notify.base import Notification, Notifier, redact_url

_log = get_logger("stonks.notify.webhook")

#: The header carrying ``sha256=<hex HMAC of the raw body>``.
SIGNATURE_HEADER = "X-Stonks-Signature-256"

#: The name and version of the body a person's webhook receives. A change
#: that removes or renames a field takes a new version; adding one does not.
WEBHOOK_SCHEMA = "stonks.notification"
WEBHOOK_SCHEMA_VERSION = 1


#: Slack reads ``<!channel>``, ``<@user>`` and ``<https://...|label>`` in
#: ``text`` as a mention or a link. A name a person typed must never be one.
_CHAT_CONTROL = re.compile(r"<(?=[!@#]|[A-Za-z][A-Za-z0-9+.-]*:)")


def _chat_text(text: str) -> str:
    return _CHAT_CONTROL.sub("‹", text)


def notification_body(
    *, category: str, level: str, title: str, body: str, deep_link: str | None
) -> dict[str, Any]:
    """The versioned JSON a person's webhook receives (REQ-NOTIF-MAIL-6).

    ``message`` and ``fields`` repeat ``body``, ``category`` and
    ``deep_link`` under the names of the first webhooks, so a receiver
    written for those keeps working. ``text`` is a one-line rendering for
    chat tools that read only that field."""
    return {
        "schema": WEBHOOK_SCHEMA,
        "schema_version": WEBHOOK_SCHEMA_VERSION,
        "category": category,
        "level": level,
        "title": title,
        "body": body,
        "deep_link": deep_link,
        "message": body,
        "fields": {"category": category, "deep_link": deep_link},
        "text": _chat_text(f"[{level.upper()}] {title}: {body}"),
    }


def sign_body(secret: str, body: bytes) -> str:
    """``sha256=`` and the hex HMAC-SHA256 of ``body`` keyed by ``secret``."""
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class WebhookTarget:
    """A person's webhook: the URL and the secret its requests are signed
    with. Both are secrets, so neither shows in ``repr``."""

    url: str = field(repr=False)
    secret: str | None = field(default=None, repr=False)


class RedirectRefused(Exception):
    """The endpoint answered with a redirect and the notifier does not follow them."""


class _Session(Protocol):
    def post(
        self, url: str, json: Any = ..., timeout: float = ..., headers: Any = ..., **kwargs: Any
    ) -> Any: ...


class WebhookNotifier(Notifier):
    rate_limited = True
    channel = "webhook"

    def __init__(
        self,
        url: str,
        timeout_seconds: float = 5.0,
        session: _Session | None = None,
        *,
        follow_redirects: bool = True,
        secret: str | None = None,
    ) -> None:
        self._url = url
        self._timeout = timeout_seconds
        self._session = session if session is not None else requests.Session()
        self._follow_redirects = follow_redirects
        self._secret = secret

    def __repr__(self) -> str:
        return f"WebhookNotifier(url={redact_url(self._url)!r}, timeout={self._timeout})"

    def notify(self, notification: Notification) -> None:
        # Own failure event (redacted) instead of the base class's generic one.
        try:
            self._send(notification)
        except Exception as exc:
            _log.error(
                "notify.webhook.failed",
                url=redact_url(self._url),
                title=notification.title,
                error=self._redact(str(exc)),
                error_type=type(exc).__name__,
            )

    def _send(self, notification: Notification) -> None:
        self.post_body(
            {
                "level": notification.level,
                "title": notification.title,
                "message": notification.message,
                "fields": notification.json_fields(),
                "text": _chat_text(
                    f"[{notification.level.upper()}] {notification.title}: {notification.message}"
                ),
            }
        )

    def post_body(self, body: dict[str, Any]) -> None:
        """POST ``body`` as JSON (signed when there is a secret). Raises on
        an HTTP error or a refused redirect."""
        extra: dict[str, Any] = {} if self._follow_redirects else {"allow_redirects": False}
        headers = {"Content-Type": "application/json"}
        if self._secret:
            # Signed: the exact bytes the signature covers.
            raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
            headers[SIGNATURE_HEADER] = sign_body(self._secret, raw)
            extra["data"] = raw
        else:
            extra["json"] = body
        resp = self._session.post(self._url, timeout=self._timeout, headers=headers, **extra)
        if not self._follow_redirects and 300 <= int(resp.status_code) < 400:
            raise RedirectRefused(f"HTTP {resp.status_code}: redirects are not followed")
        resp.raise_for_status()

    def _redact(self, text: str) -> str:
        """Scrub the URL and every secret-bearing fragment of it: urllib3
        errors name only the path (``... with url: /services/T0/B0/TOKEN``),
        so replacing the full URL alone would leak the token."""
        if not self._url:
            return text
        parts = urlsplit(self._url)
        replacements = {self._url: redact_url(self._url)}
        if parts.query:
            replacements[f"{parts.path}?{parts.query}"] = "/***"
            replacements[parts.query] = "***"
        if parts.path not in ("", "/"):
            replacements[parts.path] = "/***"
        if parts.password:
            replacements[parts.password] = "***"
        # Longest first, so the full URL wins over its own path.
        for fragment in sorted(replacements, key=len, reverse=True):
            text = text.replace(fragment, replacements[fragment])
        return text
