"""StrategyService — registered strategies: list, detail, lifecycle status,
and resolving a :class:`StrategyRef` into a runnable strategy instance.

Status changes (BL-24) go through :func:`change_status`, the one service-level
entry point shared by every transport (API, MCP via the API, CLI, Studio): it
evaluates the go-live gate for a promotion and hands the report to
``StrategyRegistry.set_status``, which enforces the rules and writes the
audit row. Views carry each strategy's metadata card (BL-26) and history.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import date
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from stonks.accounts.audit import AuditLog
from stonks.accounts.default_book import ensure_default_subscription
from stonks.app.actors import actor_names
from stonks.app.catalog import CatalogService, class_path_of
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.pagination import Page
from stonks.app.plain_errors import ASK_ADMIN
from stonks.app.ranking import RankingService
from stonks.app.reasons import LongReason
from stonks.app.serialize import FiniteFloat, UtcText, finite, to_jsonable
from stonks.app.strategy_access import (
    approver_id,
    hold_live_follows,
    manages,
    refuse_restarting_others,
    require_manager,
    visible_creator,
)
from stonks.app.strategy_figures import StrategyProvenance, load_provenance
from stonks.app.strategy_names import (
    approved_by_override,
    draft_refs,
    status_label,
    strategy_authors,
    strategy_display_name,
)
from stonks.app.strategy_trials import strategy_trials
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.protocols import Strategy
from stonks.ingest.data_dependencies import (
    DataUpdate,
    describe,
    index_universe_ids,
    kinds_for_strategy,
)
from stonks.ingest.redact import format_exception
from stonks.logging import get_logger
from stonks.production.golive import evaluate_golive
from stonks.registry.materiality import MaterialityTier
from stonks.registry.reviews import ReviewOutcome, ReviewState, record_review, review_states
from stonks.registry.store import (
    ArtifactChangedError,
    GovernanceError,
    PromotionRefused,
    StatusChange,
    StrategyHandle,
    log_intervention,
)
from stonks.strategies.base import AlphaFamily, Premise, StrategyMetadata, strategy_metadata

StrategyStatus = Literal["active", "shadow", "retired"]
_STATUSES = ("active", "shadow", "retired")

_log = get_logger("stonks.app.strategies")


class FailingCheck(BaseModel):
    """One go-live check that failed (``GoLiveCheck`` without ``passed``)."""

    name: str
    detail: str = ""
    value: float | None = None
    limit: float | None = None


class PromotionRefusedError(ConflictError):
    """A promotion the go-live gate refused (HTTP 409). ``failures`` lists
    the failing go-live checks as ``"name: detail"`` lines, so transports
    can show them one per line; ``checks`` holds them structured, and the
    API returns them as the problem's ``failing_checks``."""

    def __init__(
        self,
        message: str,
        failures: list[str] | None = None,
        checks: list[FailingCheck] | None = None,
    ) -> None:
        super().__init__(message)
        self.failures = list(failures or [])
        self.checks = list(checks or [])

    def problem_extensions(self) -> dict[str, Any]:
        """Extra problem-details members (``api.errors`` adds them)."""
        return {"failing_checks": [c.model_dump() for c in self.checks]}


class StrategyRef(BaseModel):
    """Which strategy to run: a registered id, or a catalog class + params.

    Exactly one of ``strategy_id`` / ``class_path`` is set. Future sources
    of runnable strategies (e.g. a studio draft id) become one more
    alternative here and one more branch in :meth:`StrategyService.resolve`.
    """

    strategy_id: str | None = None
    class_path: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        if (self.strategy_id is None) == (self.class_path is None):
            raise ValueError("set exactly one of strategy_id or class_path")
        return self


class SurvivalReportView(BaseModel):
    test_id: str
    passed: bool
    metrics: dict[str, FiniteFloat]
    notes: str
    #: The threshold and options the test ran with (REQ-LAB-SURV-16).
    options: dict[str, Any] = Field(default_factory=dict)
    #: The test had no question to answer (REQ-FLOW-HONEST-17): show "Not
    #: needed", never a pass or a fail, and leave it out of every count.
    not_needed: bool = False


class StrategyMetadataView(BaseModel):
    """The strategy's hypothesis card and capability hooks (BL-26)."""

    hypothesis: str
    alpha_family: AlphaFamily
    premise: Premise
    label_horizon_bars: int
    required_history_bars: int


class StatusChangeView(BaseModel):
    """One audited status change or intervention (BL-24)."""

    id: int
    kind: str
    from_status: str | None
    to_status: str | None
    #: The words people read for the two statuses (REQ-STRAT-UI-9).
    from_label: str | None = None
    to_label: str | None = None
    actor: str
    #: The person's display name; null for the system or a deleted account.
    actor_name: str | None = None
    #: Stonks made the change on its own (the quit rule, a registration).
    automatic: bool = False
    reason: str
    override: bool
    golive_passed: bool | None
    golive_report: dict[str, Any] | None
    created_at: UtcText


class StatusChangeRequest(BaseModel):
    """Body of a status-change route (promote / retire / shadow, Studio
    enable / disable). Every change needs a ``reason``; a promotion without
    a passing go-live check needs ``override`` plus a ``reason`` of at least
    20 characters."""

    model_config = ConfigDict(extra="forbid")

    reason: LongReason
    override: bool = False
    #: Deprecated and ignored: the audit actor is always the signed-in
    #: caller. Still accepted so old clients don't get a 422.
    actor: str | None = Field(default=None, min_length=1, max_length=100)


class StarterLabelView(BaseModel):
    """Set on a strategy of the starter set (``stonks starter install``):
    a simple reference shipped with Stonks, On trial like any other."""

    title: str
    summary: str


class StrategyReviewView(BaseModel):
    """The periodic review of an approved strategy (REQ-STRAT-MON-4)."""

    approved_at: date | None = None
    last_reviewed_at: date | None = None
    last_reviewed_by: str | None = None
    #: Set while the strategy is approved: the last review (or the
    #: approval) plus ``every_days``.
    next_review_on: date | None = None
    #: The next review date has passed: "Review due". Trading goes on.
    due: bool = False
    #: How much hangs on it, from who follows it (REQ-STRAT-INV-7).
    tier: MaterialityTier = "research"
    #: Days between reviews at this tier (``[registry] review_every_days*``).
    every_days: int | None = None
    #: What the last review found (REQ-STRAT-MON-5): passed, watch or retire.
    last_outcome: ReviewOutcome | None = None

    @classmethod
    def of(cls, state: ReviewState) -> StrategyReviewView:
        return cls(
            approved_at=state.approved_at,
            last_reviewed_at=state.last_reviewed_at,
            last_reviewed_by=state.last_reviewed_by,
            next_review_on=state.next_review_on,
            due=state.due,
            tier=state.tier,
            every_days=state.every_days,
            last_outcome=state.last_outcome,  # type: ignore[arg-type]
        )


class ReviewRequest(BaseModel):
    """Body of ``POST /api/strategies/{id}/review``. ``notes`` is the
    reason. ``watch`` and ``retire`` need one (REQ-STRAT-MON-5)."""

    model_config = ConfigDict(extra="forbid")

    notes: str = Field(default="", max_length=2_000)
    outcome: ReviewOutcome = Field(
        default="passed",
        description=(
            "passed: it trades like its lab result. watch: keep it and look again soon. "
            "retire: stop it, which retires the strategy too."
        ),
    )


class StrategyReportRequest(BaseModel):
    """Body of ``POST /api/strategies/{id}/report`` (REQ-STRAT-SEC-10)."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(
        min_length=1, max_length=1_000, description="What is wrong with it, in your words."
    )


class StrategyReportView(BaseModel):
    """The answer to a report: the admins were told."""

    reported: bool = True


class StrategySummary(BaseModel):
    id: str
    #: The name people read: a starter's title, the Studio draft's name, or
    #: the id in words (``etf_trend`` reads "ETF trend").
    name: str = ""
    #: The Studio draft it was registered from, or null.
    draft_id: str | None = None
    #: What kind of strategy it is, in the Lab's words ("Moving average
    #: trend"), or "" when its class cannot be loaded.
    kind: str = ""
    #: A wrapped strategy in words, from the inside out ("Momentum, only when
    #: the market is above its 200-day average"), or "" when nothing wraps it.
    in_words: str = ""
    #: It learns from data, so it has model versions to refit (roadmap 22.6).
    retrainable: bool = False
    class_path: str
    status: StrategyStatus
    status_label: str = Field(
        default="",
        description="The status in the console's words: On trial, Approved, Approved by "
        "override or Retired.",
    )
    approved_by_override: bool = Field(
        default=False,
        description="Approved without a passing approval check, by an override with a reason.",
    )
    params: dict[str, Any]
    applicable_asset_classes: list[str]
    metadata: StrategyMetadataView
    created_at: UtcText
    updated_at: UtcText
    starter: StarterLabelView | None = Field(
        default=None, description="Set for a starter strategy: its plain title and summary."
    )
    review: StrategyReviewView = Field(
        default_factory=StrategyReviewView,
        description="The periodic review: next date and whether it is due (approved only).",
    )
    created_by: str | None = Field(
        default=None,
        description=(
            "Who made it (REQ-STRAT-REG-16): your own user id, member for another person "
            "(admins read the id), or lab, studio, starter or system when no person is on "
            "record. Null for a strategy registered before it was kept."
        ),
    )
    code_identity: dict[str, Any] | None = Field(
        default=None,
        description=(
            "The code it was registered with (REQ-STRAT-REG-17): kind package with git_sha "
            "and source_hash, or kind user_code with code_sha256. Null when not recorded."
        ),
    )


class QuitRuleView(BaseModel):
    """The quit rule as it applies to this strategy (REQ-STRAT-MON-7)."""

    #: The attributed drawdown since promotion that trips it, as a fraction;
    #: ``None`` when no backtest drawdown is on record (it is skipped).
    limit: FiniteFloat | None
    #: ``oos_multiple`` or ``mc_trades.p95_max_dd``.
    limit_source: str | None
    quit_multiple: float
    #: ``real_money``: demote only while followed in auto with real money.
    auto_demote_setting: Literal["real_money", "always", "never"]
    #: Someone follows it in auto at a real-money portfolio now.
    followed_with_real_money: bool
    #: A breach today moves it to shadow (else it only alerts the admins).
    auto_demote: bool


class NotifiedView(BaseModel):
    """Who a status change told (REQ-STRAT-STATE-9): everybody who follows
    the strategy, in any mode, and the owners of the portfolios asked what to
    do with its positions. Counted, not named: who follows a strategy is each person's
    own business."""

    people: int = Field(default=0, description="How many people were told.")
    you: bool = Field(default=False, description="The caller is one of them.")


class StrategyDetail(StrategySummary):
    #: Who made the strategy, named in the follow dialog (REQ-QUAL-COMP-6),
    #: or null when nobody is on record.
    author: str | None = None
    #: Settings the lab ever tried for it (P2): its Studio draft's, or its
    #: class's over every recorded run. 0 when the lab never ran it.
    n_trials: int = 0
    survival_reports: list[SurvivalReportView]
    status_history: list[StatusChangeView]
    quit_rule: QuitRuleView
    #: The lab run that registered it (REQ-STRAT-INV-4).
    provenance: StrategyProvenance = Field(default_factory=StrategyProvenance)
    #: The caller may demote, retire, review or swap it: its author or an
    #: admin (the API checks again).
    can_manage: bool = False
    #: Set on the answer to a status change only (REQ-STRAT-STATE-9).
    notified: NotifiedView | None = None
    #: REQ-DATA-LOSS-7: when the index membership, fundamentals or
    #: calendars it reads last updated. A stale one holds it from opening
    #: anything new in the tick.
    data_updates: list[DataUpdate] = Field(default_factory=list)


class StrategyStatusCounts(BaseModel):
    """How many registered strategies are in each lifecycle status."""

    active: int
    shadow: int
    retired: int
    total: int


class StrategyService:
    def __init__(self, context: AppContext, catalog: CatalogService) -> None:
        self._ctx = context
        self._catalog = catalog
        #: Called with the strategy id after it turned active, outside the
        #: status transaction (the kept lake snapshot, REQ-LAB-REPRO-9). A
        #: hook that raises is logged and never fails the promotion.
        self.on_active: list[Callable[[str], None]] = []

    def list(
        self,
        *,
        status: str | None = None,
        q: str | None = None,
        created_by: str | None = None,
        limit: int,
        offset: int,
        principal: Principal | None = None,
    ) -> Page[StrategySummary]:
        """``q`` keeps strategies whose id or class path contains it
        (case-insensitive). ``created_by`` keeps those one person or source
        made (REQ-STRAT-REG-16), as ``principal`` reads the maker: another
        person is ``member`` to somebody who is no admin."""
        if status is not None and status not in _STATUSES:
            raise ValidationError(f"status must be one of {list(_STATUSES)}, got {status!r}")
        creator = (created_by or "").strip() or None
        with self._ctx.registry() as registry:
            handles = registry.list_all(status=status)
        if creator:
            handles = [h for h in handles if visible_creator(h.created_by, principal) == creator]
        needle = (q or "").strip().lower()
        if needle:
            handles = [
                h for h in handles if needle in h.id.lower() or needle in h.class_path.lower()
            ]
        page = handles[offset : offset + limit]
        with self._ctx.state() as state:
            drafts = draft_refs(state, [h.id for h in page])
            reviews = self._reviews(state, [h.id for h in page])
            overridden = approved_by_override(state, [h.id for h in page])
        items = [
            self._summary(
                h, drafts.get(h.id), reviews.get(h.id), principal, override=h.id in overridden
            )
            for h in page
        ]
        return Page[StrategySummary](items=items, total=len(handles), limit=limit, offset=offset)

    def counts(self) -> StrategyStatusCounts:
        with self._ctx.state() as state:
            rows = state.sql("SELECT status, COUNT(*) AS n FROM strategies GROUP BY status")
        by_status = dict.fromkeys(_STATUSES, 0) | {r["status"]: int(r["n"]) for r in rows}
        return StrategyStatusCounts(
            active=by_status["active"],
            shadow=by_status["shadow"],
            retired=by_status["retired"],
            total=sum(by_status.values()),
        )

    def get(self, strategy_id: str, principal: Principal | None = None) -> StrategyDetail:
        with self._ctx.registry() as registry:
            handle = next((h for h in registry.list_all() if h.id == strategy_id), None)
            if handle is None:
                raise NotFoundError(f"no strategy with id {strategy_id!r}")
            reports = registry.get_reports(strategy_id)
            history = registry.status_history(strategy_id)
        with self._ctx.state() as state:
            draft = draft_refs(state, [strategy_id]).get(strategy_id)
            author = strategy_authors(state, [strategy_id])[strategy_id]
            review = self._reviews(state, [strategy_id]).get(strategy_id)
            override = strategy_id in approved_by_override(state, [strategy_id])
            quit_view = self._quit_view(state, strategy_id, reports)
            can_manage = manages(state, principal, strategy_id)
            names = actor_names(state, (c.actor for c in history))
            n_trials = strategy_trials(state, strategy_id, handle.class_path)
        return StrategyDetail(
            **self._summary(handle, draft, review, principal, override=override).model_dump(),
            author=author,
            n_trials=n_trials,
            survival_reports=[
                SurvivalReportView(
                    test_id=r.test_id,
                    passed=r.passed,
                    metrics={k: finite(v) for k, v in dict(r.metrics).items()},
                    notes=r.notes,
                    options=dict(r.options),
                    not_needed=r.not_needed,
                )
                for r in reports
            ],
            status_history=[_change_view(c, names) for c in history],
            quit_rule=quit_view,
            provenance=load_provenance(handle.artifact_path),
            can_manage=can_manage,
            data_updates=self._data_updates(handle.class_path, handle.params),
        )

    def _data_updates(self, class_path: str, params: dict[str, Any]) -> list[DataUpdate]:
        """REQ-DATA-LOSS-7: the kinds it reads, with their last update. A
        busy lake leaves the dates empty, never the page."""
        production = self._ctx.settings.production
        universe = production.universe if isinstance(production.universe, str) else None
        try:
            with self._ctx.lake() as lake:
                index = universe is not None and universe in index_universe_ids(lake)
                kinds = kinds_for_strategy(class_path, params, index_universe=index)
                return describe(lake, kinds, production.data_age)
        except Exception as exc:
            _log.warning("strategies.data_updates_unreadable", error=str(exc))
            return []

    def history(self, strategy_id: str) -> list[StatusChangeView]:
        """The strategy's audited status changes, oldest first."""
        return self.get(strategy_id).status_history

    def set_status(
        self,
        strategy_id: str,
        status: StrategyStatus,
        *,
        actor: str = "api",
        reason: str | None = None,
        override: bool = False,
        principal: Principal | None = None,
    ) -> StrategyDetail:
        """``principal`` is the signed-in caller. Anything but an approval
        then needs the strategy's author or an admin."""
        if principal is not None and status != "active":
            self.require_manager(principal, strategy_id)
        told: list[str] = []
        change = change_status(
            self._ctx,
            strategy_id,
            status,
            actor=actor,
            reason=reason,
            override=override,
            notified=told,
        )
        if change is not None and status == "active":
            for hook in self.on_active:
                try:
                    hook(strategy_id)
                except Exception as exc:
                    _log.warning(
                        "strategy.on_active_failed", strategy_id=strategy_id, error=str(exc)
                    )
        detail = self.get(strategy_id, principal)
        people = set(told)
        me = principal.user_id if principal is not None else None
        detail.notified = NotifiedView(people=len(people), you=me is not None and me in people)
        return detail

    def require_manager(self, principal: Principal, strategy_id: str) -> None:
        """404 for an unknown strategy, 403 for anyone but its author and
        the admins."""
        with self._ctx.state() as state:
            if not state.sql("SELECT 1 FROM strategies WHERE id = ?", [strategy_id]):
                raise NotFoundError(f"no strategy with id {strategy_id!r}")
            require_manager(state, principal, strategy_id)

    def promote(
        self,
        strategy_id: str,
        *,
        actor: str = "api",
        reason: str | None = None,
        override: bool = False,
    ) -> StrategyDetail:
        """Move to ``active``: needs a passing go-live check, or
        ``override=True`` with a reason of at least 20 characters."""
        return self.set_status(strategy_id, "active", actor=actor, reason=reason, override=override)

    def retire(
        self, strategy_id: str, *, actor: str = "api", reason: str | None = None
    ) -> StrategyDetail:
        return self.set_status(strategy_id, "retired", actor=actor, reason=reason)

    def shadow(
        self, strategy_id: str, *, actor: str = "api", reason: str | None = None
    ) -> StrategyDetail:
        return self.set_status(strategy_id, "shadow", actor=actor, reason=reason)

    def mark_reviewed(
        self,
        strategy_id: str,
        *,
        actor: str,
        notes: str = "",
        outcome: ReviewOutcome = "passed",
        principal: Principal | None = None,
    ) -> StrategyDetail:
        """Record the periodic review of an approved strategy by its author
        or an admin (REQ-STRAT-MON-4): the next review is due after
        its tier's number of days. Only an approved strategy is reviewed.

        The ``outcome`` (REQ-STRAT-MON-5) is logged with the review and as a
        ``review`` intervention. ``watch`` and ``retire`` need a reason in
        ``notes``. ``retire`` then retires the strategy through the one
        status writer, with the same reason."""
        text = notes.strip()
        if outcome != "passed" and not text:
            raise ValidationError(f"a review that ends in {outcome!r} needs a reason")
        if principal is not None:
            self.require_manager(principal, strategy_id)
        with self._ctx.state() as state:
            rows = state.sql("SELECT status FROM strategies WHERE id = ?", [strategy_id])
            if not rows:
                raise NotFoundError(f"no strategy with id {strategy_id!r}")
            if rows[0]["status"] != "active":
                raise ConflictError("only an approved strategy has a periodic review")
            with state.transaction():
                record_review(state, strategy_id, actor=actor, notes=notes, outcome=outcome)
                log_intervention(
                    state,
                    "review",
                    actor=actor,
                    reason=_review_reason(outcome, text),
                    strategy_id=strategy_id,
                )
                AuditLog(state).record(
                    actor,
                    "strategy.reviewed",
                    "strategy",
                    strategy_id,
                    details={"notes": notes, "outcome": outcome},
                )
        if outcome == "retire":
            change_status(
                self._ctx,
                strategy_id,
                "retired",
                actor=actor,
                reason=_review_reason(outcome, text),
            )
        return self.get(strategy_id, principal)

    def report(self, strategy_id: str, *, principal: Principal, reason: str) -> StrategyReportView:
        """Tell the admins that someone finds a registered strategy wrong or
        abusive (REQ-STRAT-SEC-10). Anyone signed in may: the shared registry
        has no listing approval (Owner S9). Logged to the audit trail. The
        admins get one alert per person and strategy a day."""
        from stonks.core.text import capped
        from stonks.notify.events import Audience, Event
        from stonks.notify.router import configured_router

        text = capped(reason, 1_000)
        if not text:
            raise ValidationError("say what is wrong with it")
        with self._ctx.state() as state:
            if not state.sql("SELECT 1 FROM strategies WHERE id = ?", [strategy_id]):
                raise NotFoundError(f"no strategy with id {strategy_id!r}")
            name = strategy_display_name(
                strategy_id,
                draft_name=(draft_refs(state, [strategy_id]).get(strategy_id) or ("", ""))[1],
            )
            AuditLog(state).record(
                principal.actor,
                "strategy.reported",
                "strategy",
                strategy_id,
                details={"reason": text},
            )
            day = SYSTEM_CLOCK.now().date().isoformat()
            event = Event(
                category="system",
                level="warning",
                title="A strategy was reported",
                body=(
                    f"Someone reported the strategy {capped(name, 100)}: {capped(text, 300)} "
                    "Open it to read it, and retire it if it should not be shared."
                ),
                audience=Audience.admins(),
                dedupe_key=f"strategy_report:{strategy_id}:{principal.user_id}:{day}",
                deep_link=f"/strategies/{strategy_id}",
                strategy_id=strategy_id,
            )
            try:
                configured_router(state).publish(event)
            except Exception as exc:
                _log.error("strategy.report_alert_failed", strategy_id=strategy_id, error=str(exc))
        _log.info("strategy.reported", strategy_id=strategy_id, actor=principal.actor)
        return StrategyReportView()

    def _reviews(self, state: Any, ids: list[str]) -> dict[str, StrategyReviewView]:
        today = SYSTEM_CLOCK.now().date()
        every = self._ctx.settings.registry.review_days()
        return {
            r.strategy_id: StrategyReviewView.of(r)
            for r in review_states(state, today, every, strategy_ids=ids)
        }

    def promotion_warnings(self, strategy_id: str) -> list[str]:
        """Non-blocking concerns to show before promoting (e.g. an empty
        hypothesis card, P1)."""
        return _promotion_warnings(self.get(strategy_id).metadata)

    # ---- resolving refs ----------------------------------------------------

    def strategy_class(self, ref: StrategyRef) -> type:
        """The class a ref points at, without instantiating it."""
        if ref.class_path is not None:
            return self._catalog.strategy_class(ref.class_path)
        # A registered strategy was vetted when it was registered: load it
        # through the registry (like ``resolve``), not the catalog
        # allow-list, which only gates class paths sent by clients.
        return type(self._load_registered(ref.strategy_id or ""))

    def pinned[R: BaseModel](self, request: R, owner_id: str | None) -> R:
        """``request`` with every ranking system its strategy names written
        out whole, so what is tested is what later trades
        (REQ-LEAD-RANK-6). Another person's system is a 404."""
        ref: StrategyRef = request.strategy  # type: ignore[attr-defined]
        params = RankingService(self._ctx).pin_params(owner_id, ref.params)
        if params == ref.params:
            return request
        return request.model_copy(update={"strategy": ref.model_copy(update={"params": params})})

    def resolve(self, ref: StrategyRef) -> Strategy:
        """Instantiate the strategy a ref points at. Registered ids load
        through the registry (restoring fitted state); class paths must be
        offered by the catalog and get their params validated."""
        if ref.strategy_id is not None:
            return self._load_registered(ref.strategy_id)
        cls = self._catalog.strategy_class(ref.class_path or "")
        try:
            return cls(dict(ref.params))
        except ValueError as exc:  # the parameter check, written for people
            raise ValidationError(f"invalid params for {class_path_of(cls)}: {exc}") from None
        except (TypeError, KeyError) as exc:
            raise ValidationError(f"invalid params for {class_path_of(cls)}").with_detail(
                format_exception(exc)
            ) from None

    # ---- internals ---------------------------------------------------------

    def _load_registered(self, strategy_id: str) -> Strategy:
        """The registered strategy. A bundle that cannot be loaded is one
        plain sentence, with the raw error for admins (REQ-STRAT-XC-2)."""
        with self._ctx.registry() as registry:
            if not any(h.id == strategy_id for h in registry.list_all()):
                raise NotFoundError(f"no strategy with id {strategy_id!r}")
            try:
                return registry.load(strategy_id)
            except KeyError:
                raise NotFoundError(f"no strategy with id {strategy_id!r}") from None
            except ArtifactChangedError as exc:
                raise ConflictError(str(exc)) from None
            except Exception as exc:
                _log.warning(
                    "strategy.load_failed", strategy_id=strategy_id, error_type=type(exc).__name__
                )
                raise ConflictError(
                    f"The saved files of strategy {strategy_id!r} could not be loaded. {ASK_ADMIN}"
                ).with_detail(format_exception(exc)) from None

    def _quit_view(self, state: Any, strategy_id: str, reports: Any) -> QuitRuleView:
        from stonks.production.quit_rule import (
            auto_demotes,
            followed_with_real_money,
            quit_limit,
        )

        settings = self._ctx.settings.production.quit_rule
        metrics = {r.test_id: dict(r.metrics) for r in reports}
        limit = quit_limit(metrics, settings)
        setting: Literal["real_money", "always", "never"] = (
            "real_money"
            if settings.auto_demote is None
            else ("always" if settings.auto_demote else "never")
        )
        return QuitRuleView(
            limit=limit[0] if limit else None,
            limit_source=limit[1] if limit else None,
            quit_multiple=settings.quit_multiple,
            auto_demote_setting=setting,
            followed_with_real_money=followed_with_real_money(
                state, strategy_id, self._ctx.settings
            ),
            auto_demote=auto_demotes(state, strategy_id, settings, self._ctx.settings),
        )

    def _summary(
        self,
        h: StrategyHandle,
        draft: tuple[str, str] | None = None,
        review: StrategyReviewView | None = None,
        principal: Principal | None = None,
        *,
        override: bool = False,
    ) -> StrategySummary:
        from stonks.starter import starter_info

        meta = _describe(h.class_path, h.params)
        kind, retrainable, in_words = _class_facts(h.class_path, h.params)
        starter = starter_info(h.id)
        return StrategySummary(
            id=h.id,
            name=strategy_display_name(h.id, draft_name=draft[1] if draft else None),
            draft_id=draft[0] if draft else None,
            kind=kind,
            in_words=in_words,
            retrainable=retrainable,
            class_path=h.class_path,
            status=h.status,  # type: ignore[arg-type]
            status_label=status_label(h.status, override=override) or "",
            approved_by_override=override,
            params=to_jsonable(h.params),
            applicable_asset_classes=list(meta.applicable_asset_classes),
            metadata=StrategyMetadataView(
                hypothesis=meta.hypothesis,
                alpha_family=meta.alpha_family,
                premise=meta.premise,
                label_horizon_bars=meta.label_horizon_bars,
                required_history_bars=meta.required_history_bars,
            ),
            created_at=h.created_at,
            updated_at=h.updated_at,
            starter=StarterLabelView(title=starter.title, summary=starter.summary)
            if starter is not None
            else None,
            review=review or StrategyReviewView(),
            created_by=visible_creator(h.created_by, principal),
            code_identity=h.code_identity,
        )


def change_status(
    ctx: AppContext,
    strategy_id: str,
    status: str,
    *,
    actor: str,
    reason: str | None = None,
    override: bool = False,
    notified: list[str] | None = None,
) -> StatusChange | None:
    """The service-level status change every transport uses.

    A move to ``active`` evaluates the go-live gate (``[golive]`` policy)
    and passes the report to the registry, which refuses the promotion
    unless it passed or ``override`` comes with a long enough reason; the
    report is stored with the audit row either way. A promotion by the owner
    of ``pf_default`` also subscribes it to the strategy in paper when it has
    no follow (``accounts.default_book``), in the same transaction. Nobody
    else's follow, mode or portfolio changes (Owner S10): a stopped strategy
    other people still follow must go back on trial first. Demotions need a
    reason. Maps registry errors onto service errors: unknown id ->
    ``NotFoundError``, refused promotion -> ``ConflictError``, a broken
    rule (missing actor / reason) -> ``ValidationError``. ``notified``, when
    given, gets the user id of each person the change told (REQ-STRAT-STATE-9).
    """
    told: list[str] = notified if notified is not None else []
    if status not in _STATUSES:
        raise ValidationError(f"status must be one of {list(_STATUSES)}, got {status!r}")
    with ctx.state() as state:
        registry = ctx.registry_on(state)
        try:
            report = (
                evaluate_golive(
                    state,
                    registry,
                    strategy_id,
                    ctx.settings.golive,
                    production_universe=ctx.settings.production.universe,
                )
                if status == "active"
                else None
            )
            with state.transaction():
                approver = approver_id(actor)
                current = _status_of(state, strategy_id)
                if status == "active" and current == "retired":
                    refuse_restarting_others(state, strategy_id, approver)
                change = registry.set_status(
                    strategy_id,
                    status,
                    actor=actor,
                    reason=reason,
                    golive_report=report,
                    override=override,
                )
                if change is not None:
                    _audit_status(state, change)
                    # the registry told every follower once, with the pause of
                    # their live follows (production.status_notices)
                    told.extend(_followers(state, strategy_id))
                if change is not None and status == "active":
                    paused = hold_live_follows(state, strategy_id, str(current))
                    told.extend(_subscription_owners(state, paused))
                    # the default book follows what its owner approves, in
                    # paper at every broker (REQ-STRAT-GATE-18)
                    ensure_default_subscription(state, strategy_id, approved_by=approver)
        except KeyError:
            raise NotFoundError(f"no strategy with id {strategy_id!r}") from None
        except PromotionRefused as exc:
            raise PromotionRefusedError(
                str(exc), _failed_checks(report), _failing_checks(report)
            ) from None
        except GovernanceError as exc:
            raise ValidationError(str(exc)) from None
        if change is not None and (
            status == "retired" or (status == "shadow" and change.from_status == "active")
        ):
            # REQ-STRAT-XA-2: each owner holding its positions decides
            from stonks.accounts.retirement import ask_retirement_choices

            asked = ask_retirement_choices(state, strategy_id)
            told.extend(choice.owner_id for choice in asked)
            if asked:
                _log.info("strategy.retirement_asked", strategy_id=strategy_id, asked=len(asked))
        if change is not None and status == "active":
            handle = next(h for h in registry.list_all() if h.id == strategy_id)
            for warning in _promotion_warnings(_describe(handle.class_path, handle.params)):
                _log.warning("strategy.promotion_warning", strategy_id=strategy_id, warning=warning)
    if change is not None:
        _log.info(
            "strategy.status_changed",
            strategy_id=strategy_id,
            from_status=change.from_status,
            status=status,
            actor=change.actor,
            override=change.override,
            golive_passed=change.golive_passed,
        )
    return change


def _followers(state: Any, strategy_id: str) -> list[str]:
    """Everybody with a follow of ``strategy_id`` that is on, in any mode."""
    rows = state.sql(
        "SELECT DISTINCT user_id FROM subscriptions WHERE strategy_id = ? AND enabled = 1",
        [strategy_id],
    )
    return [str(r["user_id"]) for r in rows]


def _subscription_owners(state: Any, subscription_ids: list[str]) -> list[str]:
    if not subscription_ids:
        return []
    marks = ",".join("?" * len(subscription_ids))
    rows = state.sql(
        f"SELECT p.owner_id AS owner FROM subscriptions s JOIN portfolios p"
        f" ON p.id = s.portfolio_id WHERE s.id IN ({marks})",
        subscription_ids,
    )
    return [str(r["owner"]) for r in rows if r["owner"]]


def _status_of(state: Any, strategy_id: str) -> str | None:
    rows = state.sql("SELECT status FROM strategies WHERE id = ?", [strategy_id])
    return str(rows[0]["status"]) if rows else None


def _audit_status(state: Any, change: StatusChange) -> None:
    """The ``audit_log`` twin of the ``status_changes`` row: who, through
    which credential, from what to what and why (REQ-QUAL-LIFT-2)."""
    AuditLog(state).record(
        change.actor,
        "strategy.status",
        "strategy",
        change.strategy_id,
        details={
            "old": change.from_status,
            "new": change.to_status,
            "reason": change.reason,
            "override": change.override,
        },
    )


def _failed_checks(report: Any) -> list[str]:
    return [
        f"{c.name}: {c.detail}" if c.detail else c.name
        for c in getattr(report, "checks", None) or []
        if not c.passed
    ]


def _failing_checks(report: Any) -> list[FailingCheck]:
    return [
        FailingCheck(
            name=c.name,
            detail=c.detail or "",
            value=_finite_or_none(c.value),
            limit=_finite_or_none(c.limit),
        )
        for c in getattr(report, "checks", None) or []
        if not c.passed
    ]


def _finite_or_none(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _review_reason(outcome: str, text: str) -> str:
    """The logged reason of a periodic review (REQ-STRAT-MON-5)."""
    head = f"Periodic review: {outcome}"
    return f"{head}. {text}" if text else head


def _promotion_warnings(meta: StrategyMetadata | StrategyMetadataView) -> list[str]:
    warnings = []
    if not meta.hypothesis.strip():
        warnings.append(
            "hypothesis is empty: state the mechanism, counterparty and failure mode (P1)"
        )
    return warnings


def _is_automatic(actor: str) -> bool:
    """Stonks itself, not a person. ``service:cli`` is someone at the shell."""
    return actor == "system" or (actor.startswith("service:") and actor != "service:cli")


def _change_view(c: StatusChange, names: dict[str, str]) -> StatusChangeView:
    return StatusChangeView(
        id=c.id,
        kind=c.kind,
        from_status=c.from_status,
        to_status=c.to_status,
        from_label=status_label(c.from_status),
        to_label=status_label(c.to_status, override=c.override),
        actor=c.actor,
        actor_name=names.get(c.actor),
        automatic=_is_automatic(c.actor),
        reason=c.reason,
        override=c.override,
        golive_passed=c.golive_passed,
        golive_report=c.golive_report,
        created_at=c.created_at,
    )


def _class_facts(class_path: str, params: dict[str, Any]) -> tuple[str, bool, str]:
    """The class's plain title (as the Lab names it), whether it learns from
    data and its wrapper chain in words; ``("", False, "")`` when the class
    cannot be loaded."""
    import importlib

    from stonks.lifecycle.retrain import is_retrainable
    from stonks.strategies.words import plain_title, strategy_words

    try:
        module_name, cls_name = class_path.split(":", 1)
        cls = getattr(importlib.import_module(module_name), cls_name)
    except Exception:
        return "", False, ""
    try:
        instance = cls(dict(params))
        retrainable, in_words = is_retrainable(instance), strategy_words(instance)
    except Exception:
        retrainable, in_words = False, ""
    return plain_title(cls), retrainable, in_words


def _describe(class_path: str, params: dict[str, Any]) -> StrategyMetadata:
    """The strategy's metadata, read off an instance built from its params
    when it can be (what it actually trades: ``RuleStrategy`` takes classes
    from its spec's universe, a wrapper from its inner strategy, any
    strategy from an ``asset_classes`` override), else off the class."""
    import importlib

    try:
        module_name, cls_name = class_path.split(":", 1)
        cls = getattr(importlib.import_module(module_name), cls_name)
    except Exception:
        return StrategyMetadata()
    try:
        return strategy_metadata(cls(dict(params)))
    except Exception:
        return strategy_metadata(cls)
