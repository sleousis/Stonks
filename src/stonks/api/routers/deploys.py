"""Automatic deploys on the home PC (docs/design/auto-deploy.md section 8).

Admins read the Deploys view and drop Pause, Resume, Deploy now and Roll
back into the deployer's inbox; each writes an audit row. Roll back
restarts the app on the previous release, so it needs a fresh second
factor. Every signed-in person can read the running version (the console
footer and the Health page). The deployer's machine token (``deploy.agent``)
reads the readiness, posts notices and audit records, and reads the admin
roster for app-down alerts. No person holds that permission."""

from __future__ import annotations

from fastapi import APIRouter, status
from pydantic import BaseModel

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.backups import BACKUP_JOB, PREPARE_JOB, VerifyView
from stonks.app.deploys import (
    AuditResult,
    BannerView,
    DeployCommand,
    DeployCommandBody,
    DeploysView,
    NoticeResult,
    RollbackBody,
    VersionView,
)
from stonks.app.errors import ValidationError
from stonks.app.jobs import Job
from stonks.app.serialize import UtcDatetime
from stonks.auth import Permission
from stonks.autodeploy.contract import (
    BannerRequest,
    DeployAuditRecord,
    DeployNotice,
    Readiness,
    Roster,
)

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/deploys",
    tags=["deploys"],
    responses=PROBLEM_RESPONSES,
)
#: The deployer's own calls, under the design's ``/api/deploy`` prefix.
agent_router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/deploy",
    tags=["deploys"],
    responses=PROBLEM_RESPONSES,
)


@router.get(
    "/version",
    response_model=VersionView,
    operation_id="getAppVersion",
    dependencies=needs(Permission.READ),
)
def get_app_version(services: ServicesDep, principal: PrincipalDep) -> VersionView:
    """The version this server runs: the package version and, when known,
    the commit and pull request it was built from. Admins also read the
    data folder (REQ-OPS-DEP-19)."""
    return services.deploys.version(principal)


@router.get(
    "",
    response_model=DeploysView,
    operation_id="getDeploys",
    dependencies=needs(Permission.DEPLOY_MANAGE),
)
def get_deploys(services: ServicesDep, principal: PrincipalDep) -> DeploysView:
    """The running release, what the deployer is doing or waiting for, the
    last 50 deploys, the DORA figures for 30 days, recent commands and
    whether Roll back is possible. ``enabled`` is false (with a ``note``)
    while ``[deploy] home`` is not set."""
    return services.deploys.overview(principal)


@router.post(
    "/commands",
    response_model=DeployCommand,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="sendDeployCommand",
    dependencies=needs(Permission.DEPLOY_MANAGE),
)
def send_deploy_command(
    body: DeployCommandBody, services: ServicesDep, principal: PrincipalDep
) -> DeployCommand:
    """Pause or resume automatic updates, or deploy the newest green commit
    now (it skips the quiet period but still drains and waits for lab
    runs). The deployer picks the command up within a minute; its outcome
    shows in the Deploys view. 409 while an update runs (Deploy now) or
    when updates are off."""
    return services.deploys.command(principal, body)


@router.post(
    "/rollback",
    response_model=DeployCommand,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="rollbackDeploy",
    dependencies=needs(Permission.DEPLOY_ROLLBACK),
)
def rollback_deploy(
    body: RollbackBody, services: ServicesDep, principal: PrincipalDep
) -> DeployCommand:
    """Go back to the previous release through the normal drain. Needs a
    fresh second factor. 409 when the running release changed the database
    since (a restore on the PC is needed then) or an update runs."""
    return services.deploys.rollback(principal, body)


@agent_router.post(
    "/notice",
    response_model=NoticeResult,
    operation_id="postDeployNotice",
    dependencies=needs(Permission.DEPLOY_AGENT),
)
def post_deploy_notice(
    body: DeployNotice, services: ServicesDep, principal: PrincipalDep
) -> NoticeResult:
    """Send a deploy notice (started, done, deferred, ...) to every admin as
    the ``deploy`` category, once per deploy and kind. With
    ``telegram_sent`` (the deployer sent it while the app was down) the app
    delivers push and the feed only."""
    return services.deploys.notice(principal, body)


@agent_router.post(
    "/audit",
    response_model=AuditResult,
    operation_id="postDeployAudit",
    dependencies=needs(Permission.DEPLOY_AGENT),
)
def post_deploy_audit(
    body: DeployAuditRecord, services: ServicesDep, principal: PrincipalDep
) -> AuditResult:
    """Write an admin command run on the PC while the app was down (restore
    and roll back) to the audit log, once per record."""
    return services.deploys.record_audit(principal, body)


@agent_router.get(
    "/roster",
    response_model=Roster,
    operation_id="getDeployRoster",
    dependencies=needs(Permission.DEPLOY_AGENT),
)
def get_deploy_roster(services: ServicesDep, principal: PrincipalDep) -> Roster:
    """Admins' linked Telegram chats, which the deployer caches to alert
    while the app is down."""
    return services.deploys.roster(principal)


@router.get(
    "/banner",
    response_model=BannerView | None,
    operation_id="getDeployBanner",
    dependencies=needs(Permission.READ),
)
def get_deploy_banner(services: ServicesDep) -> BannerView | None:
    """ "Stonks is updating", while an update is about to restart the app
    (null otherwise)."""
    return services.deploys.banner()


@agent_router.get(
    "/readiness",
    response_model=Readiness,
    operation_id="getDeployReadiness",
    dependencies=needs(Permission.DEPLOY_AGENT),
)
def get_deploy_readiness(services: ServicesDep) -> Readiness:
    """For the deploy machine token only. Whether the app can restart now: the running sha, what blocks (a
    trading run due, long jobs), the next trading fire, the migrations both
    stores applied and the drain."""
    return services.drain.readiness()


@agent_router.post(
    "/banner",
    response_model=BannerView,
    operation_id="setDeployBanner",
    dependencies=needs(Permission.APP_RESTART),
)
def set_deploy_banner(
    body: BannerRequest, services: ServicesDep, principal: PrincipalDep
) -> BannerView:
    """Show "Stonks is updating" to signed-in users before the swap."""
    return services.deploys.set_banner(principal, body)


class DeployBackupView(BaseModel):
    id: str
    status: str
    backup_id: str | None = None
    error: str | None = None
    #: When the job last got further. The deployer gives up on a job that
    #: stands still, not on one that takes long.
    progress_at: UtcDatetime | None = None


@agent_router.post(
    "/backup/prepare",
    response_model=DeployBackupView,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="prepareDeployBackup",
    dependencies=needs(Permission.APP_RESTART),
)
def prepare_deploy_backup(services: ServicesDep) -> DeployBackupView:
    """Get the slow part of the next backup done while the app still works,
    before an update drains it. Poll ``GET /api/deploy/backup/{id}``."""
    return _backup_view(services.backups.submit_prepare())


def _backup_view(job: Job) -> DeployBackupView:
    done = job.status == "succeeded"
    return DeployBackupView(
        id=job.id,
        status=job.status,
        backup_id=(job.result or {}).get("backup_id") if done else None,
        error=job.error,
        progress_at=job.updated_at or job.started_at,
    )


@agent_router.post(
    "/backup",
    response_model=DeployBackupView,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="startDeployBackup",
    dependencies=needs(Permission.APP_RESTART),
)
def start_deploy_backup(services: ServicesDep, principal: PrincipalDep) -> DeployBackupView:
    """The backup an update takes before the swap: the one job a drained
    app still starts."""
    job = services.backups.submit(owner_id=None, during_drain=True, actor=principal.actor)
    return _backup_view(job)


@agent_router.get(
    "/backup/{job_id}",
    response_model=DeployBackupView,
    operation_id="getDeployBackup",
    dependencies=needs(Permission.APP_RESTART),
)
def get_deploy_backup(job_id: str, services: ServicesDep) -> DeployBackupView:
    """The update's backup job, or its preparation; asking keeps a drained
    app drained while it runs."""
    services.drain.renew()
    job = services.runner.store.get(job_id)
    if job.kind not in (BACKUP_JOB, PREPARE_JOB):
        raise ValidationError(f"{job_id} is not a backup job")
    return _backup_view(job)


@agent_router.post(
    "/backup/{job_id}/verify",
    response_model=VerifyView,
    operation_id="verifyDeployBackup",
    dependencies=needs(Permission.APP_RESTART),
)
def verify_deploy_backup(job_id: str, services: ServicesDep, principal: PrincipalDep) -> VerifyView:
    """Whether the update's backup is verified. Its job checks checksums,
    sizes, schema versions and row counts before it stores the backup, and
    fails otherwise, so this answers at once."""
    services.drain.renew()
    job = services.runner.store.get(job_id)
    backup_id = (job.result or {}).get("backup_id") if job.status == "succeeded" else None
    if job.kind != BACKUP_JOB or not backup_id:
        raise ValidationError(f"{job_id} is not a finished backup job")
    return services.backups.confirm(str(backup_id), actor=principal.actor)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (
    Mount(router),
    Mount(agent_router),
)
