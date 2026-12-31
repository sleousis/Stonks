"""Your price alerts (roadmap 20.2): rules on a ticker or a watchlist,
checked after each data refresh and sent through your notification
channels. Another person's rule is a 404, admins included."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Path, Query, Response
from pydantic import BaseModel, ConfigDict

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.pagination import Page, page_of
from stonks.app.price_alerts import (
    PriceAlertCreate,
    PriceAlertEventView,
    PriceAlertQuote,
    PriceAlertRunView,
    PriceAlertUpdate,
    PriceAlertView,
)
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/price-alerts",
    tags=["price-alerts"],
    responses=PROBLEM_RESPONSES,
)

AlertId = Annotated[str, Path(max_length=64)]


class PriceAlertRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: date | None = None
    #: Check the latest 1m bars (streaming on) instead of the daily closes.
    intraday: bool = False


@router.get("", response_model=Page[PriceAlertView], operation_id="listPriceAlerts")
def list_price_alerts(
    services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[PriceAlertView]:
    """Your price alert rules, oldest first, with the price each last saw."""
    return page_of(services.price_alerts.list(principal), page)


@router.post(
    "",
    status_code=201,
    response_model=PriceAlertView,
    operation_id="createPriceAlert",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def create_price_alert(
    body: PriceAlertCreate, services: ServicesDep, principal: PrincipalDep
) -> PriceAlertView:
    """A new rule: crosses_above or crosses_below a level, moves_pct by a
    percent over window_days, or earnings_within or ex_dividend_within
    days_ahead, on a ticker or on one of your watchlists. A price rule on a
    ticker with no daily closes yet is a 422 unless ``if_no_prices`` asks to
    fetch them (``fetch_job_id`` names the job) or to save the rule anyway."""
    return services.price_alerts.create(principal, body)


@router.get(
    "/events", response_model=Page[PriceAlertEventView], operation_id="listPriceAlertEvents"
)
def list_price_alert_events(
    services: ServicesDep,
    principal: PrincipalDep,
    page: PageDep,
    rule_id: Annotated[str | None, Query(max_length=64)] = None,
) -> Page[PriceAlertEventView]:
    """When your rules fired, newest first."""
    return services.price_alerts.events(
        principal, rule_id=rule_id, limit=page.limit, offset=page.offset
    )


@router.post(
    "/evaluate",
    response_model=PriceAlertRunView,
    operation_id="evaluatePriceAlerts",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def evaluate_price_alerts(
    services: ServicesDep, principal: PrincipalDep, body: PriceAlertRunRequest | None = None
) -> PriceAlertRunView:
    """Check every enabled rule of every person against the latest closes
    now (the scheduler runs this after each price ingest)."""
    return services.price_alerts.evaluate_view(
        principal, body.as_of if body else None, intraday=bool(body and body.intraday)
    )


@router.get("/quote", response_model=PriceAlertQuote, operation_id="getPriceAlertQuote")
def get_price_alert_quote(
    services: ServicesDep,
    principal: PrincipalDep,
    ticker: Annotated[str, Query(min_length=1, max_length=40)],
) -> PriceAlertQuote:
    """The ticker's last daily close with its day and currency, shown next to
    an alert's level. ``has_prices`` false: Stonks has no close of it yet,
    so an alert on it could never fire until its prices are fetched."""
    return services.price_alerts.quote(principal, ticker)


@router.get("/{alert_id}", response_model=PriceAlertView, operation_id="getPriceAlert")
def get_price_alert(
    alert_id: AlertId, services: ServicesDep, principal: PrincipalDep
) -> PriceAlertView:
    return services.price_alerts.get(principal, alert_id)


@router.patch(
    "/{alert_id}",
    response_model=PriceAlertView,
    operation_id="updatePriceAlert",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def update_price_alert(
    alert_id: AlertId, body: PriceAlertUpdate, services: ServicesDep, principal: PrincipalDep
) -> PriceAlertView:
    """Rename a rule, change its thresholds, or switch it on or off."""
    return services.price_alerts.update(principal, alert_id, body)


@router.delete(
    "/{alert_id}",
    status_code=204,
    response_class=Response,
    operation_id="deletePriceAlert",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def delete_price_alert(
    alert_id: AlertId, services: ServicesDep, principal: PrincipalDep
) -> Response:
    services.price_alerts.delete(principal, alert_id)
    return Response(status_code=204)


@router.post(
    "/{alert_id}/restore",
    response_model=PriceAlertView,
    operation_id="restorePriceAlert",
    dependencies=needs(Permission.NOTIFICATIONS_MANAGE),
)
def restore_price_alert(
    alert_id: AlertId, services: ServicesDep, principal: PrincipalDep
) -> PriceAlertView:
    """Undo a delete within 15 minutes: the alert comes back with its
    history. 404 when there is nothing to undo."""
    return services.price_alerts.restore(principal, alert_id)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
