"""A live portfolio's owner settings (roadmap 19.6, 19.7, 19.9, 19.13): the
allocation Stonks may trade, the account profile that picks the account
rules, buying power and margin use, the live stage with its gate reports,
and the dry-run preview.
Changes and promotions need a fresh second factor (``live.manage``) and
are audited. A demotion and a preview need ``portfolio.trade``."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.api.slow_reads import bounded, person
from stonks.app.live import (
    AccountProfileBody,
    AccountProfileView,
    BrokerCapabilitiesView,
    GateReportView,
    LiveAllocationUpdate,
    LiveAllocationView,
    LivePreviewView,
    LiveRulesView,
    LiveService,
    LiveStageView,
    LiveStopsView,
    MarginView,
    OrderChecksBody,
    OwnerStepBody,
    RealMoneyPathView,
    StageDemoteBody,
    StagePromoteBody,
    StopChoiceBody,
)
from stonks.app.live_readiness import (
    DowntimeView,
    LiveReadinessService,
    RehearsalBody,
    RehearsalsView,
    RehearsalView,
)
from stonks.app.live_record import LiveRecordView
from stonks.app.option_strategies import (
    OptionDocumentsView,
    OptionRunView,
    RecordOptionDocument,
    StartRealRun,
)
from stonks.app.options_live import OptionsApprovalUpdate, OptionsLiveService, OptionsLiveView
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/portfolios",
    tags=["live"],
    responses=PROBLEM_RESPONSES,
)

PortfolioId = Annotated[str, Path(max_length=64)]


def _service(services: ServicesDep) -> LiveService:
    return services.live


@router.get(
    "/{portfolio_id}/live/allocation",
    response_model=LiveAllocationView,
    operation_id="getLiveAllocation",
)
def get_live_allocation(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> LiveAllocationView:
    """How much Stonks may trade in this live portfolio. ``amount`` is
    ``null`` until you set it, and then nothing opens."""
    return _service(services).get_allocation(principal, portfolio_id)


@router.put(
    "/{portfolio_id}/live/allocation",
    response_model=LiveAllocationView,
    operation_id="setLiveAllocation",
    dependencies=needs(Permission.LIVE_MANAGE),
)
def set_live_allocation(
    portfolio_id: PortfolioId,
    body: LiveAllocationUpdate,
    services: ServicesDep,
    principal: PrincipalDep,
) -> LiveAllocationView:
    """Set the amount by hand, with a reason. Needs a fresh second factor.
    The book's gross exposure is capped at it (``capital_ramp``)."""
    return _service(services).set_allocation(principal, portfolio_id, body)


@router.get(
    "/{portfolio_id}/live/account-profile",
    response_model=AccountProfileView | None,
    operation_id="getAccountProfile",
)
def get_account_profile(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> AccountProfileView | None:
    """The account profile, or ``null`` until one is set."""
    return _service(services).get_profile(principal, portfolio_id)


@router.put(
    "/{portfolio_id}/live/account-profile",
    response_model=AccountProfileView,
    operation_id="setAccountProfile",
    dependencies=needs(Permission.LIVE_MANAGE),
)
def set_account_profile(
    portfolio_id: PortfolioId,
    body: AccountProfileBody,
    services: ServicesDep,
    principal: PrincipalDep,
) -> AccountProfileView:
    """Set where the account is held and its type. Shorts need a margin
    account. Needs a fresh second factor. A margin account also needs margin
    accounts turned on by the admin, the account rules and the margin call
    rule on, ``acknowledge_margin_risks`` and the broker reporting a margin
    account (409 otherwise)."""
    return _service(services).set_profile(principal, portfolio_id, body)


@router.get(
    "/{portfolio_id}/live/rules",
    response_model=LiveRulesView,
    operation_id="getLiveRules",
    dependencies=needs(Permission.READ),
)
def get_live_rules(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> LiveRulesView:
    """Which live safeguards and account rules act on this portfolio, as its
    book follows them. Read only: the limits are set by the admin and your
    own risk limits."""
    return _service(services).rules(principal, portfolio_id)


@router.get(
    "/{portfolio_id}/live/margin",
    response_model=MarginView,
    operation_id="getLiveMargin",
    dependencies=needs(Permission.READ),
)
def get_live_margin(
    portfolio_id: PortfolioId,
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
) -> MarginView:
    """Buying power and margin use, read from the broker now, with the
    margin cushion, the safety buffer, the pattern day trader state and the
    latest margin check. ``account`` is ``null`` when the broker cannot be
    read (``read_error`` says why). Read only."""
    return bounded(
        services,
        response,
        "live-margin",
        lambda: _service(services).margin(principal, portfolio_id),
        key=(person(principal), portfolio_id),
        what="the broker account",
    )


@router.get(
    "/{portfolio_id}/live/capabilities",
    response_model=BrokerCapabilitiesView,
    operation_id="getLiveCapabilities",
    dependencies=needs(Permission.READ),
)
def get_live_capabilities(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> BrokerCapabilitiesView:
    """What the portfolio needs from its broker (account, what-if, quotes,
    borrow, executions) and whether the broker has each, checked now. One
    it lacks reads "not available at this broker", with what happens to
    opening orders. Read only."""
    return _service(services).capabilities(principal, portfolio_id)


# ---- stages, gates and the preview (19.9) --------------------------------------------


@router.get(
    "/{portfolio_id}/live/stage",
    response_model=LiveStageView,
    operation_id="getLiveStage",
    dependencies=needs(Permission.READ),
)
def get_live_stage(
    portfolio_id: PortfolioId,
    services: ServicesDep,
    principal: PrincipalDep,
    days: Annotated[int, Query(ge=1, le=260)] = 30,
) -> LiveStageView:
    """The portfolio's live stage, its changes and the last sessions' gate
    metrics (orders, rejections, stuck orders, fill quality, tracking and
    drift)."""
    return _service(services).stage(principal, portfolio_id, days)


@router.get(
    "/{portfolio_id}/live/gate-report",
    response_model=GateReportView,
    operation_id="getLiveGateReport",
    dependencies=needs(Permission.READ),
)
def get_live_gate_report(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> GateReportView:
    """What a promotion to the next stage needs, checked now. A check with
    ``passed: null`` has no data yet and does not block."""
    return _service(services).gate_report(principal, portfolio_id)


@router.get(
    "/{portfolio_id}/live/path",
    response_model=RealMoneyPathView,
    operation_id="getLivePath",
    dependencies=needs(Permission.READ),
)
def get_live_path(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> RealMoneyPathView:
    """Every gate left between paper and live for this portfolio, in
    order: paper days, a recent replay, the go-live check, the broker, your
    account checks, each stage gate, broker paper sessions, the kill switch
    drill and the allocation. Each item has its state and the one action
    that clears it. Checked now, read only."""
    return _service(services).path(principal, portfolio_id)


@router.get(
    "/{portfolio_id}/live/record",
    response_model=LiveRecordView,
    operation_id="getLiveRecord",
    dependencies=needs(Permission.READ),
)
def get_live_record(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> LiveRecordView:
    """The portfolio's real-money record: for each session since its first
    live day its own return, its model book's and the replayed backtest's,
    as growth of 1 with the test's range, a missing value kept with its
    reason. With it: the total gap in one sentence, one phrase (On track,
    Below what its test suggested or Too early to tell), whether it is
    proof yet, the expectation frozen at the move to real money, and every
    change, deposit, order by hand and halt with its date and reason.
    Empty for a portfolio that never traded real money."""
    return _service(services).record(principal, portfolio_id)


@router.put(
    "/{portfolio_id}/live/path/steps/{step}",
    response_model=RealMoneyPathView,
    operation_id="tickLivePathStep",
    dependencies=needs(Permission.PORTFOLIO_TRADE),
)
def tick_live_path_step(
    portfolio_id: PortfolioId,
    step: Annotated[str, Path(max_length=40)],
    body: OwnerStepBody,
    services: ServicesDep,
    principal: PrincipalDep,
) -> RealMoneyPathView:
    """Tick (or untick) a step on the path that Stonks cannot see, such as
    the account approved and funded or the broker's own order limits. The
    tick is stored with its date and never changed: a new tick adds a row.
    Only the portfolio's owner. It opens no gate."""
    return _service(services).tick_owner_step(principal, portfolio_id, step, body)


@router.get(
    "/{portfolio_id}/live/stops",
    response_model=LiveStopsView,
    operation_id="getLiveStops",
    dependencies=needs(Permission.READ),
)
def get_live_stops(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> LiveStopsView:
    """Whether protective stops are on, what the owner accepted, and each
    real-money position with no confirmed working stop at the broker: its
    share of the portfolio's value and why. Read from the ledger and the
    latest snapshot. Empty for a paper portfolio."""
    return _service(services).stops(principal, portfolio_id)


@router.put(
    "/{portfolio_id}/live/stops",
    response_model=LiveStopsView,
    operation_id="chooseLiveStops",
    dependencies=needs(Permission.LIVE_MANAGE),
)
def choose_live_stops(
    portfolio_id: PortfolioId,
    body: StopChoiceBody,
    services: ServicesDep,
    principal: PrincipalDep,
) -> LiveStopsView:
    """Turn protective stops on for this portfolio, or accept in writing
    that its positions have none while Stonks is off. Moving up to real
    money needs one of the two. Needs a fresh second factor."""
    return _service(services).choose_stops(principal, portfolio_id, body)


def _readiness(services: ServicesDep) -> LiveReadinessService:
    return services.live_readiness


@router.get(
    "/{portfolio_id}/live/downtime",
    response_model=DowntimeView,
    operation_id="getLiveDowntime",
    dependencies=needs(Permission.READ),
)
def get_live_downtime(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> DowntimeView:
    """The times Stonks was off for a full trading session while this
    portfolio traded real money, with what changed meanwhile. While one is
    not confirmed, sales still go out and new buys wait for the owner."""
    return _readiness(services).downtime(principal, portfolio_id)


@router.post(
    "/{portfolio_id}/live/downtime/{hold_id}/confirm",
    response_model=DowntimeView,
    operation_id="confirmLiveDowntime",
    dependencies=needs(Permission.PORTFOLIO_TRADE),
)
def confirm_live_downtime(
    portfolio_id: PortfolioId,
    hold_id: Annotated[int, Path(ge=1)],
    services: ServicesDep,
    principal: PrincipalDep,
) -> DowntimeView:
    """The owner read what changed while Stonks was off: new buys may go
    out again from the next run. The owner's own step, audited."""
    return _readiness(services).confirm_downtime(principal, portfolio_id, hold_id)


@router.get(
    "/{portfolio_id}/live/rehearsals",
    response_model=RehearsalsView,
    operation_id="getLiveRehearsals",
    dependencies=needs(Permission.READ),
)
def get_live_rehearsals(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> RehearsalsView:
    """The rehearsals recorded for this portfolio, newest first. The gate
    to real money reads them."""
    return _readiness(services).rehearsals(principal, portfolio_id)


@router.post(
    "/{portfolio_id}/live/rehearsals",
    response_model=RehearsalView,
    operation_id="recordLiveRehearsal",
    dependencies=needs(Permission.PORTFOLIO_TRADE),
)
def record_live_rehearsal(
    portfolio_id: PortfolioId,
    body: RehearsalBody,
    services: ServicesDep,
    principal: PrincipalDep,
) -> RehearsalView:
    """After a rehearsal (gateway restart, forced disconnect, weekly
    re-authentication, broker outage, a full session with the PC off),
    check its outcome at the broker now and record it, passed or failed.
    Reads the broker and never sends an order."""
    return _readiness(services).record_rehearsal(principal, portfolio_id, body)


@router.post(
    "/{portfolio_id}/live/stage/promote",
    response_model=LiveStageView,
    operation_id="promoteLiveStage",
    dependencies=needs(Permission.LIVE_MANAGE),
)
def promote_live_stage(
    portfolio_id: PortfolioId,
    body: StagePromoteBody,
    services: ServicesDep,
    principal: PrincipalDep,
) -> LiveStageView:
    """One stage up. The gate report is computed now and must pass. Type
    the target stage in ``confirm``. Needs a fresh second factor."""
    return _service(services).promote(principal, portfolio_id, body)


@router.post(
    "/{portfolio_id}/live/stage/demote",
    response_model=LiveStageView,
    operation_id="demoteLiveStage",
    dependencies=needs(Permission.PORTFOLIO_TRADE),
)
def demote_live_stage(
    portfolio_id: PortfolioId,
    body: StageDemoteBody,
    services: ServicesDep,
    principal: PrincipalDep,
) -> LiveStageView:
    """Down to any lower stage, with a reason. It only reduces risk, so it
    needs no second factor."""
    return _service(services).demote(principal, portfolio_id, body)


@router.post(
    "/{portfolio_id}/live/order-checks",
    response_model=LiveStageView,
    operation_id="checkLiveOrders",
    dependencies=needs(Permission.PORTFOLIO_TRADE),
)
def check_live_orders(
    portfolio_id: PortfolioId,
    body: OrderChecksBody,
    services: ServicesDep,
    principal: PrincipalDep,
) -> LiveStageView:
    """Send each order type to the exchange in its check-only mode. The
    exchange reads the order and places nothing. Only at the practice
    stage."""
    return _service(services).check_orders(principal, portfolio_id, body)


@router.post(
    "/{portfolio_id}/live/preview",
    response_model=LivePreviewView,
    operation_id="previewLiveOrders",
    dependencies=needs(Permission.PORTFOLIO_TRADE),
)
def preview_live_orders(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> LivePreviewView:
    """The orders the live book would send now: a dry run through every
    rule and the broker's what-if. It never transmits an order."""
    return _service(services).preview(principal, portfolio_id)


# ---- live options (17.8) ----------------------------------------------------------------


@router.get(
    "/{portfolio_id}/live/options",
    response_model=OptionsLiveView,
    operation_id="getOptionsLive",
    dependencies=needs(Permission.READ),
)
def get_options_live(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> OptionsLiveView:
    """Whether an option order may open in this portfolio, and every
    reason it may not: the admin's switch, the live stage and the options
    approval level. Off by default."""
    return OptionsLiveService(services.context).view(principal, portfolio_id)


@router.put(
    "/{portfolio_id}/live/options/approval",
    response_model=OptionsLiveView,
    operation_id="setOptionsApproval",
    dependencies=needs(Permission.LIVE_MANAGE),
)
def set_options_approval(
    portfolio_id: PortfolioId,
    body: OptionsApprovalUpdate,
    services: ServicesDep,
    principal: PrincipalDep,
) -> OptionsLiveView:
    """Set the options approval level (none, covered, spreads or naked)
    with a reason. Needs a fresh second factor. It never turns options on
    by itself: the switch and the stage still apply."""
    return OptionsLiveService(services.context).set_level(principal, portfolio_id, body)


@router.post(
    "/{portfolio_id}/live/options/strategy",
    response_model=OptionRunView,
    status_code=201,
    operation_id="startOptionRealRun",
    dependencies=needs(Permission.LIVE_MANAGE),
)
def start_option_real_run(
    portfolio_id: PortfolioId, body: StartRealRun, services: ServicesDep, principal: PrincipalDep
) -> OptionRunView:
    """Run the strategy of a paper run with real money in your own broker
    portfolio. Needs a fresh second factor, an options level, and the
    evidence: a passed backtest on real quotes, 20 trading days on paper and
    one full expiry (409 names what is missing). Every order still waits
    for your approval as a ticket."""
    return services.option_strategies.start_real(principal, portfolio_id, body)


@router.get(
    "/{portfolio_id}/live/options/documents",
    response_model=OptionDocumentsView,
    operation_id="getOptionDocuments",
    dependencies=needs(Permission.READ),
)
def get_option_documents(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> OptionDocumentsView:
    """What is known about the key information documents for buying options
    in this portfolio, and whether its account needs them."""
    return services.option_strategies.documents(principal, portfolio_id)


@router.post(
    "/{portfolio_id}/live/options/documents",
    response_model=OptionDocumentsView,
    operation_id="recordOptionDocument",
    dependencies=needs(Permission.LIVE_MANAGE),
)
def record_option_document(
    portfolio_id: PortfolioId,
    body: RecordOptionDocument,
    services: ServicesDep,
    principal: PrincipalDep,
) -> OptionDocumentsView:
    """Record that the options on one underlying have a key information
    document at your broker, or that they have none. The newest answer
    counts, and a later refusal by the broker replaces it. Needs a fresh
    second factor."""
    return services.option_strategies.record_document(principal, portfolio_id, body)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
