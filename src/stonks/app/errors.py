"""Transport-neutral error types raised by the service layer.

The REST API maps each subclass onto an HTTP status and a problem-details
body; the CLI and MCP server map them onto their own conventions.
"""

from __future__ import annotations

from typing import ClassVar, Self


class AppError(Exception):
    """Base for expected, user-facing service errors. ``code`` is a stable
    machine code clients may match on (problem details ``code``).

    ``str(exc)`` is one plain sentence for everyone. ``admin_detail`` is the
    raw error behind it: a job keeps it in ``error_detail`` and the API
    sends it to admins only (REQ-STRAT-XC-2)."""

    title = "Application error"
    code: ClassVar[str] = "error"
    admin_detail: str | None = None

    def with_detail(self, detail: str | None) -> Self:
        """This error carrying the raw ``detail`` for admins."""
        self.admin_detail = detail
        return self


class NotFoundError(AppError):
    title = "Not found"
    code = "not_found"


class ValidationError(AppError):
    title = "Invalid request"
    code = "invalid_request"


class FieldError(ValidationError):
    """One input field is wrong, with a stable machine ``code`` per field
    (HTTP 422, problem details ``errors: [{field, code, message}]``)."""

    def __init__(self, field: str, code: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.code = code  # type: ignore[misc]  # instance code per field

    def problem_extensions(self) -> dict[str, object]:
        return {"errors": [{"field": self.field, "code": self.code, "message": str(self)}]}


class ConflictError(AppError):
    title = "Conflict"
    code = "conflict"


class ConfigurationError(AppError):
    """A required setting (API key, token, ...) is missing."""

    title = "Service not configured"
    code = "not_configured"


class RateLimitedError(AppError):
    """The caller asked too often; ``retry_after`` seconds until it may try
    again (HTTP 429 with ``Retry-After``)."""

    title = "Too many requests"
    code = "rate_limited"
    http_status = 429

    def __init__(self, message: str, *, retry_after: int) -> None:
        super().__init__(message)
        self.retry_after = retry_after
        self.headers = {"Retry-After": str(retry_after)}


class UpstreamError(AppError):
    """A data vendor or other upstream service failed (HTTP 502)."""

    title = "Upstream service failed"
    code = "upstream_failed"
    http_status = 502
