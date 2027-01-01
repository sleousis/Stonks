"""Services — one container wiring every service onto one AppContext and
one JobRunner. Transports build it once and call into it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from stonks.app.account import AccountService
from stonks.app.alerts import AlertService
from stonks.app.assistant import AssistantService
from stonks.app.assistant_chat import AssistantChatService
from stonks.app.assistant_models import ModelSlotService
from stonks.app.assistant_research import ResearchService
from stonks.app.assistant_tasks import AssistantTaskService
from stonks.app.backfill_job import BackfillJobService
from stonks.app.backfill_topup import BackfillTopupService
from stonks.app.backups import BackupService
from stonks.app.briefings import BriefingService
from stonks.app.brokers import BrokerConnector, BrokerService
from stonks.app.buyable import BuyableService
from stonks.app.calendar_feeds import CalendarFeedService
from stonks.app.calendar_push import CalendarPushService
from stonks.app.calendars import CalendarService
from stonks.app.catalog import CatalogService, LabCatalogSource, StrategySource
from stonks.app.charts import ChartFetchService
from stonks.app.company import CompanyService
from stonks.app.connections import ConnectionsAppService
from stonks.app.context import AppContext
from stonks.app.degraded import DegradedService
from stonks.app.deploys import DeployService
from stonks.app.drain import DrainController
from stonks.app.drain_gates import ChatStreams, OrderGate, RequestTracker
from stonks.app.engine_host import EngineHostService
from stonks.app.errors import ConflictError, NotFoundError
from stonks.app.factors import FactorService
from stonks.app.filed_accounts import FiledAccountsService
from stonks.app.filing_reviews import FilingReviewService
from stonks.app.filing_text import FilingTextService
from stonks.app.http_metrics import HttpMetrics
from stonks.app.ideas_recheck import IdeasRecheckService
from stonks.app.indices import IndexService
from stonks.app.ingest import IngestService
from stonks.app.insights import InsightsService
from stonks.app.instrument import InstrumentService
from stonks.app.intraday_setup import IntradaySetupService
from stonks.app.jobs import Job, JobRunner, JobStore
from stonks.app.lab import LabService, lab_objectives
from stonks.app.lab_verify import LabVerifyService
from stonks.app.lab_workers import LabWorkerService
from stonks.app.last_known import SlowReads
from stonks.app.live import LiveService
from stonks.app.live_prices import LivePricesService
from stonks.app.live_readiness import LiveReadinessService
from stonks.app.log_view import LogViewService
from stonks.app.manual_orders import ManualOrdersService
from stonks.app.market import MarketDataService
from stonks.app.model_versions import ModelVersionService
from stonks.app.notifications import NotificationsAppService
from stonks.app.operations import OperationsService
from stonks.app.option_strategies import OptionStrategyService
from stonks.app.options import OptionsService
from stonks.app.order_drafts import OrderDraftService
from stonks.app.orders import OrdersService
from stonks.app.ownership import check_owner, owner_filter, owner_of, sees_all
from stonks.app.pagination import CursorPage
from stonks.app.planner import ExecutionService
from stonks.app.plans import PlanService
from stonks.app.portfolio import PortfolioService
from stonks.app.portfolio_access import PortfolioAccessService
from stonks.app.price_alerts import PriceAlertService
from stonks.app.price_checks import PriceCheckService
from stonks.app.ranking import RankingService
from stonks.app.ranking_models import RankingModelService
from stonks.app.raw_trades import RawTradeService
from stonks.app.real_money import RealMoneyService
from stonks.app.records import RecordService
from stonks.app.reruns import RerunService
from stonks.app.retirement_choices import RetirementChoiceService
from stonks.app.sample_checks import SampleCheckService
from stonks.app.schedule import ScheduleService
from stonks.app.screen_alerts import ScreenAlertService
from stonks.app.screener import ScreenerService
from stonks.app.signals import SignalService
from stonks.app.status_board import StatusBoardService
from stonks.app.strategies import StrategyService
from stonks.app.stream_host import StreamHostService
from stonks.app.stream_tokens import IssuedStreamToken, StreamTokenSigner
from stonks.app.studio import RuleStrategySource, StudioService
from stonks.app.studio_lockbox import STUDIO_LOCKBOX_JOB
from stonks.app.subscriptions import SubscriptionService
from stonks.app.telegram import TelegramService
from stonks.app.tickets import TicketService
from stonks.app.ticks import TickService
from stonks.app.today_markets import TodayMarketsService
from stonks.app.together import TogetherService
from stonks.app.trial_ledger import TrialLedgerService
from stonks.app.universes import UniverseService
from stonks.app.user_strategies import UserStrategyFinder, install_for, uninstall
from stonks.auth.notices import configured_notifier
from stonks.auth.passwords import PasswordPolicy
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.auth.service import AuthService
from stonks.config import configured_secrets
from stonks.lab.offload.executor import make_lab_executor
from stonks.logging import get_logger
from stonks.ops.crash_watch import CrashWatch
from stonks.platform_view.service import PlatformService, build_platform_service
from stonks.production.tick import recover_interrupted_ticks
from stonks.quotas.service import QuotaService
from stonks.sandbox.boundary import code_strategies_blocked, code_strategies_on
from stonks.signup.mailer import mailer_from_env
from stonks.signup.password_screen import ConfiguredScreen
from stonks.signup.service import SignupService
from stonks.store.ingest_runs import recover_interrupted_ingest_runs

_log = get_logger("stonks.app.services")


def default_strategy_sources() -> list[StrategySource]:
    """The lab's catalog (examples + ``MacroRegimeFilter``, the same list
    ``stonks lab run`` resolves from) plus the Studio's ``RuleStrategy``."""
    return [LabCatalogSource(), RuleStrategySource()]


def _auth_service(context: AppContext) -> AuthService:
    """Sign-in for every transport, from ``[auth]``. The legacy
    ``STONKS_API_TOKEN`` is read on each call so tests can swap it."""

    def legacy() -> str | None:
        token = context.settings.api.token
        return token.get_secret_value() if token is not None else None

    return AuthService(
        context.state,
        settings=context.settings.auth,
        legacy_token=legacy,
        policy=PasswordPolicy(
            ConfiguredScreen(lambda: context.settings.accounts.signup.password_screen_online)
        ),
        consent_versions=lambda: context.settings.accounts.signup.versions,
        notifier=configured_notifier(),
    )


def _signup_service(context: AppContext, auth: AuthService) -> SignupService:
    """Open sign-up over the live settings (console overrides apply within
    the settings poll) and the account email queue."""
    from stonks.app.account import data_dir
    from stonks.auth.geoip import country_lookup

    return SignupService(
        context.state,
        auth=auth,
        settings=lambda: context.settings.accounts.signup,
        mailer=mailer_from_env(),
        data_dir=lambda: data_dir(context),
        country=lambda: country_lookup(context.settings.accounts.geoip_country_file),
    )


def _memory_notice(context: AppContext, text: str) -> None:
    """One admin notice per memory guard trip (app/memory_guard.py)."""
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    event = Event(
        category="system",
        level="error",
        urgency="high",
        title="Jobs stopped: app memory",
        body=text,
        audience=Audience.admins(),
        deep_link="/ops/jobs",
    )
    with context.state() as state:
        configured_router(state).publish(event)


def _configured_secrets(context: AppContext) -> list[str]:
    return configured_secrets(context.settings)


def _without_detail(job: Job) -> Job:
    return job if job.error_detail is None else job.model_copy(update={"error_detail": None})


def _shown(job: Job, principal: Principal | None) -> Job:
    """The job as ``principal`` may read it. The answer of a final check is
    for the person alone: the assistant never sees a figure from the months
    the tests keep back (REQ-FLOW-AI-5)."""
    if principal is not None and principal.via == "assistant" and job.kind == STUDIO_LOCKBOX_JOB:
        job = job.model_copy(update={"result": None, "message": None})
    return job if sees_all(principal) else _without_detail(job)


class JobService:
    """Transport-facing view of the job runner."""

    def __init__(self, runner: JobRunner, stream_tokens: StreamTokenSigner) -> None:
        self._runner = runner
        self._store = runner.store
        self._tokens = stream_tokens

    @property
    def kinds(self) -> list[str]:
        return self._runner.kinds

    def list(
        self,
        principal: Principal | None = None,
        *,
        status: str | None = None,
        kind: str | None = None,
        limit: int,
        offset: int,
        cursor: str | None = None,
    ) -> CursorPage[Job]:
        """Jobs the caller may see: their own, or every job for admins."""
        page = self._store.list(
            status=status,
            kind=kind,
            owner_id=owner_filter(principal),
            limit=limit,
            offset=offset,
            cursor=cursor,
        )
        return page.model_copy(update={"items": [_shown(j, principal) for j in page.items]})

    def get(self, job_id: str, principal: Principal | None = None) -> Job:
        """One job; another user's job is ``NotFoundError`` (admins see all).
        The raw error of a crash (``error_detail``) is for admins only."""
        job = self._store.get(job_id)
        check_owner(job.owner_id, principal, f"no job with id {job_id!r}")
        return _shown(job, principal)

    def cancel(
        self, job_id: str, principal: Principal | None = None, *, kind: str | None = None
    ) -> Job:
        """Cancel a queued job, or ask a running cancellable one (lab run,
        ingest) to stop at its next checkpoint; otherwise ``ConflictError``.
        Operator jobs (ticks, ingests, backups) need
        ``Permission.OPERATIONS_RUN``; ``principal=None`` is in-process.
        With ``kind``, a job of another kind is ``NotFoundError`` (the
        ingest's own cancel route). The kind's cancel hook then runs (the
        ingest writes its audit row)."""
        found = self.get(job_id, principal)
        if kind is not None and found.kind != kind:
            raise NotFoundError(f"no {kind} job with id {job_id!r}")
        if principal is not None:
            require(
                principal,
                Permission.OPERATIONS_RUN
                if self._runner.is_operation(found.kind)
                else Permission.LAB_RUN,
            )
        job = self._runner.cancel(job_id)
        _log.info("job.cancel", job_id=job_id, status=job.status)
        self._runner.after_cancel(job, principal.actor if principal is not None else "service:app")
        return job

    def submit(self, kind: str, params: dict[str, Any], principal: Principal | None = None) -> Job:
        return self._runner.submit(kind, params, owner_id=owner_of(principal))

    def wait(self, job_id: str, timeout: float | None = None) -> Job:
        return self._runner.wait(job_id, timeout=timeout)

    def typed_result[M: BaseModel](
        self,
        job_id: str,
        kind: str,
        model: type[M],
        principal: Principal | None = None,
        *,
        partial: bool = False,
    ) -> M:
        """The result of a succeeded ``kind`` job, validated as ``model``.

        ``NotFoundError`` when there is no such job of that kind;
        ``ConflictError`` while it has not succeeded (queued, running,
        failed or cancelled jobs have no result). With ``partial`` a job
        that was cancelled or stopped part way answers with what it had
        finished, when it kept that.
        """
        job = self.get(job_id, principal)
        if job.kind != kind:
            raise NotFoundError(f"no {kind} job with id {job_id!r}")
        stopped = job.status in ("cancelled", "failed") and job.result is not None
        if job.status != "succeeded" and not (partial and stopped):
            detail = f": {job.error}" if job.error else ""
            raise ConflictError(f"job {job_id} has no result; it is {job.status}{detail}")
        return model.model_validate(job.result)

    def stream_token(self, job_id: str, principal: Principal) -> IssuedStreamToken:
        """A short-lived token that authorizes reading this job's event
        stream only, for ``principal``'s user (see
        :mod:`stonks.app.stream_tokens`)."""
        require(principal, Permission.READ)
        self.get(job_id, principal)  # NotFoundError for an unknown or someone else's job
        token = self._tokens.issue(job_id, principal.user_id)
        _log.info("job.stream_token_issued", job_id=job_id, expires_at=token.expires_at)
        return token

    def verify_stream_token(self, job_id: str, token: str) -> str | None:
        """The user id the token was issued to, or ``None``."""
        return self._tokens.verify(token, job_id)

    def is_tracked(self, job_id: str) -> bool:
        """False once this process will never update the job again."""
        return self._runner.is_tracked(job_id)


@dataclass
class Services:
    context: AppContext
    runner: JobRunner
    jobs: JobService
    catalog: CatalogService
    portfolio: PortfolioService
    portfolio_access: PortfolioAccessService
    strategies: StrategyService
    model_versions: ModelVersionService
    lab_verify: LabVerifyService
    ideas_recheck: IdeasRecheckService
    market: MarketDataService
    indices: IndexService
    orders: OrdersService
    manual_orders: ManualOrdersService
    live: LiveService
    live_readiness: LiveReadinessService
    order_drafts: OrderDraftService
    tickets: TicketService
    execution: ExecutionService
    price_alerts: PriceAlertService
    plans: PlanService
    buyable: BuyableService
    retirement_choices: RetirementChoiceService
    ingest: IngestService
    ticks: TickService
    lab: LabService
    lab_workers: LabWorkerService
    operations: OperationsService
    price_checks: PriceCheckService
    sample_checks: SampleCheckService
    reruns: RerunService
    records: RecordService
    filing_reviews: FilingReviewService
    brokers: BrokerService
    studio: StudioService
    alerts: AlertService
    backups: BackupService
    connections: ConnectionsAppService
    notifications: NotificationsAppService
    schedule: ScheduleService
    signals: SignalService
    universes: UniverseService
    auth: AuthService
    #: Open sign-up: self-service accounts, links, approvals (docs/signup.md).
    signup: SignupService
    #: Per-person quotas (``[accounts.quotas]``).
    quotas: QuotaService
    #: The signed-in person's own data: export and deletion.
    account: AccountService
    #: Real-money readiness, cleared by each trader alone (REQ-ACCT-REG-20).
    real_money: RealMoneyService
    subscriptions: SubscriptionService
    insights: InsightsService
    #: What moves together and what carries the risk (REQ-BOOKS-TOG-1).
    together: TogetherService
    ledger: TrialLedgerService
    assistant: AssistantService
    assistant_chat: AssistantChatService
    assistant_tasks: AssistantTaskService
    assistant_models: ModelSlotService
    research: ResearchService
    telegram: TelegramService
    factors: FactorService
    #: Saved ranking systems and their scores (REQ-LEAD-RANK-1).
    ranking: RankingService
    #: Trained ranking models, each a factor for a system (REQ-LEAD-RANK-18).
    ranking_models: RankingModelService
    options: OptionsService
    #: Options strategies that run each day, on paper or for real
    #: (REQ-LEAD-OPT-1).
    option_strategies: OptionStrategyService
    calendars: CalendarService
    #: The iCalendar feed behind a revocable token (REQ-UNIV-CAL-17).
    calendar_feeds: CalendarFeedService
    #: The Google Calendar push (REQ-UNIV-CAL-24).
    calendar_push: CalendarPushService
    #: The instrument page's facts next to the chart (REQ-UNIV-MKT-9).
    instrument: InstrumentService
    #: A company's accounts, insider trades, analysts and holders (REQ-UNIV-MKT-14).
    company: CompanyService
    #: Moves, exchanges, index charts and headlines on Today (REQ-UX-TODAY-12).
    today_markets: TodayMarketsService
    #: Quarters, last twelve months and ratios from SEC filings (REQ-LEAD-HIST-12).
    filed_accounts: FiledAccountsService
    #: Quoted passages of a company's SEC filing (REQ-DATA-SRC-16).
    filing_text: FilingTextService
    screener: ScreenerService
    #: Saved screens that run on a schedule and notify their owner.
    screen_alerts: ScreenAlertService
    briefings: BriefingService
    #: The backfill's daily top-up on the lake-writer lane (``backfill_topup``).
    backfill_topup: BackfillTopupService
    #: The full backfill as a long-running job of the app (``[ingest.backfill]
    #: run_in_app``), writing through the lake-writer lane batch by batch.
    backfill: BackfillJobService
    #: What is degraded right now, for the health report (P49).
    degraded: DegradedService
    #: Automatic deploys on the home PC: the Deploys view, its commands and
    #: the deployer's notices (docs/design/auto-deploy.md section 8).
    deploys: DeployService
    #: Every component's coarse health for the public status page (P49).
    status_board: StatusBoardService = field(init=False)
    platform: PlatformService = field(init=False)
    logs: LogViewService = field(init=False)
    #: Prepare for restart: the graceful drain every restart uses
    #: (docs/design/auto-deploy.md section 12).
    drain: DrainController = field(init=False)
    #: The stream inside the app (``[streaming] run_in_app``), writing
    #: through the lake-writer lane (REQ-ADV-STREAM-13).
    stream_host: StreamHostService = field(init=False)
    #: "Fetch data" from a chart without prices (REQ-UNIV-MKT-10).
    chart_fetch: ChartFetchService = field(init=False)
    live_prices: LivePricesService = field(init=False)
    #: Raw trades and quotes of a few chosen tickers (REQ-LEAD-TICK-1).
    raw_trades: RawTradeService = field(init=False)
    #: The engine inside the app with ``[engine] run_in_app`` (REQ-ADV-STREAM-13).
    engine_host: EngineHostService = field(init=False)
    intraday_setup: IntradaySetupService = field(init=False)
    #: HTTP requests in progress, the order gate and the streaming chat
    #: answers: what the drain waits for or closes.
    requests: RequestTracker = field(default_factory=RequestTracker)
    #: Request counts and times of this process, for ``/metrics``.
    http_metrics: HttpMetrics = field(default_factory=HttpMetrics)
    #: Seconds the last start took to migrate and open the stores.
    start_seconds: float | None = None
    order_gate: OrderGate = field(default_factory=OrderGate)
    chat_streams: ChatStreams = field(default_factory=ChatStreams)
    #: Reads that can stall, bounded and served from their last known value
    #: (``api/slow_reads.py``, REQ-QUAL-RES-2).
    slow_reads: SlowReads = field(default_factory=SlowReads)
    _user_finder: UserStrategyFinder | None = field(default=None, repr=False)
    #: The ASGI app serving these services, set by ``create_app``: the
    #: in-process scheduler runs briefings through its MCP tools (23.8).
    asgi_app: Any = field(default=None, repr=False)

    @classmethod
    def create(
        cls,
        context: AppContext,
        *,
        strategy_sources: Sequence[StrategySource] | None = None,
        broker_connector: BrokerConnector | None = None,
    ) -> Services:
        settings = context.settings
        runner = JobRunner(
            JobStore(settings.state.path),
            max_workers=settings.api.max_concurrent_jobs,
            secrets=lambda: _configured_secrets(context),
            # Roadmap 14.9: heavy lab jobs may run in a lab worker process.
            lab_executor=make_lab_executor(
                settings.lab.offload,
                state_path=settings.state.path,
                lake_path=settings.lake.path,
                open_lake=context.lake,
            ),
        )
        # REQ-QUAL-RES-7: every background job has a time limit
        runner.set_time_limit(lambda: 60.0 * context.settings.jobs.timeout_minutes)
        # REQ-QUAL-RES-14: one person's fetches and exports never fill the
        # shared queues
        from stonks.app.job_fairness import HeavyJobCap

        runner.set_submit_gate(
            HeavyJobCap(
                context.state,
                lambda: runner.fair_share_kinds,
                lambda: context.settings.jobs.max_heavy_per_person,
            ).check
        )
        # REQ-LAB-PAR-6: every lab pool of this process shares the
        # [lab.parallel] cap, so concurrent lab jobs never start more
        # worker processes than it and the tick and the API stay responsive.
        # The memory guard below counts them, so they must fit its limit too
        from stonks.lab.parallel import PROCESS_BUDGET

        PROCESS_BUDGET.configure(
            settings.lab.parallel, memory_limit=settings.jobs.memory_limit_bytes()
        )
        # P49: a lab job whose progress stops for the health check's limit
        # reads as stalled on every job read (REQ-LAB-RUN-13)
        runner.store.stall_after_seconds = lambda: (
            60.0 * context.settings.production.health.stalled_lab_job_minutes
        )
        # [jobs]: stop research jobs before they take the app down (the
        # 2026-12-08 memory incident, docs/operations.md)
        from stonks.app.memory_guard import MemoryGuard

        runner.watch_memory(
            MemoryGuard(
                runner,
                limit=lambda: context.settings.jobs.memory_limit_bytes(),
                interval=lambda: context.settings.jobs.memory_check_seconds,
                notify=lambda text: _memory_notice(context, text),
            )
        )
        catalog = CatalogService(
            sources=list(strategy_sources)
            if strategy_sources is not None
            else default_strategy_sources()
        )
        strategies = StrategyService(context, catalog)
        lab_verify = LabVerifyService(context, runner, objectives=lab_objectives())
        # a strategy that turns active gets its kept lake snapshot (REQ-LAB-REPRO-9)
        strategies.on_active.append(lab_verify.snapshot_after_promotion)
        orders = OrdersService(context)
        manual_orders = ManualOrdersService(context)
        lab = LabService(context, strategies, runner)
        portfolio = PortfolioService(context)
        assistant = AssistantService(context)
        assistant_chat = AssistantChatService(context, assistant)
        universes = UniverseService(context, runner)
        auth = _auth_service(context)
        quotas = QuotaService(context.state, lambda: context.settings.accounts.quotas)
        backfill = BackfillJobService(context, runner)
        market = MarketDataService(context)
        calendar_feeds = CalendarFeedService(context)
        calendar_push = CalendarPushService(context, calendar_feeds, runner)
        degraded = DegradedService(
            context, jobs=runner.store, backfill=backfill, assistant=assistant
        )
        deploys = DeployService(context)
        insights = InsightsService(context, portfolio)
        services = cls(
            context=context,
            runner=runner,
            jobs=JobService(
                runner, StreamTokenSigner(ttl_seconds=settings.api.stream_token_ttl_seconds)
            ),
            catalog=catalog,
            portfolio=portfolio,
            portfolio_access=PortfolioAccessService(context),
            strategies=strategies,
            model_versions=ModelVersionService(context, runner),
            lab_verify=lab_verify,
            ideas_recheck=IdeasRecheckService(context, runner),
            market=market,
            indices=IndexService(context, runner),
            orders=orders,
            manual_orders=manual_orders,
            live=LiveService(context),
            live_readiness=LiveReadinessService(context),
            order_drafts=OrderDraftService(context, manual_orders),
            tickets=TicketService(context),
            execution=ExecutionService(context),
            price_alerts=PriceAlertService(context, runner=runner),
            plans=PlanService(context),
            buyable=BuyableService(context),
            retirement_choices=RetirementChoiceService(context),
            ingest=IngestService(context, runner, after_prices=market.refresh_breadth),
            ticks=TickService(context, orders, runner),
            lab=lab,
            # Roadmap 14.9: the lab queue over the API for remote workers.
            lab_workers=LabWorkerService(context, runner),
            operations=OperationsService(
                context, degraded=degraded.blocks, deploy_check=deploys.health_check
            ),
            price_checks=PriceCheckService(context),
            sample_checks=SampleCheckService(context),
            reruns=RerunService(context),
            records=RecordService(context),
            filing_reviews=FilingReviewService(context),
            brokers=BrokerService(
                context, connector=broker_connector, secrets=lambda: _configured_secrets(context)
            ),
            # Wired here (not lazily) so the studio job kinds are registered
            # before recover_interrupted() and the first request.
            studio=StudioService(context, lab, runner),
            alerts=AlertService(context),
            backups=BackupService(context, runner, pause=[backfill]),
            connections=ConnectionsAppService(context),
            notifications=NotificationsAppService(context),
            schedule=ScheduleService(context),
            signals=SignalService(context, strategies, runner),
            universes=universes,
            auth=auth,
            signup=_signup_service(context, auth),
            quotas=quotas,
            account=AccountService(context, runner, quotas, auth),
            real_money=RealMoneyService(context),
            subscriptions=SubscriptionService(context),
            insights=insights,
            together=TogetherService(context, portfolio, insights),
            ledger=TrialLedgerService(context),
            assistant=assistant,
            assistant_chat=assistant_chat,
            assistant_tasks=AssistantTaskService(context, assistant, assistant_chat),
            assistant_models=ModelSlotService(context, assistant),
            # Roadmap 22.9: the research loop runs as a job, so it is wired
            # here with the other job kinds. It uses the assistant's model.
            research=ResearchService(
                context,
                lab,
                strategies,
                catalog,
                runner,
                model_factory=lambda: assistant.scheduled_model_factory,
            ),
            telegram=TelegramService(context),
            briefings=BriefingService(context, assistant, assistant_chat),
            factors=FactorService(context, runner),
            ranking=RankingService(context, runner),
            ranking_models=RankingModelService(context, runner),
            options=OptionsService(context, runner, portfolio),
            option_strategies=OptionStrategyService(context),
            calendars=CalendarService(context, runner, after_refresh=calendar_push.submit_all),
            calendar_feeds=calendar_feeds,
            calendar_push=calendar_push,
            instrument=InstrumentService(context, universe_filter=universes.access.visible_ids),
            company=CompanyService(context),
            today_markets=TodayMarketsService(context),
            filed_accounts=FiledAccountsService(context),
            filing_text=FilingTextService(context),
            screener=ScreenerService(context, universes, runner),
            screen_alerts=ScreenAlertService(context, runner),
            backfill_topup=BackfillTopupService(context, runner),
            backfill=backfill,
            degraded=degraded,
            deploys=deploys,
            # the base settings: a slow state file must not delay the bound
            slow_reads=SlowReads(lambda: context.base_settings.api.slow_read_wait_seconds),
        )
        services.schedule.bind(services)
        services.plans.bind(services)
        services.assistant_chat.followers.append(services.assistant_tasks.follow)
        services.assistant.on_turn_end = services.assistant_chat.person_is_free
        services.assistant.scheduled_place = services.assistant_chat.research_place
        services.assistant_chat.app_getter = lambda: services.asgi_app
        services.order_drafts.on_change = services.assistant_chat.draft_changed
        services.order_drafts.on_recheck = services.assistant_chat.draft_rechecked
        services.assistant_chat.risk_check = services.order_drafts.risk_check
        # The base settings: the status answer never waits on the overrides.
        services.status_board = StatusBoardService(services, settings=lambda: context.base_settings)
        services.drain = DrainController(services)
        # The console's Platform tab reads the native monitor (platform.read).
        services.platform = build_platform_service(lambda: context.base_settings.platform)
        # This process's own last log lines, for admins (REQ-OPS-OBS-8).
        services.logs = LogViewService(secrets=lambda: _configured_secrets(context))
        services.manual_orders.order_gate = services.order_gate
        services.tickets.order_gate = services.order_gate
        services.stream_host = StreamHostService(context, runner)
        host = services.stream_host
        services.live_prices = LivePricesService(context, host)
        host.looking = services.live_prices.looking
        services.engine_host = EngineHostService(context, host.feed)
        services.intraday_setup = IntradaySetupService(context, live_prices=lambda: host.state)
        services.price_alerts.live_prices = lambda: host.state
        services.chart_fetch = ChartFetchService(context, runner)
        services.raw_trades = RawTradeService(
            context,
            runner,
            sees_stream=services.live_prices.sees_stream,
            following=host.following,
        )
        return services

    def start(self, *, need_lake: bool = False) -> None:
        """Migrate both stores, fail jobs a previous process left behind and
        let registered code strategies be imported by class path while
        Python strategies are on (see ``app.user_strategies``).
        A lake that does not open leaves the app serving without it, unless
        ``need_lake`` (``AppContext.start``)."""
        self.context.start(need_lake=need_lake)
        self._crash_watch().started()
        # Held, parked and queued jobs are kept and resume after the app
        # serves (resume_after_start); only jobs left running by a crash
        # fail (docs/design/auto-deploy.md section 12.3).
        recovered = self.runner.store.recover_interrupted(keep_queued=self.runner.requeues)
        if recovered:
            _log.warning("jobs.recovered_interrupted", count=recovered)
        self.drain.recover_at_start()
        with self.context.state() as state:  # ticks run here, as jobs (TO-06)
            recover_interrupted_ticks(state)
        self._recover_interrupted_ingest()
        if self._user_finder is None:
            # Always installed: it resolves code strategies only while the
            # switch is on, read per import, so the console switch needs no
            # restart (REQ-STRAT-CODE-2).
            context = self.context
            self._user_finder = install_for(
                context.settings,
                enabled=lambda: code_strategies_on(context.settings),
            )
            if context.settings.api.allow_code_strategies and (why := code_strategies_blocked()):
                _log.warning("code_strategies.stay_off", reason=why)
        # The model slot reads what the model server holds in the background
        # and marks switches a previous process left open (CHAT-MODEL-22).
        self.assistant.start()

    def _recover_interrupted_ingest(self) -> None:
        """Close data updates a killed process left ``running`` (this
        process holds the lake, so none of them can still be writing). A
        lake another process holds is left alone: the next health run
        sweeps it."""
        try:
            with self.context.lake() as lake:
                recover_interrupted_ingest_runs(lake)
        except Exception as exc:
            _log.warning("ingest.recover_interrupted_failed", error=str(exc))

    def shutdown(self, wait: bool = True) -> None:
        # the engine ends its run first, while its prices still come. Then
        # the stream writes its finished bars and the backfill its batch in
        # flight, both through the lane
        self.engine_host.stop_hosted()
        self.stream_host.stop_hosted()
        self.live_prices.stop()
        self.backfill.stop_hosted()
        # Jobs that never started stay queued and start after the next
        # start; nothing is cancelled by a stop (section 12).
        self.runner.shutdown(wait=wait, keep_queued=True)
        self.studio.values.close()
        self.assistant.stop()
        if self._user_finder is not None:
            uninstall(self._user_finder)
            self._user_finder = None
        self._crash_watch().stopped()
        self.context.close()

    def _crash_watch(self) -> CrashWatch:
        """The crash loop alert (REQ-OPS-DEP-26), its files next to the state DB."""
        from stonks.notify import notifier_from_settings

        settings = self.context.settings
        return CrashWatch(
            Path(settings.state.path).parent,
            settings.crash_watch,
            notifier=notifier_from_settings(settings),
        )
