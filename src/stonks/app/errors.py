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


class SaidError(ValidationError):
    """A refusal said in both console languages. ``str(exc)`` is the English
    one, and the problem body carries both as ``said``."""

    def __init__(self, en: str, el: str) -> None:
        super().__init__(en)
        self.said = {"en": en, "el": el}

    def problem_extensions(self) -> dict[str, object]:
        return {"said": self.said}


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


class NeedsJobError(ConflictError):
    """The work takes longer than a request may (REQ-UNIV-XC-2). The message
    names the route that runs it as a background job (HTTP 409)."""

    title = "Run it as a job"
    code = "needs_job"


class PreconditionFailedError(AppError):
    """A write sent ``If-Match`` with a tag that is no longer current: the
    record changed since the client read it (HTTP 412, REQ-API-WRITE-3)."""

    title = "Precondition failed"
    code = "precondition_failed"
    http_status = 412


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


#: Seconds a client waits before it retries a busy write or read.
BUSY_RETRY_AFTER_SECONDS = 5


class BusyError(ConflictError):
    """The ``lake_write`` lane stayed busy for its set wait (HTTP 503
    ``lake_busy`` with ``Retry-After``, REQ-API-WRITE-10). Nothing was written: the same call can be sent
    again. A ``ConflictError``, so callers that catch the old lane refusal
    still do."""

    title = "Busy"
    code = "lake_busy"
    http_status = 503

    def __init__(
        self,
        message: str = "busy with another write, retry in a moment",
        *,
        retry_after: int = BUSY_RETRY_AFTER_SECONDS,
    ) -> None:
        super().__init__(message)
        self.retry_after = retry_after
        self.headers = {"Retry-After": str(retry_after)}


class LakeUnavailableError(AppError):
    """The lake file does not open (damaged, written by a newer DuckDB, held
    by another process): HTTP 503. The app serves what needs no lake and
    tries the file again by itself (REQ-DATA-STORE-14)."""

    title = "Lake unavailable"
    code = "lake_unavailable"
    http_status = 503
