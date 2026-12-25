"""Auth errors. They are :class:`~stonks.app.errors.AppError` subclasses that
carry their own HTTP status (``http_status``) and headers, so the API maps
them without a router knowing about auth. Messages start with a stable code
(``mfa_required: ...``) that clients may match on."""

from __future__ import annotations

from typing import ClassVar

from stonks.app.errors import AppError, ConfigurationError


class AuthError(AppError):
    title = "Unauthorized"
    http_status: ClassVar[int] = 401
    code: ClassVar[str] = "unauthorized"

    def __init__(self, message: str = "", *, headers: dict[str, str] | None = None) -> None:
        super().__init__(f"{self.code}: {message}" if message else self.code)
        self.headers = headers


class NotAuthenticated(AuthError):
    """No credential, or one that is wrong, expired or revoked."""

    code = "not_authenticated"

    def __init__(self, message: str = "missing or invalid credentials") -> None:
        super().__init__(message, headers={"WWW-Authenticate": "Bearer"})


class ReadsOpen(NotAuthenticated):
    """No credential on a route about the caller, while this server answers
    reads without one (``open_reads_on_loopback`` from a loopback peer). A
    signed-out console reads this instead of probing a data route."""

    code = "reads_open"

    def __init__(self) -> None:
        super().__init__("nobody is signed in; this server answers reads without a credential")


class InvalidCredentials(AuthError):
    """Wrong email, password or second-factor code (never says which)."""

    code = "invalid_credentials"


class MfaRequired(AuthError):
    """The session passed the password step but not the second factor.
    ``next_step`` tells the client which screen to show: ``enrol`` (set up
    the authenticator) or ``verify`` (enter a code)."""

    code = "mfa_required"

    def __init__(self, message: str = "", *, next_step: str | None = None) -> None:
        super().__init__(message)
        self.next_step = next_step

    def problem_extensions(self) -> dict[str, str]:
        return {"next_step": self.next_step} if self.next_step else {}


class SecondFactorNeeded(AuthError):
    """A password reset on an account with a second factor needs a code
    or a recovery code too (REQ-ACCT-REG-8). Only the holder of the reset
    link learns this."""

    code = "second_factor_required"

    def __init__(self) -> None:
        super().__init__("enter a code from your authenticator app or a recovery code")


class PermissionDenied(AuthError):
    title = "Forbidden"
    http_status = 403
    code = "forbidden"


class StepUpRequired(PermissionDenied):
    """Needs a second factor verified in the last few minutes, in the UI."""

    code = "step_up_required"


class CsrfFailed(PermissionDenied):
    code = "csrf_failed"


class MfaLocked(PermissionDenied):
    """Too many wrong codes in a row over the account's life (REQ-ACCT-MFA-10):
    no code is checked until an admin resets the second factor."""

    code = "mfa_locked"

    def __init__(self) -> None:
        super().__init__(
            "too many wrong codes in a row; codes are off for this account until an admin"
            " resets the second factor"
        )


class TooManyAttempts(AuthError):
    title = "Too Many Requests"
    http_status = 429
    code = "too_many_attempts"

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(
            "too many failed attempts; try again later",
            headers={"Retry-After": str(max(1, int(retry_after_seconds)))},
        )


class StateBusy(AuthError):
    """The account database is held by another writer past its busy
    timeout (REQ-ACCT-OPS-5): 503 with ``Retry-After``, never a hang."""

    title = "Service Unavailable"
    http_status = 503
    code = "busy"

    def __init__(self, retry_after_seconds: int = 5) -> None:
        super().__init__(
            "the account database is busy, try again in a few seconds",
            headers={"Retry-After": str(max(1, int(retry_after_seconds)))},
        )


class AuthNotConfigured(ConfigurationError):
    """A secret the auth layer needs (STONKS_API_TOKEN, STONKS_SECRET_KEYS) is missing."""


class AccountNotReady(PermissionDenied):
    """A correct password for an account that may not sign in yet:
    ``email_unverified`` (the confirmation link was not used) or
    ``awaiting_approval`` (an admin has not approved it). Raised only after
    the password matched, so the code tells a stranger nothing."""

    def __init__(self, code: str) -> None:
        self.code = code  # type: ignore[misc]  # one class, two codes
        messages = {
            "email_unverified": "confirm your email first; check your inbox for our link",
            "awaiting_approval": "your account is waiting for an admin to approve it",
        }
        super().__init__(messages.get(code, code))


class ConsentRequired(PermissionDenied):
    """The account has not accepted the current terms, privacy notice or
    risk notice. Every unsafe request is refused until it does, except
    consent, sign-out, data export, account deletion and whatever only
    closes a position or stops trading (``api/deps.py``)."""

    code = "consent_required"

    def __init__(self, kinds: list[str]) -> None:
        super().__init__("accept the updated " + ", ".join(kinds) + " to continue")
        self.kinds = list(kinds)


class PasswordChangeRequired(PermissionDenied):
    """The person signed in with the first password an admin set. Until they
    choose their own, only that change, who they are and sign-out go through
    (REQ-ACCT-AUTH-12)."""

    code = "password_change_required"

    def __init__(self) -> None:
        super().__init__("choose your own password to continue")
