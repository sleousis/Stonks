"""Automatic deploys on the home PC (docs/design/auto-deploy.md section 8).

Admins read the Deploys view and drop Pause, Resume, Deploy now and Roll
back into the deployer's inbox; each writes an audit row. Roll back
restarts the app on the previous release, so it needs a fresh second
factor. Every signed-in person can read the running version (the console
footer and the Health page). The deployer's machine token (``deploy.agent``)
posts notices and reads the admin roster for app-down alerts."""

from __future__ import annotations

from fastapi import APIRouter, status

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.app.deploys import (
    DeployCommand,
    DeployCommandBody,
    DeploysView,
    NoticeResult,
    RollbackBody,
    VersionView,
)
from stonks.auth import Permission
from stonks.autodeploy.contract import DeployNotice, Roster

router = APIRouter(prefix="/api/deploys", tags=["deploys"], responses=PROBLEM_RESPONSES)
#: The deployer's own calls, under the design's ``/api/deploy`` prefix.
agent_router = APIRouter(prefix="/api/deploy", tags=["deploys"], responses=PROBLEM_RESPONSES)


@router.get(
    "/version",
    response_model=VersionView,
    operation_id="getAppVersion",
    dependencies=needs(Permission.READ),
)
def get_app_version(services: ServicesDep) -> VersionView:
    """The version this server runs: the package version and, when known,
    the commit and pull request it was built from."""
    return services.deploys.version()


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
