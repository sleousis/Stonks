"""Signed lines: a short text this server can later prove it wrote.

An HMAC-SHA256 with a key derived from the master keys of
:mod:`stonks.security.crypto`. The line is readable by anyone and holds no
secret. It only cannot be changed. A line signed under an older key of the
ring still checks out.

Format: ``base64url(payload) "." key_id "." base64url(hmac)``.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from typing import Any

from stonks.security.crypto import KeyRing, SecretBoxError

#: Longest line :meth:`LineSigner.read` looks at.
MAX_LINE = 4096


class LineSigner:
    def __init__(self, keyring: KeyRing, *, purpose: str) -> None:
        self._ring = keyring
        self._purpose = purpose.encode()

    @classmethod
    def from_env(cls, *, purpose: str) -> LineSigner | None:
        """``None`` on a server without master keys: it signs nothing, and
        trusts no line."""
        try:
            return cls(KeyRing.from_env(), purpose=purpose)
        except SecretBoxError:
            return None

    def sign(self, payload: dict[str, Any]) -> str:
        key_id = self._ring.active_key_id
        text = _b64(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
        return f"{text}.{key_id}.{_b64(self._mac(key_id, text))}"

    def read(self, line: Any) -> dict[str, Any] | None:
        """The payload of a line this server signed, else ``None``."""
        if not isinstance(line, str) or len(line) > MAX_LINE or line.count(".") < 2:
            return None
        text, _, rest = line.partition(".")
        key_id, _, mac = rest.rpartition(".")
        try:
            given = _unb64(mac)
            if key_id not in self._ring.key_ids:
                return None
            if not hmac.compare_digest(given, self._mac(key_id, text)):
                return None
            payload = json.loads(_unb64(text))
        except (ValueError, binascii.Error):
            return None
        return payload if isinstance(payload, dict) else None

    def _mac(self, key_id: str, text: str) -> bytes:
        # a key of its own per purpose, so the master key signs nothing itself
        key = hmac.new(self._ring.key(key_id), b"stonks.line:" + self._purpose, hashlib.sha256)
        return hmac.new(key.digest(), f"{key_id}.{text}".encode(), hashlib.sha256).digest()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text.encode("ascii", "strict") + b"=" * (-len(text) % 4))
