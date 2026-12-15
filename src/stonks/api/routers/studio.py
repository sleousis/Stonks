"""Strategy Studio: rule templates + schema, drafts, validation, backtest
and lab-run jobs, registration and enable / disable.

Code-draft operations answer 403 while ``api.allow_code_strategies`` is
off (in TOML or as the admin's console override), and need
``strategy.code`` (traders and admins; the code runs in the sandbox). Rule
drafts need ``lab.run``. The draft's owner may register it On trial
(``strategy.trial``): that is paper only and changes nothing for anyone
else. Enabling it (approval) needs ``strategy.go_live`` and starts nobody
else's trading. Disabling can stop other people's follows, so it needs the
strategy's author or an admin.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Response

from stonks.api.deps import OptionalPrincipalDep, PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES, ProblemDetails
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.jobs import Job
from stonks.app.pagination import Page
from stonks.app.strategies import StatusChangeRequest
from stonks.app.studio import (
    CodeStrategiesDisabledError,
    Draft,
    DraftBacktestRequest,
    DraftBacktests,
    DraftCreate,
    DraftJobs,
    DraftLabRunRequest,
    DraftRevisions,
    DraftUpdate,
    DraftValidation,
    RuleTemplateView,
    SpecValidateRequest,
    StudioCapabilities,
    StudioService,
    ValidateRequest,
    studio_service,
)
from stonks.auth import Permission, Principal, require

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/studio",
    tags=["studio"],
    responses={
        **PROBLEM_RESPONSES,
        403: {"model": ProblemDetails, "description": "Code strategies are disabled"},
    },
)


def _call[T](services: Any, fn: Callable[[StudioService], T]) -> T:
    try:
        return fn(studio_service(services))
    except CodeStrategiesDisabledError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None


def _guard_code(services: Any, principal: Principal, draft_id: str) -> None:
    """The draft must be the caller's (404 otherwise; admins reach every
    draft), and code drafts need ``strategy.code`` (traders and admins, REQ-STRAT-CODE-2)."""
    draft = _call(services, lambda s: s.get_draft(draft_id, principal))
    if draft.kind == "code":  # traders and admins; the code runs sandboxed
        require(principal, Permission.CODE_STRATEGIES)


@router.get(
    "/capabilities", response_model=StudioCapabilities, operation_id="getStudioCapabilities"
)
def capabilities(services: ServicesDep) -> StudioCapabilities:
    """Which Studio features this server allows (e.g. code strategies), so a
    client can hide what would answer 403."""
    return _call(services, lambda s: s.capabilities())


@router.get("/templates", response_model=list[RuleTemplateView], operation_id="listStudioTemplates")
def templates(services: ServicesDep) -> list[RuleTemplateView]:
    """Starter rule specs for the rule builder."""
    return _call(services, lambda s: s.templates())


@router.get("/schema", response_model=dict[str, Any], operation_id="getRuleSpecSchema")
def schema(services: ServicesDep) -> dict[str, Any]:
    """JSON Schema of a rule spec (version 1)."""
    return _call(services, lambda s: s.schema())


@router.post(
    "/spec/validate",
    response_model=DraftValidation,
    operation_id="validateRuleSpec",
    dependencies=needs(Permission.LAB_RUN),
)
def validate_spec(body: SpecValidateRequest, services: ServicesDep) -> DraftValidation:
    """Validate a rule spec without saving it (no smoke run)."""
    return _call(services, lambda s: s.validate_spec(body.spec))


@router.get("/drafts", response_model=Page[Draft], operation_id="listDrafts")
def list_drafts(
    services: ServicesDep, principal: OptionalPrincipalDep, page: PageDep
) -> Page[Draft]:
    """Your drafts, newest first. Admins see every draft."""
    return _call(
        services,
        lambda s: s.list_drafts(limit=page.limit, offset=page.offset, principal=principal),
    )


@router.post(
    "/drafts",
    response_model=Draft,
    status_code=201,
    operation_id="createDraft",
    dependencies=needs(Permission.LAB_RUN),
)
def create_draft(body: DraftCreate, services: ServicesDep, principal: PrincipalDep) -> Draft:
    if body.kind == "code":
        require(principal, Permission.CODE_STRATEGIES)
    return _call(
        services,
        lambda s: s.create_draft(body, owner_id=principal.user_id, actor=principal.actor),
    )


@router.post(
    "/drafts/from-strategy/{strategy_id}",
    response_model=Draft,
    status_code=201,
    operation_id="createDraftFromStrategy",
    dependencies=needs(Permission.LAB_RUN),
)
def create_draft_from_strategy(
    strategy_id: str, services: ServicesDep, principal: PrincipalDep
) -> Draft:
    """A new draft of yours from a registered rule strategy's rules, named
    "Copy of ...". A code strategy is a 422."""
    return _call(
        services,
        lambda s: s.draft_from_strategy(
            strategy_id, owner_id=principal.user_id, actor=principal.actor
        ),
    )


@router.get("/drafts/{draft_id}", response_model=Draft, operation_id="getDraft")
def get_draft(draft_id: str, services: ServicesDep, principal: OptionalPrincipalDep) -> Draft:
    """One of your drafts (another user's draft is a 404; admins see all)."""
    return _call(services, lambda s: s.get_draft(draft_id, principal))


@router.get("/drafts/{draft_id}/jobs", response_model=DraftJobs, operation_id="getDraftJobs")
def get_draft_jobs(
    draft_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> DraftJobs:
    """The draft's newest backtest and lab run with the request each ran, in
    whatever state they are, so a reload or another device shows the same."""
    return _call(services, lambda s: s.latest_jobs(draft_id, principal))


@router.patch(
    "/drafts/{draft_id}",
    response_model=Draft,
    operation_id="updateDraft",
    dependencies=needs(Permission.LAB_RUN),
)
def update_draft(
    draft_id: str, body: DraftUpdate, services: ServicesDep, principal: PrincipalDep
) -> Draft:
    _guard_code(services, principal, draft_id)
    return _call(services, lambda s: s.update_draft(draft_id, body, actor=principal.actor))


@router.post(
    "/drafts/{draft_id}/duplicate",
    response_model=Draft,
    status_code=201,
    operation_id="duplicateDraft",
    dependencies=needs(Permission.LAB_RUN),
)
def duplicate_draft(draft_id: str, services: ServicesDep, principal: PrincipalDep) -> Draft:
    """A copy of one of your drafts, named "Copy of ...", with its own
    history and no tries yet."""
    _guard_code(services, principal, draft_id)
    return _call(
        services,
        lambda s: s.duplicate_draft(
            draft_id, principal=principal, owner_id=principal.user_id, actor=principal.actor
        ),
    )


@router.get(
    "/drafts/{draft_id}/revisions",
    response_model=DraftRevisions,
    operation_id="listDraftRevisions",
)
def list_draft_revisions(
    draft_id: str, services: ServicesDep, principal: OptionalPrincipalDep, page: PageDep
) -> DraftRevisions:
    """The draft's saved revisions, newest first. Edits within 10 minutes
    join one revision."""
    return _call(
        services,
        lambda s: s.revisions(draft_id, limit=page.limit, offset=page.offset, principal=principal),
    )


@router.post(
    "/drafts/{draft_id}/revisions/{number}/restore",
    response_model=Draft,
    operation_id="restoreDraftRevision",
    dependencies=needs(Permission.LAB_RUN),
)
def restore_draft_revision(
    draft_id: str, number: int, services: ServicesDep, principal: PrincipalDep
) -> Draft:
    """Put an earlier revision back into the draft. The restore is saved as
    a new revision, so nothing is lost."""
    _guard_code(services, principal, draft_id)
    return _call(
        services,
        lambda s: s.restore_revision(draft_id, number, principal=principal, actor=principal.actor),
    )


@router.delete(
    "/drafts/{draft_id}",
    response_model=Draft,
    operation_id="deleteDraft",
    dependencies=needs(Permission.LAB_RUN),
)
def delete_draft(draft_id: str, services: ServicesDep, principal: PrincipalDep) -> Draft:
    """Delete a draft (returns it); a strategy registered from it stays."""
    _guard_code(services, principal, draft_id)
    return _call(services, lambda s: s.delete_draft(draft_id, actor=principal.actor))


@router.post(
    "/drafts/{draft_id}/validate",
    response_model=DraftValidation,
    operation_id="validateDraft",
    dependencies=needs(Permission.LAB_RUN),
)
def validate_draft(
    draft_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    body: ValidateRequest | None = None,
) -> DraftValidation:
    """Validate the draft and smoke-run ``estimate_return`` (on the given
    lake tickers, or on synthetic sample data)."""
    _guard_code(services, principal, draft_id)
    return _call(
        services, lambda s: s.validate_draft(draft_id, body or ValidateRequest(), principal)
    )


@router.post(
    "/drafts/{draft_id}/backtests",
    **JOB_CREATED,
    operation_id="startDraftBacktest",
    dependencies=needs(Permission.LAB_RUN),
)
def start_backtest(
    draft_id: str,
    body: DraftBacktestRequest,
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
) -> Job:
    """Queue a backtest of the draft; the job result is a ``BacktestResult``."""
    _guard_code(services, principal, draft_id)
    return accepted(
        _call(services, lambda s: s.submit_backtest(draft_id, body, owner_id=principal.user_id)),
        response,
    )


@router.get(
    "/drafts/{draft_id}/backtests",
    response_model=DraftBacktests,
    operation_id="listDraftBacktests",
    dependencies=needs(Permission.LAB_RUN),
)
def list_draft_backtests(
    draft_id: str, services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> DraftBacktests:
    """The draft's finished backtests, newest first, to compare two side by
    side, and how often the draft was tried: the count belongs next to every
    Sharpe ratio (P2). Results go after the server's job retention time, the
    count stays."""
    return _call(
        services,
        lambda s: s.backtests(draft_id, limit=page.limit, offset=page.offset, principal=principal),
    )


@router.post(
    "/drafts/{draft_id}/lab-runs",
    **JOB_CREATED,
    operation_id="startDraftLabRun",
    dependencies=needs(Permission.LAB_RUN),
)
def start_lab_run(
    draft_id: str,
    body: DraftLabRunRequest,
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
) -> Job:
    """Queue tune → fit → survival suite for the draft; the job result is a
    ``LabRunView``. Registering the result puts it on trial, which any
    trader may do."""
    _guard_code(services, principal, draft_id)
    if body.registers:
        require(principal, Permission.STRATEGY_TRIAL)
    return accepted(
        _call(services, lambda s: s.submit_lab_run(draft_id, body, owner_id=principal.user_id)),
        response,
    )


@router.post(
    "/drafts/{draft_id}/register",
    response_model=Draft,
    operation_id="registerDraft",
    dependencies=needs(Permission.STRATEGY_TRIAL),
)
def register_draft(draft_id: str, services: ServicesDep, principal: PrincipalDep) -> Draft:
    """Put the draft's strategy On trial (``shadow``). Only the draft's owner
    (or an admin) may: another user's draft is a 404."""
    _guard_code(services, principal, draft_id)
    return _call(services, lambda s: s.register_draft(draft_id, actor=principal.actor))


@router.post(
    "/drafts/{draft_id}/enable",
    response_model=Draft,
    operation_id="enableDraft",
    dependencies=needs(Permission.STRATEGY_GO_LIVE),
)
def enable_draft(
    draft_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    body: StatusChangeRequest,
) -> Draft:
    """Promote the registered strategy to ``active``: the same go-live gate
    as ``POST /api/strategies/{id}/promote`` (409 when refused; ``override``
    needs a ``reason`` of at least 20 characters). Needs a fresh second
    factor (step-up), as a promotion does. Another person's draft is a 404:
    approve their strategy on its own page."""
    _guard_code(services, principal, draft_id)
    return _call(
        services,
        lambda s: s.enable(
            draft_id, reason=body.reason, override=body.override, actor=principal.actor
        ),
    )


@router.post(
    "/drafts/{draft_id}/disable",
    response_model=Draft,
    operation_id="disableDraft",
    dependencies=needs(Permission.STRATEGY_PROMOTE),
)
def disable_draft(
    draft_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    body: StatusChangeRequest,
) -> Draft:
    """Move the registered strategy back to ``shadow``: its author or an
    admin. Needs a ``reason`` (422 without one)."""
    _guard_code(services, principal, draft_id)
    return _call(
        services,
        lambda s: s.disable(
            draft_id, reason=body.reason, actor=principal.actor, principal=principal
        ),
    )
