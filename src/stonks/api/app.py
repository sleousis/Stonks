"""FastAPI app factory for the Stonks REST API.

Only this package imports FastAPI/Starlette; routes are thin adapters over
:mod:`stonks.app` services. Route functions that touch the lake or state
are plain ``def`` so FastAPI runs them in its threadpool instead of
blocking the event loop.
"""

from __future__ import annotations

import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import anyio
from anyio import to_thread
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stonks.access_alerts.watch import AccessWatch
from stonks.api.audit_trail import AuditTrailMiddleware
from stonks.api.csp import SecurityHeadersMiddleware
from stonks.api.deadline import DeadlineMiddleware
from stonks.api.deprecation import DeprecationMiddleware
from stonks.api.deps import (
    CSRF_HEADER,
    MetricsAccessConfig,
    authorize,
    authorize_metrics,
    authorize_stream,
    require_token,
    route_permissions,
)
from stonks.api.errors import PROBLEM_MEDIA_TYPE, install_error_handlers
from stonks.api.etag import ConditionalGetMiddleware
from stonks.api.idempotency import IdempotencyMiddleware
from stonks.api.limits import BodyLimitMiddleware, PersonSlots, RateCeiling
from stonks.api.mounts import AuthGroup
from stonks.api.request_log import RequestLogMiddleware
from stonks.api.routers import MOUNTS as ROUTER_MOUNTS
from stonks.api.routers.health import _version
from stonks.api.routers.jobs import JobEvent
from stonks.api.safe_json import SafeJSONRoute
from stonks.api.startup import StartupGate, StartupGateMiddleware
from stonks.api.static import mount_spa
from stonks.app import stream_host
from stonks.app.console_events import SharedVersions
from stonks.app.context import AppContext, SourceFactory
from stonks.app.drain import exit_hook_set
from stonks.app.error_codes import catalog as error_catalog
from stonks.app.idempotency import IdempotencyStore
from stonks.app.services import Services
from stonks.app.session_end import install_session_end
from stonks.app.signal_drain import app_drain_port, set_drain_port
from stonks.config import Settings
from stonks.logging import REQUEST_ID_HEADER, get_logger
from stonks.ops.clock_check import start_clock_check
from stonks.ops.wake import WakeKeeper, start_wake_keeper

_log = get_logger("stonks.api")

_LOOPBACK_HOSTS = ["localhost", "127.0.0.1", "::1", "[::1]"]
#: The API should be ready this soon after it starts, on the full lake too.
#: The deployer's health gate refuses a release that takes longer.
START_BUDGET_SECONDS = 60.0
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

    gate = StartupGate()
    #: The wake keeper start_up made, for the shutdown.
    keepers: list[WakeKeeper] = []

    # Sign-ups, failed sign-ins and 429 answers spiking (REQ-QUAL-OBS-7).
    access_watch = AccessWatch(
        svc.context.settings.state.path,
        lambda: svc.context.settings.access_alerts,
        limited=lambda since, until: svc.http_metrics.limited_between(
            since.timestamp(), until.timestamp()
        ),
    )

    def start_up() -> None:
        """The slow part of a start, on the gate's thread: the app already
        answers its liveness probe (REQ-QUAL-RES-1)."""
        began = time.perf_counter()
        # A lake file that does not open must fail a rehearsal, never a start.
        svc.start(need_lake=rehearsal_mode())
        # How long the stores took to migrate and open (REQ-API-OPS-8).
        svc.start_seconds = time.perf_counter() - began
        if svc.start_seconds > START_BUDGET_SECONDS:
            _log.warning(
                "api.start_slow",
                seconds=round(svc.start_seconds, 1),
                budget_seconds=START_BUDGET_SECONDS,
            )
        if rehearsal_mode():
            # The deployer's rehearsal on a scratch copy (REQ-OPS-CD-17): no
            # scheduler, bot, delivery, backfill or job resumes, so nothing
            # reaches a broker, a chat or a vendor.
            _log.info("api.rehearsal_mode")
            return
        # Intraday portfolios trade on a thread of this process, on the
        # app's own prices, unless [engine] run_in_app is off. Before the
        # scheduler, whose first job may be engine_start.
        svc.engine_host.start_hosted()
        # Hosts the scheduler loop when [scheduler].backend resolves to
        # in_process; a no-op otherwise.
        svc.schedule.start_hosted()
        if svc.schedule.handle is not None:
            # The process that runs the jobs keeps a local PC awake in
            # market hours (REQ-OPS-DEP-20). A no-op off Windows.
            keeper = start_wake_keeper(svc.context.settings)
            if keeper is not None:
                keepers.append(keeper)
        # The Telegram bot polls when [telegram].enabled and the token is set.
        svc.telegram.start_hosted()
        # The full backfill when [ingest.backfill] run_in_app (and
        # auto_start, or it was running when the app stopped).
        svc.backfill.start_hosted()
        # Live prices when [streaming] enabled and run_in_app.
        if stream_host.SERVE_STREAM_ENABLED:
            svc.stream_host.start_hosted()
        # Ends the jobs of lab workers that are gone.
        svc.lab_workers.start_hosted()
        # Held, parked and queued jobs start after the app serves (CD-57).
        svc.drain.resume_after_start()
        access_watch.start()
        # Is the server clock right (REQ-OPS-DEP-22): asked on a helper
        # thread, so a start never waits on the network.
        health_cfg = svc.context.settings.production.health
        start_clock_check(health_cfg.clock_server, health_cfg.max_clock_skew_seconds)

    async def run_chat(stop: anyio.Event) -> None:
        """The agentic chat's turns run here, not in the requests (D2). It
        reads the migrated state, so it starts after the work, and the gate
        opens once it runs."""
        if not await gate.work_finished(stop) or gate.failed:
            gate.settle()
            return
        try:
            async with svc.assistant_chat.serve():
                gate.mark_ready()
                await stop.wait()
        except Exception as exc:
            gate.fail(f"{type(exc).__name__}: {exc}")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        sys.setswitchinterval(svc.context.settings.api.switch_interval_ms / 1000)
        gate.begin(start_up)
        # A stop signal (docker stop) drains through this port (REQ-OPS-DEP-32).
        set_drain_port(app_drain_port(svc))
        if exit_hook_set():
            # Windows shutdown, restart or sign-out: a fast drain (CD-61).
            install_session_end(svc.drain, svc.context.settings)
        _log.info("api.started", host=cfg.host, port=cfg.port)
        if cfg.token is not None:
            # REQ-ACCT-TOK-10: the shared token is accepted only with this
            # warning, and stops after its last version.
            _log.warning(
                "auth.legacy_token_configured",
                accepted=svc.auth.legacy_token_accepted(),
                last_version=settings.auth.legacy_token_last_version,
                detail="STONKS_API_TOKEN is deprecated. Switch every client to a "
                "personal API token (stk_...)",
            )
        stop = anyio.Event()
        try:
            async with anyio.create_task_group() as tg:
                tg.start_soon(run_chat, stop)
                try:
                    yield
                finally:
                    stop.set()
        finally:
            set_drain_port(None)
            # A start still running finishes before anything stops.
            await to_thread.run_sync(gate.join)
            # Stop the loop first (it waits for a running job), so no new
            # job is submitted to a runner that is shutting down.
            svc.schedule.stop_hosted()
            while keepers:
                keepers.pop().stop()
            access_watch.stop()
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
    app.state.startup = gate
    app.state.access_watch = access_watch
    svc.asgi_app = app
    app.state.sse_poll_seconds = sse_poll_seconds
    app.state.console_versions = SharedVersions()
    app.state.metrics_access = MetricsAccessConfig()
    # The one safety ceiling per credential (stonks.api.limits) and the kept
    # answers of POSTs with an Idempotency-Key (stonks.app.idempotency).
    app.state.rate_ceiling = RateCeiling()
    # Books work in flight per person (REQ-BOOKS-LIM-2).
    app.state.person_slots = PersonSlots()
    app.state.idempotency = IdempotencyStore(
        lambda: svc.context.settings.state.path,
        hours=lambda: svc.context.settings.api.idempotency_hours,
    )

    install_error_handlers(app)
    # Routers are discovered from stonks.api.routers (REQ-API-CORE-11). Each
    # declares its auth group, and the group picks the auth dependency.
    guards: dict[AuthGroup, list[Any]] = {
        "public": [],
        "api": [Depends(authorize)],
        "token": [Depends(require_token)],
        "stream": [Depends(authorize_stream)],
        "metrics": [Depends(authorize_metrics)],
    }
    for mount in ROUTER_MOUNTS:
        app.include_router(mount.router, dependencies=guards[mount.group])
    if cfg.ui_dist.is_dir():
        mount_spa(app, cfg.ui_dist)
    _install_openapi_postprocessing(app)

    # Middleware: last added runs first. Security headers wrap everything,
    # then the host check (DNS-rebinding guard for the open-on-loopback
    # reads), then CORS, then logging, then the body cap, then the time
    # budget, then the Idempotency-Key replay, then the audit trail, then
    # the deprecation headers closest to the routes (they read the matched
    # route from the scope).
    # Innermost: ETag and 304 on JSON reads (REQ-API-MOB-3).
    app.add_middleware(ConditionalGetMiddleware)
    app.add_middleware(DeprecationMiddleware)
    app.add_middleware(AuditTrailMiddleware)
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
    app.add_middleware(RequestLogMiddleware, metrics=svc.http_metrics)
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
    # Inside the host check: the probes answer while the app starts, the
    # rest waits, and nothing but health answers before setup.
    app.add_middleware(
        StartupGateMiddleware,
        gate=gate,
        wait_seconds=lambda: svc.context.settings.api.startup_wait_seconds,
        configured=lambda: _configured(app, svc),
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=sorted(set(allowed)))
    # Outermost, so every response gets the CSP and the basic security
    # headers, the host check's 400 too (stonks.api.csp).
    app.add_middleware(
        SecurityHeadersMiddleware,
        captcha=lambda: svc.context.settings.accounts.signup.captcha,
    )
    return app


def _configured(app: FastAPI, svc: Services) -> bool:
    """Someone can sign in (REQ-API-CORE-19). The dev profile's open
    loopback reads need nobody, so it counts as set up."""
    if svc.context.settings.api.open_reads_on_loopback:
        return True
    auth = getattr(app.state, "auth", None) or svc.auth
    return auth.is_configured()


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
