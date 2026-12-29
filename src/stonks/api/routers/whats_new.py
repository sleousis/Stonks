"""What's new: the notes of this build, and which ones the caller has seen."""

from __future__ import annotations

from fastapi import APIRouter

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.whats_new import (
    WhatsNewSeen,
    WhatsNewService,
    WhatsNewUnseenView,
    WhatsNewView,
)
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/whats-new",
    tags=["whats-new"],
    responses=PROBLEM_RESPONSES,
)


def _service(services: ServicesDep) -> WhatsNewService:
    return WhatsNewService(services.context)


@router.get("", response_model=WhatsNewView, operation_id="getWhatsNew")
def get_whats_new(services: ServicesDep, principal: PrincipalDep) -> WhatsNewView:
    """What changed in Stonks in plain words, newest first, in English and
    Greek. Notes for admins are listed for admins only."""
    return _service(services).get(principal)


@router.get("/unseen", response_model=WhatsNewUnseenView, operation_id="getWhatsNewUnseen")
def get_whats_new_unseen(services: ServicesDep, principal: PrincipalDep) -> WhatsNewUnseenView:
    """How many notes you have not seen yet (the dot in the menu)."""
    return _service(services).unseen(principal)


@router.post(
    "/seen",
    response_model=WhatsNewUnseenView,
    operation_id="markWhatsNewSeen",
    dependencies=needs(Permission.READ),
)
def mark_whats_new_seen(
    body: WhatsNewSeen, services: ServicesDep, principal: PrincipalDep
) -> WhatsNewUnseenView:
    """Mark the notes that were on your screen as seen, on every device."""
    return _service(services).mark_seen(principal, body)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
