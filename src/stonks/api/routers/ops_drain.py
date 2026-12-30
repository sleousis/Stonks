"""Prepare for restart: the graceful drain (docs/design/auto-deploy.md
section 12). Admins use it from the console; the deployer uses it with its
machine token. Nothing here kills a process: a drained app exits by itself
through its normal shutdown, with exit code 75."""

from __future__ import annotations

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, ConfigDict, Field

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.drain import DrainRefused
from stonks.app.errors import ConflictError
from stonks.auth import Permission
from stonks.auth.policy import require
from stonks.autodeploy.contract import DrainRequest, DrainStatus, ResumeReport

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/ops/drain",
    tags=["operations"],
    responses=PROBLEM_RESPONSES,
)


class DrainStartBody(DrainRequest):
    #: A restart: once drained the app exits by itself and its launcher
    #: starts it again. Without it the app only prepares and waits.
    exit_when_drained: bool = False


class DrainCancelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="", max_length=300)


class DrainReleaseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deploy_id: str | None = Field(default=None, max_length=100)


class DrainForceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=300)
    #: Type ``FORCE RESTART`` exactly.
    confirmation: str = Field(max_length=40)


@router.get(
    "",
    response_model=DrainStatus,
    operation_id="getDrain",
    dependencies=needs(Permission.APP_RESTART),
    responses={204: {"description": "No drain yet"}},
)
def get_drain(services: ServicesDep) -> DrainStatus | Response:
    """The drain now, with what it waits for, holds and parked; or the
    last one. 204 when the app never drained."""
    current = services.drain.status()
    if current is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return current


@router.post(
    "",
    response_model=DrainStatus,
    operation_id="startDrain",
    dependencies=needs(Permission.APP_RESTART),
)
def start_drain(
    body: DrainStartBody, services: ServicesDep, principal: PrincipalDep
) -> DrainStatus:
    """Prepare for restart: new jobs are held, running work goes to a safe
    point, the scheduler starts nothing new. 409 with the blockers when a
    trading run, a submit window, the engine or a restore holds now. With
    ``exit_when_drained`` it is a restart: the app exits by itself once
    drained, and its launcher starts it again. An admin may drain past the
    blockers with ``override_reason`` (audited), but a deploy agent token
    may not."""
    if (body.override_reason or "").strip():
        require(principal, Permission.DEPLOY_MANAGE)
    try:
        return services.drain.start(
            body, actor=principal.actor, exit_when_drained=body.exit_when_drained
        )
    except DrainRefused as exc:
        raise _Refused(str(exc), exc.status) from None


@router.post(
    "/cancel",
    response_model=DrainStatus,
    operation_id="cancelDrain",
    dependencies=needs(Permission.APP_RESTART),
)
def cancel_drain(body: DrainCancelBody, services: ServicesDep) -> DrainStatus:
    """Lift the drain: held jobs start now. 409 once the app is exiting."""
    return services.drain.cancel(body.reason or "cancelled")


@router.post(
    "/exit",
    response_model=DrainStatus,
    operation_id="exitDrained",
    dependencies=needs(Permission.APP_RESTART),
)
def exit_drained(services: ServicesDep) -> DrainStatus:
    """Only when drained: the app leaves through its normal shutdown and
    its launcher starts it again (exit code 75)."""
    return services.drain.exit()


@router.post(
    "/force",
    response_model=DrainStatus,
    operation_id="forceDrain",
    dependencies=needs(Permission.APP_RESTART),
)
def force_drain(
    body: DrainForceBody, services: ServicesDep, principal: PrincipalDep
) -> DrainStatus:
    """Force a drain that waits on long jobs: they park at their next
    checkpoint or are asked to stop; after a minute the app exits and its
    launcher starts it again. Refused while a trading run, a submit window or the engine runs."""
    return services.drain.force(body.reason, body.confirmation, actor=principal.actor)


@router.post(
    "/release",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="releaseDrain",
    dependencies=needs(Permission.APP_RESTART),
)
def release_drain(body: DrainReleaseBody, services: ServicesDep) -> Response:
    """The deployer's gate passed: held and parked work resumes now."""
    services.drain.release(body.deploy_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/resume-report",
    response_model=ResumeReport,
    operation_id="getDrainResumeReport",
    dependencies=needs(Permission.APP_RESTART),
    responses={204: {"description": "Nothing was paused"}},
)
def get_resume_report(services: ServicesDep) -> ResumeReport | Response:
    """What the last drain paused and what resumed after the start."""
    report = services.drain.resume_report()
    if report is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return report


class _Refused(ConflictError):
    def __init__(self, message: str, drain: DrainStatus) -> None:
        super().__init__(message)
        self.drain = drain

    def problem_extensions(self) -> dict:
        return {"drain": self.drain.model_dump(mode="json")}


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
