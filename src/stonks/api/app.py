"""FastAPI app factory for the Stonks REST API.

Only this package imports FastAPI/Starlette; routes are thin adapters over
:mod:`stonks.app` services. Route functions that touch the lake or state
are plain ``def`` so FastAPI runs them in its threadpool instead of
blocking the event loop.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stonks.api.csp import SecurityHeadersMiddleware
from stonks.api.deadline import DeadlineMiddleware
from stonks.api.deps import (
    CSRF_HEADER,
    LEGACY_CREDENTIAL_FLAG,
    LEGACY_WARNING,
    MetricsAccessConfig,
    authorize,
    authorize_metrics,
    authorize_stream,
    require_token,
    route_permissions,
)
from stonks.api.errors import PROBLEM_MEDIA_TYPE, install_error_handlers
from stonks.api.idempotency import IdempotencyMiddleware
from stonks.api.limits import BodyLimitMiddleware, RateCeiling
from stonks.api.routers import (
    API_ROUTERS,
    METRICS_ROUTERS,
    PUBLIC_ROUTERS,
    STREAM_ROUTERS,
    TOKEN_ROUTERS,
)
from stonks.api.routers.health import _version
from stonks.api.routers.jobs import JobEvent
from stonks.api.safe_json import SafeJSONRoute
from stonks.api.static import mount_spa
from stonks.app.context import AppContext, SourceFactory
from stonks.app.error_codes import catalog as error_catalog
from stonks.app.idempotency import IdempotencyStore
from stonks.app.services import Services
from stonks.app.signal_drain import app_drain_port, set_drain_port
from stonks.config import Settings
from stonks.logging import REQUEST_ID_HEADER, get_logger

_log = get_logger("stonks.api")

_LOOPBACK_HOSTS = ["localhost", "127.0.0.1", "::1", "[::1]"]
#: Bind addresses that are not a host name a client would send.
_WILDCARD_BINDS = frozenset({"0.0.0.0", "::", "[::]", ""})


def create_app(
    settings: Settings,
    *,
    services: Services | None = None,
    source_factory: SourceFactory | None = None,
    sse_poll_seconds: float = 0.5,
) -> FastAPI:
    svc = services or Services.create(AppContext(settings, source_factory=source_factory))
    cfg = settings.api

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        svc.start()
        if rehearsal_mode():
            # The deployer's rehearsal on a scratch copy (REQ-OPS-CD-17): no
            # scheduler, bot, delivery, backfill or job resumes, so nothing
            # reaches a broker, a chat or a vendor.
            _log.info("api.rehearsal_mode")
        else:
            # Hosts the scheduler loop when [scheduler].backend resolves to
            # in_process; a no-op otherwise.
            svc.schedule.start_hosted()
            # The Telegram bot polls when [telegram].enabled and the token is set.
            svc.telegram.start_hosted()
            # The full backfill when [ingest.backfill] run_in_app (and
            # auto_start, or it was running when the app stopped).
            svc.backfill.start_hosted()
            # Held, parked and queued jobs start after the app serves (CD-57).
            svc.drain.resume_after_start()
        # A stop signal (docker stop) drains through this port (REQ-OPS-DEP-32).
        set_drain_port(app_drain_port(svc))
        _log.info("api.started", host=cfg.host, port=cfg.port)
        try:
            # The agentic chat's turns run here, not in the requests (D2).
            async with svc.assistant_chat.serve():
                yield
        finally:
            set_drain_port(None)
            # Stop the loop first (it waits for a running job), so no new
            # job is submitted to a runner that is shutting down.
            svc.schedule.stop_hosted()
            svc.telegram.stop_hosted()
            # Queued jobs stay queued (held) and start after the next start;
            # running lab runs park at their next trial. wait=False only
            # returns early: the interpreter still joins running workers
            # (ticks, ingests) at exit. Use Prepare for restart (the drain)
            # so nothing runs at this point; a hard kill still marks a
            # running job failed at the next start.
            svc.shutdown(wait=False)
            _log.info("api.stopped")

    app = FastAPI(
        title="Stonks API",
        version=_version(),
        description="Research + trading system: portfolio, strategies, market data, "
        "lab runs and background jobs.",
        lifespan=lifespan,
    )
    # Strict JSON: NaN and Infinity become null (REQ-API-CORE-15).
    app.router.route_class = SafeJSONRoute
    app.state.services = svc
    svc.asgi_app = app
    app.state.sse_poll_seconds = sse_poll_seconds
    app.state.metrics_access = MetricsAccessConfig()
    # The one safety ceiling per credential (stonks.api.limits) and the kept
    # answers of POSTs with an Idempotency-Key (stonks.app.idempotency).
    app.state.rate_ceiling = RateCeiling()
    app.state.idempotency = IdempotencyStore(
        lambda: svc.context.settings.state.path,
        hours=lambda: svc.context.settings.api.idempotency_hours,
    )

    install_error_handlers(app)
    for router in PUBLIC_ROUTERS:
        app.include_router(router)
    for router in API_ROUTERS:
        app.include_router(router, dependencies=[Depends(authorize)])
    for router in TOKEN_ROUTERS:
        app.include_router(router, dependencies=[Depends(require_token)])
    for router in STREAM_ROUTERS:
        app.include_router(router, dependencies=[Depends(authorize_stream)])
    for router in METRICS_ROUTERS:
        app.include_router(router, dependencies=[Depends(authorize_metrics)])
    if cfg.ui_dist.is_dir():
        mount_spa(app, cfg.ui_dist)
    _install_openapi_postprocessing(app)

    # Middleware: last added runs first. Security headers wrap everything,
    # then the host check (DNS-rebinding guard for the open-on-loopback
    # reads), then CORS, then logging, then the body cap, then the time
    # budget, then the Idempotency-Key replay closest to the routes.
    app.add_middleware(IdempotencyMiddleware)
    # The time budget sits just outside the replay, so a write that runs
    # past it still records its answer for a retry (REQ-API-JOBS-9).
    app.add_middleware(
        DeadlineMiddleware,
        budget=lambda: svc.context.settings.api.request_budget_seconds,
        tracker=svc.requests,
    )

    def body_limits() -> tuple[int, int]:
        api = svc.context.settings.api
        return api.max_body_bytes, api.max_upload_bytes

    app.add_middleware(BodyLimitMiddleware, limits=body_limits)
    app.add_middleware(_RequestLogMiddleware)
    app.add_middleware(_InFlightMiddleware, tracker=svc.requests)
    # Only the Angular dev server's origin ([api].ui_origin) may call the
    # API cross-origin, with the session cookie and its CSRF header, and only
    # in the dev profile ([api].cors_ui_origin). The built console is
    # same-origin and needs no CORS at all.
    if cfg.cors_ui_origin:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[cfg.ui_origin],
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "Last-Event-ID",
                CSRF_HEADER,
                REQUEST_ID_HEADER,
            ],
        )
    allowed = [*_LOOPBACK_HOSTS, *cfg.allowed_hosts]
    if cfg.host not in _WILDCARD_BINDS:  # "0.0.0.0" binds every address, names none
        allowed.append(cfg.host)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=sorted(set(allowed)))
    # Outermost, so every response gets the CSP and the basic security
    # headers, the host check's 400 too (stonks.api.csp).
    app.add_middleware(
        SecurityHeadersMiddleware,
        captcha=lambda: svc.context.settings.accounts.signup.captcha,
    )
    return app


def _component_schema(model: type[BaseModel], schemas: dict[str, Any]) -> dict[str, Any]:
    """``model``'s response schema as a component: its nested models point at
    the components FastAPI already made (the ``-Output`` twin when a model is
    also a request body), and any it did not make are added, so every
    ``$ref`` resolves and no ``$defs`` stay nested."""
    schema = model.model_json_schema(
        ref_template="#/components/schemas/{model}", mode="serialization"
    )
    defs: dict[str, Any] = schema.pop("$defs", {})
    prefix = "#/components/schemas/"

    def target(name: str) -> str:
        if name not in schemas and f"{name}-Output" in schemas:
            return f"{name}-Output"
        return name

    def relink(node: Any) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith(prefix):
                return {**node, "$ref": prefix + target(ref[len(prefix) :])}
            return {key: relink(value) for key, value in node.items()}
        if isinstance(node, list):
            return [relink(value) for value in node]
        return node

    for name, sub in defs.items():
        if target(name) not in schemas:
            schemas[name] = relink(sub)
    return relink(schema)


def _install_openapi_postprocessing(app: FastAPI) -> None:
    """Error responses are ``application/problem+json`` whatever the route's
    success media type, and the SSE route's ``data`` payload is typed as
    :class:`JobEvent` so generated clients get a model for it."""
    base_openapi = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        spec = base_openapi()
        problem_ref = {"$ref": "#/components/schemas/ProblemDetails"}
        schemas = spec.setdefault("components", {}).setdefault("schemas", {})
        schemas["JobEvent"] = _component_schema(JobEvent, schemas)
        for item in spec.get("paths", {}).values():
            for op in item.values():
                for code, resp in op.get("responses", {}).items():
                    content = resp.get("content", {})
                    if code.isdigit() and int(code) >= 400 and content:
                        resp["content"] = {PROBLEM_MEDIA_TYPE: {"schema": problem_ref}}
                    stream = content.get("text/event-stream")
                    # Streams typed by their route (the assistant's events)
                    # keep their own schema. The job stream is typed here.
                    data = (stream or {}).get("itemSchema", {}).get("properties", {}).get("data")
                    if stream and "itemSchema" in stream and "contentSchema" not in (data or {}):
                        stream["itemSchema"]["properties"]["data"] = {
                            "contentMediaType": "application/json",
                            "contentSchema": {"$ref": "#/components/schemas/JobEvent"},
                        }
        # The permission each route checks (design section 8), for clients
        # and reviewers: ``x-permission: strategy.promote``.
        for method, path, permission in route_permissions(app.routes):
            op = spec.get("paths", {}).get(path, {}).get(method.lower())
            if op is not None:
                op["x-permission"] = permission.value
        # Every problem ``code`` with its meaning and what to do: the
        # console's copy and the docs' catalog read it (REQ-API-ERR-6).
        spec["x-error-codes"] = error_catalog()
        app.openapi_schema = spec
        return spec

    app.openapi = openapi  # type: ignore[method-assign]


def rehearsal_mode() -> bool:
    """``STONKS_REHEARSAL=1``: the deployer's rehearsal serve."""
    import os

    from stonks.autodeploy.contract import REHEARSAL_ENV

    return os.environ.get(REHEARSAL_ENV, "").strip() in ("1", "true", "yes")


class _InFlightMiddleware:
    """Counts requests in progress for the drain (REQ-OPS-CD-45). Pure ASGI;
    a response that starts as an event stream is not waited for."""

    def __init__(self, app: ASGIApp, tracker: Any) -> None:
        self.app = app
        self.tracker = tracker

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        rid = self.tracker.begin(str(scope.get("path") or ""))

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                for key, value in message.get("headers", []):
                    if key.lower() == b"content-type" and value.startswith(b"text/event-stream"):
                        self.tracker.mark_stream(rid)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            self.tracker.end(rid)


#: Ids a caller may send: plain, bounded, and safe in a log line and a header.
_REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{7,63}")


def _client_request_id(scope: Scope) -> str | None:
    """The caller's ``X-Request-ID`` when the caller is trusted, which means
    the request carried a credential that checked out (REQ-API-CORE-5).
    Anyone else's is ignored, so a stranger cannot write into the logs."""
    if scope.get("state", {}).get("principal") is None:
        return None
    name = REQUEST_ID_HEADER.lower().encode()
    sent = [value for key, value in scope.get("headers", []) if key.lower() == name]
    if len(sent) != 1:
        return None
    text = sent[0].decode("latin-1")
    return text if _REQUEST_ID.fullmatch(text) else None


class _RequestLogMiddleware:
    """One structured log line per request, under the id the answer carries
    in ``x-request-id``: the signed-in caller's own, else a new one. Pure
    ASGI (not ``BaseHTTPMiddleware``) so streamed SSE responses pass
    through untouched. Logs the path only — never headers or query strings, which
    may carry credentials."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        scope.setdefault("state", {})
        request_id: str | None = None
        started = time.perf_counter()
        status = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status, request_id
            if message["type"] == "http.response.start":
                status = message["status"]
                # Known only now: the route has resolved the caller.
                request_id = _client_request_id(scope) or uuid.uuid4().hex[:12]
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode()))
                if scope.get("state", {}).get(LEGACY_CREDENTIAL_FLAG):
                    # The shared STONKS_API_TOKEN goes at the next release
                    # (REQ-ACCT-TOK-10): every answer to it says so.
                    headers.append((b"deprecation", b"true"))
                    headers.append((b"x-stonks-warning", LEGACY_WARNING.encode()))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            _log.info(
                "api.request",
                request_id=request_id or _client_request_id(scope) or uuid.uuid4().hex[:12],
                method=scope.get("method"),
                path=scope.get("path"),
                status=status,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
