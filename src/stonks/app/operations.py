"""OperationsService — read-only views of the production layer: the risk
policy, the full health report and real / shadow P&L."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel, Field

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.app.context import AppContext
from stonks.app.degraded import DegradedBlockView
from stonks.app.errors import LakeUnavailableError, NotFoundError
from stonks.app.ownership import sees_all
from stonks.app.pagination import Page
from stonks.app.portfolio import DayChangeView
from stonks.app.price_currency import (
    BOOK_CURRENCY,
    Priced,
    book_currency,
    model_book_currencies,
    price_views,
)
from stonks.app.serialize import UtcDatetime, finite
from stonks.app.strategy_figures import FigureReader, StrategyFigures
from stonks.app.strategy_names import StrategyNamed
from stonks.auth.principal import Principal
from stonks.config import HealthConfig, RiskPolicy
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.progress import counted
from stonks.fx import stale_rate_day
from stonks.insights.flows import flows_or_missing, lake_fx_loader
from stonks.insights.labels import return_figures
from stonks.insights.models import ReturnFigure, UnconfirmedInflow
from stonks.insights.returns import (
    mwr,
    mwr_is_annualized,
    net_flows,
    twr,
    unconfirmed,
    value_change,
)
from stonks.ops import disk_encryption
from stonks.production.halts import HEALTH_ACTOR, read_health, run_health
from stonks.production.health import HealthCheck
from stonks.production.live.stamp import BookStamps
from stonks.production.pnl import PnlRow, load_corrections, load_pnl, old_price_day, stale_as_of
from stonks.production.pnl_costs import cost_split
from stonks.production.universe import EmptyUniverseError, production_tickers
from stonks.signup.mail_domain import MAIL_DOMAIN_WATCH, MailDomainWatch, sender_domain
from stonks.slo.service import ServiceLevelsView, board
from stonks.store.lake import DuckDBLake


class PnlRowView(BaseModel):
    day: date
    total_value: float = Field(
        description="In the `currency` of the series, `base_currency` in `base_rows`."
    )
    #: ``None`` on the first row and across gaps longer than a long weekend.
    daily_change: float | None
    daily_return: float | None
    #: Calendar days since the previous row.
    days_elapsed: int | None = None
    cumulative_return: float | None
    #: <= 0, relative to the running peak since inception.
    drawdown: float


class PnlCostSplitView(BaseModel):
    """What the book's value change over the rows is made of. Costs are
    positive: ``market - fees - financing - slippage = total``."""

    #: The value change before costs (null when the rows give no change).
    market: float | None
    fees: float = Field(description="In the `currency` of the series.")
    financing: float
    slippage: float
    #: The value change after costs, deposits and withdrawals taken out.
    total: float | None


class PnlCorrectionView(BaseModel):
    """A past day whose value changed after it was first recorded: that
    day and the next were recomputed (REQ-PORT-PNL-19)."""

    day: date
    previous_value: float = Field(description="In the `currency` of the series.")
    new_value: float = Field(description="In the `currency` of the series.")
    change: float
    #: Which writer changed it: ``tick`` (a rerun of that day),
    #: ``sync`` (a broker sync) or ``import`` (a statement import).
    source: str
    tick_id: str | None = None
    recorded_at: UtcDatetime
    #: Why, when it is known: a ``split`` or a ``dividend`` that arrived
    #: after its ex-date, with the ticker and that date.
    cause: Literal["split", "dividend"] | None = None
    ticker: str | None = None
    event_date: date | None = None


#: ``overview`` is the small answer for a first screen: every figure over the
#: whole history, but only the last :data:`OVERVIEW_DAYS` of ``rows``.
PnlView = Literal["full", "overview"]
OVERVIEW_DAYS = 93


class PnlSeries(BaseModel):
    """One row per day. ``strategy_id`` is ``None`` for the real portfolio
    and a shadow strategy's id for its virtual portfolio."""

    strategy_id: str | None
    rows: list[PnlRowView]
    #: The first day of the history. Earlier than the first of ``rows`` when
    #: the answer holds only the end of it (real portfolios only).
    first_day: date | None = None
    #: The worst ``drawdown`` of the whole range asked for, also when ``rows``
    #: holds only the end of it (real portfolios only).
    max_drawdown: float | None = None
    #: The currency of ``rows``, ``costs`` and ``corrections``. For a model
    #: book the one its instruments share.
    currency: str | None = Field(default=None, description=BOOK_CURRENCY)
    #: The portfolio's base currency (real portfolios only, roadmap 20.5).
    base_currency: str | None = None
    #: The book trades real money (LIVE); false is paper money (PAPER).
    #: ``None`` for a shadow book, which is never money (CHAT-GENUI-7).
    live: bool | None = None
    #: ``rows`` revalued in the base currency: cash as is, each holding at
    #: that day's close and FX rate. ``None`` for shadow books, or when
    #: a held currency has no FX rate on some day (see ``fx_missing``). The
    #: ``overview`` does not work them out: null there says nothing about rates.
    base_rows: list[PnlRowView] | None = None
    fx_missing: list[str] = []
    #: Deposits less withdrawals inside the range of the rows (real portfolios).
    net_flows: float = 0.0
    #: Cash that went up at the broker and is not confirmed as a deposit. It
    #: is out of every return here, which are not final while one is listed
    #: (REQ-LEAD-CASH-5).
    unconfirmed_inflows: list[UnconfirmedInflow] = []
    #: Time-weighted return over the rows: deposits and withdrawals taken
    #: out, so a deposit is never profit (``cumulative_return`` is the plain
    #: change in value).
    twr: float | None = None
    #: Money-weighted return over the rows (XIRR): per year over a year or
    #: more, else the plain rate over the range (REQ-BOOKS-PNL-8).
    mwr: float | None = None
    #: True when ``mwr`` is per year, false when it is the plain rate over a
    #: range under 365 days, ``None`` without a return.
    mwr_annualized: bool | None = None
    #: The same two returns, each with its method (TWR or MWR), the first
    #: and last date it covers and whether it is per year (REQ-BOOKS-PNL-10).
    returns: list[ReturnFigure] = []
    #: The oldest exchange rate day behind the latest of ``base_rows``;
    #: ``None`` when no rate was needed (REQ-BOOKS-X-12).
    fx_as_of: date | None = None
    #: ``fx_as_of`` when that rate is more than 5 business days older than
    #: the value's day; ``None`` when it is fresh (REQ-BOOKS-FX-9).
    fx_stale_day: date | None = None
    #: The headline value and day change (real portfolios), the same one
    #: ``/api/insights`` carries.
    day_change: DayChangeView | None = None
    #: The day of the prices behind the figures (the oldest one while a
    #: position has no newer price, REQ-DATA-LOSS-4), and whether it is older
    #: than one trading day (REQ-PORT-PNL-13).
    as_of: date | None = None
    stale: bool = False
    #: Fees, financing and slippage apart from market P&L over the rows
    #: (REQ-PORT-PNL-15). Null for shadow books.
    costs: PnlCostSplitView | None = None
    #: Changes to past days inside the rows' range (REQ-PORT-PNL-19).
    corrections: list[PnlCorrectionView] = []


class ShadowPnlSummary(StrategyNamed):
    strategy_id: str
    #: Registry status now (a promoted strategy keeps its shadow history).
    status: str | None
    days: int
    first_day: date | None
    latest_day: date | None
    total_value: float | None
    #: The currency of the model book: the one its instruments share, null
    #: when they differ or it is unknown.
    currency: str | None = None
    cumulative_return: float | None
    max_drawdown: float | None
    #: How to read the return: paper, its period, too early, old, trials.
    #: Null when the strategy left the registry.
    figures: StrategyFigures | None = None


class ShadowDecisionView(Priced, StrategyNamed):
    id: int
    tick_id: str
    strategy_id: str
    as_of: date
    ticker: str
    side: str
    #: Filled quantity, or the proposed quantity when rejected.
    quantity: float
    price: float | None
    status: str
    created_at: UtcDatetime


class HealthCheckView(BaseModel):
    name: str
    ok: bool
    detail: str
    #: A warning: worth fixing, but it never makes the report unhealthy and
    #: never opens a halt (open sign-up without email, waiting approvals).
    warning: bool = False
    #: The raw error of a check that crashed. ``null`` for anyone but admins.
    error_detail: str | None = None


class DataJobView(BaseModel):
    """One scheduled job that fills the lake, and its last success."""

    job: str
    #: What it brings, e.g. ``Prices``.
    title: str
    #: ``None``: it never succeeded on this install.
    last_success_at: UtcDatetime | None
    age_seconds: int | None
    last_run_at: UtcDatetime | None
    #: ``succeeded``, ``skipped`` (nothing to do) or ``failed``.
    last_status: str | None


class HealthReportView(BaseModel):
    healthy: bool
    checked_at: UtcDatetime
    checks: list[HealthCheckView]
    #: The ``[production.health]`` limits the checks were judged against.
    thresholds: HealthConfig
    #: Some block is degraded (P49): the app serves, slower or with older
    #: values. Separate from ``healthy``: never opens a halt.
    degraded: bool = False
    #: Each degraded block with a plain sentence, empty when none is.
    degraded_blocks: list[DegradedBlockView] = []


def _health_universe(lake: Any, configured: Any, tickers: Sequence[str] | None) -> list[str]:
    """``tickers``, else ``[production].universe`` resolved on today (a
    list, or a universe id's members). A universe that resolves to nothing
    checks no freshness, so it never opens the operational halt (BE-06)."""
    try:
        return production_tickers(lake, configured, datetime.now(UTC).date(), tickers=tickers)
    except EmptyUniverseError:
        return []


def with_extra_checks(view: HealthReportView, extra: list[HealthCheckView]) -> HealthReportView:
    """``view`` plus checks made outside the production report (sign-up
    mail, the mail domain, deploys). A failing one that is not a warning
    makes the report unhealthy (REQ-OPS-DEP-24). It was added after the
    operational halt was decided, so it never opens one."""
    failed = any(not c.ok and not c.warning for c in extra)
    return view.model_copy(
        update={"checks": [*view.checks, *extra], "healthy": view.healthy and not failed}
    )


class OperationsService:
    def __init__(
        self,
        context: AppContext,
        *,
        degraded: Callable[[], list[DegradedBlockView]] | None = None,
        deploy_check: Callable[[], HealthCheck | None] | None = None,
    ) -> None:
        self._ctx = context
        #: Automatic deploy problems (REQ-OPS-CD-39); None while deploys are off.
        self._deploy_check = deploy_check
        self._degraded = degraded or list

    # ---- risk --------------------------------------------------------------

    def risk_policy(self) -> RiskPolicy:
        return self._ctx.settings.production.risk.model_copy(deep=True)

    # ---- health ------------------------------------------------------------

    def health_report(
        self, tickers: Sequence[str] | None = None, *, principal: Principal | None = None
    ) -> HealthReportView:
        """Every check behind ``stonks health``; freshness covers ``tickers``
        or, by default, ``[production].universe``. Read-only: it lists open
        halts but never opens or clears one (TO-03). Raw errors are kept
        for admins and in-process callers (REQ-DATA-SURF-14)."""
        p = self._ctx.settings.production
        with self._ctx.state() as state, self._health_lake() as (lake, problem):
            universe = _health_universe(lake, p.universe, tickers) if lake is not None else []
            report = read_health(
                state,
                lake,
                universe,
                p.health,
                settings=self._ctx.settings,
                lake_problem=problem,
            )
        admin = sees_all(principal)
        return self._with_warnings(
            _health_view(report, p.health, self._degraded(), admin=admin), admin=admin
        )

    def run_health(
        self, tickers: Sequence[str] | None = None, *, actor: str = HEALTH_ACTOR
    ) -> HealthReportView:
        """The scheduled health job: the same checks, then the global
        operational halt is opened or cleared from them, as ``actor``.
        Callers are trusted (the scheduler, an admin through
        ``operations.run``)."""
        p = self._ctx.settings.production
        with self._ctx.state() as state, self._health_lake() as (lake, problem):
            universe = _health_universe(lake, p.universe, tickers) if lake is not None else []
            report = run_health(
                state,
                lake,
                universe,
                p.health,
                actor=actor,
                settings=self._ctx.settings,
                lake_problem=problem,
            )
        return self._with_warnings(_health_view(report, p.health, self._degraded()))

    @contextmanager
    def _health_lake(self) -> Iterator[tuple[DuckDBLake | None, str | None]]:
        """The lake, or ``None`` and why it does not open: the report then
        fails ``lake_open`` instead of failing itself (REQ-DATA-STORE-14)."""
        with ExitStack() as stack:
            try:
                lake = stack.enter_context(self._ctx.lake())
            except LakeUnavailableError as exc:
                yield None, str(exc)
                return
            yield lake, None

    def data_jobs(self) -> list[DataJobView]:
        """How long ago each scheduled data job last succeeded
        (REQ-DATA-FRESH-9). Reads the state only."""
        from stonks.scheduling.data_jobs import data_job_ages

        now = datetime.now(UTC)
        scheduler = self._ctx.settings.scheduler
        if not scheduler.enabled:
            return []
        with self._ctx.state() as state:
            jobs = data_job_ages(state, scheduler)
        out: list[DataJobView] = []
        for job in jobs:
            age = job.age(now)
            out.append(
                DataJobView(
                    job=job.job,
                    title=job.title,
                    last_success_at=job.last_success_at,
                    age_seconds=None if age is None else int(age.total_seconds()),
                    last_run_at=job.last_run_at,
                    last_status=job.last_status,
                )
            )
        return out

    def _with_warnings(self, view: HealthReportView, *, admin: bool = True) -> HealthReportView:
        return with_extra_checks(
            view,
            [
                *self.signup_checks(),
                *self.mail_domain_checks(),
                *self.deploy_checks(),
                *(self.disk_checks() if admin else []),
            ],
        )

    def disk_checks(
        self, *, watch: disk_encryption.DiskEncryptionWatch | None = None
    ) -> list[HealthCheckView]:
        """``disk_encryption`` (REQ-QUAL-THR-3), for admins only: a warning
        while a disk that holds the databases is not encrypted. No check
        where the machine cannot tell."""
        stores = self._ctx.settings
        paths = [Path(stores.state.path), Path(stores.lake.path)]
        found = (watch or disk_encryption.DISK_ENCRYPTION_WATCH).latest(paths)
        if found is None:
            return []
        detail = (
            "the disks that hold the data are encrypted"
            if found
            else "a disk that holds the data is not encrypted, or its encryption is paused."
            " Turn on BitLocker or device encryption in the Windows settings"
        )
        return [HealthCheckView(name="disk_encryption", ok=found, detail=detail, warning=not found)]

    def deploy_checks(self) -> list[HealthCheckView]:
        """``deploys`` (REQ-OPS-CD-39): a warning when an update failed and
        left the app stopped, updates have waited a day, or the deployer is
        silent. No check while automatic deploys are off. ``stonks health``
        runs the same check (:meth:`DeployService.health_check`)."""
        if self._deploy_check is None:
            return []
        check = self._deploy_check()
        if check is None:
            return []
        return [
            HealthCheckView(
                name=check.name, ok=check.ok, detail=check.detail, warning=check.warning
            )
        ]

    def signup_checks(self, *, email_available: bool | None = None) -> list[HealthCheckView]:
        """``signup_email`` (REQ-ACCT-SIGNUP-13, REQ-OPS-DEP-24): fails when
        an admin set sign-up to Open but no verification mail can go out,
        and warns when it is unset or Approval (an admin approves new
        accounts then). ``signup_waiting`` warns when an account has waited
        more than 48 hours for approval, or the proxy setup looks wrong.
        Neither opens the operational halt: trading never stops for mail."""
        from stonks.signup.mailer import mailer_from_env

        mode = self._ctx.settings.accounts.signup.mode
        works = mailer_from_env().available if email_available is None else email_available
        checks: list[HealthCheckView] = []
        if mode != "closed" and not works:
            set_up = "set STONKS_SMTP_HOST, STONKS_SMTP_FROM and STONKS_NOTIFY_PUBLIC_BASE_URL"
            if mode == "open":
                detail = (
                    "sign-up is set to Open but this server can't send verification email"
                    f" ({set_up}); new accounts wait for an admin"
                )
                checks.append(HealthCheckView(name="signup_email", ok=False, detail=detail))
            else:
                detail = (
                    f"sign-up is not closed but this server can't send email ({set_up});"
                    " new accounts wait for an admin"
                )
                checks.append(
                    HealthCheckView(name="signup_email", ok=False, detail=detail, warning=True)
                )
        else:
            checks.append(HealthCheckView(name="signup_email", ok=True, detail="ok"))
        problems: list[str] = []
        cutoff = (datetime.now(UTC) - timedelta(hours=48)).isoformat(timespec="seconds")
        with self._ctx.state() as state:
            waiting = state.sql(
                "SELECT COUNT(*) AS n FROM users WHERE approval = 'pending'"
                " AND deleted_at IS NULL AND created_at < ?",
                [cutoff],
            )[0]["n"]
        if waiting:
            problems.append(f"{counted(waiting, 'account')} waited more than 48 hours for approval")
        if mode != "closed":
            from stonks.signup.limits import PROXY_WATCH

            proxy = PROXY_WATCH.warning()
            if proxy:
                problems.append(proxy)
        if problems:
            checks.append(
                HealthCheckView(
                    name="signup_waiting", ok=False, detail="; ".join(problems), warning=True
                )
            )
        return checks

    def mail_domain_checks(self, *, watch: MailDomainWatch | None = None) -> list[HealthCheckView]:
        """``mail_domain`` (REQ-QUAL-OPEN-26): warns when the domain account
        emails come from has no SPF, DKIM or DMARC record. No check while
        email is not set up (``signup_email`` says that)."""
        from stonks.notify.settings import SmtpSettings

        smtp = SmtpSettings()
        domain = sender_domain(smtp.sender) if smtp.configured else None
        if domain is None:
            return []
        report = (watch or MAIL_DOMAIN_WATCH).latest(domain, smtp.dkim_selector)
        if report is None:
            detail = f"reading the mail records of {domain}"
            return [HealthCheckView(name="mail_domain", ok=True, detail=detail)]
        return [
            HealthCheckView(
                name="mail_domain", ok=report.ok, detail=report.sentence(), warning=not report.ok
            )
        ]

    def service_levels(self) -> ServiceLevelsView:
        """The written service levels and their results (REQ-OPS-OBS-9)."""
        with self._ctx.state() as state:
            return board(state, self._ctx.settings, datetime.now(UTC))

    # ---- P&L ---------------------------------------------------------------

    def pnl(
        self,
        since: date | None = None,
        *,
        portfolio_id: str = DEFAULT_PORTFOLIO_ID,
        view: PnlView = "full",
    ) -> PnlSeries:
        """One portfolio's daily P&L. Callers resolve ``portfolio_id``
        through ``PortfolioService.resolve`` first."""
        with self._ctx.state() as state:
            rows = load_pnl(state, since=since, portfolio_id=portfolio_id)
            snapshots, base = _snapshot_points(state, portfolio_id)
            found, flow_missing = flows_or_missing(
                state, portfolio_id, fx_loader=lake_fx_loader(self._ctx.lake)
            )
            flows = found or []
            points = [(r.day, r.total_value) for r in rows]
            # Costs inside the change: those after the first row's value.
            window = rows[0].day + timedelta(days=1) if rows else since
            split = cost_split(
                state,
                portfolio_id,
                since=window,
                value_change=_value_change(points, flows) if not flow_missing else None,
            )
            corrections = load_corrections(state, portfolio_id, since=since)
            old_prices = old_price_day(state, portfolio_id, SYSTEM_CLOCK.now())
            live = BookStamps(state, self._ctx.settings).live(portfolio_id)
            currency = book_currency(self._ctx, state, portfolio_id)
        shown = rows
        base_rows, missing, fx_as_of = None, list[str](), None
        if view == "overview":
            shown = [r for r in rows if r.day >= rows[-1].day - timedelta(days=OVERVIEW_DAYS)]
        else:
            base_rows, missing, fx_as_of = self._base_rows(snapshots, base, since)
        if flow_missing:
            missing = sorted({*missing, flow_missing})
        money_weighted = None if flow_missing else mwr(points, flows)
        today = datetime.now(UTC).date()
        held = [t for t, q in snapshots[-1].positions.items() if q] if snapshots else []
        headline = DayChangeView.of(
            rows,
            None if flow_missing else flows,
            tickers=held,
            today=today,
            old_prices=old_prices,
            currency=currency,
        )
        return PnlSeries(
            strategy_id=None,
            rows=[_pnl_view(r) for r in shown],
            first_day=snapshots[0].day if snapshots else None,
            max_drawdown=min((finite(r.drawdown) or 0.0 for r in rows), default=None),
            currency=currency,
            base_currency=base,
            live=live,
            base_rows=base_rows,
            fx_missing=missing,
            net_flows=net_flows(points, flows),
            unconfirmed_inflows=[
                UnconfirmedInflow(day=f.day, amount=f.amount, currency=base)
                for f in unconfirmed(points, flows)
            ],
            twr=None if flow_missing else twr(points, flows),
            mwr=money_weighted,
            mwr_annualized=None if money_weighted is None else mwr_is_annualized(points),
            returns=[] if flow_missing else return_figures(points, flows),
            fx_as_of=fx_as_of,
            fx_stale_day=(stale_rate_day([(fx_as_of, snapshots[-1].day)]) if snapshots else None),
            day_change=headline,
            as_of=headline.prices_from if headline else None,
            stale=headline is not None and headline.stale,
            costs=PnlCostSplitView(
                market=finite(split.market),
                fees=split.fees,
                financing=split.financing,
                slippage=split.slippage,
                total=finite(split.total),
            ),
            corrections=[
                PnlCorrectionView(
                    day=c.day,
                    previous_value=c.previous_value,
                    new_value=c.new_value,
                    change=c.change,
                    source=c.source,
                    tick_id=c.tick_id,
                    recorded_at=datetime.fromisoformat(c.recorded_at),
                    cause=cast("Any", c.cause),
                    ticker=c.ticker,
                    event_date=c.event_date,
                )
                for c in corrections
            ],
        )

    def _base_rows(
        self, snapshots: list[Any], base: str, since: date | None
    ) -> tuple[list[PnlRowView] | None, list[str], date | None]:
        """The daily P&L in ``base`` (see :mod:`stonks.fx.valuation`), the
        currencies with no rate, and the oldest rate day behind the last value."""
        from stonks.fx import FxRates, load_fx_rates
        from stonks.fx.units import quote_units
        from stonks.fx.valuation import CloseSeries, load_closes, values_in_base
        from stonks.production.pnl import daily_pnl

        tickers = sorted({t for s in snapshots for t in s.positions})
        closes = CloseSeries({})
        currencies: dict[str, str] = {}
        fx = FxRates([])
        if tickers:
            with self._ctx.lake() as lake:
                currencies = quote_units(lake, tickers)
                if any(c != base for c in currencies.values()):
                    closes = load_closes(lake, tickers, snapshots[0].day, snapshots[-1].day)
                    fx = load_fx_rates(lake, {*currencies.values(), base})
        points, missing = values_in_base(snapshots, closes, currencies, base, fx)
        if points is None:
            return None, missing, None
        held = (
            {currencies[t] for t in snapshots[-1].positions if t in currencies}
            if snapshots
            else set[str]()
        )
        used = [fx.rate_day(c, base, points[-1][0]) for c in held]
        oldest = min((d for d in used if d is not None), default=None)
        return [_pnl_view(r) for r in daily_pnl(points, since=since)], missing, oldest

    def shadow_pnl(self, strategy_id: str, since: date | None = None) -> PnlSeries:
        with self._ctx.state() as state:
            known = state.sql("SELECT 1 FROM strategies WHERE id = ?", [strategy_id])
            if not known:
                raise NotFoundError(f"no strategy with id {strategy_id!r}")
            rows = load_pnl(state, since=since, strategy_id=strategy_id)
            currency = model_book_currencies(self._ctx, state, [strategy_id]).get(strategy_id)
        as_of = rows[-1].day if rows else None
        return PnlSeries(
            strategy_id=strategy_id,
            rows=[_pnl_view(r) for r in rows],
            currency=currency,
            as_of=as_of,
            stale=as_of is not None and stale_as_of(as_of, datetime.now(UTC).date()),
        )

    def shadow_pnl_summaries(
        self, *, since: date | None = None, limit: int, offset: int
    ) -> Page[ShadowPnlSummary]:
        """Per strategy with a virtual portfolio: its latest value, return
        since inception and worst drawdown (within ``since``). A book that
        cannot be read keeps its row, marked unavailable (REQ-STRAT-STATE-7)."""
        with self._ctx.state() as state:
            registry = self._ctx.registry_on(state)
            handles = {h.id: h for h in registry.list_all()}
            reader = FigureReader(state, self._ctx.settings)
            ids_rows = state.sql(
                "SELECT DISTINCT strategy_id FROM shadow_portfolio_snapshots ORDER BY strategy_id"
            )
            ids = [r["strategy_id"] for r in ids_rows]
            page_ids = ids[offset : offset + limit]
            currencies = model_book_currencies(self._ctx, state, page_ids)
            items = []
            for sid in page_ids:
                handle = handles.get(sid)
                rows: list[PnlRow] = []
                figures = None
                try:
                    whole = load_pnl(state, strategy_id=sid)
                    if handle is not None:
                        figures = reader.read(handle, registry.get_reports(sid), whole)
                    if figures is None or not figures.unavailable:
                        rows = [r for r in whole if since is None or r.day >= since]
                except Exception as exc:
                    if handle is None:
                        continue
                    figures = reader.failed(handle, exc)
                if figures is not None:
                    # the answer is shared by everyone who asks
                    figures.unavailable_detail = None
                last = rows[-1] if rows else None
                items.append(
                    ShadowPnlSummary(
                        strategy_id=sid,
                        status=handle.status if handle else None,
                        days=len(rows),
                        first_day=rows[0].day if rows else None,
                        latest_day=last.day if last else None,
                        total_value=finite(last.total_value) if last else None,
                        currency=currencies.get(sid),
                        cumulative_return=finite(last.cumulative_return) if last else None,
                        max_drawdown=finite(min(r.drawdown for r in rows)) if rows else None,
                        figures=figures,
                    )
                )
        return Page[ShadowPnlSummary](items=items, total=len(ids), limit=limit, offset=offset)

    # ---- shadow decisions --------------------------------------------------

    def shadow_decisions(
        self,
        *,
        strategy_id: str | None = None,
        ticker: str | None = None,
        as_of: date | None = None,
        limit: int,
        offset: int,
    ) -> Page[ShadowDecisionView]:
        where: list[str] = []
        params: list[Any] = []
        for column, value in (
            ("strategy_id", strategy_id),
            ("ticker", ticker),
            ("as_of", as_of.isoformat() if as_of else None),
        ):
            if value is not None:
                where.append(f"{column} = ?")
                params.append(value)
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        with self._ctx.state() as state:
            total = int(state.sql(f"SELECT COUNT(*) FROM shadow_decisions{clause}", params)[0][0])
            rows = state.sql(
                f"SELECT * FROM shadow_decisions{clause} ORDER BY as_of DESC, id DESC "
                "LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
        items = [
            ShadowDecisionView(
                id=r["id"],
                tick_id=r["tick_id"],
                strategy_id=r["strategy_id"],
                as_of=date.fromisoformat(r["as_of"]),
                ticker=r["ticker"],
                side=r["side"],
                quantity=float(r["quantity"]),
                price=None if r["price"] is None else float(r["price"]),
                status=r["status"],
                created_at=datetime.fromisoformat(r["created_at"]),
            )
            for r in rows
        ]
        price_views(self._ctx, items)
        return Page[ShadowDecisionView](items=items, total=total, limit=limit, offset=offset)


def _health_view(
    report: Any,
    thresholds: HealthConfig,
    degraded: list[DegradedBlockView],
    *,
    admin: bool = True,
) -> HealthReportView:
    return HealthReportView(
        healthy=report.healthy,
        checked_at=report.checked_at,
        checks=[
            HealthCheckView(
                name=c.name,
                ok=c.ok,
                detail=c.detail,
                warning=c.warning,
                error_detail=c.error_detail if admin else None,
            )
            for c in report.checks
        ],
        thresholds=thresholds.model_copy(),
        degraded=bool(degraded),
        degraded_blocks=degraded,
    )


def _snapshot_points(state: Any, portfolio_id: str) -> tuple[list[Any], str]:
    """The portfolio's last snapshot per day (as ``load_pnl`` reads them)
    with cash and holdings, and its base currency."""
    import json

    from stonks.fx.valuation import SnapshotPoint
    from stonks.production.ledger import ledger_filter
    from stonks.production.pnl import _snapshot_day
    from stonks.production.pnl_restate import snapshot_changes

    where, params = ledger_filter(state, "portfolio_snapshots", portfolio_id)
    late = snapshot_changes(state, portfolio_id)
    rows = state.sql(
        "SELECT id, as_of, taken_at, cash, positions_json, total_value FROM portfolio_snapshots"
        f" WHERE {where} ORDER BY id",
        params,
    )
    by_day: dict[date, Any] = {}
    for r in rows:
        day = _snapshot_day(r["as_of"], r["taken_at"])
        by_day[day] = SnapshotPoint(
            day=day,
            # a late split or dividend counts as cash the day was short of
            cash=float(r["cash"]) + late.get(int(r["id"]), 0.0),
            positions=json.loads(r["positions_json"] or "{}"),
            total_value=float(r["total_value"]) + late.get(int(r["id"]), 0.0),
        )
    found = state.sql("SELECT base_currency FROM portfolios WHERE id = ?", [portfolio_id])
    base = str(found[0]["base_currency"]).upper() if found else "USD"
    return [by_day[d] for d in sorted(by_day)], base


def _value_change(points: Sequence[tuple[date, float]], flows: Sequence[Any]) -> float | None:
    """The value change over ``points`` less the deposits and withdrawals
    inside them, confirmed or not (0 with one point, ``None`` without points)."""
    if len(points) < 2:
        return 0.0 if points else None
    return value_change(points, flows)


def _pnl_view(row: PnlRow) -> PnlRowView:
    return PnlRowView(
        day=row.day,
        total_value=float(row.total_value),
        daily_change=finite(row.daily_change),
        daily_return=finite(row.daily_return),
        days_elapsed=row.days_elapsed,
        cumulative_return=finite(row.cumulative_return),
        drawdown=finite(row.drawdown) or 0.0,
    )
