"""StudioService — define, test and enable strategies from the UI.

A *draft* is a strategy being edited: a declarative rule spec
(``kind='rule'``, run by :class:`~stonks.strategies.rule_based.RuleStrategy`)
or, when explicitly enabled, Python source (``kind='code'``). Drafts can be
validated (spec validation plus a smoke run of ``estimate_return``),
backtested and lab-run as background jobs, registered (landing in
``shadow``, like every lab-registered strategy) and then enabled
(``active``) or disabled (back to ``shadow``) through the registry.

Code strategies — security model
--------------------------------
A code draft is arbitrary Python, so it never runs in the server. It runs
in a locked-down sandbox worker (:mod:`stonks.sandbox`, REQ-STRAT-CODE-7):
a separate process with none of the server's secrets, no network, no new
processes, no reads of the data, state or other people's code, writes only
in its own temp directory, memory and CPU caps, and a time limit per call.
Its data handle reaches only read methods of the lake the caller passes.
The server talks to it through a proxy class and only accepts plain JSON
back. Any trader may write one once ``[api] allow_code_strategies = true``
(REQ-STRAT-CODE-2). The guard rails besides the sandbox:

- While disabled, every operation on a code draft raises
  :class:`CodeStrategiesDisabledError` (HTTP 403) *before* any file is
  written or loaded; listing drafts shows code drafts without source.
  Queued code jobs re-check the flag when they start.
- Source is stored in the state DB and only written to disk when it must
  run, as ``<user_strategies_dir>/<draft id>_<sha256 prefix>.py``
  (content-addressed, so a registered strategy keeps pointing at the
  exact code it was registered with even if the draft is edited later).
- The module is loaded only in the sandbox, as ``stonks_user_strategies.<stem>``;
  the server's ``sys.modules`` entry of that name holds the proxy class.
  Nothing is loaded at server start.
- A module must define exactly one :class:`BaseStrategy` subclass, whose
  ``parameter_spec`` defaults must validate and whose ``estimate_return``
  / ``decide`` must run on synthetic sample data, before it can be
  backtested, lab-run or registered.

Registered code strategies have class paths under
``stonks_user_strategies``; a fresh process resolves them only through the
``sys.meta_path`` hook in :mod:`stonks.app.user_strategies`, which
``Services.start`` installs while code strategies are enabled. Otherwise
the Ranker skips them with a warning.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic import ValidationError as PydanticValidationError

from stonks.accounts.audit import AuditLog
from stonks.app.context import AppContext
from stonks.app.draft_history import (
    RevisionChange,
    actor_of,
    keep_revision,
    put_back,
    record_revision,
)
from stonks.app.errors import (
    AppError,
    ConflictError,
    NotFoundError,
    SaidError,
    ValidationError,
)
from stonks.app.fair_tests import FairTests, FlowChecksView
from stonks.app.flow_result import FlowTrade
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.lab import (
    BACKTEST_JOB,
    LAB_ACTOR,
    LAB_ENSURE_JOB,
    BacktestOptions,
    BacktestRequest,
    BacktestResult,
    LabRunOptions,
    LabRunRequest,
    LabRunView,
    LabService,
    check_embargo,
)
from stonks.app.lab_register import registration_reason
from stonks.app.ownership import check_owner, owner_filter, sees_all
from stonks.app.pagination import Page
from stonks.app.plain_errors import plain_code_errors, strategy_failure
from stonks.app.serialize import UtcDatetime, UtcText, to_jsonable
from stonks.app.strategies import StrategyRef, StrategyStatus, change_status
from stonks.app.strategy_access import record_author, require_manager
from stonks.app.studio_copies import StudioCopies
from stonks.app.studio_files import StudioFiles, list_size
from stonks.app.studio_flow import (
    DraftFormat,
    FlowError,
    StudioFlow,
    Text,
    is_blocks,
    off_names,
    rules_as_blocks,
    same_rules,
    stored_list,
)
from stonks.app.studio_lockbox import StudioLockbox
from stonks.app.studio_proposals import StudioProposals
from stonks.app.studio_tradingview import StudioTradingView
from stonks.app.studio_values import (
    RunNames,
    StudioValues,
    naive_utc,
    pause_reason,
    sample_names,
)
from stonks.app.studio_versions import StudioVersions, after_lockbox, changes_between
from stonks.app.universe_access import UniverseAccess
from stonks.app.user_strategies import code_sandbox, load_user_strategy, user_strategies_dir
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.interval import Interval
from stonks.core.params import validate_params
from stonks.core.protocols import SurvivalReport
from stonks.core.types import Order, Portfolio
from stonks.lab.dataset import listed_tickers
from stonks.lab.governance import MIN_HYPOTHESIS_CHARS, says_too_little
from stonks.lab.lineage import Carried, LineageStore
from stonks.lab.runner import ic_meta_of
from stonks.lab.trials import TrialLedger
from stonks.logging import get_logger
from stonks.production.universe import EmptyUniverseError, production_tickers
from stonks.sandbox.boundary import code_strategies_blocked, code_strategies_on
from stonks.sandbox.limits import deadline_passed, run_deadline
from stonks.sandbox.strategy import SandboxedStrategy
from stonks.store.pit import PitSession
from stonks.strategies.flow import FlowDocument
from stonks.strategies.flow.checking import SLOWER, slower_than_tested
from stonks.strategies.flow.values import TradeBook
from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH, RuleStrategy
from stonks.strategies.rules import TEMPLATES, RuleSpecError, rule_spec_json_schema, validate_spec
from stonks.strategies.rules.cost import Rates, bars_between, estimate
from stonks.strategies.rules.interpreter import window_size
from stonks.strategies.rules.meaning import meaning_hash
from stonks.strategies.rules.sample import SampleLake, synthetic_bars
from stonks.strategies.rules.templates import FIRST_TEMPLATE, Said
from stonks.strategies.soft_fail import is_ticker_failure
from stonks.universes.base import UNIVERSE_ID_PATTERN

STUDIO_BACKTEST_JOB = "studio_backtest"
STUDIO_LAB_RUN_JOB = "studio_lab_run"
USER_MODULE_PREFIX = "stonks_user_strategies"

DraftKind = Literal["rule", "code"]
DraftStatus = Literal["draft", "registered"]

_MAX_SOURCE_CHARS = 200_000
_SAMPLE_TICKERS = ("SAMPLE_A", "SAMPLE_B")
_SAMPLE_BARS = 400
_SAMPLE_EVAL_BARS = 20
_MODULE_NAME = re.compile(rf"^{USER_MODULE_PREFIX}\.[a-z0-9_]{{1,80}}$")

#: What a lab run answers when the draft does not say why it should work.
_HYPOTHESIS_FIRST: dict[str, str] = {
    "rule": (
        f"write a hypothesis of at least {MIN_HYPOTHESIS_CHARS} characters before the lab run: "
        "what edge the rules use and who pays for it (P1)"
    ),
    "code": (
        'give the strategy class a hypothesis before the lab run: hypothesis = "...", at least '
        f"{MIN_HYPOTHESIS_CHARS} characters on what edge it uses and who pays for it (P1)"
    ),
}

_log = get_logger("stonks.app.studio")


#: Whose words a draft holds when they are not its owner's.
CameFrom = Literal["file", "member"]


class CodeStrategiesDisabledError(AppError):
    """A code-draft operation while Python strategies are off."""

    title = "Code strategies disabled"


class DraftMovedError(ConflictError):
    """A save that started from an older revision of the draft
    (REQ-FLOW-VER-2). Nothing was written."""

    title = "Changed somewhere else"
    code = "draft_moved"


class RuleStrategySource:
    """Catalog source offering :class:`RuleStrategy`, so a
    ``StrategyRef(class_path=RULE_STRATEGY_CLASS_PATH, params={"spec": …})``
    resolves through the catalog."""

    name = "studio"

    def discover(self) -> list[type]:
        return [RuleStrategy]


# ---- models -----------------------------------------------------------------


class StudioCapabilities(BaseModel):
    """What this server lets the Studio do."""

    #: Python strategies are on (``[api] allow_code_strategies``, on Linux
    #: only): code drafts can be created, tested
    #: and registered (otherwise those operations answer 403).
    code_strategies: bool


class RuleTemplateView(BaseModel):
    """A starting point, titled by its idea (REQ-FLOW-START-2)."""

    id: str
    #: The English name, for clients that show one language.
    title: str
    #: What it does, in English.
    description: str
    name: Text
    #: What it does.
    idea: Text
    #: When it fails.
    fails: Text
    #: Who might be on the other side of its trades.
    other_side: Text
    spec: dict[str, Any]


class FirstVisit(BaseModel):
    """What the Studio opens: a template draft on the first visit, else nothing."""

    #: The private draft the first visit opens, or null on a later visit.
    draft_id: str | None


#: The onboarding step that records a person's first visit to the Studio.
STUDIO_FIRST_VISIT_STEP = "studio_first_visit"


def _text(said: Said) -> Text:
    return Text(en=said.en, el=said.el)


class DraftCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: DraftKind = "rule"
    #: The RuleSpec for rule drafts (may be work in progress); the
    #: constructor params for code drafts.
    spec: dict[str, Any] = Field(default_factory=dict)
    source_code: str | None = Field(default=None, max_length=_MAX_SOURCE_CHARS)
    flow: dict[str, Any] | None = Field(
        default=None,
        description="A rule draft as a document of blocks, in place of `spec`.",
    )
    copy_of: str | None = Field(
        default=None,
        max_length=64,
        description="One of your rule drafts this one is a copy of. The copy counts as the same "
        "strategy: its checks and the months kept back stay together.",
    )

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value

    @model_validator(mode="after")
    def _kind_fields(self) -> Self:
        if self.kind == "rule" and self.source_code is not None:
            raise ValueError("source_code is only allowed on code drafts")
        if self.kind == "code" and self.copy_of is not None:
            raise ValueError("copy_of is only for rule drafts")
        if self.kind == "code" and not (self.source_code or "").strip():
            raise ValueError("code drafts need source_code")
        if self.flow is not None and (self.kind != "rule" or self.spec):
            raise ValueError("flow is only allowed on rule drafts, and in place of spec")
        return self


class DraftUpdate(BaseModel):
    base_revision: int | None = Field(
        default=None,
        ge=1,
        description="The revision of the draft this change started from. When the draft moved on "
        "since, nothing is saved and the answer is 409 draft_moved. Without it the change is "
        "saved over whatever is there.",
    )
    name: str | None = Field(default=None, min_length=1, max_length=100)
    spec: dict[str, Any] | None = None
    source_code: str | None = Field(default=None, max_length=_MAX_SOURCE_CHARS)


class Draft(BaseModel):
    id: str
    name: str
    kind: DraftKind
    #: The rules it runs as. Empty while a draft made of blocks is unfinished.
    spec: dict[str, Any]
    format: DraftFormat = Field(
        default="rules",
        description="`blocks` once a rule draft was changed as blocks "
        "(`GET /api/studio/drafts/{id}/flow`).",
    )
    #: ``None`` for rule drafts, and for code drafts while code strategies
    #: are disabled.
    source_code: str | None
    status: DraftStatus
    registered_strategy_id: str | None
    #: Registry status of the registered strategy, when there is one.
    strategy_status: StrategyStatus | None
    revision: int = Field(
        default=1, description="Goes up by one with every saved change. Send it as base_revision."
    )
    created_at: UtcText
    updated_at: UtcText
    #: Who made it. Only the owner and admins see or change a draft.
    owner_id: str | None = None
    came_from: CameFrom | None = Field(
        default=None,
        description="`file`: opened from a strategy file. `member`: built by another member and "
        "sent as a copy. Null: made here by its owner.",
    )


class DraftRevision(BaseModel):
    """One saved state of a draft (REQ-STRAT-STUDIO-18)."""

    number: int = Field(description="1 for the draft as created, then 2, ...")
    change: RevisionChange = Field(
        description="What made it: created, edited, renamed, restored or duplicated."
    )
    name: str
    spec: dict[str, Any]
    #: ``None`` for rule drafts, and for code drafts while code strategies
    #: are disabled.
    source_code: str | None
    #: The revision a restore copied, for ``restored``.
    restored_from: int | None = None
    created_at: UtcText
    #: Later than ``created_at`` when edits joined this revision.
    updated_at: UtcText
    changes: list[Text] = Field(
        default_factory=list,
        description="What changed since the revision before, one sentence each. Empty for the "
        "first one and for code.",
    )
    tested: bool = Field(default=False, description="A test ran on it. It is never thinned out.")
    on_trial: bool = Field(default=False, description="It was put on trial.")
    after_lockbox: bool = Field(
        default=False,
        description="Made after the months kept back were seen: say “Made after you looked”.",
    )


class DraftRevisions(Page[DraftRevision]):
    """A draft's revisions, newest first. ``current`` is the number of the
    revision the draft holds now."""

    current: int | None = None


class ValidationIssue(BaseModel):
    path: str
    message: str


class SmokeCheck(BaseModel):
    ok: bool
    data: Literal["lake", "sample"]
    tickers: list[str]
    #: ``estimate_return`` calls made / how many returned a pick.
    evaluations: int
    signals: int
    errors: list[str]
    #: Bars of history the strategy needs before it can act (REQ-STRAT-CAT-16).
    required_history_bars: int = 0
    #: Plain sentences that do not fail the check: a lake ticker with fewer
    #: bars than the strategy needs, so a run on it would wait or never act.
    warnings: list[str] = Field(default_factory=list)


class DraftValidation(BaseModel):
    valid: bool
    issues: list[ValidationIssue]
    smoke: SmokeCheck | None = None
    error_detail: str | None = Field(
        default=None,
        description="The raw error behind a failed check, for admins only: null for everyone else.",
    )


class ValidateRequest(BaseModel):
    """Smoke-run on these lake tickers (sample data when empty), over the
    last ``bars`` bars up to ``as_of`` (latest data when omitted)."""

    tickers: list[str] = Field(default_factory=list, max_length=20)
    as_of: date | None = None
    bars: int = Field(default=_SAMPLE_EVAL_BARS, ge=1, le=250)


class SpecValidateRequest(BaseModel):
    spec: dict[str, Any]


class _Window(BaseModel):
    universe: list[str] = Field(
        default_factory=list,
        description="The names to test. Leave it out for rules that choose from a stored "
        "universe: the test then reads its members as of each day.",
    )
    universe_id: str | None = Field(
        default=None,
        pattern=UNIVERSE_ID_PATTERN,
        description="A stored universe. Stonks fills in the one the rules choose from.",
    )
    start: date
    end: date
    interval: str = "1d"

    @model_validator(mode="after")
    def _window(self) -> Self:
        if self.start >= self.end:
            raise ValueError("start must be before end")
        return self


class DraftBacktestRequest(_Window, BacktestOptions):
    """A :class:`~stonks.app.lab.BacktestRequest` without the strategy
    (the draft is the strategy)."""


class CostEstimate(BaseModel):
    """What a test would cost before it starts (REQ-FLOW-LIMIT-2). Over the
    limit the test does not start: the message offers fewer names or a lab
    job, and the window is never shortened."""

    seconds: float = Field(description="About how long the test would take.")
    limit_seconds: float
    over: bool
    names: int
    bars: int
    blocks: int
    window: int = Field(description="Bars the longest measure reads.")
    names_that_fit: int = Field(description="Most names that fit the limit over the same window.")
    message: Text


class FetchNamesRequest(BaseModel):
    """Names the block values lack bars for, to fetch (REQ-FLOW-LIVE-8)."""

    tickers: list[str] = Field(min_length=1, max_length=25)
    day: date | None = Field(default=None, description="The last day the values show.")


class QuickTestRequest(BaseModel):
    """A quick test (REQ-FLOW-TEST-1): Stonks picks the names from the
    strategy's lineage, so a copy gets the same ones, and the years up to
    the practice end. Names of your own are marked as yours."""

    own: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="Names you add, at most `own_names` (5). They replace names Stonks picks.",
    )


class QuickTest(BaseModel):
    """What made a backtest a quick test. It counts as one check, and never
    stands for a lab run, a trial or a go-live check."""

    names: int = Field(description="How many names it covered.")
    own: list[str] = Field(default_factory=list, description="The names you chose.")
    years: int


class DraftLabRunRequest(_Window, LabRunOptions):
    """A :class:`~stonks.app.lab.LabRunRequest` without the strategy. A
    rule draft's spec is fixed (it has no tunable parameters); a code
    draft's class is tuned over its parameter space. Registering
    (``register_strategy`` always, ``register_if_passes`` only on a pass)
    links the new strategy to the draft."""

    @model_validator(mode="after")
    def _embargo_fits_the_window(self) -> Self:
        check_embargo(self, self.embargo_bars)
        return self


class DraftJob(BaseModel):
    """A draft's background job and the request it ran, so a client can
    show the job again and send the same request once more."""

    #: The job without its result: read that with ``GET /api/jobs/{id}``.
    job: Job
    #: The body of the backtest or lab run request.
    request: dict[str, Any]
    rules_changed: bool = Field(
        default=False,
        description="The draft's rules trade differently now than when this ran, so its result is "
        "not about the rules as they are.",
    )
    quick: QuickTest | None = Field(
        default=None, description="Set when the backtest was a quick test."
    )


class DraftJobs(BaseModel):
    """The newest backtest and lab run of a draft, in whatever state they
    are. The same on every device and after a reload."""

    backtest: DraftJob | None = None
    lab_run: DraftJob | None = None


class DraftBacktestRow(BaseModel):
    """One finished backtest of a draft. The whole result and the rules it
    ran are on its job (``GET /api/jobs/{job_id}``)."""

    job_id: str
    number: int = Field(description="1 for the draft's first backtest, then 2, ...")
    created_at: UtcDatetime
    start: date
    end: date
    interval: str
    tickers: int
    final_return: float | None
    sharpe: float | None
    max_drawdown: float | None
    trade_count: int | None


class TrialCheckView(BaseModel):
    """Which of a draft's names the daily trading run trades
    (REQ-FLOW-TEST-10)."""

    n_names: int = Field(
        description="The names the rules list, else the ones its newest test used. 0 when it has "
        "neither: it then picks from the trading run's own list."
    )
    n_untraded: int = Field(description="How many of them the daily trading run does not trade.")
    untraded: list[str] = Field(description="Up to 5 of those.")
    n_traded_daily: int = Field(description="How many names the daily trading run trades.")
    own_list: str | None = Field(
        default=None,
        description="The stored universe the rules choose from. The daily trading run scores the "
        "strategy over its members of the day instead of its own list.",
    )
    off: list[Text] = Field(
        default_factory=list,
        description="Each stop, gate or other step that is switched off.",
    )
    slower: Text | None = Field(
        default=None,
        description="Said when the rules decide more than once a day: the daily trading run "
        "decides once, so it would not trade them as tested.",
    )
    private_lists: list[OpenedList] = Field(
        default_factory=list,
        description="Private universes everyone could see from then on. Send their ids as "
        "`open_lists`.",
    )
    notes: str = Field(default="", description="The notes everyone will read.")
    hypothesis: str = Field(default="", description="The reason everyone will read.")


class OpenedList(BaseModel):
    """A private universe everyone may see once the strategy is on trial and
    followed or approved."""

    id: str
    name: str
    n_names: int
    yours: bool = Field(description="Only its owner may open it to everyone.")


class RegisterDraftRequest(BaseModel):
    open_lists: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="The private universes the person said everyone may see: each one "
        "`trial-check` lists. Without them nothing goes on trial.",
    )


class PracticeEndUpdate(BaseModel):
    practice_end: date = Field(description="The new last day tests may read. It only moves later.")


class DraftBacktests(Page[DraftBacktestRow]):
    """A draft's finished backtests, newest first, and how often the draft
    was tried (P2): show the count next to every Sharpe ratio."""

    n_backtests: int = Field(description="Backtests started on this draft, failed ones included.")
    n_lab_trials: int = Field(description="Settings tried by this draft's lab runs.")
    n_tries: int = Field(description="Both together.")


# ---- service ----------------------------------------------------------------


class StudioService:
    def __init__(self, context: AppContext, lab: LabService, runner: JobRunner) -> None:
        self._ctx = context
        self._lab = lab
        self._runner = runner
        self.flow = StudioFlow(context)
        self.tradingview = StudioTradingView(context)
        #: Block values as you edit, worked out in their own process (FLOW12).
        self.values = StudioValues(
            context,
            self.flow,
            paused=lambda: pause_reason(runner, lambda: context.settings),
            tests=self._test_names,
        )
        # Cooperative, like API backtests: stops within one bar of a cancel.
        runner.register(
            STUDIO_BACKTEST_JOB, self._handle_code_backtest, cancellable=True, restart="wait"
        )
        # Cooperative, like API lab runs: stops between trials and tests.
        runner.register(STUDIO_LAB_RUN_JOB, self._handle_lab_run, cancellable=True, restart="wait")
        self.versions = StudioVersions(self)
        self.files = StudioFiles(self)
        self.proposals = StudioProposals(self)
        self.copies = StudioCopies(self)
        self.lockbox = StudioLockbox(self)

    # ---- reads -------------------------------------------------------------

    def capabilities(self) -> StudioCapabilities:
        return StudioCapabilities(code_strategies=code_strategies_on(self._ctx.settings))

    def templates(self) -> list[RuleTemplateView]:
        return [
            RuleTemplateView(
                id=t.id,
                title=t.title,
                description=t.description,
                name=_text(t.name),
                idea=_text(t.idea),
                fails=_text(t.fails),
                other_side=_text(t.other_side),
                spec=t.spec,
            )
            for t in TEMPLATES.values()
        ]

    def first_visit(self, principal: Principal | None) -> FirstVisit:
        """A person's first visit opens "Buy the dip in strong stocks" as a
        private draft, never a blank page. Every later visit, or a person who
        already has drafts, opens the list (REQ-FLOW-START-1)."""
        if principal is None or principal.scope.is_service or not principal.user_id:
            return FirstVisit(draft_id=None)
        user_id = principal.user_id
        with self._ctx.state() as state, state.transaction():
            fresh = state.execute(
                "INSERT INTO onboarding_steps (user_id, step, state, updated_at)"
                " VALUES (?, ?, 'done', ?) ON CONFLICT (user_id, step) DO NOTHING",
                [user_id, STUDIO_FIRST_VISIT_STEP, _now()],
            )
            if fresh.rowcount == 0:
                return FirstVisit(draft_id=None)
            owned = state.sql("SELECT 1 FROM strategy_drafts WHERE owner_id = ? LIMIT 1", [user_id])
        if owned:
            return FirstVisit(draft_id=None)
        template = TEMPLATES[FIRST_TEMPLATE]
        draft = self.create_draft(
            DraftCreate(name=template.name.en, kind="rule", spec=template.spec), owner_id=user_id
        )
        _log.info("studio.first_visit", draft_id=draft.id)
        return FirstVisit(draft_id=draft.id)

    def schema(self) -> dict[str, Any]:
        return rule_spec_json_schema()

    def validate_spec(self, spec: dict[str, Any]) -> DraftValidation:
        try:
            validate_spec(spec)
        except RuleSpecError as exc:
            return DraftValidation(valid=False, issues=_issues(exc))
        return DraftValidation(valid=True, issues=[])

    # ---- drafts CRUD -------------------------------------------------------

    def list_drafts(
        self, *, limit: int, offset: int, principal: Principal | None = None
    ) -> Page[Draft]:
        """The caller's drafts, newest first (admins: every draft)."""
        owner = owner_filter(principal)
        clause, params = (" WHERE owner_id = ?", [owner]) if owner is not None else ("", [])
        with self._ctx.state() as state:
            total = int(state.sql(f"SELECT COUNT(*) FROM strategy_drafts{clause}", params)[0][0])
            rows = state.sql(
                f"SELECT * FROM strategy_drafts{clause} ORDER BY created_at DESC, rowid DESC "
                "LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
            items = [self._view(state, row) for row in rows]
        return Page[Draft](items=items, total=total, limit=limit, offset=offset)

    def get_draft(self, draft_id: str, principal: Principal | None = None) -> Draft:
        """One draft; another user's draft is ``NotFoundError`` (admins see all)."""
        with self._ctx.state() as state:
            row = self._row(state, draft_id)
            check_owner(row["owner_id"], principal, f"no draft with id {draft_id!r}")
            return self._view(state, row)

    def create_draft(
        self,
        body: DraftCreate,
        *,
        owner_id: str | None = None,
        actor: str | None = None,
        copied_from: str | None = None,
        from_strategy: str | None = None,
        blocks: tuple[str, str | None] | None = None,
        came_from: CameFrom | None = None,
        carried: Carried | None = None,
    ) -> Draft:
        """A new draft. Its first revision and one ``audit_log`` row (kind
        and id, never the rules) are written with it (REQ-STRAT-AUD-1).
        ``from_strategy`` is the registered strategy its rules come from, so
        a copy of your own goes on counting its checks. ``blocks`` is a stored
        blocks document and layout to start from, as a copy does.
        ``came_from`` says whose words it holds when they are not its owner's,
        and ``carried`` is the past a sent copy brings along."""
        self._guard(body.kind)
        draft_id = f"draft_{uuid.uuid4().hex[:12]}"
        now = _now()
        who = actor_of(actor, owner_id)
        row: dict[str, Any] = {
            "id": draft_id,
            "name": body.name,
            "kind": body.kind,
            "spec_json": json.dumps(to_jsonable(body.spec), sort_keys=True),
            "source_code": body.source_code,
            "status": "draft",
            "created_at": now,
            "updated_at": now,
            "owner_id": owner_id,
            "came_from": came_from,
        }
        if body.flow is not None:
            row |= self.flow.new(body.flow, name=body.name, owner_id=owner_id)
        if blocks is not None:
            row |= {"flow_json": blocks[0], "view_json": blocks[1]}
        self._check_named(owner_id, row)
        with self._ctx.state() as state, state.transaction():
            if body.copy_of is not None:
                source = self._row(state, body.copy_of)
                if source["owner_id"] != LineageStore(state).owner(
                    owner_id
                ):  # like a draft that is not there
                    raise NotFoundError(f"no draft with id {body.copy_of!r}")
                if source["kind"] != "rule":
                    raise ValidationError("copy_of is only for rule drafts")
            state.execute(
                f"INSERT INTO strategy_drafts ({', '.join(row)}) "
                f"VALUES ({', '.join('?' * len(row))})",
                list(row.values()),
            )
            if body.kind == "rule":
                FairTests(self._ctx.settings, state).start_draft(
                    draft_id, copy_of=body.copy_of, strategy_id=from_strategy, carried=carried
                )
            change: RevisionChange = "duplicated" if copied_from or body.copy_of else "created"
            record_revision(state, draft_id, change, actor=who)
            details: dict[str, Any] = {"kind": body.kind}
            if came_from is not None:
                details["came_from"] = came_from
            if copied_from or body.copy_of:
                details["copied_from"] = copied_from or body.copy_of
            if body.kind == "code":
                details["code_sha256"] = _code_digest(body.source_code)
            _audit(state, who, "studio.draft.created", draft_id, details)
        _log.info("studio.draft_created", draft_id=draft_id, kind=body.kind)
        return self.get_draft(draft_id)

    def duplicate_draft(
        self,
        draft_id: str,
        *,
        principal: Principal | None = None,
        owner_id: str | None = None,
        actor: str | None = None,
    ) -> Draft:
        """A copy of one of your drafts, named "Copy of ..."
        (REQ-STRAT-STUDIO-19). The copy is a fresh draft: not registered,
        its own history, and its blocks and their layout as they are. A copy
        of your own rule draft counts as the same strategy for fair counting,
        as ``copy_of`` does."""
        self.get_draft(draft_id, principal)
        with self._ctx.state() as state:
            row = self._row(state, draft_id)
            mine = row["owner_id"] == LineageStore(state).owner(owner_id)
        body = DraftCreate(
            name=_copy_name(row["name"]),
            kind=row["kind"],
            spec=json.loads(row["spec_json"] or "{}"),
            source_code=row["source_code"] if row["kind"] == "code" else None,
            copy_of=draft_id if mine and row["kind"] == "rule" else None,
        )
        return self.create_draft(
            body,
            owner_id=owner_id,
            actor=actor,
            copied_from=draft_id,
            blocks=(row["flow_json"], row["view_json"]) if row["flow_json"] is not None else None,
            came_from=row["came_from"],
        )

    def draft_from_strategy(
        self, strategy_id: str, *, owner_id: str | None = None, actor: str | None = None
    ) -> Draft:
        """A new draft from a registered rule strategy's rules, named "Copy
        of ..." (REQ-STRAT-STUDIO-19). Every strategy is readable by every
        person, so anyone who may build may start from one. A copy of your
        own strategy goes on counting its checks, and a copy of somebody
        else's keeps back the months its author's tests keep back."""
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT class_path, params_json FROM strategies WHERE id = ?", [strategy_id]
            )
        if not rows:
            raise NotFoundError(f"no strategy with id {strategy_id!r}")
        if rows[0]["class_path"] != RULE_STRATEGY_CLASS_PATH:
            raise ValidationError(
                "only a strategy built from Studio rules can start a draft; this one is code"
            )
        spec = json.loads(rows[0]["params_json"] or "{}").get("spec") or {}
        label = str(spec.get("name") or "").strip() or strategy_id
        body = DraftCreate(name=_copy_name(label), kind="rule", spec=spec)
        return self.create_draft(
            body,
            owner_id=owner_id,
            actor=actor,
            copied_from=f"strategy:{strategy_id}",
            from_strategy=strategy_id,
        )

    def update_draft(self, draft_id: str, body: DraftUpdate, *, actor: str | None = None) -> Draft:
        """Save the fields given. A change that started from an older
        revision is refused (``DraftMovedError``). One that changes nothing
        is accepted and adds no revision, so a save whose answer got lost can
        be sent again. Rules sent to a draft become edits of its document,
        and on a draft made of blocks so does the name. A change is kept in the history, and a
        rename or a code save writes an ``audit_log`` row (REQ-STRAT-AUD-1)."""
        if body.spec is not None:
            before = self.get_draft(draft_id)
            named = _own_list(body.spec)
            if named is not None and named != _own_list(before.spec):
                self._check_list(_person_of(actor, before.owner_id), named)
        with self._ctx.state() as state, state.transaction():
            row = self._row(state, draft_id)
            who = actor_of(actor, row["owner_id"])
            if body.source_code is not None and row["kind"] != "code":
                raise ValidationError("source_code is only allowed on code drafts")
            new: dict[str, Any] = {}
            if body.name is not None:
                if not body.name.strip():
                    raise ValidationError("name must not be blank")
                new["name"] = body.name.strip()
            if body.spec is not None and not same_rules(row, body.spec):
                new["spec_json"] = json.dumps(to_jsonable(body.spec), sort_keys=True)
            if body.source_code is not None:
                if not body.source_code.strip():
                    raise ValidationError("source_code must not be blank")
                new["source_code"] = body.source_code
            if any(row[column] != value for column, value in new.items()):
                if body.base_revision not in (None, row["revision"]):
                    raise DraftMovedError(
                        "this draft was changed somewhere else since you opened it, so your "
                        "change was not saved. Open the newer one, or keep yours as a copy"
                    )
                if is_blocks(row):
                    # The document is the draft: the name and the rules change
                    # it, and the flow's write adds the revision.
                    self.flow.replace(
                        state,
                        row,
                        name=new.get("name"),
                        spec=body.spec if "spec_json" in new else None,
                    )
                elif not (
                    row["kind"] == "rule"
                    and "spec_json" in new
                    and rules_as_blocks(state, row, name=new.get("name"), spec=body.spec or {})
                ):
                    columns = ", ".join(f"{column} = ?" for column in new)
                    state.execute(
                        f"UPDATE strategy_drafts SET {columns}, updated_at = ?,"
                        " revision = revision + 1 WHERE id = ?",
                        [*new.values(), _now(), draft_id],
                    )
                renamed = "name" in new and new["name"] != row["name"]
                content = any(column != "name" and row[column] != v for column, v in new.items())
                record_revision(state, draft_id, "edited" if content else "renamed", actor=who)
                if renamed:
                    _audit(state, who, "studio.draft.renamed", draft_id, {"kind": row["kind"]})
                if "source_code" in new and new["source_code"] != row["source_code"]:
                    details = {"kind": "code", "code_sha256": _code_digest(body.source_code)}
                    _audit(state, who, "studio.draft.code_saved", draft_id, details)
        # Read after the transaction ends, so the answer is what was saved.
        return self.get_draft(draft_id)

    def delete_draft(self, draft_id: str, *, actor: str | None = None) -> Draft:
        """Delete the draft and its history. A strategy registered from it
        stays registered. One ``audit_log`` row (REQ-STRAT-AUD-1)."""
        draft = self.get_draft(draft_id)
        who = actor_of(actor, draft.owner_id)
        with self._ctx.state() as state, state.transaction():
            state.execute("DELETE FROM strategy_drafts WHERE id = ?", [draft_id])
            _audit(state, who, "studio.draft.deleted", draft_id, {"kind": draft.kind})
        _log.info("studio.draft_deleted", draft_id=draft_id)
        return draft

    # ---- revisions (REQ-STRAT-STUDIO-18) -----------------------------------

    def revisions(
        self, draft_id: str, *, limit: int, offset: int, principal: Principal | None = None
    ) -> DraftRevisions:
        """The draft's revisions, newest first, each with what it changed."""
        draft = self.get_draft(draft_id, principal)
        show_source = self._ctx.settings.api.allow_code_strategies
        with self._ctx.state() as state:
            total = int(
                state.sql("SELECT COUNT(*) FROM draft_revisions WHERE draft_id = ?", [draft_id])[0][
                    0
                ]
            )
            # one more than asked, to say what the last one of the page changed
            rows = state.sql(
                "SELECT * FROM draft_revisions WHERE draft_id = ? ORDER BY number DESC"
                " LIMIT ? OFFSET ?",
                [draft_id, limit + 1, offset],
            )
            opened_at = (
                FairTests(self._ctx.settings, state).checks(draft_id).lockbox_opened_at
                if draft.kind == "rule"
                else None
            )
            newest = state.sql(
                "SELECT MAX(number) FROM draft_revisions WHERE draft_id = ?", [draft_id]
            )[0][0]
        return DraftRevisions(
            items=[
                _revision(
                    row,
                    show_source,
                    before=rows[i + 1] if draft.kind == "rule" and i + 1 < len(rows) else None,
                    opened_at=opened_at,
                )
                for i, row in enumerate(rows[:limit])
            ],
            total=total,
            limit=limit,
            offset=offset,
            current=newest,
        )

    def restore_revision(
        self,
        draft_id: str,
        number: int,
        *,
        principal: Principal | None = None,
        actor: str | None = None,
    ) -> Draft:
        """Put an earlier revision back into the draft. The restore is a new
        revision, so the state before it stays in the history too."""
        draft = self.get_draft(draft_id, principal)
        who = actor_of(actor, draft.owner_id)
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT * FROM draft_revisions WHERE draft_id = ? AND number = ?",
                [draft_id, number],
            )
        if not rows:
            raise NotFoundError(f"draft {draft_id} has no revision {number}")
        old = rows[0]
        if draft.kind == "rule":  # its owner may have stopped sharing the list since
            self._check_named(_person_of(actor, draft.owner_id), dict(old))
        with self._ctx.state() as state, state.transaction():
            put_back(state, draft_id, old)
            record_revision(state, draft_id, "restored", actor=who, restored_from=number)
            details: dict[str, Any] = {"kind": draft.kind, "revision": number}
            if draft.kind == "code":
                details["code_sha256"] = _code_digest(old["source_code"])
            _audit(state, who, "studio.draft.restored", draft_id, details)
        return self.get_draft(draft_id)

    # ---- validate ----------------------------------------------------------

    def validate_draft(
        self, draft_id: str, request: ValidateRequest, principal: Principal | None = None
    ) -> DraftValidation:
        """Every problem is one plain sentence. The raw error goes to
        admins only (REQ-STRAT-SEC-8)."""
        result = self._validate(self.get_draft(draft_id), request)
        return result if sees_all(principal) else result.model_copy(update={"error_detail": None})

    def _validate(self, draft: Draft, request: ValidateRequest) -> DraftValidation:
        if draft.kind == "code":
            try:
                loaded = self._load_code(draft)
            except ValidationError as exc:
                return DraftValidation(
                    valid=False,
                    issues=[ValidationIssue(path="source_code", message=str(exc))],
                    error_detail=exc.admin_detail,
                )
            smoke, detail = self._smoke_code(loaded, draft)
            issues = [ValidationIssue(path="source_code", message=e) for e in smoke.errors]
            return DraftValidation(valid=smoke.ok, issues=issues, smoke=smoke, error_detail=detail)

        try:
            spec = (self.flow.rules(draft.id) or validate_spec(draft.spec)).model_dump(mode="json")
        except FlowError as exc:
            issues = [ValidationIssue(path=p.path, message=p.message.en) for p in exc.problems]
            return DraftValidation(valid=False, issues=issues)
        except RuleSpecError as exc:
            return DraftValidation(valid=False, issues=_issues(exc))
        factory = lambda: RuleStrategy({"spec": spec})  # noqa: E731
        if request.tickers and Path(self._ctx.settings.lake.path).exists():
            with self._ctx.state() as state:
                end = FairTests(self._ctx.settings, state).practice_end_of(draft.id)
            if end is not None:  # no signals from the months kept back either
                request = request.model_copy(update={"as_of": min(request.as_of or end, end)})
            smoke, detail = self._smoke_lake(factory, request)
        else:
            smoke, detail = _smoke_sample(factory, request.bars)
        issues = [ValidationIssue(path="", message=e) for e in smoke.errors]
        return DraftValidation(valid=smoke.ok, issues=issues, smoke=smoke, error_detail=detail)

    # ---- backtest + lab run ------------------------------------------------

    def submit_backtest(
        self,
        draft_id: str,
        request: DraftBacktestRequest,
        *,
        owner_id: str | None = None,
        quick: QuickTest | None = None,
    ) -> Job:
        draft = self.get_draft(draft_id)
        _parse_interval(request.interval)
        if draft.kind == "rule":
            spec = self._rules(draft)
            request = _over_own_list(request, spec)
            cost = self._cost(spec, request, owner_id=owner_id)
            if cost.over:
                raise SaidError(cost.message.en, cost.message.el)
            ref = StrategyRef(class_path=RULE_STRATEGY_CLASS_PATH, params={"spec": spec})
            job = self._lab.submit_backtest(
                BacktestRequest(strategy=ref, **request.model_dump()),
                owner_id=owner_id,
                draft_id=draft.id,
                extra=None if quick is None else {"quick": quick.model_dump(mode="json")},
            )
            self._record_run(draft.id, job, "backtest")
            return job
        request = _over_own_list(request, {})
        loaded = self._checked_code(draft)
        self._lab.check_lab_quota(owner_id)
        self._lab.check_request_limits(request, owner_id=owner_id)
        job = self._runner.submit(
            STUDIO_BACKTEST_JOB,
            {
                "draft_id": draft.id,
                "module": loaded.module_name,
                "path": loaded.path.name,
                "params": draft.spec,
                "request": request.model_dump(mode="json"),
            },
            owner_id=owner_id,
        )
        self._record_run(draft.id, job, "backtest")
        return job

    def quick_test(
        self,
        draft_id: str,
        request: QuickTestRequest,
        *,
        owner_id: str | None = None,
        principal: Principal | None = None,
    ) -> Job:
        """A quick test of a rule draft (REQ-FLOW-TEST-1): the real backtest
        over up to ``quick_names`` names and ``quick_years`` years ending at
        the practice end. Stonks picks the names from the lineage, the names
        the strategy could choose on that day, so a copy draws the same
        ones. It counts as one check, like any backtest."""
        draft = self.get_draft(draft_id, principal)
        if draft.kind != "rule":
            raise ValidationError("Only a strategy made of rules has a quick test.")
        spec = self._rules(draft)
        limits = self._ctx.settings.studio.tests
        most_own = self._ctx.settings.studio.values.own_names
        own = list(dict.fromkeys(t.strip().upper() for t in request.own if t.strip()))
        if len(own) > most_own:
            raise ValidationError(
                f"Add at most {most_own} stocks of your own, you added {len(own)}."
            )
        with self._ctx.state() as state:
            fair = FairTests(self._ctx.settings, state)
            end = fair.practice_end_of(draft_id) or fair.latest_practice_end()
            lineage = fair.lineage_of(draft_id) or draft_id
        today = SYSTEM_CLOCK.now().date()
        end = min(end, today) if end is not None else today
        start = _years_before(end, limits.quick_years)
        document = self.flow.get(draft_id, principal).document.as_json()
        own_list = _own_list(spec)
        if own_list is not None:
            UniverseAccess(self._ctx).check_usable(owner_id, own_list)
        with self._ctx.lake() as lake:
            universe = self.values.universe_on(lake, document, end)
        room = max(0, limits.quick_names - len(own))
        picked = sample_names([t for t in universe if t not in own], f"lineage:{lineage}", room)
        names = [*picked, *own][: limits.quick_names]
        if not names:
            raise ValidationError(
                f"This strategy has no stocks to choose from on {end}. Name some stocks in "
                "Choose from, or add stocks of your own."
            )
        body = DraftBacktestRequest(
            universe=names, start=start, end=end, interval=str(spec.get("interval") or "1d")
        )
        quick = QuickTest(
            names=len(names), own=[t for t in own if t in names], years=limits.quick_years
        )
        return self.submit_backtest(draft_id, body, owner_id=owner_id, quick=quick)

    def _test_names(self, draft_id: str, job_id: str, principal: Principal | None) -> RunNames:
        """What "Why did it buy this?" needs of a backtest of the draft: its
        names, its rules and what it held at each trade it lists."""
        draft = self.get_draft(draft_id, principal)
        try:
            job = self._runner.store.get(job_id)
        except (NotFoundError, AppError):
            raise NotFoundError(f"no test {job_id!r} of this draft") from None
        owner = owner_filter(principal)
        if (
            job.kind not in (BACKTEST_JOB, STUDIO_BACKTEST_JOB)
            or job.params.get("draft_id") != draft_id
            or (owner is not None and job.owner_id != owner)
        ):
            raise NotFoundError(f"no test {job_id!r} of this draft")
        sent = job.params.get("request", job.params)
        names = [str(t) for t in sent.get("universe") or []]
        if not names and sent.get("universe_id"):
            with self._ctx.lake() as lake:
                names = lake.members_between(
                    sent["universe_id"],
                    date.fromisoformat(sent["start"]),
                    date.fromisoformat(sent["end"]),
                )
        summary = (job.result if isinstance(job.result, dict) else {}).get("summary") or {}
        trades: dict[tuple[str, datetime], TradeBook | None] = {}
        for raw in summary.get("trades") or []:
            trade = FlowTrade.model_validate(raw)
            kept = trade.book
            book = TradeBook(tuple(kept.held), tuple(kept.sold)) if kept is not None else None
            trades[(trade.ticker, naive_utc(trade.bought))] = book
        return RunNames(
            names=names,
            changed=_rules_changed(draft.spec, job.params),
            rules=_rules_of(job.params),
            trades=trades,
        )

    def fetch_names(
        self,
        draft_id: str,
        request: FetchNamesRequest,
        *,
        owner_id: str | None = None,
        principal: Principal | None = None,
    ) -> Job:
        """Fetch the bars the block values lack, as the lab's data job: the
        values never fetch on their own (REQ-FLOW-LIVE-8). The window is the
        days the values show plus the warm-up of the rules."""
        draft = self.get_draft(draft_id, principal)
        if draft.kind != "rule":
            raise ValidationError("Only a strategy made of rules has block values.")
        spec = self._rules(draft)
        settings = self._ctx.settings.studio.values
        end = request.day or SYSTEM_CLOCK.now().date()
        bars = settings.shown_bars + window_size(validate_spec(spec))
        start = end - timedelta(days=math.ceil(bars * 365 / 252) + 10)
        lab_request = LabRunRequest(
            strategy=StrategyRef(class_path=RULE_STRATEGY_CLASS_PATH, params={"spec": spec}),
            universe=sorted({t.strip().upper() for t in request.tickers if t.strip()}),
            start=start,
            end=end,
            interval=str(spec.get("interval") or "1d"),
            ensure_data=True,
        )
        self._runner.check_submit(LAB_ENSURE_JOB, owner_id)
        job = self._runner.submit(
            LAB_ENSURE_JOB, lab_request.model_dump(mode="json"), owner_id=owner_id
        )
        self.values.expect(lab_request.universe, Interval.parse(lab_request.interval))
        return job

    def estimate_test(
        self, draft_id: str, request: DraftBacktestRequest, principal: Principal | None = None
    ) -> CostEstimate:
        """What a test of the draft would cost, before it starts
        (REQ-FLOW-LIMIT-2). Nothing runs and nothing counts."""
        draft = self.get_draft(draft_id, principal)
        if draft.kind != "rule":
            raise ValidationError("Only a strategy made of rules has an estimate.")
        _parse_interval(request.interval)
        spec = self._rules(draft)
        owner_id = None if principal is None else principal.user_id
        return self._cost(spec, _over_own_list(request, spec), owner_id=owner_id)

    def _cost(
        self, spec: dict[str, Any], request: DraftBacktestRequest, *, owner_id: str | None
    ) -> CostEstimate:
        limits = self._ctx.settings.studio.tests
        n_names = len(request.universe)
        if not n_names and request.universe_id is not None:
            UniverseAccess(self._ctx).check_usable(owner_id, request.universe_id)
            with self._ctx.lake() as lake:
                n_names = len(lake.members_between(request.universe_id, request.start, request.end))
        rules = validate_spec(spec)
        bars = bars_between(request.start, request.end, _parse_interval(request.interval))
        found = estimate(
            rules,
            names=n_names,
            bars=bars,
            rates=Rates(
                limits.seconds_per_name_bar,
                limits.seconds_per_block,
                limits.seconds_per_window_bar,
            ),
            limit=limits.max_seconds,
        )
        over = limits.max_seconds > 0 and found.seconds > limits.max_seconds
        took, most = _duration(found.seconds), _duration(limits.max_seconds)
        if over:
            fit = found.names_that_fit
            fewer = ("1 stock", "1 τίτλο") if fit == 1 else (f"{fit} stocks", f"{fit} τίτλους")
            message = Said(
                f"This test would take about {took.en}, over the limit of {most.en}. Test at most "
                f"{fewer[0]} over the same years, or run it in the lab as a "
                "job.",
                f"Αυτή η δοκιμή θα διαρκούσε περίπου {took.el}, πάνω από το όριο των {most.el}. "
                f"Δοκιμάστε το πολύ {fewer[1]} στα ίδια έτη, ή τρέξτε τη στο "
                "εργαστήριο ως εργασία.",
            )
        else:
            message = Said(
                f"This test should take about {took.en}.",
                f"Αυτή η δοκιμή θα διαρκέσει περίπου {took.el}.",
            )
        return CostEstimate(
            seconds=round(found.seconds, 1),
            limit_seconds=limits.max_seconds,
            over=over,
            names=found.names,
            bars=found.bars,
            blocks=found.blocks,
            window=found.window,
            names_that_fit=found.names_that_fit,
            message=_text(message),
        )

    def backtests(
        self, draft_id: str, *, limit: int, offset: int, principal: Principal | None = None
    ) -> DraftBacktests:
        """The draft's finished backtests whose result is still kept, for the
        side by side view, with the draft's try count (P2)."""
        self.get_draft(draft_id, principal)
        owner = owner_filter(principal)
        mine, params = (" AND j.owner_id = ?", [owner]) if owner is not None else ("", [])
        ranked = (
            "SELECT job_id, created_at, ROW_NUMBER() OVER (ORDER BY created_at, rowid) AS number"
            " FROM draft_runs WHERE draft_id = ? AND kind = 'backtest'"
        )
        kept = (
            f" FROM ({ranked}) d JOIN jobs j ON j.id = d.job_id"
            f" WHERE j.status = 'succeeded' AND j.result_json IS NOT NULL{mine}"
        )
        figures = ", ".join(
            f"json_extract(j.result_json, '$.{name}') AS {name}"
            for name in ("final_return", "sharpe", "max_drawdown", "trade_count")
        )
        with self._ctx.state() as state:
            tried = state.sql(
                "SELECT COUNT(*) FROM draft_runs WHERE draft_id = ? AND kind = 'backtest'",
                [draft_id],
            )[0][0]
            ledger = TrialLedger(state, self._ctx.settings.registry.artifacts_dir)
            lab_trials = ledger.n_trials_draft(draft_id)
            total = state.sql(f"SELECT COUNT(*){kept}", [draft_id, *params])[0][0]
            rows = state.sql(
                f"SELECT d.*, j.params_json, {figures}{kept}"
                " ORDER BY d.number DESC LIMIT ? OFFSET ?",
                [draft_id, *params, limit, offset],
            )
        return DraftBacktests(
            items=[_backtest_row(r) for r in rows],
            total=int(total),
            limit=limit,
            offset=offset,
            n_backtests=int(tried),
            n_lab_trials=lab_trials,
            n_tries=int(tried) + lab_trials,
        )

    def _record_run(self, draft_id: str, job: Job, kind: Literal["backtest", "lab_run"]) -> None:
        """Count the job as a try of the draft; the count outlives the job."""
        with self._ctx.state() as state:
            state.execute(
                "INSERT OR IGNORE INTO draft_runs (job_id, draft_id, kind, created_at, revision)"
                " SELECT ?, id, ?, ?, ? FROM strategy_drafts WHERE id = ?",
                [job.id, kind, _now(), keep_revision(state, draft_id, "tested"), draft_id],
            )

    def submit_lab_run(
        self, draft_id: str, request: DraftLabRunRequest, *, owner_id: str | None = None
    ) -> Job:
        """Queue a lab run of the draft. It needs a hypothesis first (P1): a
        rule draft keeps it in its spec (one sent with the request is stored
        there when the draft has none), a code draft in its class. The trial
        ledger records it, and the registered strategy shows it on its card."""
        draft = self.get_draft(draft_id)
        _parse_interval(request.interval)
        self._lab.check_lab_quota(owner_id)
        asked: dict[str, str] = {}
        request = _over_own_list(request, self._rules(draft) if draft.kind == "rule" else {})
        if draft.kind == "rule":
            request, asked = self._lab.cut_to_practice(
                RuleStrategy,
                {"spec": self._rules(draft)},
                request,
                owner_id=owner_id,
                draft_id=draft.id,
            )
        self._lab.check_request_limits(request, owner_id=owner_id)
        opening = self._lab.check_lockbox(request, owner_id=owner_id)
        if opening is not None and draft.kind == "rule":
            raise SaidError(
                "The months kept back are opened by the final check of this strategy, once and "
                "for one version. Run the lab without them first.",
                "Οι μήνες που κρατιούνται στην άκρη ανοίγουν με τον τελικό έλεγχο της "
                "στρατηγικής, μία φορά και για μία έκδοση. Τρέξτε πρώτα το εργαστήριο χωρίς "
                "αυτούς.",
            )
        if request.registers and draft.kind == "rule":
            own_list = _own_list(self._rules(draft))
            UniverseAccess(self._ctx).refuse_unconfirmed(own_list)
            UniverseAccess(self._ctx).refuse_huge(own_list)
        if request.registers and draft.status == "registered":
            raise ConflictError(
                f"draft {draft_id} is already registered as {draft.registered_strategy_id}"
            )
        params: dict[str, Any] = {"draft_id": draft.id, "kind": draft.kind, **asked}
        if draft.kind == "rule":
            spec = self._rules(draft)
            own = spec["hypothesis"]
            if says_too_little(own) and not says_too_little(request.hypothesis):
                own = spec["hypothesis"] = (request.hypothesis or "").strip()
                self.update_draft(
                    draft_id,
                    DraftUpdate(
                        spec=draft.spec | {"hypothesis": own}, base_revision=draft.revision
                    ),
                )
            params["spec"] = spec
        else:
            loaded = self._checked_code(draft)
            own = getattr(loaded.cls, "hypothesis", "")
            params |= {"module": loaded.module_name, "path": loaded.path.name}
        if says_too_little(own):
            raise ValidationError(_HYPOTHESIS_FIRST[draft.kind])
        if says_too_little(request.hypothesis):
            request = request.model_copy(update={"hypothesis": own.strip()})
        params["request"] = request.model_dump(mode="json")
        job = self._runner.submit(STUDIO_LAB_RUN_JOB, params, owner_id=owner_id)
        self._record_run(draft.id, job, "lab_run")
        if opening is not None:
            self._lab.lockbox.record(
                opening,
                strategy_classes=[f"studio_draft:{draft.id}"],
                start=request.start,
                end=request.end,
                job_id=job.id,
            )
        return job

    # ---- how often it was checked --------------------------------------------

    def checks(self, draft_id: str, principal: Principal | None = None) -> FlowChecksView:
        """How often the draft's strategy was checked, and the months its
        tests keep back (REQ-FLOW-HONEST-3, -15, -16)."""
        self.get_draft(draft_id, principal)
        with self._ctx.state() as state:
            return FairTests(self._ctx.settings, state).checks(draft_id)

    def move_practice_end(
        self, draft_id: str, body: PracticeEndUpdate, principal: Principal | None = None
    ) -> FlowChecksView:
        """Move the draft's practice end forward (REQ-FLOW-HONEST-16)."""
        self.get_draft(draft_id, principal)
        with self._ctx.state() as state:
            fair = FairTests(self._ctx.settings, state)
            fair.move_practice_end(
                draft_id,
                body.practice_end,
                moved_by=None if principal is None else principal.user_id,
            )
            return fair.checks(draft_id)

    def trial_check(self, draft_id: str, principal: Principal | None = None) -> TrialCheckView:
        """Which names of the draft the daily trading run would not trade."""
        draft = self.get_draft(draft_id, principal)
        universe = draft.spec.get("universe") if draft.kind == "rule" else None
        off: list[Text] = []
        slower: Text | None = None
        if draft.kind == "rule":
            _, flow = self.flow.document(draft_id, principal)
            off = off_names(b.kind for b in flow.blocks if b.off)
            slower = Text.of(SLOWER) if slower_than_tested(flow.decides.interval) else None
        said: dict[str, Any] = {
            "notes": str(draft.spec.get("description") or "") if draft.kind == "rule" else "",
            "hypothesis": str(draft.spec.get("hypothesis") or "") if draft.kind == "rule" else "",
        }
        own_list = universe.get("universe_id") if isinstance(universe, dict) else None
        if isinstance(own_list, str):
            # the daily trading run scores it over its own list (FLOW20)
            UniverseAccess(self._ctx).check_usable(
                None if principal is None else principal.user_id, own_list
            )
            with self._ctx.lake() as lake:
                members = lake.members_as_of(own_list, SYSTEM_CLOCK.now().date())
            return TrialCheckView(
                n_names=len(members),
                n_untraded=0,
                untraded=[],
                n_traded_daily=len(members),
                own_list=own_list,
                off=off,
                slower=slower,
                private_lists=self._private_lists(
                    own_list, None if principal is None else principal.user_id
                ),
                **said,
            )
        names = (universe.get("tickers") if isinstance(universe, dict) else None) or []
        if not names:
            jobs = self.latest_jobs(draft_id, principal)
            ran = [j for j in (jobs.backtest, jobs.lab_run) if j is not None]
            newest = max(ran, key=lambda j: j.job.created_at, default=None)
            names = (newest.request.get("universe") or []) if newest is not None else []
        names = list(dict.fromkeys(str(n) for n in names))
        with self._ctx.lake() as lake:
            try:
                daily = set(
                    production_tickers(
                        lake, self._ctx.settings.production.universe, datetime.now(UTC).date()
                    )
                )
            except EmptyUniverseError:
                daily = set()
        untraded = [n for n in names if n not in daily]
        return TrialCheckView(
            n_names=len(names),
            n_untraded=len(untraded),
            untraded=untraded[:5],
            n_traded_daily=len(daily),
            off=off,
            slower=slower,
            **said,
        )

    # ---- lists other people may not see (REQ-FLOW-SAFE-4) ------------------------

    def _check_list(self, user_id: str | None, universe_id: str) -> None:
        """A list the person may not see answers as if it did not exist."""
        UniverseAccess(self._ctx).check_usable(user_id, universe_id)

    def _check_named(self, user_id: str | None, row: Mapping[str, Any]) -> None:
        """The stored list a draft or a revision names, if any."""
        if row.get("flow_json"):
            named = stored_list(FlowDocument.model_validate(json.loads(row["flow_json"])))
        else:
            named = _own_list(json.loads(row.get("spec_json") or "{}"))
        if named is not None:
            self._check_list(user_id, named)

    def _private_lists(self, own_list: str | None, user_id: str | None) -> list[OpenedList]:
        access = UniverseAccess(self._ctx)
        if own_list is None or not access.is_private(own_list):
            return []
        name, n = list_size(self._ctx, own_list)
        return [
            OpenedList(
                id=own_list, name=name, n_names=n, yours=access.owner_of(own_list) == user_id
            )
        ]

    def _lists_to_open(
        self, own_list: str | None, confirmed: Sequence[str], user_id: str | None
    ) -> list[str]:
        """The private lists this registration opens to everyone. Only the
        list's owner may, and only after saying yes."""
        if own_list is None:
            return []
        self._check_list(user_id, own_list)
        access = UniverseAccess(self._ctx)
        if not access.is_private(own_list):
            return []
        if user_id is None or access.owner_of(own_list) != user_id:
            raise SaidError(
                "Only the owner of this private list can put a strategy that chooses from it on "
                "trial, because everyone could see the list from then on.",
                "Μόνο ο κάτοχος αυτής της ιδιωτικής λίστας μπορεί να βάλει σε δοκιμή στρατηγική που "
                "επιλέγει από αυτήν, γιατί από τότε θα μπορούσαν να τη δουν όλοι.",
            )
        if own_list not in confirmed:
            raise SaidError(
                "Everyone could see your private list once this strategy is on trial. Say yes to "
                "that first, or choose stocks another way.",
                "Όλοι θα μπορούσαν να δουν την ιδιωτική σας λίστα μόλις η στρατηγική μπει σε "
                "δοκιμή. Δώστε πρώτα την έγκρισή σας ή επιλέξτε μετοχές με άλλον "
                "τρόπο.",
            )
        return [own_list]

    def latest_jobs(self, draft_id: str, principal: Principal | None = None) -> DraftJobs:
        """The draft's newest backtest and lab run (REQ-STRAT-STATE-8)."""
        draft = self.get_draft(draft_id, principal)
        owner = owner_filter(principal)

        def newest(kinds: tuple[str, ...], model: type[BaseModel]) -> DraftJob | None:
            job = self._runner.store.latest_of_draft(draft_id, kinds, owner_id=owner)
            if job is None:
                return None
            # A code draft's job and every lab run nest their request.
            sent = job.params.get("request", job.params)
            quick = job.params.get("quick")
            return DraftJob(
                job=job.model_copy(update={"result": None, "error_detail": None}),
                request={k: v for k, v in sent.items() if k in model.model_fields},
                rules_changed=draft.kind == "rule" and _rules_changed(draft.spec, job.params),
                quick=QuickTest.model_validate(quick) if isinstance(quick, dict) else None,
            )

        return DraftJobs(
            backtest=newest((BACKTEST_JOB, STUDIO_BACKTEST_JOB), DraftBacktestRequest),
            lab_run=newest((STUDIO_LAB_RUN_JOB,), DraftLabRunRequest),
        )

    # ---- registration + lifecycle -----------------------------------------

    def register_draft(
        self,
        draft_id: str,
        *,
        actor: str | None = None,
        open_lists: Sequence[str] = (),
        user_id: str | None = None,
    ) -> Draft:
        """Register the draft's strategy in ``shadow``: the same registry
        path a lab run with ``register_strategy`` takes. A rule draft takes
        the robustness reports and provenance of its newest finished lab run
        when that run passed on the same rules (REQ-FLOW-TEST-11), so the
        approval check can read them. Otherwise it has no reports.

        ``open_lists`` are the private universes ``user_id`` said everyone
        may see (REQ-FLOW-SAFE-4)."""
        draft = self.get_draft(draft_id)
        if draft.status == "registered":
            raise ConflictError(
                f"draft {draft_id} is already registered as {draft.registered_strategy_id}"
            )
        opens: list[str] = []
        if draft.kind == "rule":
            rules = self._rules(draft)
            opens = self._lists_to_open(_own_list(rules), open_lists, user_id)
            UniverseAccess(self._ctx).refuse_huge(_own_list(rules))
            strategy: Any = RuleStrategy({"spec": rules})
            tested = self._passed_lab_run(draft.id, rules)
        else:
            strategy = self._checked_code(draft).cls(dict(draft.spec))
            tested = None
        if tested is None:
            self._register(
                draft.id, draft.name, strategy, [], actor=actor, opens=opens, opened_by=user_id
            )
        else:
            reports, meta, run_id = tested
            self._register(
                draft.id,
                draft.name,
                strategy,
                reports,
                meta=meta,
                reason=registration_reason(run_id),
                actor=actor,
                opens=opens,
                opened_by=user_id,
            )
        return self.get_draft(draft_id)

    def _passed_lab_run(
        self, draft_id: str, rules: dict[str, Any]
    ) -> tuple[list[SurvivalReport], dict[str, Any], str] | None:
        """The reports, provenance and run id of the draft's newest finished
        lab run, when it passed on rules that trade like ``rules``. An older
        passing run never stands in for a newer one that failed. The
        rules a run tested are the ones it settled on: a tuned value counts
        as the best one it found (REQ-STRAT-STUDIO-20)."""
        job = self._runner.store.latest_of_draft(draft_id, (STUDIO_LAB_RUN_JOB,), succeeded=True)
        if job is None or not isinstance(job.result, dict):
            return None
        try:
            view = LabRunView.model_validate(job.result)
        except PydanticValidationError:
            return None
        if view.verdict != "pass" or not view.run_id:
            return None
        winner = view.best_params.get("spec")
        if _rules_changed(rules, {"spec": winner} if winner else job.params):
            return None
        reports = [
            SurvivalReport(
                test_id=r.test_id,
                passed=r.passed,
                metrics={k: float(v) for k, v in r.metrics.items() if v is not None},
                notes=r.notes,
                options=dict(r.options),
                not_needed=r.not_needed,
            )
            for r in view.survival_reports
        ]
        with self._ctx.state() as state:
            run = TrialLedger(state, self._ctx.settings.registry.artifacts_dir).run(view.run_id)
        if run is None:
            return None
        meta: dict[str, Any] = {
            "lab_run_id": view.run_id,
            "n_trials_total": view.n_trials_class,
            "hypothesis": run.get("hypothesis"),
            "premortem": run.get("premortem"),
            "manifest": run.get("manifest") or {},
        }
        meta.update(ic_meta_of(reports))
        return reports, meta, view.run_id

    def enable(
        self,
        draft_id: str,
        *,
        reason: str | None = None,
        override: bool = False,
        actor: str = "studio",
    ) -> Draft:
        """Promote the registered strategy: same go-live rules as
        ``StrategyService.promote``. ``actor`` is audited (the caller)."""
        return self._set_status(draft_id, "active", reason=reason, override=override, actor=actor)

    def disable(
        self,
        draft_id: str,
        *,
        reason: str | None = None,
        actor: str = "studio",
        principal: Principal | None = None,
    ) -> Draft:
        """Back to ``shadow``: the strategy's author or an admin."""
        strategy_id = self.get_draft(draft_id).registered_strategy_id
        if principal is not None and strategy_id is not None:
            with self._ctx.state() as state:
                require_manager(state, principal, strategy_id)
        return self._set_status(draft_id, "shadow", reason=reason, actor=actor)

    def user_strategy_class(self, class_path: str) -> type:
        """Resolve a registered code strategy's ``stonks_user_strategies.<stem>:Class``
        path from the user strategies directory. The hook a registry /
        catalog loader calls for that namespace; refuses while code
        strategies are disabled."""
        self._require_code_enabled()
        module_name, _, cls_name = class_path.partition(":")
        cls = self._import_user_class(module_name, f"{module_name.rsplit('.', 1)[-1]}.py")
        if cls.__name__ != cls_name:
            raise ValidationError(f"{module_name} defines {cls.__name__}, not {cls_name}")
        return cls

    # ---- job handlers ------------------------------------------------------

    def _handle_code_backtest(self, params: dict[str, Any], ctx: JobContext) -> BacktestResult:
        self._require_code_enabled()
        cls = self._import_user_class(params["module"], params["path"])
        request = DraftBacktestRequest.model_validate(params["request"])
        with plain_code_errors("running the backtest"):
            return self._run_backtest(cls(dict(params.get("params") or {})), request, job=ctx)

    def _handle_lab_run(self, params: dict[str, Any], ctx: JobContext) -> LabRunView:
        request = DraftLabRunRequest.model_validate(params["request"])
        if params["kind"] == "rule":
            cls: type = RuleStrategy.bind(params["spec"])
        else:
            self._require_code_enabled()
            cls = self._import_user_class(params["module"], params["path"])
        # The same code path as API lab runs (costs, cancellation checks,
        # walk-forward defaults); only registration also links the draft.
        draft_id = params["draft_id"]
        lab_request = LabRunRequest(
            strategy=StrategyRef(class_path=f"{cls.__module__}:{cls.__name__}"),
            **request.model_dump(),
        )

        def register(strategy: Any, reports: list[Any], **registration: Any) -> str:
            return self._register(
                draft_id, self._draft_name(draft_id), strategy, reports, **registration
            )

        with plain_code_errors("running the lab test"):
            return self._lab.run_lab_class(cls, lab_request, progress=ctx, register=register)

    # ---- internals: drafts -------------------------------------------------

    def _guard(self, kind: str) -> None:
        if kind == "code":
            self._require_code_enabled()

    def _require_code_enabled(self) -> None:
        if why := code_strategies_blocked():
            raise CodeStrategiesDisabledError(why)
        if not self._ctx.settings.api.allow_code_strategies:
            raise CodeStrategiesDisabledError(
                "code strategies are disabled; set [api] allow_code_strategies = true to "
                "allow user Python code (it runs in a locked-down sandbox)"
            )

    def _row(self, state: Any, draft_id: str) -> Any:
        rows = state.sql("SELECT * FROM strategy_drafts WHERE id = ?", [draft_id])
        if not rows:
            raise NotFoundError(f"no draft with id {draft_id!r}")
        self._guard(rows[0]["kind"])
        return rows[0]

    def _rules(self, draft: Draft) -> dict[str, Any]:
        """The complete rules a rule draft runs as, or a plain sentence on
        what is missing."""
        spec = self.flow.rules(draft.id)
        return spec.model_dump(mode="json") if spec is not None else _valid_spec(draft.spec)

    def _view(self, state: Any, row: Any) -> Draft:
        sid = row["registered_strategy_id"]
        status = None
        if sid:
            found = state.sql("SELECT status FROM strategies WHERE id = ?", [sid])
            status = found[0]["status"] if found else None
        show_source = row["kind"] == "code" and code_strategies_on(self._ctx.settings)
        return Draft(
            id=row["id"],
            name=row["name"],
            kind=row["kind"],
            spec=json.loads(row["spec_json"] or "{}"),
            format="blocks" if is_blocks(row) else "rules",
            source_code=row["source_code"] if show_source else None,
            status=row["status"],
            registered_strategy_id=sid,
            strategy_status=status,
            owner_id=row["owner_id"],
            came_from=row["came_from"],
            revision=row["revision"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _draft_name(self, draft_id: str) -> str:
        with self._ctx.state() as state:
            rows = state.sql("SELECT name FROM strategy_drafts WHERE id = ?", [draft_id])
        return rows[0]["name"] if rows else draft_id

    def _register(
        self,
        draft_id: str,
        name: str,
        strategy: Any,
        reports: list[Any],
        *,
        meta: Mapping[str, Any] | None = None,
        reason: str | None = None,
        actor: str | None = None,
        opens: Sequence[str] = (),
        opened_by: str | None = None,
    ) -> str:
        """Claim the draft and register its strategy. A lab run passes its
        provenance (``meta``) and a ``reason`` naming the run, logged as the
        registration's ``status_changes`` row (REQ-LAB-XAREA-1)."""
        sid = f"{_slug(name)}_{uuid.uuid4().hex[:8]}"
        with self._ctx.state() as state:
            # Claim the draft first (a guarded single UPDATE), so two
            # concurrent registrations (a lab-run job and a direct register)
            # can't both register it.
            claimed = state.execute(
                "UPDATE strategy_drafts SET status = 'registered', registered_strategy_id = ?, "
                "updated_at = ? WHERE id = ? AND status = 'draft'",
                [sid, _now(), draft_id],
            )
            if claimed.rowcount != 1:
                raise ConflictError(f"draft {draft_id} is already registered (or was deleted)")
            owner = state.sql("SELECT owner_id FROM strategy_drafts WHERE id = ?", [draft_id])
            registry = self._ctx.registry_on(state)
            try:
                with plain_code_errors("saving the strategy"), state.transaction():
                    registry.register(
                        strategy,
                        reports,
                        strategy_id=sid,
                        meta=meta,
                        actor=LAB_ACTOR if reason is not None else None,
                        reason=reason,
                        created_by="studio",
                    )
                    owner_id = owner[0]["owner_id"] if owner else None
                    record_author(registry, sid, owner_id)
                    keep_revision(state, draft_id, "trial")
                    for universe_id in opens:
                        state.execute(
                            "INSERT INTO strategy_list_opens"
                            " (strategy_id, universe_id, opened_by, opened_at) VALUES (?, ?, ?, ?)",
                            [sid, universe_id, opened_by, _now()],
                        )
                    # REQ-STRAT-AUD-1: putting the draft on trial
                    _audit(
                        state,
                        actor_of(actor, owner_id),
                        "studio.draft.trial",
                        draft_id,
                        {"strategy_id": sid} | ({"opened_lists": list(opens)} if opens else {}),
                    )
            except BaseException:
                state.execute(
                    "UPDATE strategy_drafts SET status = 'draft', registered_strategy_id = NULL "
                    "WHERE id = ? AND registered_strategy_id = ?",
                    [draft_id, sid],
                )
                raise
        _log.info("studio.draft_registered", draft_id=draft_id, strategy_id=sid)
        return sid

    def _set_status(
        self,
        draft_id: str,
        status: StrategyStatus,
        *,
        reason: str | None = None,
        override: bool = False,
        actor: str = "studio",
    ) -> Draft:
        draft = self.get_draft(draft_id)
        if draft.registered_strategy_id is None:
            raise ConflictError(f"draft {draft_id} is not registered yet")
        try:
            change_status(
                self._ctx,
                draft.registered_strategy_id,
                status,
                actor=actor,
                reason=reason,
                override=override,
            )
        except NotFoundError:
            raise NotFoundError(
                f"registered strategy {draft.registered_strategy_id!r} no longer exists"
            ) from None
        _log.info(
            "studio.strategy_status",
            draft_id=draft_id,
            strategy_id=draft.registered_strategy_id,
            status=status,
        )
        return self.get_draft(draft_id)

    # ---- internals: running ------------------------------------------------

    def _run_backtest(
        self, strategy: Any, request: DraftBacktestRequest, *, job: JobContext | None = None
    ) -> BacktestResult:
        """Same backtest path as API backtests (cost model, trade ledger)."""
        return self._lab.run_backtest_strategy(strategy, request, job=job)

    def _smoke_lake(
        self, factory: Callable[[], Any], request: ValidateRequest
    ) -> tuple[SmokeCheck, str | None]:
        errors: list[str] = []
        warnings: list[str] = []
        details: list[str] = []
        evaluations = signals = 0
        try:
            strategy = factory()
        except Exception as exc:
            return _failed_smoke("lake", list(request.tickers), exc)
        interval = Interval.parse(strategy.spec.interval)
        end = request.as_of or date(2200, 1, 1)
        needed = _required_history(strategy)
        with self._ctx.lake() as lake:
            # the same point-in-time view the backtest and the tick use (P12)
            benchmark = self._ctx.settings.lab.benchmark
            session = PitSession(lake, listed=listed_tickers(request.tickers, benchmark, strategy))
            stopped = False
            for ticker in request.tickers:
                if stopped:
                    break  # the strategy, not the ticker, failed: the rest would too
                bars = lake.get_bars(ticker, interval, start=datetime(1900, 1, 1), end=end)
                if bars is None or bars.empty:
                    errors.append(f"{ticker}: no {interval.code} bars in the lake")
                    continue
                if len(bars) < needed:
                    warnings.append(
                        f"{ticker} has {len(bars)} {interval.code} bars, and these rules need "
                        f"{needed} before they can act. Load more history or use shorter "
                        "indicators."
                    )
                for ts in bars["timestamp"].iloc[-request.bars :]:
                    try:
                        at = _as_datetime(ts)
                        view = session.at(at, decision_interval=interval)
                        r = strategy.estimate_return(ticker, at, view)
                    except Exception as exc:
                        failure = strategy_failure(exc, doing=f"scoring {ticker}")
                        errors.append(failure.text)
                        details.append(failure.detail)
                        stopped = not is_ticker_failure(exc)
                        break
                    evaluations += 1
                    signals += r is not None
        check = SmokeCheck(
            ok=not errors,
            data="lake",
            tickers=list(request.tickers),
            evaluations=evaluations,
            signals=signals,
            errors=errors,
            required_history_bars=needed,
            warnings=warnings,
        )
        return check, "; ".join(details) or None

    # ---- internals: code drafts --------------------------------------------

    def _checked_code(self, draft: Draft) -> _LoadedCode:
        """Load a code draft and run its smoke check; ValidationError on
        any failure."""
        loaded = self._load_code(draft)
        smoke, detail = self._smoke_code(loaded, draft)
        if not smoke.ok:
            raise ValidationError(" ".join(smoke.errors)).with_detail(detail)
        return loaded

    def _smoke_code(self, loaded: _LoadedCode, draft: Draft) -> tuple[SmokeCheck, str | None]:
        """The smoke check of a code draft, stopped and reported past
        ``[sandbox] smoke_timeout_seconds`` (REQ-STRAT-CODE-6)."""
        limit = self._ctx.settings.sandbox.smoke_timeout_seconds
        with run_deadline(limit):
            smoke, detail = _smoke_sample(lambda: loaded.cls(dict(draft.spec)))
            if smoke.ok or not deadline_passed():
                return smoke, detail
        _log.warning("studio.smoke_timed_out", draft_id=draft.id, seconds=limit)
        errors = [f"the smoke run passed its time limit of {limit:g} s: stopped"]
        return smoke.model_copy(update={"errors": errors}), detail

    def _load_code(self, draft: Draft) -> _LoadedCode:
        self._require_code_enabled()
        source = draft.source_code or ""
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]
        stem = f"{_slug(draft.id)}_{digest}"
        directory = user_strategies_dir(self._ctx.settings)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{stem}.py"
        if not path.exists():
            path.write_text(source, encoding="utf-8", newline="\n")
        module_name = f"{USER_MODULE_PREFIX}.{stem}"
        cls = self._import_user_class(module_name, path.name)
        return _LoadedCode(module_name=module_name, path=path, cls=cls)

    def _import_user_class(self, module_name: str, file_name: str) -> type:
        """Import ``file_name`` from the user strategies directory as
        ``module_name`` and return its single BaseStrategy subclass."""
        self._require_code_enabled()
        directory = user_strategies_dir(self._ctx.settings).resolve()
        path = (directory / file_name).resolve()
        if (
            not _MODULE_NAME.match(module_name)
            or path.parent != directory
            or path.suffix != ".py"
            or path.stem != module_name.rsplit(".", 1)[1]
        ):
            raise ValidationError("refusing to import a module outside the user strategies dir")
        if not path.is_file():
            raise ValidationError(f"user strategy file {path.name} is missing")
        settings = self._ctx.settings
        with plain_code_errors("loading the code"):
            return load_user_strategy(
                module_name,
                path,
                code_sandbox(settings),
                fit_timeout=settings.sandbox.fit_timeout_seconds,
            )


@dataclass(frozen=True)
class _LoadedCode:
    module_name: str
    path: Path
    cls: type


# ---- helpers ----------------------------------------------------------------


def _smoke_sample(
    factory: Callable[[], Any], bars: int = _SAMPLE_EVAL_BARS
) -> tuple[SmokeCheck, str | None]:
    """Construct the strategy, check its parameter spec, run
    ``estimate_return`` over the last ``bars`` synthetic bars of two sample
    tickers and ``decide`` once. Returns the check and, for admins, the raw
    error behind a failure."""
    tickers: list[str] = list(_SAMPLE_TICKERS)
    frames = {t: synthetic_bars(_SAMPLE_BARS, seed=i + 1) for i, t in enumerate(tickers)}
    lake = SampleLake(frames)
    try:
        strategy = factory()
        spec = type(strategy).parameter_spec()
        defaults = {p.name: p.default for p in spec}
        validate_params(defaults, spec)
    except Exception as exc:
        return _failed_smoke("sample", tickers, exc)

    # every call of a sandboxed strategy is checked by its proxy, whose own
    # messages are written for people
    proxy = isinstance(strategy, SandboxedStrategy)
    errors: list[str] = []
    detail: str | None = None
    evaluations = signals = 0
    picks: list[tuple[float, str]] = []
    stamps = frames[tickers[0]]["timestamp"].iloc[-bars:]
    as_of = _as_datetime(stamps.iloc[-1])
    for ticker in tickers:
        for ts in stamps:
            try:
                r = strategy.estimate_return(ticker, _as_datetime(ts), lake)
            except Exception as exc:
                failure = strategy_failure(
                    exc, doing="scoring the sample data (estimate_return)", checked=proxy
                )
                errors.append(failure.text)
                detail = failure.detail
                break
            evaluations += 1
            if r is None:
                continue
            if not isinstance(r, int | float) or isinstance(r, bool) or not math.isfinite(r):
                errors.append(f"estimate_return must return a finite float or None, got {r!r}")
                break
            signals += 1
            if ts == stamps.iloc[-1]:
                picks.append((float(r), ticker))
        if errors:
            break
    needed = _required_history(strategy)
    warnings: list[str] = []
    if needed > _SAMPLE_BARS:  # REQ-STRAT-CAT-16: say why the check gives no signals
        warnings.append(
            f"The sample data has {_SAMPLE_BARS} bars, and these rules need {needed} before "
            "they can act, so this check gives no signals. Check them on tickers with more "
            "history."
        )
    if not errors:
        prices = {t: float(f["close"].iloc[-1]) for t, f in frames.items()}
        try:
            orders = strategy.decide(
                sorted(picks, reverse=True), Portfolio(cash=10_000.0), prices, as_of
            )
            if not isinstance(orders, list) or not all(isinstance(o, Order) for o in orders):
                errors.append("decide must return a list of Order")
        except Exception as exc:
            failure = strategy_failure(exc, doing="choosing orders (decide)", checked=proxy)
            errors.append(failure.text)
            detail = failure.detail
    check = SmokeCheck(
        ok=not errors,
        data="sample",
        tickers=tickers,
        evaluations=evaluations,
        signals=signals,
        errors=errors,
        required_history_bars=needed,
        warnings=warnings,
    )
    return check, detail


def _required_history(strategy: Any) -> int:
    try:
        return max(0, int(getattr(strategy, "required_history_bars", 0) or 0))
    except (TypeError, ValueError):
        return 0


def _failed_smoke(
    data: Literal["lake", "sample"], tickers: list[str], exc: Exception
) -> tuple[SmokeCheck, str | None]:
    if isinstance(exc, RuleSpecError):
        message, detail = str(exc), None
    else:
        failure = strategy_failure(exc, doing="building the strategy", checked=True)
        message, detail = failure.text, failure.detail
    check = SmokeCheck(
        ok=False, data=data, tickers=tickers, evaluations=0, signals=0, errors=[message]
    )
    return check, detail


def _rules_of(params: dict[str, Any]) -> dict[str, Any] | None:
    """The rules a job with ``params`` ran, ``None`` when it ran code."""
    return params.get("spec") or ((params.get("strategy") or {}).get("params") or {}).get("spec")


def _rules_changed(spec: dict[str, Any], params: dict[str, Any]) -> bool:
    """Whether a rule draft trades differently now than the job with
    ``params`` did. Its name, notes and hypothesis change nothing."""
    ran = _rules_of(params)
    if ran is None:
        return False
    try:
        return meaning_hash(spec) != meaning_hash(ran)
    except RuleSpecError:
        return True  # unfinished rules are not the ones that ran


def _years_before(day: date, years: int) -> date:
    """The same day ``years`` years before (28 February for a 29th)."""
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


def _duration(seconds: float) -> Said:
    if seconds < 90:
        n = max(1, round(seconds))
        return Said(
            f"{n} seconds" if n != 1 else "1 second",
            f"{n} δευτερόλεπτα" if n != 1 else "1 δευτερόλεπτο",
        )
    n = max(2, round(seconds / 60))
    return Said(f"{n} minutes", f"{n} λεπτά")


def _backtest_row(row: Any) -> DraftBacktestRow:
    params = json.loads(row["params_json"])
    request = params.get("request", params)  # a code draft's job nests its request
    return DraftBacktestRow(
        job_id=row["job_id"],
        number=row["number"],
        created_at=row["created_at"],
        start=request["start"],
        end=request["end"],
        interval=request.get("interval", "1d"),
        tickers=len(request.get("universe") or []),
        final_return=row["final_return"],
        sharpe=row["sharpe"],
        max_drawdown=row["max_drawdown"],
        trade_count=row["trade_count"],
    )


def _person_of(actor: str | None, owner_id: str | None) -> str | None:
    """The person behind an audit actor, else the draft's owner."""
    if actor and actor.startswith("user:"):
        return actor.removeprefix("user:")
    return owner_id


def _revision(
    row: Any, show_source: bool, *, before: Any = None, opened_at: datetime | None = None
) -> DraftRevision:
    return DraftRevision(
        number=row["number"],
        change=row["change"],
        name=row["name"],
        spec=json.loads(row["spec_json"] or "{}"),
        source_code=row["source_code"] if show_source else None,
        restored_from=row["restored_from"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        changes=[Text.of(c.text) for c in changes_between(before, row)],
        tested=row["tested_at"] is not None,
        on_trial=row["trial_at"] is not None,
        after_lockbox=after_lockbox(row, opened_at),
    )


def _audit(state: Any, actor: str, action: str, draft_id: str, details: dict[str, Any]) -> None:
    """One ``audit_log`` row for a draft action, in the caller's
    transaction. It names the draft and what happened, never the rules or
    the code (only a code fingerprint), and never the draft's name."""
    AuditLog(state).record(actor, action, "strategy_draft", draft_id, details=details)


def _code_digest(source: str | None) -> str:
    return hashlib.sha256((source or "").encode("utf-8")).hexdigest()[:16]


def _copy_name(name: str) -> str:
    return f"Copy of {name}"[:100].rstrip()


def _issues(exc: RuleSpecError) -> list[ValidationIssue]:
    return [ValidationIssue(path=i.path, message=i.message) for i in exc.issues]


def _valid_spec(spec: dict[str, Any]) -> dict[str, Any]:
    try:
        return validate_spec(spec).model_dump(mode="json")
    except RuleSpecError as exc:
        raise ValidationError(str(exc)) from None


def _class_path(strategy: Any) -> str:
    cls = type(strategy)
    return f"{cls.__module__}:{cls.__name__}"


def _own_list(spec: Mapping[str, Any]) -> str | None:
    """The stored universe the rules choose from (REQ-FLOW-BLOCK-19)."""
    universe = spec.get("universe")
    named = universe.get("universe_id") if isinstance(universe, dict) else None
    return named if isinstance(named, str) else None


def _over_own_list[T: _Window](request: T, spec: Mapping[str, Any]) -> T:
    """The test over the stored universe the rules choose from: every name
    that was a member on any of its days, each only while it was one."""
    own = _own_list(spec)
    if own is not None:
        if request.universe_id not in (None, own):
            raise ValidationError("These rules choose from another stored universe.")
        request = request.model_copy(update={"universe_id": own})
    if not request.universe and request.universe_id is None:
        raise ValidationError("Name at least one stock to test.")
    return request


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return (slug or "strategy")[:40].rstrip("_") or "strategy"


def _parse_interval(code: str) -> Interval:
    try:
        return Interval.parse(code)
    except (ValueError, TypeError) as exc:
        raise ValidationError(f"invalid interval {code!r}: {exc}") from None


def _as_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    if hasattr(value, "to_pydatetime"):
        return value.to_pydatetime()
    return datetime(value.year, value.month, value.day)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


# ---- wiring -----------------------------------------------------------------

_wiring_lock = threading.Lock()


def studio_service(services: Any) -> StudioService:
    """The :class:`StudioService` of a ``Services`` container, created on
    first use (and cached on it) until ``Services.create`` wires one in."""
    existing = getattr(services, "studio", None)
    if isinstance(existing, StudioService):
        return existing
    with _wiring_lock:
        existing = getattr(services, "studio", None)
        if not isinstance(existing, StudioService):
            existing = StudioService(services.context, services.lab, services.runner)
            services.studio = existing
    return existing
