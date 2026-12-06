"""``PasswordScreen``: is this password known to attackers? (NIST SP 800-63B
5.1.1.2: compare new passwords against breached and commonly used ones and
context-specific words).

- :class:`CommonPasswordList` (default, offline): a bundled list of the most
  common passwords of 12 characters or more from public breach compilations
  (SecLists ``Pwdb``, ``xato-net`` and NCSC lists, MIT licensed), compared
  case-insensitively. Shorter ones fail the length rule anyway.
- :class:`HibpRangeScreen` (online, off by default): Have I Been Pwned's
  range API. Only the first five characters of the SHA-1 leave the server
  (k-anonymity). A network failure never blocks a password.

No maintained Python library ships an offline breached-password list, so
the list is package data behind this seam (design 8.3).
"""

from __future__ import annotations

import gzip
import hashlib
import re
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable
from functools import cache
from importlib import resources

from stonks.logging import get_logger

_log = get_logger("stonks.signup.password_screen")

_LIST_FILE = "common-passwords.txt.gz"
_LETTERS = re.compile(r"[^\w]|[\d_]", re.UNICODE)
#: Always context words: the service's own name.
SERVICE_WORDS = ("stonks",)


class PasswordScreen(ABC):
    """``True`` when the password must not be used."""

    @abstractmethod
    def is_compromised(self, password: str) -> bool: ...


@cache
def _bundled() -> frozenset[str]:
    data = resources.files("stonks.signup").joinpath("data", _LIST_FILE).read_bytes()
    return frozenset(gzip.decompress(data).decode("utf-8").splitlines())


class CommonPasswordList(PasswordScreen):
    def __init__(self, words: Iterable[str] | None = None) -> None:
        self._words = frozenset(w.casefold() for w in words) if words is not None else None

    @property
    def words(self) -> frozenset[str]:
        return self._words if self._words is not None else _bundled()

    def is_compromised(self, password: str) -> bool:
        return password.casefold() in self.words


HttpGet = Callable[[str], str]


def _httpx_get(url: str) -> str:
    import httpx2

    resp = httpx2.get(url, timeout=5.0, headers={"Add-Padding": "true"})
    resp.raise_for_status()
    return resp.text


class HibpRangeScreen(PasswordScreen):
    """Have I Been Pwned's ``/range/{prefix}`` API. ``http_get`` is a seam
    so default test runs stay offline."""

    URL = "https://api.pwnedpasswords.com/range/"

    def __init__(self, http_get: HttpGet | None = None) -> None:
        self._get = http_get or _httpx_get

    def is_compromised(self, password: str) -> bool:
        digest = hashlib.sha1(password.encode("utf-8"), usedforsecurity=False).hexdigest()
        prefix, suffix = digest[:5].upper(), digest[5:].upper()
        try:
            body = self._get(self.URL + prefix)
        except Exception as exc:  # the online check is a bonus, never a blocker
            _log.warning("signup.hibp_unavailable", error_type=type(exc).__name__)
            return False
        for line in body.splitlines():
            head, _, count = line.strip().partition(":")
            if head.upper() == suffix and count.strip() not in ("", "0"):
                return True
        return False


class CombinedScreen(PasswordScreen):
    """Compromised when any screen says so (the list first, it is local)."""

    def __init__(self, *screens: PasswordScreen) -> None:
        self._screens = screens

    def is_compromised(self, password: str) -> bool:
        return any(s.is_compromised(password) for s in self._screens)


def context_words(email: str | None, name: str | None) -> list[str]:
    """Words a password must not be: the email's local part (and its parts),
    the name (and its parts) and the service's name, case-folded, letters
    only, 3 characters or more."""
    words: list[str] = list(SERVICE_WORDS)
    if email and "@" in email:
        local = email.split("@", 1)[0]
        words.append(local)
        words.extend(re.split(r"[._+\-]", local))
    if name:
        words.append(name)
        words.extend(name.split())
    out = {_letters(w) for w in words}
    return sorted(w for w in out if len(w) >= 3)


def _letters(text: str) -> str:
    return _LETTERS.sub("", text.casefold())


def is_context_password(password: str, words: Iterable[str]) -> bool:
    """True when the password is just a context word with digits or symbols
    around it (``stonks2026!!!!``, ``JaneDoe123456``)."""
    core = _letters(password)
    return bool(core) and core in set(words)


class ConfiguredScreen(PasswordScreen):
    """The bundled list, plus the online range check while
    ``password_screen_online`` is on (read on every check, so the console
    setting applies at once)."""

    def __init__(
        self,
        online: Callable[[], bool],
        *,
        local: PasswordScreen | None = None,
        remote: PasswordScreen | None = None,
    ) -> None:
        self._online = online
        self._local = local or CommonPasswordList()
        self._remote = remote

    def is_compromised(self, password: str) -> bool:
        if self._local.is_compromised(password):
            return True
        if not self._online():
            return False
        if self._remote is None:
            self._remote = HibpRangeScreen()
        return self._remote.is_compromised(password)
