"""The path to real money of one portfolio (REQ-UX-MONEY-13,
REQ-EXEC-STAGE-12).

One ordered list of every gate left between paper and live, so a person
sees the whole way and the next step in one place:

1. paper days, n of the gate's count (the auto gate's 20);
2. a recent replay that decided (roadmap 23.15);
3. the go-live check: every followed strategy promoted to ``active``;
4. a broker linked to the portfolio;
5. the owner's account checks, cleared by the owner alone
   (REQ-ACCT-REG-5, REQ-ACCT-REG-20);
6. the read-only gateway stage and broker paper, one gate each;
7. the broker paper sessions, a passing kill switch drill and the
   allocation;
8. the gate into ``live_small``, the first stage with real money.

Each item has a state (``done``, ``todo``, ``waiting`` for someone else,
``later`` behind an earlier stage), one sentence on where it stands, the
one action that clears it, and ``place``: which part of the console the
action lives on. The console maps a place to its own route.

Nothing here decides a promotion: :func:`~stonks.production.live.gates.gate_report`
still does, computed at that moment. This only reads it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Literal

from stonks.accounts.paper import TradedFollow, traded_follows
from stonks.plans.books import MixPlan, mix_plan_running
from stonks.production.live.gates import (
    GateCheck,
    GateFacts,
    GateReport,
    drill_check,
    gate_days,
    rehearsal_checks,
)
from stonks.production.live.owner_steps import OwnerStep
from stonks.production.live.path_dates import PathTimeline, path_dates
from stonks.production.live.replay import NO_PRICES, NO_STRATEGY
from stonks.production.live.settings import StageGateSettings
from stonks.production.live.stages import PRACTICE, LiveStage, stage_index, stage_path
from stonks.store.state import SqliteState

PathState = Literal["done", "todo", "waiting", "later"]
#: Where the action lives in the console.
PathPlace = Literal[
    "follows", "plans", "strategies", "connections", "profile", "stage", "allocation", "admin"
]

#: The items, in the order a person clears them. At an exchange with no
#: test account the two ``broker_paper`` items are the practice stage's:
#: the step is the same, the words are not (REQ-LEAD-COIN-18).
PATH_KEYS: tuple[str, ...] = (
    "paper_days",
    "recent_replay",
    "go_live",
    "broker",
    "account_checks",
    "stage_gateway_readonly",
    "stage_broker_paper",
    "broker_paper_sessions",
    "kill_switch_drill",
    "rehearsals",
    "allocation",
    "stage_live_small",
)

#: The stage the path ends at: the first that trades real money.
LIVE: LiveStage = "live_small"

_STAGE_TITLE: dict[str, str] = {
    "gateway_readonly": "Read-only gateway stage",
    "broker_paper": "Broker paper stage",
    "exchange_practice": "Practice stage",
    "live_small": "Real money stage (small)",
}


@dataclass(frozen=True)
class PathItem:
    key: str
    title: str
    state: PathState
    #: Where it stands, in one sentence.
    detail: str
    #: The one action that clears it (``None`` once done).
    action: str | None
    place: PathPlace | None
    value: Any = None
    required: Any = None
    #: The earliest date this gate can pass, counted in sessions of the
    #: portfolio's exchange from today's progress (REQ-LEAD-START-1).
    #: ``None`` once done or without a calendar.
    due: date | None = None


@dataclass(frozen=True)
class RealMoneyPath:
    portfolio_id: str
    stage: LiveStage
    items: tuple[PathItem, ...]
    #: The earliest date of the first real order (REQ-LEAD-START-1).
    first_real_order: date | None = None
    #: Sessions from today until then.
    first_real_order_sessions: int | None = None
    #: The steps Stonks cannot see, each ticked by the owner
    #: (REQ-LEAD-START-2).
    owner_steps: tuple[OwnerStep, ...] = ()

    @property
    def next_key(self) -> str | None:
        """The first item not done (``None``: the path is walked)."""
        return next((i.key for i in self.items if i.state != "done"), None)

    @property
    def ready(self) -> bool:
        return self.next_key is None


def real_money_path(
    state: SqliteState,
    portfolio_id: str,
    *,
    report: GateReport,
    facts: GateFacts,
    account_blockers: Sequence[str],
    settings: StageGateSettings,
    today: date,
    timeline: PathTimeline | None = None,
    owner_steps: Sequence[OwnerStep] = (),
) -> RealMoneyPath:
    """The path for ``portfolio_id``, read from the gate report computed
    now (``report``), what the service layer knows (``facts``) and the
    owner's account checks (``account_blockers``, empty when clear).
    With a ``timeline`` each gate not passed carries its earliest date.
    ``owner_steps``: the steps Stonks cannot see, with the owner's ticks."""
    current = report.from_stage
    here = stage_index(current)
    past_first_gate = here >= stage_index("gateway_readonly")
    past_paper = here > stage_index("broker_paper")
    paper: LiveStage = "broker_paper" if facts.route.test_account else PRACTICE
    subs = traded_follows(state, portfolio_id, today=today)
    plan = mix_plan_running(state, portfolio_id)
    items = [
        _paper_days(subs, settings.min_paper_days, past_first_gate)
        if plan is None
        else _plan_paper_days(plan, settings.min_paper_days, past_first_gate),
        _replay(report, mix=plan is not None),
        _go_live(subs, timeline) if plan is None else _MIX_NEEDS_NO_TEST,
        _broker(facts.broker_linked),
        _account(account_blockers),
        _stage_item("gateway_readonly", here, report),
        _stage_item(paper, here, report),
        _paper_sessions(state, portfolio_id, settings, here, paper),
        _drill(drill_check(state, portfolio_id, today, settings.drill_max_age_days), past_paper),
        _rehearsals(rehearsal_checks(state, portfolio_id, today, settings), past_paper, paper),
        _allocation(facts.allocation_set),
        _stage_item(LIVE, here, report, paper),
    ]
    assert tuple(i.key for i in items) == PATH_KEYS
    if timeline is None:
        return RealMoneyPath(
            portfolio_id=portfolio_id,
            stage=current,
            items=tuple(items),
            owner_steps=tuple(owner_steps),
        )
    dates = path_dates(
        stage=current,
        fewest_paper_days=plan.paper_days
        if plan is not None
        else min((f.paper_days for f in subs), default=0),
        timeline=timeline,
        metrics=report.metrics,
        settings=settings,
        today=today,
    )
    dated = tuple(replace(i, due=dates.due.get(i.key)) if i.state != "done" else i for i in items)
    return RealMoneyPath(
        portfolio_id=portfolio_id,
        stage=current,
        items=dated,
        first_real_order=dates.first_real_order,
        first_real_order_sessions=dates.first_real_order_sessions,
        owner_steps=tuple(owner_steps),
    )


# ---- the items ----------------------------------------------------------------------


def _paper_days(subs: Sequence[TradedFollow], need: int, passed: bool) -> PathItem:
    title = "Paper days"
    fewest = min((f.paper_days for f in subs), default=0)
    if not subs:
        return PathItem(
            "paper_days",
            title,
            "done" if passed else "todo",
            "No follow in this portfolio yet.",
            None if passed else "Follow an approved strategy here on Paper.",
            None if passed else "strategies",
            value=0,
            required=need,
        )
    done = passed or fewest >= need
    return PathItem(
        "paper_days",
        title,
        "done" if done else "todo",
        f"Paper days: {min(fewest, need) if done else fewest} of {need}.",
        None if done else "Keep the follow on Paper. Stonks counts each session.",
        None if done else "follows",
        value=fewest,
        required=need,
    )


def _plan_paper_days(plan: MixPlan, need: int, passed: bool) -> PathItem:
    """The paper days of the fixed mix plan that runs the portfolio
    (REQ-LEAD-PLAN-3)."""
    done = passed or plan.paper_days >= need
    todo = (
        "Resume the plan. Stonks counts each session it holds its mix on paper."
        if plan.status != "active"
        else "Keep the plan on paper. Stonks counts each session it holds its mix."
        if plan.acts
        else "Let the plan ask you first or act by itself, on paper."
    )
    return PathItem(
        "paper_days",
        "Paper days",
        "done" if done else "todo",
        f"Paper days of your plan: {min(plan.paper_days, need) if done else plan.paper_days}"
        f" of {need}.",
        None if done else todo,
        None if done else "plans",
        value=plan.paper_days,
        required=need,
    )


#: A fixed mix claims no edge, so there is nothing to approve (LEAD4).
_MIX_NEEDS_NO_TEST = PathItem(
    "go_live", "Approval check", "done", "A fixed mix needs no lab test.", None, None
)


def _replay(report: GateReport, *, mix: bool = False) -> PathItem:
    """The replay of recent sessions. One that had nothing to replay blocks
    no promotion, but it is not done either (U-15)."""
    title = "Recent replay"
    check = _check(report, "recent_replay")
    if report.target is None:
        return PathItem("recent_replay", title, "done", "Every gate is behind you.", None, None)
    if check is None:
        return PathItem(
            "recent_replay",
            title,
            "waiting",
            "No replay ran with this report.",
            "Open the stage to check again.",
            "stage",
        )
    if check.passed is False:
        return PathItem(
            "recent_replay",
            title,
            "todo",
            f"The replay of recent sessions did not pass: {check.detail}.",
            "Fix what the replay names, then check again.",
            "stage",
        )
    if check.passed is None and check.detail == NO_STRATEGY and mix:
        return PathItem(
            "recent_replay", title, "done", "A fixed mix has no strategy to replay.", None, None
        )
    if check.passed is None and check.detail == NO_STRATEGY:
        return PathItem(
            "recent_replay",
            title,
            "todo",
            "There is nothing to replay before a strategy trades here.",
            "Follow an approved strategy here on Paper.",
            "strategies",
        )
    if check.passed is None and check.detail == NO_PRICES:
        return PathItem(
            "recent_replay",
            title,
            "waiting",
            "There are no prices to replay yet.",
            "Your admin downloads the prices.",
            "admin",
        )
    replayed = check.value.get("sessions") if isinstance(check.value, dict) else None
    return PathItem(
        "recent_replay",
        title,
        "done",
        f"{check.detail[:1].upper()}{check.detail[1:]}.",
        None,
        None,
        value=len(replayed) if replayed else None,
    )


def _go_live(subs: Sequence[TradedFollow], timeline: PathTimeline | None = None) -> PathItem:
    title = "Approval check"
    if not subs:
        return PathItem(
            "go_live",
            title,
            "todo",
            "No followed strategy to check yet.",
            "Follow an approved strategy.",
            "strategies",
        )
    inactive = sorted(f.strategy_id for f in subs if f.status != "active")
    if inactive:
        counted_ = [s for s in (timeline.strategies if timeline else ()) if not s.active]
        slowest = max(counted_, key=lambda s: s.left, default=None)
        detail = f"Not approved yet: {', '.join(inactive)}."
        if slowest is not None:
            detail += (
                f" The approval check counts {min(slowest.days, slowest.need)} of"
                f" {slowest.need} paper days for {slowest.strategy_id}."
            )
        return PathItem(
            "go_live",
            title,
            "todo",
            detail,
            "Run the approval check and approve the strategy, or stop following it.",
            "strategies",
            value=None if slowest is None else slowest.days,
            required=None if slowest is None else slowest.need,
        )
    return PathItem("go_live", title, "done", "Every followed strategy is approved.", None, None)


def _broker(linked: bool) -> PathItem:
    if linked:
        return PathItem(
            "broker", "Broker connected", "done", "The portfolio trades at a broker.", None, None
        )
    return PathItem(
        "broker",
        "Broker connected",
        "todo",
        "No broker is linked to this portfolio.",
        "Connect a broker that can trade and link its account here.",
        "connections",
    )


def _account(blockers: Sequence[str]) -> PathItem:
    title = "Your account checks"
    if not blockers:
        return PathItem(
            "account_checks", title, "done", "Your account may use real money.", None, None
        )
    return PathItem(
        "account_checks",
        title,
        "todo",
        f"Still missing: {', '.join(blockers)}.",
        f"{blockers[0][:1].upper()}{blockers[0][1:]}.",
        "profile",
    )


def _stage_item(
    stage: LiveStage, here: int, report: GateReport, paper: LiveStage = "broker_paper"
) -> PathItem:
    key = f"stage_{'broker_paper' if stage == PRACTICE else stage}"
    title = _STAGE_TITLE[stage]
    at = stage_index(stage)
    if here >= at:
        return PathItem(key, title, "done", "This gate is passed.", None, None)
    if report.target != stage:
        prior = stage_path(test_account=paper != PRACTICE)[at - 1]
        before = _STAGE_TITLE.get(prior, prior)
        return PathItem(key, title, "later", f"Comes after: {before}.", None, None)
    if report.passed:
        return PathItem(
            key,
            title,
            "todo",
            "Every check passes. Move up when you are ready.",
            "Move up one stage on the stage card.",
            "stage",
        )
    failed = [c.name.replace("_", " ") for c in report.checks if c.passed is False]
    return PathItem(
        key,
        title,
        "todo",
        f"Still needed: {', '.join(failed)}.",
        "Open the stage to see what each check needs.",
        "stage",
    )


def _paper_sessions(
    state: SqliteState,
    portfolio_id: str,
    settings: StageGateSettings,
    here: int,
    stage: LiveStage,
) -> PathItem:
    practice = stage == PRACTICE
    title = "Practice sessions" if practice else "Broker paper sessions"
    need = settings.min_broker_paper_sessions
    n = len(gate_days(state, portfolio_id, stage=stage))
    paper = stage_index(stage)
    if here > paper:
        return PathItem(
            "broker_paper_sessions",
            title,
            "done",
            f"{title}: {max(n, need)} of {need}.",
            None,
            None,
            value=n,
            required=need,
        )
    if here < paper:
        return PathItem(
            "broker_paper_sessions",
            title,
            "later",
            "Starts once the portfolio is in practice."
            if practice
            else "Starts once the portfolio is in broker paper.",
            None,
            None,
            value=n,
            required=need,
        )
    done = n >= need
    return PathItem(
        "broker_paper_sessions",
        title,
        "done" if done else "todo",
        f"{title}: {n} of {need}.",
        None
        if done
        else "Let the book practise each session. Nothing is sent to the exchange."
        if practice
        else "Let the book trade at the broker's paper account each session.",
        None if done else "stage",
        value=n,
        required=need,
    )


def _said(detail: str) -> str:
    """A check's own words as a sentence. The command after the colon is the
    admin's, and the item's action names it (U-15)."""
    fact = detail.split(": ")[0]
    return f"{fact[:1].upper()}{fact[1:]}."


def _drill(check: GateCheck, passed_gate: bool) -> PathItem:
    title = "Stop trading drill"
    if passed_gate or check.passed:
        detail = check.detail if check.passed else "Passed at the gate into real money."
        return PathItem(
            "kill_switch_drill", title, "done", f"{detail[:1].upper()}{detail[1:]}.", None, None
        )
    return PathItem(
        "kill_switch_drill",
        title,
        "waiting",
        _said(check.detail),
        "Your admin runs the Stop trading drill (stonks halts drill).",
        "admin",
        value=check.value,
        required=check.required,
    )


def _rehearsals(checks: Sequence[GateCheck], passed_gate: bool, paper: LiveStage) -> PathItem:
    """The rehearsals of design section 1 and the time-off drill
    (REQ-EXEC-STAGE-7, REQ-EXEC-DOWN-8)."""
    from stonks.production.live.rehearsals import KIND_TITLES

    title = "Rehearsals"
    left = [c for c in checks if c.passed is not True]
    if passed_gate or not left:
        return PathItem(
            "rehearsals", title, "done", "Every rehearsal passed at the broker.", None, None
        )
    place = "at the practice stage" if paper == PRACTICE else "at the broker's paper account"
    names = ", ".join(KIND_TITLES[c.name.removeprefix("rehearsal_")] for c in left)
    return PathItem(
        "rehearsals",
        title,
        "waiting",
        f"Still to rehearse {place}: {names}.",
        "Your admin rehearses each one, then records it (stonks live rehearsal record).",
        "admin",
        value=len(checks) - len(left),
        required=len(checks),
    )


def _allocation(is_set: bool) -> PathItem:
    if is_set:
        return PathItem(
            "allocation", "Allocation", "done", "The amount to trade is set.", None, None
        )
    return PathItem(
        "allocation",
        "Allocation",
        "todo",
        "No amount is set, so nothing opens.",
        "Set the most Stonks may hold in this account.",
        "allocation",
    )


def _check(report: GateReport, name: str) -> GateCheck | None:
    return next((c for c in report.checks if c.name == name), None)
