"""Sealed records of a portfolio and publishing one (docs/public-records.md).
Every route needs sign-in: the public files live on a host apart from
Stonks, so publishing opens nothing here."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.pagination import Page, page_of
from stonks.app.records import (
    NotMineBody,
    PublicFilesView,
    PublishBody,
    PublishCheckBody,
    PublishingView,
    PublishSwitchBody,
    RecordTimestampsBody,
    RecordView,
)
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute, prefix="/api", tags=["records"], responses=PROBLEM_RESPONSES
)

RecordId = Annotated[str, Path(max_length=64)]


@router.get(
    "/portfolios/{portfolio_id}/records",
    response_model=Page[RecordView],
    operation_id="listRecords",
    dependencies=needs(Permission.READ),
)
def list_records(
    portfolio_id: Annotated[str, Path(max_length=64)],
    services: ServicesDep,
    principal: PrincipalDep,
    page: PageDep,
) -> Page[RecordView]:
    """The declared records of your portfolio, each with its progress to a
    full year, its reports, its outside timestamps and whether it is
    public. Another person's portfolio is a 404."""
    return page_of(services.records.of_portfolio(principal, portfolio_id), page)


# Declared before ``/records/{record_id}``.
@router.get(
    "/records/publishing",
    response_model=PublishingView,
    operation_id="getRecordPublishing",
    dependencies=needs(Permission.READ),
)
def get_publishing(services: ServicesDep, principal: PrincipalDep) -> PublishingView:
    """Whether this install may publish records, and what still keeps it
    off: the legal check, outside timestamps, a host and an address."""
    return services.records.publishing(principal)


@router.post(
    "/records/publishing/checks",
    response_model=PublishingView,
    operation_id="addRecordPublishCheck",
    dependencies=needs(Permission.SETTINGS_MANAGE),
)
def add_publish_check(
    body: PublishCheckBody, services: ServicesDep, principal: PrincipalDep
) -> PublishingView:
    """Record the date and outcome of the legal check on public results, or
    of the data vendor's written agreement. Admins with a fresh second
    factor. It publishes nothing."""
    return services.records.add_check(principal, body)


@router.put(
    "/records/publishing/switch",
    response_model=PublishingView,
    operation_id="setRecordPublishSwitch",
    dependencies=needs(Permission.SETTINGS_MANAGE),
)
def set_publish_switch(
    body: PublishSwitchBody, services: ServicesDep, principal: PrincipalDep
) -> PublishingView:
    """Turn the install's publish switch. On is refused (409) while a
    passed legal check, outside timestamps, a host or an address is
    missing. Each record still waits for its own owner."""
    return services.records.set_switch(principal, body.on)


@router.put(
    "/records/{record_id}/timestamps",
    response_model=RecordView,
    operation_id="setRecordTimestamps",
    dependencies=needs(Permission.PORTFOLIO_TRADE),
)
def set_timestamps(
    record_id: RecordId, body: RecordTimestampsBody, services: ServicesDep, principal: PrincipalDep
) -> RecordView:
    """Turn outside timestamps of your record on or off. Only the hash of
    its newest public entry is ever sent."""
    return services.records.set_timestamps(principal, record_id, body.on)


@router.post(
    "/records/{record_id}/broker-months/not-mine",
    response_model=RecordView,
    operation_id="answerRecordFlow",
    dependencies=needs(Permission.PORTFOLIO_TRADE),
)
def answer_flow(
    record_id: RecordId, body: NotMineBody, services: ServicesDep, principal: PrincipalDep
) -> RecordView:
    """Say that a deposit or withdrawal on the broker's statement is not
    this portfolio's money, so the month no longer counts it as different.
    Kept for good. Refused (409) for any other item."""
    return services.records.not_mine(principal, record_id, body)


@router.get(
    "/records/{record_id}/public-files",
    response_model=PublicFilesView,
    operation_id="previewRecordFiles",
    dependencies=needs(Permission.READ),
)
def preview_files(
    record_id: RecordId,
    services: ServicesDep,
    principal: PrincipalDep,
    label: Annotated[str, Query(min_length=1, max_length=60, description="the public label")],
) -> PublicFilesView:
    """The exact files that would be public under this label, with one hash
    over all of them. Nothing leaves this install. Refused (422) when a
    file would hold something private."""
    return services.records.files(principal, record_id, label)


@router.post(
    "/records/{record_id}/publish",
    response_model=RecordView,
    operation_id="publishRecord",
    dependencies=needs(Permission.RECORD_PUBLISH),
)
def publish_record(
    record_id: RecordId, body: PublishBody, services: ServicesDep, principal: PrincipalDep
) -> RecordView:
    """Publish exactly the files you saw (their ``files_hash``). Only the
    portfolio's own owner, in a signed-in browser with a fresh second
    factor. Refused (409) while publishing is off for the install, or when
    the files changed since you looked."""
    return services.records.publish(principal, record_id, body)


@router.post(
    "/records/{record_id}/withdraw",
    response_model=RecordView,
    operation_id="withdrawRecord",
    dependencies=needs(Permission.PORTFOLIO_TRADE),
)
def withdraw_record(
    record_id: RecordId, services: ServicesDep, principal: PrincipalDep
) -> RecordView:
    """Take your public record down. The page keeps its label, its dates
    and the word Withdrawn. Copies others saved stay with them. It works
    while publishing is off for the install."""
    return services.records.withdraw(principal, record_id)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router, "token"),)
