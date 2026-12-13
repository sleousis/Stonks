"""Problem-details (RFC 9457) error responses for every failure path."""

from __future__ import annotations

from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from stonks.api.safe_json import SafeJSONResponse
from stonks.app.error_codes import CODE_BY_STATUS, ERROR_CODES, is_refusal
from stonks.app.errors import (
    AppError,
    ConfigurationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from stonks.app.ownership import sees_all
from stonks.app.strategies import FailingCheck
from stonks.ingest.redact import redact_secrets
from stonks.logging import get_logger
from stonks.store.lake import LakeIOError, LakeLocked, is_lock_conflict

PROBLEM_MEDIA_TYPE = "application/problem+json"

#: Seconds a client waits before trying again when the lake is busy.
LAKE_BUSY_RETRY_AFTER = 5

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

_log = get_logger("stonks.api.errors")


class ProblemHalt(BaseModel):
    """The halt that refused a write: what to resume or clear."""

    id: int
    kind: str
    #: ``global``, ``user`` or ``portfolio``.
    scope: str
    user_id: str | None = None
    portfolio_id: str | None = None
    #: ``all``: no new orders. ``buys``: sells and exits still go through.
    halt: str


class ProblemDetails(BaseModel):
    #: Errors may add their own fields next to ``code`` (``current``, ``resetsAt``).
    model_config = ConfigDict(extra="allow")

    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    #: Stable machine code (``not_found``, ``step_up_required``,
    #: ``mfa_required``, ``auto_blocked``, ...). ``detail`` is for people.
    code: str | None = None
    #: 401 ``mfa_required``: ``enrol`` or ``verify``.
    next_step: str | None = None
    #: 409 ``auto_blocked``: every auto checklist item that fails.
    blockers: list[str] | None = None
    #: Field-level errors for 422 responses.
    errors: list[dict[str, Any]] | None = None
    #: A refused promotion (409): the go-live checks that failed.
    failing_checks: list[FailingCheck] | None = None
    #: 503 ``upstream_unavailable``: the broker or vendor that did not answer.
    provider: str | None = None
    #: A refused manual order (409 ``order_refused``): what each risk rule
    #: would have done to it.
    risk_adjustments: list[dict[str, Any]] | None = None
    #: A refused manual order (409 ``order_refused``) one ticket field is to
    #: blame for: ``ticker``, ``quantity`` or ``limit_price`` (REQ-EXEC-MAN-15).
    field: str | None = None
    #: A large manual order without its amount typed (409
    #: ``large_order_unconfirmed``, REQ-PORT-PRE-14): ``notional``,
    #: ``currency``, ``equity``, ``median`` and ``reasons``.
    large_order: dict[str, Any] | None = None
    #: A write a halt refused (409, REQ-API-WRITE-7): the halt.
    halt: ProblemHalt | None = None
    #: The raw error behind ``detail``, sent to admins only.
    error_detail: str | None = None


_STATUS_BY_ERROR: tuple[tuple[type[AppError], int], ...] = (
    (NotFoundError, 404),
    (ValidationError, 422),
    (ConflictError, 409),
    (ConfigurationError, 503),
)

#: Merge into a route's ``responses=`` so generated clients know the shape.
PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    code: {"model": ProblemDetails, "description": HTTPStatus(code).phrase}
    for code in (401, 404, 409, 422, 503)
}


def problem(
    request: Request,
    status: int,
    *,
    title: str | None = None,
    detail: str | None = None,
    code: str | None = None,
    errors: list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
    extensions: dict[str, Any] | None = None,
) -> JSONResponse:
    extra = dict(extensions or {})
    code = code or CODE_BY_STATUS.get(status, "error")
    if code not in ERROR_CODES:
        # Every code is listed in stonks.app.error_codes (REQ-API-ERR-6).
        _log.warning("api.unlisted_error_code", code=code, path=request.url.path)
    # An error may carry its field errors as an extension (FieldError,
    # QuotaExceeded): they go in the one ``errors`` list.
    errors = [*(errors or []), *(extra.pop("errors", None) or [])] or None
    body = ProblemDetails(
        title=title or HTTPStatus(status).phrase,
        status=status,
        detail=detail,
        instance=request.url.path,
        errors=errors,
        code=code,
        **extra,
    )
    return SafeJSONResponse(
        body.model_dump(exclude_none=True),
        status_code=status,
        media_type=PROBLEM_MEDIA_TYPE,
        headers=headers,
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        # Errors may carry their own status and headers (auth: 401/403/429).
        status = next(
            (code for cls, code in _STATUS_BY_ERROR if isinstance(exc, cls)),
            getattr(exc, "http_status", 400),
        )
        headers = getattr(exc, "headers", None)
        extend = getattr(exc, "problem_extensions", None)
        extensions = extend() if callable(extend) else None
        code = getattr(exc, "code", None)
        raw = _admin_detail(request, exc)
        if raw is not None:
            extensions = {**(extensions if isinstance(extensions, dict) else {}), **raw}
        if request.method not in _SAFE_METHODS and is_refusal(code):
            await run_in_threadpool(_audit_refusal, request, str(code), status)
        return problem(
            request,
            status,
            title=exc.title,
            detail=str(exc),
            code=code,
            headers=headers,
            extensions=extensions if isinstance(extensions, dict) else None,
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else None
        headers = dict(exc.headers) if exc.headers is not None else None
        return problem(request, exc.status_code, detail=detail, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"loc": list(e.get("loc", ())), "msg": str(e.get("msg", "")), "type": e.get("type")}
            for e in exc.errors()
        ]
        return problem(
            request, 422, title="Invalid request", detail="validation failed", errors=errors
        )

    @app.exception_handler(LakeLocked)
    async def _lake_locked(request: Request, exc: LakeLocked) -> JSONResponse:
        return _lake_busy_problem(request)

    @app.exception_handler(LakeIOError)
    async def _lake_io(request: Request, exc: Exception) -> JSONResponse:
        if is_lock_conflict(exc):
            return _lake_busy_problem(request)
        raise exc  # any other IO error is a real failure: the handler below

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        if _lake_busy(exc):
            return _lake_busy_problem(request)
        # Never echo internals (paths, SQL, credentials) to the client, and
        # scrub the configured credentials from the log line too.
        _log.error(
            "api.unhandled_error",
            path=request.url.path,
            error=redact_secrets(str(exc), _configured_secrets(request)),
            error_type=type(exc).__name__,
        )
        return problem(request, 500, detail="internal server error")


def _lake_busy_problem(request: Request) -> JSONResponse:
    """503 ``lake_busy`` with ``Retry-After``: DuckDB allows one writing
    process per lake file and another one holds it. Busy, not broken
    (REQ-API-ERR-9)."""
    _log.warning("api.lake_busy", path=request.url.path)
    return problem(
        request,
        503,
        title="Service Unavailable",
        detail="the market data store is busy with another write, try again shortly",
        code="lake_busy",
        headers={"Retry-After": str(LAKE_BUSY_RETRY_AFTER)},
    )


def _lake_busy(exc: BaseException) -> bool:
    """True when ``exc``, or an error it was raised from, is the lake's
    writer lock held by another process."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, LakeLocked) or is_lock_conflict(current):
            return True
        current = current.__cause__ or current.__context__
    return False


def _admin_detail(request: Request, exc: AppError) -> dict[str, str] | None:
    """``error_detail`` with the raw error for a signed-in admin, ``None``
    for everyone else (REQ-STRAT-XC-2)."""
    principal = getattr(request.state, "principal", None)
    if exc.admin_detail is None or principal is None or not sees_all(principal):
        return None
    return {"error_detail": redact_secrets(exc.admin_detail, _configured_secrets(request))}


def _audit_refusal(request: Request, code: str, status: int) -> None:
    """One ``request.refused`` audit row for a write refused on purpose
    (REQ-API-WRITE-11), so the history shows attempts, not only successes.
    A failed audit write is logged and never masks the refusal."""
    from stonks.accounts.audit import AuditLog
    from stonks.api.deps import client_ip

    services = getattr(request.app.state, "services", None)
    if services is None:
        return
    principal = getattr(request.state, "principal", None)
    actor = getattr(principal, "actor", None) or "anonymous"
    route = request.scope.get("route")
    path = getattr(route, "path", request.url.path)
    try:
        with services.context.state() as state:
            AuditLog(state).record(
                actor,
                "request.refused",
                "route",
                f"{request.method} {path}",
                details={"code": code, "status": status},
                ip=client_ip(request),
            )
    except Exception as exc:
        _log.warning("api.refusal_audit_failed", code=code, error=type(exc).__name__)


def _configured_secrets(request: Request) -> list[str]:
    services = getattr(request.app.state, "services", None)
    if services is None:
        return []
    try:
        return list(services.runner.secrets())
    except Exception:  # a broken secrets hook must not mask the original error
        return []
