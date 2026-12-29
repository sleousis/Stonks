"""The app's last log lines for admins in a signed-in browser
(REQ-OPS-OBS-8, docs/operations.md)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.log_view import MAX_LOG_LINES, AppLogsView, LogLevel
from stonks.auth import Permission

router = APIRouter(route_class=SafeJSONRoute, tags=["operations"], responses=PROBLEM_RESPONSES)


@router.get(
    "/api/ops/logs",
    response_model=AppLogsView,
    operation_id="getAppLogs",
    summary="The app's last log lines, redacted",
    dependencies=needs(Permission.PLATFORM_READ),
)
def get_app_logs(
    services: ServicesDep,
    principal: PrincipalDep,
    level: Annotated[LogLevel | None, Query(description="this level and above")] = None,
    run_id: Annotated[
        str | None,
        Query(max_length=120, description="a run, tick, job or request id, in full"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LOG_LINES)] = MAX_LOG_LINES,
) -> AppLogsView:
    """Newest first, since the app started. Secrets, emails and chat ids
    are replaced by ``***``. Admins in a signed-in browser only, never an
    API token."""
    return services.logs.read(principal, level=level, run_id=run_id, limit=limit)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
