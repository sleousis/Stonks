"""What triggered an alert (REQ-UX-XAREA-5): the rule, what the notification
said and the prices then and now, for the ticker page and the order ticket a
notification link opens."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query

from stonks.api.deps import PrincipalDep, ServicesDep
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.alert_triggers import AlertTriggerService, AlertTriggerView

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/alert-triggers",
    tags=["alerts"],
    responses=PROBLEM_RESPONSES,
)


@router.get("/{ref}", response_model=AlertTriggerView, operation_id="getAlertTrigger")
def get_alert_trigger(
    ref: Annotated[
        str,
        Path(max_length=32, description="price.<id>, screen.<id> or signal.<id>, as links carry"),
    ],
    services: ServicesDep,
    principal: PrincipalDep,
    ticker: Annotated[
        str | None, Query(max_length=40, description="one of the names a screen alert found")
    ] = None,
) -> AlertTriggerView:
    """What triggered one of your alerts: its words as they were sent, the
    rule, the close it was decided at and the latest close, each with its
    day. 404 for another person's alert."""
    return AlertTriggerService(services.context).get(principal, ref, ticker=ticker)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
