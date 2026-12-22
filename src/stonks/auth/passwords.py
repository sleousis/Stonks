"""Password hashing and the one password policy, behind our own seam. Wraps
``argon2-cffi`` (argon2id); no argon2 type leaves this module.

The policy follows NIST SP 800-63B: the password is NFKC normalized, then
12 to 256 characters (code points) of anything, no composition rules, no
expiry, and it must not be a known common or breached password or a
context word (:mod:`stonks.signup.password_screen`). Every path that sets a
password uses :class:`PasswordPolicy`.
"""

from __future__ import annotations

import unicodedata
from typing import TYPE_CHECKING, Literal

from argon2 import PasswordHasher as _Argon2
from argon2 import extract_parameters
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

if TYPE_CHECKING:
    from stonks.auth.settings import AuthSettings

MIN_LENGTH = 12
MAX_LENGTH = 256

PolicyCode = Literal["password_too_short", "password_too_long", "password_common"]


class PasswordPolicyError(ValueError):
    """The new password breaks the policy. ``code`` is the stable machine
    code the API returns as a field error."""

    def __init__(self, message: str, code: PolicyCode = "password_too_short") -> None:
        super().__init__(message)
        self.code: PolicyCode = code


def normalize_password(password: str) -> str:
    """NFKC, so the same password typed on two keyboards hashes the same."""
    return unicodedata.normalize("NFKC", password)


def check_policy(password: str) -> None:
    """The length rule alone (code points after NFKC)."""
    if not isinstance(password, str) or not password.strip():
        raise PasswordPolicyError("password must not be blank", "password_too_short")
    size = len(normalize_password(password))
    if size < MIN_LENGTH:
        raise PasswordPolicyError(
            f"password must have at least {MIN_LENGTH} characters", "password_too_short"
        )
    if size > MAX_LENGTH:
        raise PasswordPolicyError(
            f"password must have at most {MAX_LENGTH} characters", "password_too_long"
        )


class PasswordPolicy:
    """Length plus the screen. ``screen=None`` uses the bundled list."""

    def __init__(self, screen: object | None = None) -> None:
        from stonks.signup.password_screen import CommonPasswordList, PasswordScreen

        self._screen: PasswordScreen = (
            screen if isinstance(screen, PasswordScreen) else CommonPasswordList()
        )

    def check(self, password: str, *, email: str | None = None, name: str | None = None) -> str:
        """The normalized password, or :class:`PasswordPolicyError`."""
        from stonks.signup.password_screen import context_words, is_context_password

        check_policy(password)
        normalized = normalize_password(password)
        if is_context_password(normalized, context_words(email, name)) or (
            self._screen.is_compromised(normalized)
        ):
            raise PasswordPolicyError(
                "this password is too common or has appeared in a data leak; choose another one",
                "password_common",
            )
        return normalized


class PasswordHasher:
    """argon2id with the library's current defaults unless told otherwise
    (tests pass cheap parameters). Hashes the NFKC form; :meth:`verify`
    also accepts hashes made from the raw form before normalization."""

    def __init__(
        self,
        *,
        time_cost: int | None = None,
        memory_cost: int | None = None,
        parallelism: int | None = None,
    ) -> None:
        overrides = {
            k: v
            for k, v in (
                ("time_cost", time_cost),
                ("memory_cost", memory_cost),
                ("parallelism", parallelism),
            )
            if v is not None
        }
        self._impl = _Argon2(**overrides)

    @classmethod
    def from_settings(cls, settings: AuthSettings) -> PasswordHasher:
        """The hasher of ``[auth]``'s ``password_*`` costs (REQ-ACCT-OPS-3)."""
        return cls(
            time_cost=settings.password_time_cost,
            memory_cost=settings.password_memory_kib,
            parallelism=settings.password_parallelism,
        )

    def hash(self, password: str) -> str:
        check_policy(password)
        return self._impl.hash(normalize_password(password))

    def burn(self, password: str) -> None:
        """Spend the time of a hash without keeping it (enumeration-safe
        answers for an email that already has an account)."""
        self._impl.hash(normalize_password(password or "x"))

    def verify(self, stored: str | None, password: str) -> bool:
        return self.check(stored, password) is not None

    def check(self, stored: str | None, password: str) -> Literal["ok", "legacy"] | None:
        """``ok`` for a match of the NFKC form, ``legacy`` for a match of the
        raw form only (a hash from before normalization: rehash it), None
        for no match."""
        if self._matches(stored, normalize_password(password)) and stored is not None:
            return "ok"
        if normalize_password(password) != password and self._matches(stored, password):
            return "legacy" if stored is not None else None
        return None

    def _matches(self, stored: str | None, password: str) -> bool:
        if not stored:
            # a missing account costs the same time as a wrong password
            self.burn(password)
            return False
        try:
            return self._impl.verify(stored, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            self._spend_rest(stored, password)
            return False

    def _spend_rest(self, stored: str, password: str) -> None:
        """A hash checks at the cost it was made with. After the cost was
        raised, a wrong password on a not yet rehashed account would answer
        faster than a missing account and so tell that the account exists.
        This spends the difference."""
        now = self._impl
        rest = now.time_cost
        try:
            made = extract_parameters(stored)
        except InvalidHashError:
            pass
        else:
            if (made.memory_cost, made.parallelism) == (now.memory_cost, now.parallelism):
                rest -= made.time_cost
        if rest > 0:
            _Argon2(time_cost=rest, memory_cost=now.memory_cost, parallelism=now.parallelism).hash(
                normalize_password(password or "x")
            )

    def needs_rehash(self, stored: str) -> bool:
        try:
            return self._impl.check_needs_rehash(stored)
        except InvalidHashError:
            return True
