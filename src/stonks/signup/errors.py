"""Errors of the public account routes. Each carries its HTTP status and a
stable ``code`` the console matches on (docs/design/open-signup.md, 8.5)."""

from __future__ import annotations

from typing import ClassVar

from stonks.app.errors import AppError, ConflictError


class SignupClosed(AppError):
    title = "Forbidden"
    code = "signup_closed"
    http_status: ClassVar[int] = 403

    def __init__(self) -> None:
        super().__init__("sign-up is closed right now; ask an admin for an account")


class CaptchaFailed(AppError):
    title = "Forbidden"
    code = "captcha_failed"
    http_status: ClassVar[int] = 403

    def __init__(self) -> None:
        super().__init__("we couldn't check that you are a person; try the check again")


class LinkRefused(AppError):
    """``link_used`` or ``link_invalid`` (expired, unknown, replaced)."""

    title = "Bad Request"
    http_status: ClassVar[int] = 400

    def __init__(self, code: str) -> None:
        self.code = code  # type: ignore[misc]  # one class, two codes
        super().__init__(
            "this link was already used"
            if code == "link_used"
            else "this link has expired or was replaced by a newer one"
        )


class EmailUnavailable(ConflictError):
    """The server can't send email (no SMTP or no public base URL). Says
    nothing about any address."""

    code = "email_unavailable"

    def __init__(
        self, message: str = "this server can't send email; ask an admin to reset your password"
    ) -> None:
        super().__init__(message)
