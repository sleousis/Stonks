"""GoLiveService — the go-live gate (:mod:`stonks.production.golive`) as a
typed view for transports. Same checks and numbers as ``stonks golive
check``; it only reports and never changes a strategy's status.

An active strategy's evidence is its own sleeve of the default book
(REQ-STRAT-GATE-17). Through the API only that book's owner and admins see
those figures; anyone else gets the
verdicts with the P&L values and the live costs hidden (BE-46)."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID, Role
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError
from stonks.app.price_currency import model_book_currencies
from stonks.app.serialize import FiniteFloat, UtcText
from stonks.auth.principal import Principal
from stonks.config import GoLivePolicy
from stonks.fx.units import quote_units
from stonks.production.golive import PaperSource, evaluate_golive
from stonks.store.state import SqliteState

GoLiveCheckName = Literal[
    "status",
    "min_days",
    "max_drawdown",
    "max_drift",
    "min_trades",
    "survival",
    # a strategy that shorts (roadmap 16.4)
    "short_borrow_costs",
    # incubation grade ([golive] incubation = true, BL-25)
    "within_mc_band",
    "quit_rule",
    "promotion_preset",
    "nonzero_costs",
    "hypothesis_recorded",
    "backtest_min_trades",
    # REQ-STRAT-GATE-16 (P35): a crisis seen in the backtest
    "crisis_window",
]


class GoLiveCheckView(BaseModel):
    name: GoLiveCheckName
    passed: bool
    #: The measured value (days, drawdown fraction, drift, trades, passed
    #: survival reports); None when there is nothing to measure or it is
    #: not finite.
    value: FiniteFloat
    #: The ``[golive]`` limit it is compared against (for ``survival``, the
    #: number of stored reports); None for ``status``, or when not finite
    #: (e.g. an unbounded MinTRL).
    limit: FiniteFloat
    detail: str


class PromotionChecklistView(BaseModel):
    """What a reviewer reads before promoting; it doesn't change the
    verdict. ``None`` for anything not recorded."""

    #: Tuning trials of the lab run's strategy class (P2).
    n_trials_class: int | None = None
    #: Deflated Sharpe ratio of the ``deflated_sharpe`` report.
    dsr: FiniteFloat = None
    #: Probability of backtest overfitting of the ``pbo`` report.
    pbo: FiniteFloat = None
    #: Excess CAGR over the benchmark (``benchmark_relative`` report).
    excess_cagr: FiniteFloat = None
    premortem: str | None = None
    hypothesis: str | None = None
    #: Smallest book at which 95% of the out-of-sample backtest's opening
    #: orders buy at least one whole share (roadmap 23.1).
    min_capital: FiniteFloat = None
    #: What ``min_capital`` is in: the unit every instrument of the model
    #: book is quoted in. Null when they differ or it is not known.
    currency: str | None = None
    #: Share of the out-of-sample backtest's orders whole shares skipped.
    lot_skipped_share: FiniteFloat = None
    #: How the paper result reads against its test, in one phrase: On
    #: track, Below what its test suggested or Too early to tell, by the
    #: one rule the real-money record also uses (REQ-LEAD-GAP-3).
    track: str | None = None
    #: Why, in one sentence.
    track_reason: str | None = None


class CostComparisonView(BaseModel):
    """Live shortfall of the strategy's real orders against the cost
    model's estimate (BL-32, P22), in bps."""

    orders: int = 0
    live_is_bps: FiniteFloat = None
    modelled_bps: FiniteFloat = None
    #: Live minus modelled, over the orders that recorded an estimate.
    model_gap_bps: FiniteFloat = None


class OpenHaltView(BaseModel):
    """A halt in force that an approval leaves in place (REQ-STRAT-XA-4).
    Someone else's portfolio is only counted: its kind, time and name are
    null, since they tell how that person's trading goes (API-AUTH-18)."""

    kind: str | None = None
    scope: Literal["global", "portfolio"]
    #: ``buys`` stops new buys, ``all`` stops every order.
    halt: Literal["buys", "all"]
    #: The portfolio's name when it is the caller's own. Null for a global
    #: halt, and for someone else's portfolio.
    portfolio_name: str | None = None
    tripped_at: UtcText | None = None


class OtherFollowsView(BaseModel):
    """Other people's portfolios that will trade the strategy, counted by
    follow mode and stamp. Never whose they are."""

    mode: Literal["paper", "approve", "auto"]
    #: The portfolio is at a real-money stage.
    live: bool
    portfolios: int


class GoLiveReport(BaseModel):
    strategy_id: str
    status: str
    #: Where the paper P&L comes from: the strategy's shadow book, its own
    #: sleeve of the default portfolio once approved, the whole default
    #: portfolio (stored reports from before REQ-STRAT-GATE-17), or nothing
    #: (retired).
    source: PaperSource
    passed: bool
    checks: list[GoLiveCheckView]
    #: Promotion context (trial count, DSR, PBO, benchmark excess, ...).
    checklist: PromotionChecklistView = PromotionChecklistView()
    #: Live costs against the model; null without a real paper period.
    costs: CostComparisonView | None = None
    policy: GoLivePolicy
    #: Portfolios at a real-money stage that follow the strategy in approve
    #: or automatic mode: approving it sends them real orders.
    real_money_books: int = 0
    #: Halts in force over every portfolio, or over a portfolio that follows
    #: it (the default one too, which follows on approval). Approving shows
    #: them and never lifts them (REQ-STRAT-XA-4).
    open_halts: list[OpenHaltView] = []
    #: Other people's portfolios that follow the strategy in a mode that
    #: places orders, counted by mode and stamp (REQ-STRAT-GATE-12).
    other_follows: list[OtherFollowsView] = []


#: Checks whose value is read from the paper P&L.
PNL_CHECKS = frozenset({"max_drawdown", "max_drift", "within_mc_band", "quit_rule"})
HIDDEN = "hidden: the default book's figures are for its owner and admins"
#: Sources read from the default book, whose figures only its owner and
#: admins see (BE-46).
_DEFAULT_BOOK_SOURCES = frozenset({"sleeve", "portfolio"})


class GoLiveService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def check(
        self, strategy_id: str, since: date | None = None, *, principal: Principal | None = None
    ) -> GoLiveReport:
        """Evaluate the strategy's paper period against ``[golive]``.
        ``NotFoundError`` for an unknown id. With a ``principal`` that is
        neither an admin nor the default book's owner, the default book's
        figures are hidden (BE-46). ``real_money_books`` counts the followers
        that trade real money once it is approved."""
        from stonks.production.live.stages import other_follows, real_money_books

        policy = self._ctx.settings.golive
        with self._ctx.state() as state:
            registry = self._ctx.registry_on(state)
            try:
                report = evaluate_golive(
                    state,
                    registry,
                    strategy_id,
                    policy,
                    since=since,
                    production_universe=self._ctx.settings.production.universe,
                )
            except KeyError:
                raise NotFoundError(f"no strategy with id {strategy_id!r}") from None
            hide = report.source in _DEFAULT_BOOK_SOURCES and not _sees_default_book(
                state, principal
            )
            real = real_money_books(state, strategy_id)
            halts = open_halts(state, strategy_id, principal)
            others = other_follows(state, strategy_id, principal.user_id) if principal else []
            view = self._view(report, policy).model_copy(
                update={
                    "real_money_books": real,
                    "open_halts": halts,
                    "other_follows": [
                        OtherFollowsView(mode=o.mode, live=o.live, portfolios=o.portfolios)  # type: ignore[arg-type]
                        for o in others
                    ],
                }
            )
            if view.checklist.min_capital is not None:
                view.checklist.currency = model_book_currencies(
                    self._ctx, state, [strategy_id], read=quote_units
                ).get(strategy_id)
        if not hide:
            return view
        return view.model_copy(
            update={
                "checks": [
                    c.model_copy(update={"value": None, "detail": HIDDEN})
                    if c.name in PNL_CHECKS
                    else c
                    for c in view.checks
                ],
                "costs": None,
            }
        )

    @staticmethod
    def _view(report: Any, policy: GoLivePolicy) -> GoLiveReport:
        return GoLiveReport(
            strategy_id=report.strategy_id,
            status=report.status,
            source=report.source,
            passed=report.passed,
            checks=[
                GoLiveCheckView(
                    name=c.name,  # type: ignore[arg-type]
                    passed=c.passed,
                    value=c.value,
                    limit=c.limit,
                    detail=c.detail,
                )
                for c in report.checks
            ],
            checklist=PromotionChecklistView.model_validate(report.checklist),
            costs=CostComparisonView.model_validate(report.costs) if report.costs else None,
            policy=policy.model_copy(deep=True),
        )


def open_halts(
    state: SqliteState, strategy_id: str, principal: Principal | None = None
) -> list[OpenHaltView]:
    """The halts an approval of ``strategy_id`` meets (REQ-STRAT-XA-4):
    every global halt in force, and every portfolio halt on a portfolio
    that follows it or on the default portfolio, oldest first. The name of a
    portfolio, and the kind and time of its halt, show only to its owner (no
    ``principal``: the shell, which sees all)."""
    from stonks.production.halts import list_halts

    followers = {
        str(r["portfolio_id"])
        for r in state.sql(
            "SELECT DISTINCT portfolio_id FROM subscriptions"
            " WHERE strategy_id = ? AND portfolio_id IS NOT NULL",
            [strategy_id],
        )
    } | {DEFAULT_PORTFOLIO_ID}
    halts = [
        h
        for h in list_halts(state)
        if h.scope == "global" or (h.scope == "portfolio" and h.portfolio_id in followers)
    ]
    owners = {
        str(r["id"]): (r["owner_id"], r["name"])
        for r in state.sql("SELECT id, owner_id, name FROM portfolios")
    }
    mine = None if principal is None else principal.scope.user_id
    out: list[OpenHaltView] = []
    for h in sorted(halts, key=lambda x: x.id):
        name = None
        shown = h.scope == "global"
        if h.scope == "portfolio" and h.portfolio_id in owners:
            owner, pf_name = owners[h.portfolio_id]
            shown = principal is None or (mine is not None and owner == mine)
            name = pf_name if shown else None
        out.append(
            OpenHaltView(
                kind=h.kind if shown else None,
                scope=h.scope,  # type: ignore[arg-type]
                halt=h.halt,
                portfolio_name=name,
                tripped_at=h.tripped_at if shown else None,
            )
        )
    return out


def _sees_default_book(state: SqliteState, principal: Principal | None) -> bool:
    """No principal (the CLI, a service), an admin, or the default book's owner."""
    if principal is None or principal.role is Role.ADMIN or principal.scope.is_service:
        return True
    rows = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [DEFAULT_PORTFOLIO_ID])
    return bool(rows) and rows[0]["owner_id"] == principal.scope.user_id


def golive_service(services: Any) -> GoLiveService:
    """A :class:`GoLiveService` over a ``Services`` container's context."""
    return GoLiveService(services.context)
