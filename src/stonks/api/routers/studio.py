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
from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException, Path, Query, Response
from pydantic import Field

from stonks.api.deps import (
    SHOWN_ONCE,
    OptionalPrincipalDep,
    PageDep,
    PrincipalDep,
    ServicesDep,
    needs,
)
from stonks.api.errors import PROBLEM_RESPONSES, ProblemDetails
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.fair_tests import FlowChecksView
from stonks.app.jobs import Job
from stonks.app.pagination import Page, page_of
from stonks.app.strategies import StatusChangeRequest
from stonks.app.studio import (
    CodeStrategiesDisabledError,
    CostEstimate,
    Draft,
    DraftBacktestRequest,
    DraftBacktests,
    DraftCreate,
    DraftJobs,
    DraftLabRunRequest,
    DraftRevisions,
    DraftUpdate,
    DraftValidation,
    FetchNamesRequest,
    FirstVisit,
    PracticeEndUpdate,
    QuickTestRequest,
    RegisterDraftRequest,
    RuleTemplateView,
    SpecValidateRequest,
    StudioCapabilities,
    StudioService,
    TrialCheckView,
    ValidateRequest,
    studio_service,
)
from stonks.app.studio_copies import CopyPreview, CopyRequest, SentCopy, TakenCopy
from stonks.app.studio_files import (
    ExportPreview,
    ExportRequest,
    ImportedDraft,
    ImportRequest,
    StrategyFile,
)
from stonks.app.studio_flow import (
    BlockCatalogue,
    DraftFlow,
    FlowCheck,
    FlowCheckRequest,
    FlowEditRequest,
    FoundBlocks,
    SavedFlow,
    StrategyFlow,
    only_suggests,
)
from stonks.app.studio_lockbox import LockboxCheckView, LockboxRequest
from stonks.app.studio_proposals import AcceptedProposal, FlowProposal, ProposeRequest
from stonks.app.studio_tradingview import TradingViewScript
from stonks.app.studio_values import FlowValues, FlowValuesRequest
from stonks.app.studio_versions import BlockUpgrade, VersionComparison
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


@router.post(
    "/first-visit",
    response_model=FirstVisit,
    operation_id="openStudioFirstVisit",
    dependencies=needs(Permission.LAB_RUN),
)
def first_visit(services: ServicesDep, principal: PrincipalDep) -> FirstVisit:
    """A person's first visit opens the template "Buy the dip in strong
    stocks" as a private draft. Later visits get no draft and open the list."""
    return _call(services, lambda s: s.first_visit(principal))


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


@router.get("/blocks", response_model=BlockCatalogue, operation_id="getBlockCatalogue")
def block_catalogue(
    services: ServicesDep,
    q: Annotated[
        str, Query(max_length=100, description="Search names and sentences, English or Greek.")
    ] = "",
) -> BlockCatalogue:
    """The blocks a strategy is made of, with their settings, bounds and
    words in English and Greek. The only block list there is."""
    return _call(services, lambda s: s.flow.catalogue(q))


@router.get("/blocks/find", response_model=FoundBlocks, operation_id="findBlocks")
def find_blocks(
    services: ServicesDep,
    idea: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=200)]],
        Query(min_length=1, max_length=8, description="One part of an idea, in plain words."),
    ],
) -> FoundBlocks:
    """The few blocks that fit each part of an idea, in short form, and the
    parts no block can do."""
    return _call(services, lambda s: s.flow.find(idea))


@router.get("/flow/schema", response_model=dict[str, Any], operation_id="getFlowSchema")
def flow_schema(services: ServicesDep) -> dict[str, Any]:
    """JSON Schema of a strategy as blocks (version 1)."""
    return _call(services, lambda s: s.flow.schema())


@router.post(
    "/flow/check",
    response_model=FlowCheck,
    operation_id="checkFlow",
    dependencies=needs(Permission.LAB_RUN),
)
def check_flow(body: FlowCheckRequest, services: ServicesDep) -> FlowCheck:
    """Check a strategy as blocks without saving it: every problem, each with
    the block, the field and one fix."""
    return _call(services, lambda s: s.flow.check(body.document))


@router.get(
    "/strategies/{strategy_id}/flow", response_model=StrategyFlow, operation_id="getStrategyFlow"
)
def strategy_flow(strategy_id: str, services: ServicesDep) -> StrategyFlow:
    """The rules of a registered strategy as blocks, to read only. A strategy
    that is not made of rules answers 422."""
    return _call(services, lambda s: s.flow.of_strategy(strategy_id))


@router.get(
    "/strategies/{strategy_id}/tradingview",
    response_model=TradingViewScript,
    operation_id="getStrategyTradingView",
)
def strategy_tradingview(strategy_id: str, services: ServicesDep) -> TradingViewScript:
    """The rules of a registered strategy as a TradingView script (Pine), with
    what the script leaves out. `script` is null and `refused` says why when
    the rules have no honest form there. Nothing is sent to TradingView. A
    strategy written in Python answers 422."""
    return _call(services, lambda s: s.tradingview.of_strategy(strategy_id))


@router.get(
    "/drafts/{draft_id}/tradingview",
    response_model=TradingViewScript,
    operation_id="getDraftTradingView",
)
def draft_tradingview(
    draft_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> TradingViewScript:
    """Your draft, as it is saved, as a TradingView script (Pine), with what
    the script leaves out. `script` is null and `refused` says why when the
    rules have no honest form there. Nothing is sent to TradingView. A draft
    that is not finished, or is written in Python, answers 422."""
    return _call(services, lambda s: s.tradingview.of_draft(draft_id, principal))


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
    else:
        only_suggests(principal)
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
    """Save a change. Send ``base_revision``, the ``revision`` of the draft you
    started from: when the draft moved on since, nothing is saved and the
    answer is a 409 with the code ``draft_moved``."""
    _guard_code(services, principal, draft_id)
    if body.spec is not None and body.source_code is None:
        only_suggests(principal)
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
    only_suggests(principal)
    return _call(
        services,
        lambda s: s.restore_revision(draft_id, number, principal=principal, actor=principal.actor),
    )


@router.get("/drafts/{draft_id}/flow", response_model=DraftFlow, operation_id="getDraftFlow")
def get_draft_flow(
    draft_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> DraftFlow:
    """One of your rule drafts as blocks. Reading changes nothing: an older
    draft keeps its rules until the first change."""
    return _call(services, lambda s: s.flow.get(draft_id, principal))


@router.post(
    "/drafts/{draft_id}/flow/edits",
    response_model=SavedFlow,
    operation_id="editDraftFlow",
    dependencies=needs(Permission.LAB_RUN),
)
def edit_draft_flow(
    draft_id: str, body: FlowEditRequest, services: ServicesDep, principal: PrincipalDep
) -> SavedFlow:
    """Change a rule draft as blocks: all of the edits, or none. 409
    `draft_changed` when the draft is no longer at `revision`, and 422
    `flow_refused` with every problem in `errors`. The answer has the edits
    that undo the change."""
    return _call(services, lambda s: s.flow.edit(draft_id, body, principal))


@router.post(
    "/drafts/{draft_id}/flow/values",
    response_model=FlowValues,
    operation_id="getFlowValues",
    dependencies=needs(Permission.LAB_RUN),
)
def flow_values(
    draft_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    body: FlowValuesRequest | None = None,
) -> FlowValues:
    """What every block of a rule draft says for one stock up to one day,
    and how many of the names shown say yes. Signals, counts and holdings
    only, never a performance figure, so it is free and never a check. The
    day stops at the practice end, nothing is fetched, and `missing` names
    the stocks with no bars. `waiting` means the server is busy: ask again
    with the same body."""
    return _call(
        services, lambda s: s.values.values(draft_id, body or FlowValuesRequest(), principal)
    )


@router.post(
    "/drafts/{draft_id}/flow/values/fetch",
    **JOB_CREATED,
    operation_id="fetchFlowValueNames",
    dependencies=needs(Permission.LAB_RUN),
)
def fetch_flow_value_names(
    draft_id: str,
    body: FetchNamesRequest,
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
) -> Job:
    """Fetch the bars the block values lack, as the lab's data job (the
    values never fetch on their own). Ask for the values again when the
    job has succeeded."""
    return accepted(
        _call(
            services,
            lambda s: s.fetch_names(
                draft_id, body, owner_id=principal.user_id, principal=principal
            ),
        ),
        response,
    )


@router.post(
    "/drafts/{draft_id}/estimate",
    response_model=CostEstimate,
    operation_id="estimateDraftTest",
    dependencies=needs(Permission.LAB_RUN),
)
def estimate_draft_test(
    draft_id: str, body: DraftBacktestRequest, services: ServicesDep, principal: PrincipalDep
) -> CostEstimate:
    """What a backtest of a rule draft with this body would cost before it
    starts. Over the limit the backtest is refused with the same message:
    test fewer names or run a lab job. Nothing runs and nothing counts."""
    return _call(services, lambda s: s.estimate_test(draft_id, body, principal))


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


@router.post(
    "/drafts/{draft_id}/quick-test",
    **JOB_CREATED,
    operation_id="quickTestDraft",
    dependencies=needs(Permission.LAB_RUN),
)
def quick_test_draft(
    draft_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
    body: QuickTestRequest | None = None,
) -> Job:
    """A quick test of a rule draft: the real backtest over up to 20 names
    and 5 years ending at the practice end. Stonks picks the names from the
    strategy's lineage, so a copy gets the same ones, and `own` adds yours,
    marked as yours. It counts as one check and never stands for a lab run,
    a trial or a go-live check. The job result is a ``BacktestResult``."""
    return accepted(
        _call(
            services,
            lambda s: s.quick_test(
                draft_id,
                body or QuickTestRequest(),
                owner_id=principal.user_id,
                principal=principal,
            ),
        ),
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


@router.get(
    "/drafts/{draft_id}/checks",
    response_model=FlowChecksView,
    operation_id="getDraftChecks",
    dependencies=needs(Permission.LAB_RUN),
)
def get_draft_checks(
    draft_id: str, services: ServicesDep, principal: PrincipalDep
) -> FlowChecksView:
    """How often the draft's strategy was checked, with its copies, and the
    last day its tests may read (422 for a code draft, which keeps no such
    count)."""
    return _call(services, lambda s: s.checks(draft_id, principal))


@router.get(
    "/drafts/{draft_id}/trial-check",
    response_model=TrialCheckView,
    operation_id="getDraftTrialCheck",
    dependencies=needs(Permission.LAB_RUN),
)
def get_draft_trial_check(
    draft_id: str, services: ServicesDep, principal: PrincipalDep
) -> TrialCheckView:
    """How many of the draft's names the daily trading run does not trade, to
    read before it goes on trial: those test well and then never trade."""
    return _call(services, lambda s: s.trial_check(draft_id, principal))


@router.post(
    "/drafts/{draft_id}/practice-end",
    response_model=FlowChecksView,
    operation_id="moveDraftPracticeEnd",
    dependencies=needs(Permission.LAB_RUN),
)
def move_draft_practice_end(
    draft_id: str, body: PracticeEndUpdate, services: ServicesDep, principal: PrincipalDep
) -> FlowChecksView:
    """Let the draft's tests read later months. The day only moves forward,
    to the day before the lab's lockbox at most, and the move cannot be
    undone: the months it releases count as seen."""
    only_suggests(principal)
    return _call(services, lambda s: s.move_practice_end(draft_id, body, principal))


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
def register_draft(
    draft_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    body: Annotated[RegisterDraftRequest | None, Body()] = None,
) -> Draft:
    """Put the draft's strategy On trial (``shadow``). Only the draft's owner
    (or an admin) may: another user's draft is a 404. A strategy that chooses
    from your private universe needs its id in ``open_lists``, your yes to
    everyone seeing it."""
    _guard_code(services, principal, draft_id)
    said = body.open_lists if body is not None else []
    return _call(
        services,
        lambda s: s.register_draft(
            draft_id, actor=principal.actor, open_lists=said, user_id=principal.user_id
        ),
    )


# ---- the final check (REQ-FLOW-HONEST-8) ------------------------------------------


@router.get(
    "/drafts/{draft_id}/lockbox",
    response_model=LockboxCheckView,
    operation_id="getDraftLockbox",
)
def draft_lockbox(
    draft_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> LockboxCheckView:
    """The one final check of a strategy on the months its tests keep back:
    what is missing before it can run, how often you opened these months, and
    the answer in words once it ran."""
    return _call(services, lambda s: s.lockbox.view(draft_id, principal))


@router.post(
    "/drafts/{draft_id}/lockbox",
    **JOB_CREATED,
    operation_id="openDraftLockbox",
    dependencies=needs(Permission.LOCKBOX_OPEN),
)
def open_draft_lockbox(
    draft_id: str,
    body: LockboxRequest,
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
) -> Job:
    """Do the final check: once per strategy, with its copies and versions,
    and only by the person who made it, in a signed-in browser. 409 when the
    strategy is no longer at ``revision``. The job's result is the answer."""
    return accepted(_call(services, lambda s: s.lockbox.open(draft_id, body, principal)), response)


# ---- versions (REQ-FLOW-VER-3, -4) --------------------------------------------------


@router.get(
    "/drafts/{draft_id}/compare",
    response_model=VersionComparison,
    operation_id="compareDraftVersions",
)
def compare_draft_versions(
    draft_id: str,
    services: ServicesDep,
    principal: OptionalPrincipalDep,
    first: Annotated[int, Query(ge=1, description="The number of one version.")],
    second: Annotated[int, Query(ge=1, description="The number of the other one.")],
) -> VersionComparison:
    """Two versions of a rule draft: what changed, in words, and the newest
    backtest of each with how often the strategy was checked by then."""
    return _call(services, lambda s: s.versions.compare(draft_id, first, second, principal))


@router.get(
    "/drafts/{draft_id}/upgrades",
    response_model=list[BlockUpgrade],
    operation_id="listDraftUpgrades",
)
def list_draft_upgrades(
    draft_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> list[BlockUpgrade]:
    """Blocks with a newer version of their maths, each with the buy signals
    that would change. It shows no result, so it counts as no check."""
    return _call(services, lambda s: s.versions.upgrades(draft_id, principal))


# ---- files (REQ-FLOW-SHARE-1, -3) ---------------------------------------------------


@router.get(
    "/drafts/{draft_id}/export", response_model=ExportPreview, operation_id="previewDraftExport"
)
def preview_draft_export(
    draft_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> ExportPreview:
    """What a file of the draft would hold, to look at before it is made."""
    return _call(services, lambda s: s.files.preview(draft_id, principal))


@router.post(
    "/drafts/{draft_id}/export",
    response_model=StrategyFile,
    operation_id="exportDraft",
    dependencies=needs(Permission.LAB_RUN),
)
def export_draft(
    draft_id: str, body: ExportRequest, services: ServicesDep, principal: PrincipalDep
) -> StrategyFile:
    """The draft as one JSON file. It never holds versions, results or
    account data, and a private universe goes only as its number of names."""
    return _call(services, lambda s: s.files.export(draft_id, body, principal))


@router.post(
    "/imports",
    response_model=ImportedDraft,
    status_code=201,
    operation_id="importDraft",
    dependencies=needs(Permission.LAB_RUN),
)
def import_draft(
    body: ImportRequest, services: ServicesDep, principal: PrincipalDep
) -> ImportedDraft:
    """A new draft of yours from a strategy file. Results in the file are
    ignored. A file that does not prove how often it was checked says
    "Earlier checks unknown"."""
    return _call(
        services,
        lambda s: s.files.bring_in(body, owner_id=principal.user_id, actor=principal.actor),
    )


# ---- a copy for another member (REQ-FLOW-SHARE-2) -----------------------------------


@router.post(
    "/drafts/{draft_id}/copies",
    response_model=SentCopy,
    status_code=201,
    operation_id="sendDraftCopy",
    dependencies=[*needs(Permission.FLOW_ACCEPT), SHOWN_ONCE],
)
def send_draft_copy(
    draft_id: str, body: CopyRequest, services: ServicesDep, principal: PrincipalDep
) -> SentCopy:
    """A link to a copy of your draft as it is now, for one other member. It
    opens once, within 7 days, and is in this answer only. What it holds is
    what `previewDraftExport` shows."""
    return _call(services, lambda s: s.copies.send(draft_id, body, principal))


@router.delete(
    "/drafts/{draft_id}/copies",
    status_code=204,
    operation_id="stopDraftCopies",
    dependencies=needs(Permission.FLOW_ACCEPT),
)
def stop_draft_copies(draft_id: str, services: ServicesDep, principal: PrincipalDep) -> Response:
    """Close every link of the draft that was not used. The answer never says
    whether one was."""
    _call(services, lambda s: s.copies.stop(draft_id, principal))
    return Response(status_code=204)


CopyToken = Annotated[str, Path(min_length=20, max_length=64)]


@router.get(
    "/copies/{token}",
    response_model=CopyPreview,
    operation_id="previewStrategyCopy",
    dependencies=needs(Permission.FLOW_ACCEPT),
)
def preview_strategy_copy(
    token: CopyToken, services: ServicesDep, principal: PrincipalDep
) -> CopyPreview:
    """What another member sent you, before you take it."""
    return _call(services, lambda s: s.copies.preview(token, principal))


@router.post(
    "/copies/{token}",
    response_model=TakenCopy,
    status_code=201,
    operation_id="takeStrategyCopy",
    dependencies=needs(Permission.FLOW_ACCEPT),
)
def take_strategy_copy(
    token: CopyToken, services: ServicesDep, principal: PrincipalDep
) -> TakenCopy:
    """Make the copy a private draft of yours. Nothing runs and nothing is
    followed. The sender is not told."""
    return _call(services, lambda s: s.copies.take(token, principal))


# ---- changes the assistant suggests (REQ-FLOW-AI-1, -2) -----------------------------


@router.post(
    "/proposals",
    response_model=FlowProposal,
    status_code=201,
    operation_id="proposeFlowEdits",
    dependencies=needs(Permission.LAB_RUN),
)
def propose_flow_edits(
    body: ProposeRequest, services: ServicesDep, principal: PrincipalDep
) -> FlowProposal:
    """Suggest a change to a draft of yours, or a new strategy. The edits pass
    the checks of `editDraftFlow`, and nothing changes until you accept. An
    idea that needs something no block can do names it in `missing` and holds
    no edits."""
    return _call(services, lambda s: s.proposals.propose(body, principal))


@router.get("/proposals", response_model=Page[FlowProposal], operation_id="listFlowProposals")
def list_flow_proposals(
    services: ServicesDep,
    principal: PrincipalDep,
    draft_id: Annotated[str, Query(max_length=64)],
    page: PageDep,
) -> Page[FlowProposal]:
    """The suggestions for a draft that wait for your answer, newest first."""
    waiting = _call(services, lambda s: s.proposals.open_for(draft_id, principal))
    return page_of(waiting, page)


@router.get("/proposals/{proposal_id}", response_model=FlowProposal, operation_id="getFlowProposal")
def get_flow_proposal(
    proposal_id: str, services: ServicesDep, principal: PrincipalDep
) -> FlowProposal:
    """One suggestion, with the strategy before and after it."""
    return _call(services, lambda s: s.proposals.get(proposal_id, principal))


@router.post(
    "/proposals/{proposal_id}/accept",
    response_model=AcceptedProposal,
    operation_id="acceptFlowProposal",
    dependencies=needs(Permission.FLOW_ACCEPT),
)
def accept_flow_proposal(
    proposal_id: str, services: ServicesDep, principal: PrincipalDep
) -> AcceptedProposal:
    """Say yes: all of the edits as one change that can be undone, or a new
    draft. 409 when it was answered already or the draft changed since."""
    return _call(services, lambda s: s.proposals.accept(proposal_id, principal))


@router.post(
    "/proposals/{proposal_id}/reject",
    response_model=FlowProposal,
    operation_id="rejectFlowProposal",
    dependencies=needs(Permission.FLOW_ACCEPT),
)
def reject_flow_proposal(
    proposal_id: str, services: ServicesDep, principal: PrincipalDep
) -> FlowProposal:
    """Say no. Nothing changes."""
    return _call(services, lambda s: s.proposals.reject(proposal_id, principal))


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


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
