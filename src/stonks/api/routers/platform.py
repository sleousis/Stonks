"""The console's Platform tab: the native platform monitor's detail for admins
(``platform.read``: admins in a signed-in browser, never an API token).

Read only. ``GET /api/platform`` always answers 200 while the app serves:
a monitor that is not connected, silent or refusing comes back as
``reachable: false`` with a plain sentence. History and log reads answer
503 ``monitor_unavailable`` in that case.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query

from stonks.api.deps import ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.errors import AppError, ValidationError
from stonks.auth import Permission
from stonks.platform_view.models import PlatformHistoryView, PlatformLogsView, PlatformView
from stonks.platform_view.source import MonitorRefused, MonitorUnreachable

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/platform",
    tags=["platform"],
    responses=PROBLEM_RESPONSES,
)


class MonitorUnavailable(AppError):
    title = "Platform monitor unavailable"
    code = "monitor_unavailable"
    http_status = 503


_AWAY = "The platform monitor cannot be read right now."


@router.get(
    "",
    response_model=PlatformView,
    operation_id="getPlatform",
    summary="Host, GPU, containers and log counts from the platform monitor",
    dependencies=needs(Permission.PLATFORM_READ),
)
def get_platform(services: ServicesDep) -> PlatformView:
    """Each platform part with why it has its state, the host strip (CPU,
    RAM, WSL VM, disks), the GPU, clock skew, every container (state,
    health, CPU, RAM against its limit, IO, restarts, image digest), log
    error counts and short sparklines. Reused for a few seconds."""
    return services.platform.overview()


@router.get(
    "/history",
    response_model=PlatformHistoryView,
    operation_id="getPlatformHistory",
    summary="One platform metric over time",
    dependencies=needs(Permission.PLATFORM_READ),
)
def get_platform_history(
    services: ServicesDep,
    key: Annotated[str, Query(min_length=1, max_length=120)],
    hours: Annotated[float, Query(gt=0, le=168)] = 24,
) -> PlatformHistoryView:
    """At most 120 points of one metric (``host.cpu_pct``,
    ``containers.<name>.mem_pct``, ...) from the monitor's 7-day history."""
    try:
        return services.platform.history(key, hours)
    except ValueError as exc:
        raise ValidationError(str(exc)) from None
    except (MonitorUnreachable, MonitorRefused):
        raise MonitorUnavailable(_AWAY) from None


@router.get(
    "/logs",
    response_model=PlatformLogsView,
    operation_id="getPlatformLogs",
    summary="A native log file's last lines, redacted",
    dependencies=needs(Permission.PLATFORM_READ),
)
def get_platform_logs(
    services: ServicesDep,
    file: Annotated[str, Query(min_length=1, max_length=40)],
    level: Literal["error", "warning"] | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> PlatformLogsView:
    """The last ``limit`` lines of one watched log file (``app``,
    ``deployer``, ...), optionally errors or warnings only. Tokens, emails
    and chat ids are replaced by ``***`` in the monitor and again here."""
    try:
        return services.platform.logs(file, level=level, limit=limit)
    except ValueError as exc:
        raise ValidationError(str(exc)) from None
    except (MonitorUnreachable, MonitorRefused):
        raise MonitorUnavailable(_AWAY) from None


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
