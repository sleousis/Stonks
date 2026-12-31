"""Screen alerts (roadmap 23.17): a saved screen that runs on a schedule
and notifies you about names that newly match, through your notification
channels. Notify only. Another person's screen is a 404, admins included."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Path, Query, Response
from pydantic import BaseModel, ConfigDict

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.jobs import Job
from stonks.app.pagination import Page, page_of
from stonks.app.screen_alerts import (
    SCREEN_ALERTS_JOB,
    ScreenAlertEventView,
    ScreenAlertRunView,
    ScreenAlertSet,
    ScreenAlertView,
)
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/screener",
    tags=["screener"],
    responses=PROBLEM_RESPONSES,
)

ScreenId = Annotated[str, Path(max_length=64)]


class ScreenAlertRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: date | None = None


@router.get("/alerts", response_model=Page[ScreenAlertView], operation_id="listScreenAlerts")
def list_screen_alerts(
    services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[ScreenAlertView]:
    """Your screen alerts, oldest first, with the last day each ran."""
    return page_of(services.screen_alerts.list(principal), page)


@router.get(
    "/alerts/events",
    response_model=Page[ScreenAlertEventView],
    operation_id="listScreenAlertEvents",
)
def list_screen_alert_events(
    services: ServicesDep,
    principal: PrincipalDep,
    page: PageDep,
    screen_id: Annotated[str | None, Query(max_length=64)] = None,
) -> Page[ScreenAlertEventView]:
    """When your screens found new names, or names dropped out of one that
    reports it, newest first."""
    return services.screen_alerts.events(
        principal, screen_id=screen_id, limit=page.limit, offset=page.offset
    )


@router.post(
    "/alerts/evaluate",
    **JOB_CREATED,
    operation_id="evaluateScreenAlerts",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def evaluate_screen_alerts(
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
    body: ScreenAlertRunRequest | None = None,
) -> Job:
    """Queue a run of every due screen alert of every person (the scheduler
    does this after each price ingest). One slow screen is cut off and
    recorded as an error on its alert. Read the counts at
    ``GET /api/screener/alerts/runs/{job_id}/result``."""
    return accepted(
        services.screen_alerts.submit(principal, body.as_of if body else None), response
    )


@router.get(
    "/alerts/runs/{job_id}/result",
    response_model=ScreenAlertRunView,
    operation_id="getScreenAlertRunResult",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def get_screen_alert_run_result(
    job_id: Annotated[str, Path(max_length=64)], services: ServicesDep, principal: PrincipalDep
) -> ScreenAlertRunView:
    """The counts of a finished alert run (409 until it has succeeded)."""
    return services.jobs.typed_result(job_id, SCREEN_ALERTS_JOB, ScreenAlertRunView, principal)


@router.get(
    "/screens/{screen_id}/alert", response_model=ScreenAlertView, operation_id="getScreenAlert"
)
def get_screen_alert(
    screen_id: ScreenId, services: ServicesDep, principal: PrincipalDep
) -> ScreenAlertView:
    """The alert on one of your saved screens (404 when it has none)."""
    return services.screen_alerts.get(principal, screen_id)


@router.put(
    "/screens/{screen_id}/alert",
    response_model=ScreenAlertView,
    operation_id="setScreenAlert",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def set_screen_alert(
    screen_id: ScreenId, body: ScreenAlertSet, services: ServicesDep, principal: PrincipalDep
) -> ScreenAlertView:
    """Turn the alert on for a saved screen, daily or weekly, or change it.
    The first run stores the matches and sends nothing."""
    return services.screen_alerts.set(principal, screen_id, body)


@router.delete(
    "/screens/{screen_id}/alert",
    status_code=204,
    response_class=Response,
    operation_id="deleteScreenAlert",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def delete_screen_alert(
    screen_id: ScreenId, services: ServicesDep, principal: PrincipalDep
) -> Response:
    """Remove the alert (the screen stays)."""
    services.screen_alerts.delete(principal, screen_id)
    return Response(status_code=204)


@router.post(
    "/screens/{screen_id}/alert/restore",
    response_model=ScreenAlertView,
    operation_id="restoreScreenAlert",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def restore_screen_alert(
    screen_id: ScreenId, services: ServicesDep, principal: PrincipalDep
) -> ScreenAlertView:
    """Undo a removed alert within 15 minutes: it still knows the names it
    found. 404 when there is nothing to undo."""
    return services.screen_alerts.restore(principal, screen_id)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
